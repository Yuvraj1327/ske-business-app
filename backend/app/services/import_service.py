"""
Excel import processing.

Design notes (documented simplifications for this MVP):

- Processing runs via FastAPI's BackgroundTasks rather than a dedicated
  queue (Celery/RQ + Redis). This still satisfies "don't block the API" for
  realistic small-business import sizes (hundreds to low thousands of rows).
  For very large files or multi-worker deployments, swap the BackgroundTask
  call for a real queue — the processing function itself doesn't change,
  only how it gets invoked.
- Three entity types are supported: `customers`, `products` (simple flat
  column imports), and `picklists` (the delivery-agent workflow — a
  structurally different Excel with metadata header rows before the data
  table; see `_process_picklist_import` and app/services/picklist_service.py
  for what a picklist row actually creates). Importing other financial
  records isn't supported — that needs its own validation rules that
  weren't specified, so it's not invented here.
- Uploaded files ARE persisted (see app/core/storage.py) to the configured
  Supabase Storage bucket, with a graceful local-placeholder fallback if
  Storage isn't reachable/configured, so an import never hard-fails purely
  because of the optional file-preservation step.
"""
import io
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from openpyxl import load_workbook
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import log_action
from app.core.exceptions import ValidationError
from app.core.storage import upload_import_file
from app.db.session import AsyncSessionLocal
from app.models.customer import Customer
from app.models.import_job import ImportJob, ImportJobRow
from app.models.picklist import Picklist, PicklistItem
from app.models.product import Product
from app.models.role import Role
from app.models.user import User
from app.repositories.import_repo import ImportRepository
from app.schemas.import_job import ImportJobResponse
from app.services.picklist_service import create_sale_for_picklist_row, find_or_create_customer
from app.utils.pagination import PaginationParams

# Friendly header spellings accepted in a customer sheet (matched after
# lower-casing / trimming) -> canonical column name.
_CUSTOMER_HEADER_ALIASES = {
    "customer name": "name",
    "customer code": "code",
    "external_code": "code",
    "gstin": "gst_number",
    "gst": "gst_number",
    "gst number": "gst_number",
    "type": "category",
    "outlet type": "category",
    "credit limit": "credit_limit",
    "credit customer": "credit_customer",
    "opening balance": "opening_balance",
    "mobile": "phone",
}

CUSTOMER_TEMPLATE_HEADERS = [
    "Code", "Name", "Phone", "Area", "Route", "Type", "Address", "GSTIN",
    "Credit limit", "Salesman", "Credit customer", "Opening balance",
]

SUPPORTED_ENTITY_TYPES = {"customers", "products", "picklists", "picklists_generic"}

_COLUMN_SPECS = {
    "customers": {
        "required": ["name"],
        "optional": [
            "phone", "email", "address", "gst_number", "code", "area", "route", "category",
            "credit_limit", "credit_customer", "opening_balance", "salesman",
        ],
    },
    "products": {"required": ["name", "default_price"], "optional": ["sku", "unit"]},
}


class ImportService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.imports = ImportRepository(db)

    async def start_import(
        self,
        entity_type: str,
        file_name: str,
        file_bytes: bytes,
        uploaded_by: uuid.UUID,
        delivery_agent_id: uuid.UUID | None = None,
    ) -> ImportJobResponse:
        if entity_type not in SUPPORTED_ENTITY_TYPES:
            raise ValidationError(f"entity_type must be one of {sorted(SUPPORTED_ENTITY_TYPES)}", field="entity_type")
        if not file_name.lower().endswith((".xlsx", ".xlsm")):
            raise ValidationError("Only .xlsx files are supported.", field="file")
        if not file_bytes:
            raise ValidationError("Uploaded file is empty.", field="file")

        if entity_type == "picklists_generic":
            if delivery_agent_id is None:
                raise ValidationError("Select the Delivery Agent for this picklist.", field="delivery_agent_id")
        if entity_type == "picklists":
            delivery_agent_id = await self.resolve_picklist_agent(file_bytes, delivery_agent_id)
            if delivery_agent_id is None:
                raise ValidationError(
                    "Select the Delivery Agent for this picklist (the file's delivery rep did not match anyone).",
                    field="delivery_agent_id",
                )
            agent_result = await self.db.execute(select(User).where(User.id == delivery_agent_id))
            if agent_result.scalar_one_or_none() is None:
                raise ValidationError("Selected delivery agent does not exist.", field="delivery_agent_id")

        file_url = upload_import_file(file_name, file_bytes)

        job = ImportJob(
            file_name=file_name,
            file_url=file_url,
            entity_type=entity_type,
            status="queued",
            uploaded_by=uploaded_by,
        )
        job = await self.imports.create_job(job)
        log_action(self.db, None, "import.upload", f"Import started: {file_name} ({entity_type})", "import", job.id)
        await self.db.commit()

        return ImportJobResponse.model_validate(job)

    async def resolve_picklist_agent(self, file_bytes: bytes, delivery_agent_id: uuid.UUID | None) -> uuid.UUID | None:
        """The agent chosen in the form wins; otherwise the file's
        'Delivery rep' / 'Delivery agent' line is matched to an active
        delivery-agent user by name. Returns None when neither is available."""
        if delivery_agent_id is not None:
            return delivery_agent_id
        try:
            workbook = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
            label = None
            for row in workbook.active.iter_rows(values_only=True):
                first = str(row[0]).strip().lower() if row and row[0] is not None else ""
                if first in {"delivery rep", "delivery agent"}:
                    label = next((str(c).strip() for c in row[1:] if c is not None and str(c).strip()), None)
                    break
        except Exception:
            return None
        if not label:
            return None
        name = split_code_name(label)[1].lower()
        rows = await self.db.execute(
            select(User).join(Role, Role.id == User.role_id).where(Role.name == "delivery_agent", User.is_active.is_(True))
        )
        for user in rows.scalars().all():
            if user.full_name.strip().lower() == name:
                return user.id
        return None

    async def get_job(self, job_id: uuid.UUID) -> ImportJobResponse:
        job = await self.imports.get_job(job_id)
        if job is None:
            raise ValidationError("Import job not found.")
        return ImportJobResponse.model_validate(job)

    async def list_jobs(self, pagination: PaginationParams):
        items, total = await self.imports.list_jobs(pagination)
        return [ImportJobResponse.model_validate(j) for j in items], total

    async def list_job_rows(self, job_id: uuid.UUID, pagination: PaginationParams, status: str | None):
        return await self.imports.list_job_rows(job_id, pagination, status)

    async def delete_job(self, job_id: uuid.UUID) -> None:
        """
        Deletes an import history record. This removes only the job's
        tracking/log entry (and its row-level results) — it deliberately
        does NOT delete any business data the import created (customers,
        sales, picklists, etc.), since "delete this history entry" and
        "undo everything it imported" are very different, more dangerous
        actions that weren't requested. If a Picklist references this job
        (Picklist.import_job_id), that reference is cleared first (set to
        NULL) so the picklist and its sales/customers/collections are
        preserved untouched — only the "which import created this" link is
        removed.
        """
        job = await self.imports.get_job(job_id)
        if job is None:
            raise ValidationError("Import job not found.")

        try:
            linked_picklists = await self.db.execute(select(Picklist).where(Picklist.import_job_id == job_id))
            for picklist in linked_picklists.scalars().all():
                picklist.import_job_id = None
            await self.db.flush()

            await self.imports.delete_job(job)
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise


async def process_import_job(
    job_id: uuid.UUID,
    file_bytes: bytes,
    delivery_agent_id: uuid.UUID | None = None,
    dispatch_now: bool = True,
    options: dict | None = None,
) -> None:
    """
    Runs as a FastAPI BackgroundTask AFTER the upload response has already
    been sent — this is what keeps the API responsive regardless of file
    size (see module docstring). Uses its own DB session since the
    request-scoped session is closed by the time this runs.
    """
    async with AsyncSessionLocal() as db:
        repo = ImportRepository(db)
        job = await repo.get_job(job_id)
        if job is None:
            return

        job.status = "processing"
        job.started_at = datetime.utcnow()
        await repo.save_job(job)
        await db.commit()

        try:
            if job.entity_type == "picklists_generic":
                total_rows, success_rows, failed_rows, job_rows = await _process_generic_picklist_import(
                    db, job, file_bytes, delivery_agent_id, options or {}, dispatch_now
                )
            elif job.entity_type == "picklists":
                total_rows, success_rows, failed_rows, job_rows = await _process_picklist_import(
                    db, job, file_bytes, delivery_agent_id, dispatch_now
                )
            else:
                total_rows, success_rows, failed_rows, job_rows = await _process_flat_import(db, job, file_bytes)

            if job_rows:
                await repo.add_rows(job_rows)

            job.total_rows = total_rows
            job.success_rows = success_rows
            job.failed_rows = failed_rows
            job.status = "completed"
            job.completed_at = datetime.utcnow()
            await repo.save_job(job)
            await db.commit()

        except Exception as exc:
            await db.rollback()
            # Re-fetch since the failed transaction above may have expired
            # the in-memory object's session association.
            job = await repo.get_job(job_id)
            if job is not None:
                job.status = "failed"
                job.error_message = f"Could not process file: {exc}"
                job.completed_at = datetime.utcnow()
                await repo.save_job(job)
                await db.commit()


async def _process_flat_import(db: AsyncSession, job: ImportJob, file_bytes: bytes):
    """The original customers/products import path — a flat sheet with a
    single header row followed by data rows. Unchanged from before
    picklists were added."""
    workbook = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    sheet = workbook.active

    rows_iter = sheet.iter_rows(values_only=True)
    try:
        header_row = next(rows_iter)
    except StopIteration:
        raise ValueError("The file has no rows.")

    headers = [str(h).strip().lower() if h is not None else "" for h in header_row]
    if job.entity_type == "customers":
        headers = [_CUSTOMER_HEADER_ALIASES.get(h, h) for h in headers]
    spec = _COLUMN_SPECS[job.entity_type]
    missing_required = [col for col in spec["required"] if col not in headers]
    if missing_required:
        raise ValueError(f"Missing required column(s): {', '.join(missing_required)}")

    col_index = {name: idx for idx, name in enumerate(headers)}

    existing_keys: set[str] = set()
    by_code: dict[str, Customer] = {}
    by_name: dict[str, Customer] = {}
    salesmen_by_name: dict[str, uuid.UUID] = {}
    if job.entity_type == "customers":
        result = await db.execute(select(Customer.phone).where(Customer.phone.is_not(None)))
        existing_keys = {p for (p,) in result.all() if p}
        for c in (await db.execute(select(Customer))).scalars().all():
            if c.external_code:
                by_code[c.external_code.lower()] = c
            by_name.setdefault(c.name.strip().lower(), c)
        sm_rows = await db.execute(
            select(User.id, User.full_name).join(Role, Role.id == User.role_id).where(Role.name == "salesman", User.is_active.is_(True))
        )
        salesmen_by_name = {name.strip().lower(): uid for uid, name in sm_rows.all()}
    elif job.entity_type == "products":
        result = await db.execute(select(Product.sku).where(Product.sku.is_not(None)))
        existing_keys = {s for (s,) in result.all() if s}

    total_rows = 0
    success_rows = 0
    failed_rows = 0
    job_rows: list[ImportJobRow] = []
    new_entities: list = []

    for row_number, row in enumerate(rows_iter, start=2):  # row 1 was the header
        if row is None or all(cell is None for cell in row):
            continue  # skip fully blank rows silently, not counted
        total_rows += 1

        raw_data = {headers[i]: row[i] for i in range(len(headers)) if i < len(row)}

        try:
            if job.entity_type == "customers":
                entity, dedupe_key = _build_customer(raw_data, col_index, row)
                sm_label = str(raw_data.get("salesman") or "").strip().lower()
                if sm_label:
                    sm_id = salesmen_by_name.get(sm_label)
                    if sm_id is None:
                        raise ValueError(f"Salesman '{raw_data.get('salesman')}' was not found")
                    entity.assigned_salesman_id = sm_id
                # Upsert: an existing customer with the same code (or, failing
                # that, the same name) is UPDATED instead of rejected.
                existing = by_code.get((entity.external_code or "").lower()) if entity.external_code else None
                if existing is None and not entity.external_code:
                    existing = by_name.get(entity.name.strip().lower())
                if existing is not None:
                    for attr in ("phone", "email", "address", "gst_number", "route", "category", "assigned_salesman_id"):
                        value = getattr(entity, attr)
                        if value:
                            setattr(existing, attr, value)
                    if entity.external_code and not existing.external_code:
                        existing.external_code = entity.external_code
                    if raw_data.get("credit_limit") not in (None, ""):
                        existing.credit_limit = entity.credit_limit
                    if raw_data.get("opening_balance") not in (None, ""):
                        existing.opening_balance = entity.opening_balance
                    if raw_data.get("credit_customer") not in (None, ""):
                        existing.is_credit = entity.is_credit
                    success_rows += 1
                    job_rows.append(
                        ImportJobRow(import_job_id=job.id, row_number=row_number, status="success", raw_data=_json_safe(raw_data))
                    )
                    continue
                if entity.external_code:
                    by_code[entity.external_code.lower()] = entity
                by_name.setdefault(entity.name.strip().lower(), entity)
            else:
                entity, dedupe_key = _build_product(raw_data, col_index, row)

            if dedupe_key and dedupe_key in existing_keys:
                raise ValueError(f"Duplicate value '{dedupe_key}' already exists — row skipped.")

            if dedupe_key:
                existing_keys.add(dedupe_key)
            new_entities.append(entity)
            success_rows += 1
            job_rows.append(
                ImportJobRow(import_job_id=job.id, row_number=row_number, status="success", raw_data=_json_safe(raw_data))
            )
        except Exception as row_exc:
            failed_rows += 1
            job_rows.append(
                ImportJobRow(
                    import_job_id=job.id,
                    row_number=row_number,
                    status="failed",
                    error_message=str(row_exc),
                    raw_data=_json_safe(raw_data),
                )
            )

    if new_entities:
        db.add_all(new_entities)

    return total_rows, success_rows, failed_rows, job_rows


_PICKLIST_HEADER_LABELS = {"invoice number", "customer code", "customer name", "amount payable"}
_PICKLIST_META_KEYS = {"picklist no", "delivery agent", "delivery rep", "psr route", "delivery date", "warehouse"}


async def _process_picklist_import(
    db: AsyncSession,
    job: ImportJob,
    file_bytes: bytes,
    delivery_agent_id: uuid.UUID | None,
    dispatch_now: bool = True,
):
    """
    Parses the client's delivery-picklist Excel format: a few metadata rows
    (Picklist No / Delivery agent / PSR Route) followed by a data table with
    its own header row (No., Invoice Number, Customer Code, Customer Name,
    sales man, Amount Payable), then a trailing "Total" row.

    Each data row creates a Customer (matched-or-created), a Sale + one
    synthetic SaleItem + Invoice (see picklist_service.create_sale_for_picklist_row),
    and a PicklistItem tracking its delivery/collection status — all wrapped
    under one Picklist header row for this import.
    """
    if delivery_agent_id is None:
        raise ValueError("No delivery agent was specified for this picklist import.")

    workbook = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    sheet = workbook.active
    all_rows = list(sheet.iter_rows(values_only=True))

    metadata: dict[str, str] = {}
    header_row_index: int | None = None
    header_cols: dict[str, int] = {}

    for idx, row in enumerate(all_rows):
        if row is None:
            continue
        first_cell = str(row[0]).strip().lower() if row[0] is not None else ""

        if first_cell in _PICKLIST_META_KEYS:
            value = next((str(c).strip() for c in row[1:] if c is not None and str(c).strip()), "")
            metadata[first_cell] = value
            continue

        normalized_cells = {str(c).strip().lower() for c in row if c is not None}
        if _PICKLIST_HEADER_LABELS.issubset(normalized_cells):
            header_row_index = idx
            header_cols = {str(c).strip().lower(): i for i, c in enumerate(row) if c is not None}
            break

    if header_row_index is None:
        raise ValueError(
            "Could not find the picklist's column header row "
            "(expected columns: No., Invoice Number, Customer Code, Customer Name, Amount Payable)."
        )
    if "picklist no" not in metadata:
        raise ValueError("Missing 'Picklist No' in the file header.")

    picklist_no = metadata["picklist no"]

    existing_result = await db.execute(select(Picklist).where(Picklist.picklist_no == picklist_no))
    if existing_result.scalar_one_or_none() is not None:
        raise ValueError(f"Picklist '{picklist_no}' has already been imported.")

    salesmen_by_name = await _salesmen_by_name(db)
    picklist = Picklist(
        picklist_no=picklist_no,
        delivery_agent_id=delivery_agent_id,
        psr_route=metadata.get("psr route"),
        raw_delivery_agent_label=metadata.get("delivery agent") or metadata.get("delivery rep"),
        import_job_id=job.id,
        total_amount=0,
        created_by=job.uploaded_by,
        stage="dispatched" if dispatch_now else "assigned",
        dispatched_at=datetime.utcnow() if dispatch_now else None,
        delivery_date=_parse_excel_date(metadata.get("delivery date")),
        warehouse=metadata.get("warehouse"),
    )
    db.add(picklist)
    await db.flush()

    total_rows = 0
    success_rows = 0
    failed_rows = 0
    job_rows: list[ImportJobRow] = []
    running_total = 0

    for row_number, row in enumerate(all_rows[header_row_index + 1 :], start=header_row_index + 2):
        if row is None or all(cell is None for cell in row):
            continue

        no_idx = header_cols.get("no.", 0)
        no_value = row[no_idx] if no_idx < len(row) else None
        if no_value is None or str(no_value).strip().lower() == "total":
            continue  # trailing Total row — not a data row

        total_rows += 1
        raw_data = {label: (row[i] if i < len(row) else None) for label, i in header_cols.items()}

        try:
            invoice_number = str(raw_data.get("invoice number") or "").strip()
            customer_name = str(raw_data.get("customer name") or "").strip()
            customer_code = str(raw_data.get("customer code") or "").strip() or None
            salesman_label = str(raw_data.get("sales man") or raw_data.get("salesman") or "").strip() or None
            amount_raw = raw_data.get("amount payable")

            if not invoice_number:
                raise ValueError("'Invoice Number' is required")
            if not customer_name:
                raise ValueError("'Customer Name' is required")
            try:
                amount = float(amount_raw)
            except (TypeError, ValueError):
                raise ValueError("'Amount Payable' must be a number")
            if amount < 0:
                raise ValueError("'Amount Payable' cannot be negative")

            sales_route = str(raw_data.get("sales route") or "").strip() or None
            delivery_route = str(raw_data.get("delivery route") or "").strip() or None
            credit_note = _num(raw_data.get("credit note") or next((v for k, v in raw_data.items() if k.startswith("credit note")), None))
            invoice_amount = _num(raw_data.get("invoice amount")) or (Decimal(str(amount)) + credit_note)

            customer = await find_or_create_customer(db, customer_code, customer_name, job.uploaded_by)
            if delivery_route and not customer.route:
                customer.route = delivery_route
            if customer.assigned_salesman_id is None:
                matched = _match_salesman(salesmen_by_name, sales_route or salesman_label)
                if matched is not None:
                    customer.assigned_salesman_id = matched
            sale = await create_sale_for_picklist_row(
                db, customer, invoice_number, amount, job.started_at.date() if job.started_at else datetime.utcnow().date(), job.uploaded_by
            )

            item = PicklistItem(
                picklist_id=picklist.id,
                row_no=int(no_value) if str(no_value).strip().lstrip("-").isdigit() else row_number,
                invoice_number=invoice_number,
                customer_code=customer_code,
                customer_name=customer_name,
                salesman_label=salesman_label,
                amount_payable=amount,
                customer_id=customer.id,
                sale_id=sale.id,
                status="pending",
                invoice_amount=invoice_amount,
                credit_note=credit_note,
                sales_route=sales_route,
                delivery_route=delivery_route,
            )
            db.add(item)
            await db.flush()

            running_total += amount
            success_rows += 1
            job_rows.append(
                ImportJobRow(import_job_id=job.id, row_number=row_number, status="success", raw_data=_json_safe(raw_data))
            )
        except Exception as row_exc:
            failed_rows += 1
            job_rows.append(
                ImportJobRow(
                    import_job_id=job.id,
                    row_number=row_number,
                    status="failed",
                    error_message=str(row_exc),
                    raw_data=_json_safe(raw_data),
                )
            )

    if picklist.delivery_date is None:
        picklist.delivery_date = date.today()
    picklist.total_amount = running_total
    await db.flush()

    return total_rows, success_rows, failed_rows, job_rows


def _num(value) -> Decimal:
    try:
        return Decimal(str(value).replace(",", "").strip()) if value not in (None, "") else Decimal("0")
    except InvalidOperation:
        return Decimal("0")


def _parse_excel_date(value) -> date | None:
    if value is None or str(value).strip() == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(text[:10] if fmt == "%Y-%m-%d" else text, fmt).date()
        except ValueError:
            continue
    return None


def split_code_name(label: str | None) -> tuple[str, str]:
    """'S01 - Arjun Mehta' -> ('S01', 'Arjun Mehta'); a bare name -> ('', name)."""
    text = (label or "").strip()
    if " - " in text:
        code, name = text.split(" - ", 1)
        return code.strip(), name.strip()
    return "", text


async def _salesmen_by_name(db: AsyncSession) -> dict[str, uuid.UUID]:
    rows = await db.execute(
        select(User.id, User.full_name).join(Role, Role.id == User.role_id).where(Role.name == "salesman", User.is_active.is_(True))
    )
    return {name.strip().lower(): uid for uid, name in rows.all()}


def _match_salesman(by_name: dict[str, uuid.UUID], label: str | None) -> uuid.UUID | None:
    if not label:
        return None
    return by_name.get(split_code_name(label)[1].lower())


def _to_decimal(value, field: str) -> "Decimal | None":
    if value is None or str(value).strip() == "":
        return None
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        raise ValueError(f"'{field}' must be a number")
    if number < 0:
        raise ValueError(f"'{field}' cannot be negative")
    return number


def _build_customer(raw_data: dict, col_index: dict, row: tuple):
    name = raw_data.get("name")
    if not name or not str(name).strip():
        raise ValueError("'name' is required")

    phone = raw_data.get("phone")
    phone = str(phone).strip() if phone else None

    def text(key: str) -> str | None:
        v = raw_data.get(key)
        return str(v).strip() if v is not None and str(v).strip() else None

    credit_flag = (text("credit_customer") or "").lower()
    customer = Customer(
        name=str(name).strip(),
        phone=phone,
        email=text("email"),
        address=text("address"),
        gst_number=text("gst_number"),
        external_code=text("code"),
        route=text("route") or text("area"),
        category=text("category"),
        credit_limit=_to_decimal(raw_data.get("credit_limit"), "credit_limit") or Decimal("0"),
        opening_balance=_to_decimal(raw_data.get("opening_balance"), "opening_balance") or Decimal("0"),
        is_credit=credit_flag not in {"no", "n", "false", "0", "cash"},
        is_active=True,
    )
    return customer, phone


def _build_product(raw_data: dict, col_index: dict, row: tuple):
    name = raw_data.get("name")
    if not name or not str(name).strip():
        raise ValueError("'name' is required")
    price = raw_data.get("default_price")
    try:
        price = float(price)
    except (TypeError, ValueError):
        raise ValueError("'default_price' must be a number")
    if price <= 0:
        raise ValueError("'default_price' must be greater than 0")

    sku = raw_data.get("sku")
    sku = str(sku).strip() if sku else None
    product = Product(
        name=str(name).strip(),
        sku=sku,
        unit=str(raw_data["unit"]).strip() if raw_data.get("unit") else "pcs",
        default_price=price,
        is_active=True,
    )
    return product, sku


def _json_safe(raw_data: dict) -> dict:
    """Excel cells can contain datetime/Decimal objects that aren't natively
    JSON-serializable — stringify anything that isn't a plain primitive
    before storing in the JSONB raw_data column."""
    safe = {}
    for key, value in raw_data.items():
        if value is None or isinstance(value, (str, int, float, bool)):
            safe[key] = value
        else:
            safe[key] = str(value)
    return safe


# ---------------------------------------------------------------------------
# Generic item-level picklist import
# ---------------------------------------------------------------------------
def _guess_generic_mapping(header: list[str], has_header: bool, ncols: int):
    import re as _re

    from app.schemas.import_job import GenericImportMapping

    low = [h.lower() for h in header] if has_header else []

    def find(rx: str, skip: int | None = None) -> int:
        for i, h in enumerate(low):
            if i != skip and _re.search(rx, h):
                return i
        return -1

    pr = find(r"product|item|material|particular|description|sku")
    qt = find(r"qty|quantity|units|nos|pcs|cases")
    rt = find(r"rate|price|mrp")
    cd = find(r"code|cust.*(id|no)|party.*(id|no)", pr)
    by = "code"
    if cd < 0:
        cd = find(r"cust|party|shop|retailer|store|name", pr)
        if cd >= 0:
            by = "name"
    return GenericImportMapping(
        code=cd if cd >= 0 else 0,
        product=pr if pr >= 0 else (0 if cd == 1 else 1),
        qty=qt if qt >= 0 else 2,
        rate=rt if rt >= 0 else (3 if (not has_header and ncols > 3) else -1),
        by=by,
    )


def preview_generic_picklist(file_bytes: bytes, sheet: str | None):
    """Reads an uploaded workbook and suggests how its columns map to
    customer / product / quantity / rate. Nothing is saved."""
    from app.schemas.import_job import GenericImportColumn, GenericImportPreview

    wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    names = list(wb.sheetnames)
    chosen = sheet if sheet in names else names[0]
    grid = [list(r) for r in wb[chosen].iter_rows(values_only=True) if r and any(c is not None and str(c).strip() for c in r)]
    if not grid:
        raise ValidationError("The selected sheet is empty.")
    first = grid[0]
    texty = sum(1 for c in first if c is not None and str(c).strip() and not str(c).strip().replace(".", "", 1).isdigit())
    has_header = texty >= 2
    ncols = max(len(r) for r in grid[:30])
    columns = [
        GenericImportColumn(
            index=i,
            label=f"Column {chr(65 + i) if i < 26 else i}" + (f" · {str(first[i]).strip()}" if has_header and i < len(first) and first[i] is not None else ""),
        )
        for i in range(ncols)
    ]
    header = [str(c).strip() if c is not None else "" for c in first]
    return GenericImportPreview(
        sheets=names,
        sheet=chosen,
        has_header=has_header,
        columns=columns,
        preview_rows=[[("" if c is None else str(c)) for c in r[:ncols]] for r in grid[(1 if has_header else 0): (1 if has_header else 0) + 6]],
        total_rows=len(grid) - (1 if has_header else 0),
        mapping=_guess_generic_mapping(header, has_header, ncols),
    )


async def _process_generic_picklist_import(
    db: AsyncSession,
    job: ImportJob,
    file_bytes: bytes,
    delivery_agent_id: uuid.UUID | None,
    options: dict,
    dispatch_now: bool = True,
):
    """Each customer's lines become ONE invoice (a real Sale with real items +
    Invoice using SKE's own numbering) and ONE picklist delivery row."""
    from app.models.invoice import Invoice
    from app.models.sale import Sale, SaleItem
    from app.utils.invoice_number import next_invoice_number

    if delivery_agent_id is None:
        raise ValueError("No delivery agent was specified for this picklist import.")
    m = options["mapping"]
    wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    sheet = options.get("sheet")
    ws = wb[sheet] if sheet in wb.sheetnames else wb.worksheets[0]
    grid = [list(r) for r in ws.iter_rows(values_only=True) if r and any(c is not None and str(c).strip() for c in r)]
    body = grid[1:] if options.get("has_header", True) else grid

    picklist_no = (options.get("name") or "").strip() or f"Route {date.today().strftime('%d %b %Y')}"
    if (await db.execute(select(Picklist).where(Picklist.picklist_no == picklist_no))).scalar_one_or_none() is not None:
        raise ValueError(f"Picklist '{picklist_no}' has already been imported.")

    def cell(row, idx):
        return row[idx] if 0 <= idx < len(row) else None

    # group lines by customer, remembering the source row for error reporting
    groups: dict[str, list[tuple[int, str, Decimal, Decimal | None]]] = {}
    labels: dict[str, str] = {}
    job_rows: list[ImportJobRow] = []
    failed = 0
    total_rows = 0
    for n, row in enumerate(body, start=2 if options.get("has_header", True) else 1):
        total_rows += 1
        raw = {"row": [str(c) if c is not None else "" for c in row]}
        try:
            cust_raw = str(cell(row, m["code"]) or "").strip()
            product = str(cell(row, m["product"]) or "").strip()
            qty = _num(cell(row, m["qty"]))
            if not cust_raw or not product or qty <= 0:
                raise ValueError("Needs a customer, a product and a quantity above 0")
            rate_raw = cell(row, m["rate"]) if m["rate"] >= 0 else None
            rate = _num(rate_raw) if rate_raw not in (None, "") else None
            key = cust_raw.upper() if m["by"] == "code" else cust_raw.lower()
            groups.setdefault(key, []).append((n, product, qty, rate))
            labels.setdefault(key, cust_raw)
        except Exception as exc:
            failed += 1
            job_rows.append(ImportJobRow(import_job_id=job.id, row_number=n, status="failed", error_message=str(exc), raw_data=raw))

    delivery_date = date.today()
    picklist = Picklist(
        picklist_no=picklist_no,
        delivery_agent_id=delivery_agent_id,
        import_job_id=job.id,
        total_amount=0,
        created_by=job.uploaded_by,
        stage="dispatched" if dispatch_now else "assigned",
        dispatched_at=datetime.utcnow() if dispatch_now else None,
        delivery_date=delivery_date,
    )
    db.add(picklist)
    await db.flush()

    products_by_name = {p.name.strip().lower(): p for p in (await db.execute(select(Product))).scalars().all()}
    success = 0
    running = Decimal("0")
    for idx, (key, lines) in enumerate(groups.items(), start=1):
        try:
            label = labels[key]
            if options["mapping"]["by"] == "code":
                customer = (await db.execute(select(Customer).where(func.upper(Customer.external_code) == key))).scalar_one_or_none()
                if customer is None:
                    customer = await find_or_create_customer(db, label.upper(), label, job.uploaded_by)
            else:
                customer = (await db.execute(select(Customer).where(func.lower(Customer.name) == key))).scalars().first()
                if customer is None:
                    customer = await find_or_create_customer(db, None, label, job.uploaded_by)
            sale_items, subtotal = [], Decimal("0")
            for _, pname, qty, rate in lines:
                product = products_by_name.get(pname.lower())
                if product is None:
                    product = Product(name=pname, unit="pcs", default_price=rate or Decimal("0"), is_active=True)
                    db.add(product)
                    await db.flush()
                    products_by_name[pname.lower()] = product
                unit_price = rate if rate is not None else product.default_price
                line_total = qty * unit_price
                sale_items.append(SaleItem(product_id=product.id, quantity=qty, unit_price=unit_price, line_discount=Decimal("0"), line_total=line_total))
                subtotal += line_total
            sale = Sale(
                customer_id=customer.id, salesman_id=None, sale_date=delivery_date, subtotal=subtotal, discount_amount=Decimal("0"),
                total_amount=subtotal, paid_amount=Decimal("0"), payment_status="unpaid", status="active", created_by=job.uploaded_by,
            )
            sale.items = sale_items
            db.add(sale)
            await db.flush()
            invoice_number = await next_invoice_number(db, delivery_date)
            db.add(Invoice(sale_id=sale.id, invoice_number=invoice_number, invoice_date=delivery_date, status="generated"))
            db.add(
                PicklistItem(
                    picklist_id=picklist.id, row_no=idx, invoice_number=invoice_number, customer_code=customer.external_code,
                    customer_name=customer.name, amount_payable=subtotal, invoice_amount=subtotal, customer_id=customer.id,
                    sale_id=sale.id, status="pending",
                )
            )
            await db.flush()
            running += subtotal
            success += 1
            for n, *_ in lines:
                job_rows.append(ImportJobRow(import_job_id=job.id, row_number=n, status="success", raw_data={"customer": label}))
        except Exception as exc:
            failed += len(lines)
            for n, *_ in lines:
                job_rows.append(ImportJobRow(import_job_id=job.id, row_number=n, status="failed", error_message=str(exc), raw_data={"customer": labels[key]}))
    picklist.total_amount = running
    await db.flush()
    # `success` counts invoices; report source rows for the job totals
    ok_rows = sum(1 for r in job_rows if r.status == "success")
    return total_rows, ok_rows, failed, job_rows
