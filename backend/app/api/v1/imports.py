import uuid

from fastapi import Response
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import require_permission
from app.core.security import CurrentUser
from app.db.session import get_db
from app.schemas.import_job import ImportJobListResponse, ImportJobResponse, ImportJobRowListResponse
from app.services.import_service import ImportService, process_import_job
from app.utils.pagination import PaginationParams, pagination_params

router = APIRouter(prefix="/imports", tags=["imports"])


@router.post("/upload", response_model=ImportJobResponse, status_code=202)
async def upload_import_file(
    background_tasks: BackgroundTasks,
    entity_type: str = Form(...),
    file: UploadFile = File(...),
    delivery_agent_id: uuid.UUID | None = Form(default=None),
    dispatch_now: bool = Form(default=True),
    mapping: str | None = Form(default=None, description="JSON column mapping for picklists_generic"),
    sheet: str | None = Form(default=None),
    has_header: bool = Form(default=True),
    picklist_name: str | None = Form(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_permission("imports.manage")),
) -> ImportJobResponse:
    """
    Returns immediately (202) with a job in 'queued' status — actual parsing
    happens in a background task after the response is sent, so a large
    file never blocks this request. Poll GET /imports/{job_id} for progress.

    `delivery_agent_id` is required (validated in the service layer) when
    entity_type='picklists' — the Delivery Agent this picklist's deliveries
    get assigned to. Ignored for other entity types.
    """
    file_bytes = await file.read()
    service = ImportService(db)
    if entity_type == "picklists":
        # Resolve now (also validates) so the background task gets the agent.
        delivery_agent_id = await service.resolve_picklist_agent(file_bytes, delivery_agent_id)
    job = await service.start_import(
        entity_type, file.filename or "upload.xlsx", file_bytes, current_user.id, delivery_agent_id
    )

    options = None
    if entity_type == "picklists_generic":
        import json

        from app.core.exceptions import ValidationError
        from app.schemas.import_job import GenericImportMapping

        try:
            parsed = GenericImportMapping(**json.loads(mapping or "{}"))
        except Exception as exc:
            raise ValidationError(f"Invalid column mapping: {exc}", field="mapping")
        options = {"mapping": parsed.model_dump(), "sheet": sheet, "has_header": has_header, "name": picklist_name}

    background_tasks.add_task(process_import_job, job.id, file_bytes, delivery_agent_id, dispatch_now, options)

    return job


@router.post("/picklist-preview")
async def preview_generic_picklist_file(
    file: UploadFile = File(...),
    sheet: str | None = Form(default=None),
    _: CurrentUser = Depends(require_permission("imports.manage")),
):
    """Reads an item-level Excel file (Customer / Product / Qty / Rate
    columns) and suggests the column mapping. Nothing is saved."""
    from app.schemas.import_job import GenericImportPreview
    from app.services.import_service import preview_generic_picklist

    return GenericImportPreview.model_validate(preview_generic_picklist(await file.read(), sheet))


@router.get("/template/customers")
async def customer_import_template(
    _: CurrentUser = Depends(require_permission("imports.manage")),
) -> Response:
    """Downloadable .xlsx with the columns the customer import understands."""
    import io

    from openpyxl import Workbook

    from app.services.import_service import CUSTOMER_TEMPLATE_HEADERS
    from app.utils.xlsx_export import XLSX_MEDIA_TYPE

    wb = Workbook()
    ws = wb.active
    ws.title = "Customers"
    ws.append(CUSTOMER_TEMPLATE_HEADERS)
    ws.append(["C-101", "Sri Lakshmi Stores", "9876543210", "Kukatpally", "Route A", "Kirana", "Main Road", "", 50000, "", "Yes", 12000])
    ws.append(["", "Balaji Supermarket", "9123456780", "Ameerpet", "Route B", "Supermarket", "", "", 100000, "", "Yes", 0])
    buf = io.BytesIO()
    wb.save(buf)
    return Response(
        content=buf.getvalue(),
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": 'attachment; filename="customer-master-template.xlsx"'},
    )


@router.get("", response_model=ImportJobListResponse)
async def list_import_jobs(
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("imports.manage")),
) -> ImportJobListResponse:
    service = ImportService(db)
    items, total = await service.list_jobs(pagination)
    return ImportJobListResponse(
        items=items,
        total=total,
        page=pagination.page,
        page_size=pagination.page_size,
        total_pages=max(1, -(-total // pagination.page_size)),
    )


@router.get("/{job_id}", response_model=ImportJobResponse)
async def get_import_job(
    job_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("imports.manage")),
) -> ImportJobResponse:
    service = ImportService(db)
    return await service.get_job(job_id)


@router.get("/{job_id}/rows", response_model=ImportJobRowListResponse)
async def list_import_job_rows(
    job_id: uuid.UUID,
    status: str | None = Query(default=None),
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("imports.manage")),
) -> ImportJobRowListResponse:
    service = ImportService(db)
    items, total = await service.list_job_rows(job_id, pagination, status)
    return ImportJobRowListResponse(
        items=items,
        total=total,
        page=pagination.page,
        page_size=pagination.page_size,
        total_pages=max(1, -(-total // pagination.page_size)),
    )


@router.delete("/{job_id}", status_code=204)
async def delete_import_job(
    job_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("imports.manage")),
) -> None:
    """Deletes an import history entry only — never the business data it
    created (see ImportService.delete_job)."""
    service = ImportService(db)
    await service.delete_job(job_id)
