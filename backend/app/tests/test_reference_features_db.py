"""Reference-project features, exercised against a REAL (temporary SQLite)
database with foreign keys enforced: collection approval, cheque lifecycle,
pay-against-bills, opening balance, scoped dashboard, delivery stages +
handover settlement + agent ledger, bank & cash book, purchases, payroll,
reports, audit log, customer import upsert, PDFs."""
import importlib
import io
import os
import pkgutil
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio
from openpyxl import Workbook
from sqlalchemy import event, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models as models_pkg
from app.core.exceptions import BusinessRuleError, PermissionDeniedError, ValidationError
from app.core.security import CurrentUser
from app.db.base import Base
from app.models.audit_log import AuditLog
from app.models.bank import BankAccount
from app.models.customer import Customer
from app.models.import_job import ImportJob
from app.models.invoice import Invoice
from app.models.payment import Payment
from app.models.role import Role
from app.models.sale import Sale, SaleItem
from app.models.transaction import Transaction
from app.models.user import User
from app.schemas.bank import BankEntryCreateRequest, CashCountRequest
from app.schemas.payment import PaymentBillRequest, PaymentCreateRequest
from app.schemas.picklist import AgentRecoveryRequest, PicklistScanRequest, PicklistSettleRequest
from app.services.bank_service import BankService, parse_statement
from app.services.dashboard_service import DashboardService
from app.services.delivery_service import DeliveryService
from app.services.import_service import _process_flat_import, _process_picklist_import
from app.services.payment_service import PaymentService
from app.services.picklist_service import PicklistService

D = Decimal


@compiles(JSONB, "sqlite")
def _jsonb_as_json_on_sqlite(element, compiler, **kw):  # test-only: SQLite has no JSONB
    return "JSON"

ALL_PERMS = {
    "payments.create", "payments.approve", "payments.manage_cheque_status", "picklists.manage", "picklists.settle",
    "picklists.view_assigned", "bank.manage", "customers.view_all", "reports.view",
}


def cu(user: User, role: str, *perms: str) -> CurrentUser:
    return CurrentUser(
        id=user.id, auth_user_id=user.auth_user_id, full_name=user.full_name, role_name=role, is_active=True,
        permission_keys=set(perms),
    )


@pytest_asyncio.fixture
async def factory(tmp_path):
    """SQLite by default. Set TEST_DATABASE_URL (postgresql+asyncpg://...) to
    run the same tests against a Postgres that has migrations 001-013 applied;
    every table is emptied first, so use a disposable database."""
    for mod in pkgutil.iter_modules(models_pkg.__path__):
        importlib.import_module(f"app.models.{mod.name}")
    pg_url = os.environ.get("TEST_DATABASE_URL")
    if pg_url:
        engine = create_async_engine(pg_url)
        async with engine.begin() as conn:
            names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
            await conn.exec_driver_sql(f"TRUNCATE {names} RESTART IDENTITY CASCADE")
        yield async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        await engine.dispose()
        return
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'ref.db'}")

    @event.listens_for(engine.sync_engine, "connect")
    def _fk_on(dbapi_conn, _):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # raw-SQL table (no ORM model) used by invoice numbering
        await conn.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS invoice_number_sequences (financial_year TEXT PRIMARY KEY, last_sequence INTEGER NOT NULL DEFAULT 0)"
        )
    yield async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    await engine.dispose()


async def seed(factory):
    """Roles, users, two customers (one assigned to the salesman), bank accounts."""
    async with factory() as db:
        roles = {n: Role(name=n) for n in ("admin", "manager", "salesman", "delivery_agent")}
        db.add_all(roles.values())
        await db.flush()
        users = {
            n: User(auth_user_id=uuid.uuid4(), full_name=n.replace("_", " ").title(), role_id=roles[n].id)
            for n in roles
        }
        db.add_all(users.values())
        await db.flush()
        mine = Customer(name="Mine", external_code="C1", assigned_salesman_id=users["salesman"].id, created_by=users["admin"].id)
        other = Customer(name="Other", external_code="C2", created_by=users["admin"].id)
        db.add_all([mine, other, BankAccount(name="Cash in hand", kind="cash"), BankAccount(name="Bank account", kind="bank")])
        await db.flush()
        sales = []
        for cust, amount, when in ((mine, "1000.00", date(2026, 1, 1)), (mine, "500.00", date(2026, 1, 5)), (other, "300.00", date(2026, 1, 2))):
            s = Sale(customer_id=cust.id, salesman_id=users["salesman"].id if cust is mine else None, sale_date=when,
                     subtotal=D(amount), discount_amount=D("0"), total_amount=D(amount), paid_amount=D("0"),
                     payment_status="unpaid", status="active", created_by=users["admin"].id)
            s.items = []
            db.add(s)
            sales.append(s)
        await db.flush()
        for i, s in enumerate(sales):
            db.add(Invoice(sale_id=s.id, invoice_number=f"INV-{i + 1}", invoice_date=s.sale_date, status="generated"))
        await db.commit()
        return {
            "users": {n: u.id for n, u in users.items()},
            "mine": mine.id, "other": other.id, "sales": [s.id for s in sales],
        }


async def load_user(factory, user_id) -> User:
    async with factory() as db:
        return (await db.execute(select(User).where(User.id == user_id))).scalar_one()


def admin_user(u: User) -> CurrentUser:
    return cu(u, "admin", *ALL_PERMS)


# ---------------------------------------------------------------------------
# collection approval + pay against bills + opening balance
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_salesman_collection_needs_approval_then_posts(factory):
    ids = await seed(factory)
    salesman = cu(await load_user(factory, ids["users"]["salesman"]), "salesman", "payments.create")
    manager = admin_user(await load_user(factory, ids["users"]["manager"]))

    async with factory() as db:
        pay = await PaymentService(db).create_payment(
            PaymentCreateRequest(customer_id=ids["mine"], sale_id=ids["sales"][0], amount=D("400"), payment_method="cash"), salesman
        )
    assert pay.status == "awaiting_approval"
    async with factory() as db:
        sale = (await db.execute(select(Sale).where(Sale.id == ids["sales"][0]))).scalar_one()
        assert sale.paid_amount == 0  # a pending collection counts for nothing
        assert (await db.execute(select(func.count()).select_from(Transaction))).scalar_one() == 0

    async with factory() as db:
        approved = await PaymentService(db).approve_payment(pay.id, manager)
    assert approved.status == "cleared"
    async with factory() as db:
        sale = (await db.execute(select(Sale).where(Sale.id == ids["sales"][0]))).scalar_one()
        assert sale.paid_amount == D("400.00") and sale.payment_status == "partial"
        tx = (await db.execute(select(Transaction))).scalars().all()
        assert [(t.transaction_type, t.direction, t.amount) for t in tx] == [("cash", "in", D("400.00"))]
        # approving twice is refused
        with pytest.raises(BusinessRuleError):
            await PaymentService(db).approve_payment(pay.id, manager)


@pytest.mark.asyncio
async def test_reject_leaves_sale_untouched_and_salesman_scope(factory):
    ids = await seed(factory)
    salesman = cu(await load_user(factory, ids["users"]["salesman"]), "salesman", "payments.create")
    manager = admin_user(await load_user(factory, ids["users"]["manager"]))
    async with factory() as db:
        with pytest.raises(PermissionDeniedError):  # not one of their customers
            await PaymentService(db).create_payment(
                PaymentCreateRequest(customer_id=ids["other"], amount=D("10"), payment_method="cash"), salesman
            )
        pay = await PaymentService(db).create_payment(
            PaymentCreateRequest(customer_id=ids["mine"], sale_id=ids["sales"][0], amount=D("100"), payment_method="upi"), salesman
        )
        rejected = await PaymentService(db).reject_payment(pay.id, "wrong amount", manager)
    assert rejected.status == "rejected"
    async with factory() as db:
        assert (await db.execute(select(Sale.paid_amount).where(Sale.id == ids["sales"][0]))).scalar_one() == 0
        # the salesman's payment list only shows their own customers' payments
        items, total = await PaymentService(db).list_payments(
            SimpleNamespace(page=1, page_size=20, offset=0), None, None, None, None, salesman
        )
        assert total == 1 and items[0].customer_name == "Mine"
        _, all_total = await PaymentService(db).list_payments(SimpleNamespace(page=1, page_size=20, offset=0), None, None, None, None, manager)
        assert all_total == 1


@pytest.mark.asyncio
async def test_pay_against_bills_oldest_first_and_explicit(factory):
    ids = await seed(factory)
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    async with factory() as db:
        resp = await PaymentService(db).create_payment(
            PaymentCreateRequest(customer_id=ids["mine"], amount=D("1200"), payment_method="bank_transfer", auto_allocate=True), admin
        )
    assert [(b.invoice_number, b.amount) for b in resp.bills] == [("INV-1", "1000.00"), ("INV-2", "200.00")]
    async with factory() as db:
        s1, s2 = [(await db.execute(select(Sale).where(Sale.id == i))).scalar_one() for i in ids["sales"][:2]]
        assert (s1.paid_amount, s1.payment_status) == (D("1000.00"), "paid")
        assert (s2.paid_amount, s2.payment_status) == (D("200.00"), "partial")
        from app.services.balance import customer_outstanding

        assert await customer_outstanding(db, ids["mine"]) == D("300.00")  # 1500 - 1200

    async with factory() as db:  # explicit split; more than the open balance is refused
        with pytest.raises(ValidationError):
            await PaymentService(db).create_payment(
                PaymentCreateRequest(customer_id=ids["mine"], amount=D("900"), payment_method="cash",
                                     bills=[PaymentBillRequest(sale_id=ids["sales"][1], amount=D("900"))]), admin
            )
        with pytest.raises(Exception):  # both sale_id and bills
            PaymentCreateRequest(customer_id=ids["mine"], sale_id=ids["sales"][0], amount=D("5"), payment_method="cash",
                                 bills=[PaymentBillRequest(sale_id=ids["sales"][1], amount=D("5"))])


@pytest.mark.asyncio
async def test_opening_balance_counts_in_outstanding_and_ledger(factory):
    ids = await seed(factory)
    async with factory() as db:
        cust = (await db.execute(select(Customer).where(Customer.id == ids["mine"]))).scalar_one()
        cust.opening_balance = D("250")
        cust.credit_limit = D("1000")
        await db.commit()
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    async with factory() as db:
        from app.services.customer_service import CustomerService

        svc = CustomerService(db)
        out = await svc.get_outstanding(ids["mine"], admin)
        assert out.outstanding == "1750.00"  # 250 opening + 1500 sales
        ledger = await svc.get_ledger(ids["mine"], admin)
        assert ledger.entries[0].entry_type == "opening" and ledger.outstanding == "1750.00"
        got = await svc.get_customer(ids["mine"], admin)
        assert got.over_credit_limit is True and got.outstanding == "1750.00"


# ---------------------------------------------------------------------------
# cheque lifecycle
# ---------------------------------------------------------------------------
def cheque_req(customer_id, sale_id, amount="600"):
    return PaymentCreateRequest(customer_id=customer_id, sale_id=sale_id, amount=D(amount), payment_method="cheque",
                                cheque_number="123456", cheque_date=date.today(), bank_name="SBI")


@pytest.mark.asyncio
async def test_cheque_received_deposited_cleared_then_bounced(factory):
    ids = await seed(factory)
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    async with factory() as db:
        resp = await PaymentService(db).create_payment(cheque_req(ids["mine"], ids["sales"][0]), admin)
        pid = resp.id
        assert resp.status == "pending" and resp.cheque_detail.cheque_status == "received"
        with pytest.raises(BusinessRuleError):  # a cheque can't be deposited twice
            await PaymentService(db).deposit_cheque(pid, None, None, admin)
            await PaymentService(db).deposit_cheque(pid, None, None, admin)
    async with factory() as db:
        bank = (await db.execute(select(BankAccount).where(BankAccount.kind == "bank"))).scalar_one()
        assert (await PaymentService(db).payments.get_by_id(pid)).status == "pending"
        assert (await db.execute(select(Sale.paid_amount).where(Sale.id == ids["sales"][0]))).scalar_one() == 0
    async with factory() as db:
        cleared = await PaymentService(db).clear_cheque(pid, None, admin)
        assert cleared.status == "cleared" and cleared.cheque_detail.cheque_status == "cleared"
        assert cleared.cheque_detail.deposit_account_name == "Bank account"
    async with factory() as db:
        assert (await db.execute(select(Sale.paid_amount).where(Sale.id == ids["sales"][0]))).scalar_one() == D("600.00")
    async with factory() as db:
        bounced = await PaymentService(db).bounce_cheque(pid, None, "no funds", D("150"), admin)
        assert bounced.status == "bounced"
    async with factory() as db:
        sale = (await db.execute(select(Sale).where(Sale.id == ids["sales"][0]))).scalar_one()
        assert sale.paid_amount == 0 and sale.payment_status == "unpaid"  # balance is back on the customer
        dirs = sorted((t.direction, t.amount) for t in (await db.execute(select(Transaction))).scalars().all())
        assert dirs == [("in", D("600.00")), ("out", D("600.00"))]  # clearing posted, the bounce reversed it
        # the bounce fee became a bank charge on the deposit account
        from app.models.bank import BankEntry

        fee = (await db.execute(select(BankEntry))).scalar_one()
        assert (fee.kind, fee.amount) == ("charge", D("150.00"))
        listing = await PaymentService(db).list_cheques(SimpleNamespace(page=1, page_size=20, offset=0), "bounced", None, admin)
        assert listing.total == 1 and listing.summary.bounced_count == 1


@pytest.mark.asyncio
async def test_legacy_cheque_status_endpoint_still_works(factory):
    ids = await seed(factory)
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    async with factory() as db:
        pid = (await PaymentService(db).create_payment(cheque_req(ids["mine"], ids["sales"][0], "100"), admin)).id
        done = await PaymentService(db).update_cheque_status(pid, "cleared", admin)
        assert done.status == "cleared"
        pid2 = (await PaymentService(db).create_payment(cheque_req(ids["mine"], ids["sales"][1], "50"), admin)).id
        gone = await PaymentService(db).update_cheque_status(pid2, "cancelled", admin)
        assert gone.status == "cancelled"
        with pytest.raises(BusinessRuleError):
            await PaymentService(db).update_cheque_status(pid2, "cleared", admin)


# ---------------------------------------------------------------------------
# dashboard scope
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_dashboard_is_scoped_for_salesman_not_for_admin(factory):
    ids = await seed(factory)
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    salesman = cu(await load_user(factory, ids["users"]["salesman"]), "salesman", "dashboard.view", "customers.view_assigned")
    async with factory() as db:
        mine = await DashboardService(db).get_summary("all", None, None, salesman)
        full = await DashboardService(db).get_summary("all", None, None, admin)
    assert mine.scoped and mine.total_customers == 1 and mine.outstanding_total == "1500.00"
    assert not full.scoped and full.total_customers == 2 and full.outstanding_total == "1800.00"
    assert mine.expenses_total == "0.00"
    assert full.top_outstanding[0].name == "Mine" and len(full.last_7_days) == 7


# ---------------------------------------------------------------------------
# delivery: stages, hold/carry, handover settlement, agent ledger
# ---------------------------------------------------------------------------
def picklist_xlsx(no="PL-9", rows=3):
    wb = Workbook()
    ws = wb.active
    ws.append(["Picklist No", no])
    ws.append(["Delivery Rep", "S1 - Delivery Agent"])
    ws.append(["Delivery Date", "03/01/2026"])
    ws.append(["Warehouse", "WH1"])
    ws.append(["No.", "Invoice Number", "Customer Code", "Customer Name", "Sales Route", "Delivery Route", "Invoice Amount", "Credit Note", "Amount Payable"])
    for i in range(1, rows + 1):
        ws.append([i, f"PL-INV-{i}", f"P{i}", f"Outlet {i}", "S01 - Salesman", "Route A", 1100, 100, 1000])
    ws.append(["Total", None, None, None, None, None, None, None, 3000])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def import_picklist(factory, ids, dispatch_now=True, no="PL-9"):
    async with factory() as db:
        job = ImportJob(file_name="pl.xlsx", file_url="x", entity_type="picklists", uploaded_by=ids["users"]["admin"])
        db.add(job)
        await db.flush()
        _, ok, bad, rows = await _process_picklist_import(db, job, picklist_xlsx(no), ids["users"]["delivery_agent"], dispatch_now)
        db.add_all(rows)
        await db.commit()
        assert (ok, bad) == (3, 0)


async def picklist_ids(factory, no="PL-9"):
    from app.models.picklist import Picklist

    async with factory() as db:
        pl = (await db.execute(select(Picklist).where(Picklist.picklist_no == no))).scalar_one()
        return pl.id, [i.id for i in sorted(pl.items, key=lambda i: i.row_no)]


@pytest.mark.asyncio
async def test_picklist_import_reads_extra_columns_and_matches_salesman_and_dates(factory):
    ids = await seed(factory)
    async with factory() as db:  # a salesman whose NAME matches the 'Sales Route' label
        sm = await load_user(factory, ids["users"]["salesman"])
        s = (await db.execute(select(User).where(User.id == sm.id))).scalar_one()
        s.full_name = "Salesman"
        await db.commit()
    await import_picklist(factory, ids, dispatch_now=False)
    from app.models.picklist import Picklist

    async with factory() as db:
        pl = (await db.execute(select(Picklist))).scalar_one()
        assert pl.stage == "assigned" and pl.warehouse == "WH1" and pl.delivery_date == date(2026, 1, 3)
        item = sorted(pl.items, key=lambda i: i.row_no)[0]
        assert (item.invoice_amount, item.credit_note, item.amount_payable) == (D("1100.00"), D("100.00"), D("1000.00"))
        assert item.sales_route == "S01 - Salesman" and item.delivery_route == "Route A"
        cust = (await db.execute(select(Customer).where(Customer.external_code == "P1"))).scalar_one()
        assert cust.route == "Route A" and cust.assigned_salesman_id == ids["users"]["salesman"]


@pytest.mark.asyncio
async def test_delivery_full_flow_with_shortage_hold_carry_and_undo(factory):
    ids = await seed(factory)
    await import_picklist(factory, ids, dispatch_now=False)
    pl_id, items = await picklist_ids(factory)
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    agent = cu(await load_user(factory, ids["users"]["delivery_agent"]), "delivery_agent", "picklists.view_assigned", "dashboard.view")

    async with factory() as db:  # not dispatched: agent can't confirm
        with pytest.raises(BusinessRuleError):
            await PicklistService(db).confirm_item(items[0], "cash", agent)
        with pytest.raises(PermissionDeniedError):  # only the office dispatches
            await DeliveryService(db).dispatch(pl_id, agent)
        await DeliveryService(db).dispatch(pl_id, admin)
    async with factory() as db:
        await PicklistService(db).confirm_item(items[0], "cash", agent, lat=17.4, lng=78.4, accuracy=12)
    async with factory() as db:
        await PicklistService(db).confirm_item(items[1], "online", agent)
        with pytest.raises(BusinessRuleError):  # one still pending
            await DeliveryService(db).finish_deliveries(pl_id, agent)
        await DeliveryService(db).hold_item(items[2], True, agent)
    async with factory() as db:
        pl = await DeliveryService(db).finish_deliveries(pl_id, agent)
        assert pl.stage == "delivered"
        with pytest.raises(BusinessRuleError):  # round closed
            await PicklistService(db).confirm_item(items[2], "cash", agent)
    async with factory() as db:
        await DeliveryService(db).submit_accounts(pl_id, {"500": 1, "100": 5}, agent)
    async with factory() as db:
        with pytest.raises(PermissionDeniedError):
            await DeliveryService(db).settle(pl_id, PicklistSettleRequest(), agent)
        manager = cu(await load_user(factory, ids["users"]["manager"]), "manager", "picklists.settle", "picklists.manage")
        settled = await DeliveryService(db).settle(
            pl_id, PicklistSettleRequest(handed_cash=D("900"), handed_online=D("1000"), stock_shortage=D("50"), upi_reference="UTR123"), manager
        )
        assert settled.stage == "settled" and settled.carried_to_id is not None
    async with factory() as db:
        acct = await DeliveryService(db).agent_ledger(ids["users"]["delivery_agent"], admin)
        assert acct.shortage_total == "150.00" and acct.balance_due == "150.00"  # 100 cash short + 50 stock
        from app.models.picklist import Picklist

        nxt = (await db.execute(select(Picklist).where(Picklist.carried_from_id == pl_id))).scalar_one()
        assert nxt.stage == "assigned" and len(nxt.items) == 1 and nxt.picklist_no.endswith("-N1")
        cust_sale = (await db.execute(select(Sale).where(Sale.id == nxt.items[0].sale_id))).scalar_one()
        assert cust_sale.paid_amount == 0  # held delivery stays unpaid / outstanding

        await DeliveryService(db).record_recovery(ids["users"]["delivery_agent"], AgentRecoveryRequest(amount=D("100")), manager)
        with pytest.raises(ValidationError):
            await DeliveryService(db).record_recovery(ids["users"]["delivery_agent"], AgentRecoveryRequest(amount=D("999")), manager)
        acct = await DeliveryService(db).agent_ledger(ids["users"]["delivery_agent"], agent)  # an agent sees their own
        assert acct.balance_due == "50.00" and len(acct.entries) == 2
    async with factory() as db:  # undo removes the shortage + the carried picklist
        await DeliveryService(db).undo_settle(pl_id, manager)
    async with factory() as db:
        acct = await DeliveryService(db).agent_ledger(ids["users"]["delivery_agent"], admin)
        assert acct.shortage_total == "0.00"
        assert (await db.execute(select(func.count()).select_from(__import__("app.models.picklist", fromlist=["Picklist"]).Picklist))).scalar_one() == 1


@pytest.mark.asyncio
async def test_scan_marks_delivered_with_location_and_qr_pdf(factory):
    ids = await seed(factory)
    await import_picklist(factory, ids, dispatch_now=True)
    pl_id, items = await picklist_ids(factory)
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    agent = cu(await load_user(factory, ids["users"]["delivery_agent"]), "delivery_agent", "picklists.view_assigned")
    async with factory() as db:
        code = f"SKE|{pl_id}|PL-INV-2"
        first = await DeliveryService(db).scan(pl_id, PicklistScanRequest(code=code, lat=17.1, lng=78.2, accuracy=8), agent)
        again = await DeliveryService(db).scan(pl_id, PicklistScanRequest(code="pl-inv-2"), agent)
        assert not first.already_delivered and again.already_delivered
        assert first.item.delivered_lat == 17.1 and first.item.status == "pending"  # delivered != collected
        from app.core.exceptions import NotFoundError

        with pytest.raises(NotFoundError):
            await DeliveryService(db).scan(pl_id, PicklistScanRequest(code="NOPE"), agent)
        with pytest.raises(PermissionDeniedError):
            await DeliveryService(db).qr_labels_pdf(pl_id, agent)
        _, pdf = await DeliveryService(db).qr_labels_pdf(pl_id, admin)
        assert pdf.startswith(b"%PDF")


# ---------------------------------------------------------------------------
# bank & cash book
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_bank_ledger_contra_cash_count_and_reconciliation(factory):
    ids = await seed(factory)
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    async with factory() as db:
        await PaymentService(db).create_payment(
            PaymentCreateRequest(customer_id=ids["mine"], sale_id=ids["sales"][0], amount=D("700"), payment_method="cash"), admin
        )
        await PaymentService(db).create_payment(
            PaymentCreateRequest(customer_id=ids["mine"], sale_id=ids["sales"][1], amount=D("500"), payment_method="upi", notes="UTR778899"), admin
        )
    async with factory() as db:
        svc = BankService(db)
        accounts = {a.kind: a for a in await svc.list_accounts()}
        assert accounts["cash"].book_balance == "700.00" and accounts["bank"].book_balance == "500.00"
        await svc.create_entry(BankEntryCreateRequest(kind="contra", from_account_id=accounts["cash"].id, to_account_id=accounts["bank"].id, amount=D("300")), admin)
        await svc.create_entry(BankEntryCreateRequest(kind="charge", from_account_id=accounts["bank"].id, amount=D("20")), admin)
    async with factory() as db:
        svc = BankService(db)
        accounts = {a.kind: a for a in await svc.list_accounts()}
        assert accounts["cash"].book_balance == "400.00" and accounts["bank"].book_balance == "780.00"
        with pytest.raises(Exception):  # contra needs two different accounts
            BankEntryCreateRequest(kind="contra", from_account_id=accounts["bank"].id, to_account_id=accounts["bank"].id, amount=D("1"))

        count = await svc.count_cash(CashCountRequest(denominations={"500": 1, "100": 4}), admin)
        assert (count.total, count.book_balance, count.difference) == ("900.00", "400.00", "500.00")

        ledger = await svc.ledger(accounts["bank"].id)
        assert ledger.total_in == "800.00" and ledger.total_out == "20.00" and ledger.expected_statement_balance == "0.00"  # nothing ticked yet
        first_two = [l.key for l in ledger.lines[-2:]]
        from app.schemas.bank import ReconcileRequest

        after = await svc.reconcile(accounts["bank"].id, ReconcileRequest(cleared_keys=first_two, statement_balance=D("900")), admin)
        assert after.difference is not None and sum(l.reconciled for l in after.lines) == 2


def test_statement_parser_and_matching_inputs():
    wb = Workbook()
    ws = wb.active
    ws.append(["Account statement"])
    ws.append(["Txn Date", "Description", "Ref No", "Debit", "Credit", "Balance"])
    ws.append(["02/01/2026", "UPI/UTR778899/Mine", "778899", None, 500, 1500])
    ws.append(["03/01/2026", "Bank charges", "", 20, None, 1480])
    buf = io.BytesIO()
    wb.save(buf)
    lines, closing = parse_statement("s.xlsx", buf.getvalue())
    assert [(l["credit"], l["debit"]) for l in lines] == [(D("500"), D("0")), (D("0"), D("20"))] and closing == D("1480")


@pytest.mark.asyncio
async def test_statement_upload_matches_reference_and_amount(factory):
    ids = await seed(factory)
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    async with factory() as db:
        await PaymentService(db).create_payment(
            PaymentCreateRequest(customer_id=ids["mine"], sale_id=ids["sales"][0], amount=D("500"), payment_method="upi"), admin
        )
        bank = (await db.execute(select(BankAccount).where(BankAccount.kind == "bank"))).scalar_one()
        tx = (await db.execute(select(Transaction))).scalar_one()
        tx.reference_note = "UTR778899"
        await db.commit()
    wb = Workbook()
    ws = wb.active
    ws.append(["Date", "Narration", "Chq/Ref", "Withdrawal", "Deposit", "Balance"])
    ws.append([date.today().strftime("%d/%m/%Y"), "UPI credit 778899", "778899", None, 500, 500])
    ws.append([date.today().strftime("%d/%m/%Y"), "Mystery debit", "", 75, None, 425])
    buf = io.BytesIO()
    wb.save(buf)
    async with factory() as db:
        res = await BankService(db).parse_and_match_statement(bank.id, "s.xlsx", buf.getvalue())
    assert res.matched == 1 and len(res.unmatched_lines) == 1 and res.unmatched_lines[0].debit == "75.00"
    assert res.closing_balance == "425.00" and res.book_only == []


# ---------------------------------------------------------------------------
# purchases, payroll
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_purchases_supplier_ledger_and_balance(factory):
    ids = await seed(factory)
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    from app.schemas.purchases import PurchaseRequest, SupplierPaymentRequest, SupplierRequest
    from app.services.purchase_service import PurchaseService

    async with factory() as db:
        svc = PurchaseService(db)
        sup = await svc.create_supplier(SupplierRequest(name="ACME Foods", opening_balance=D("100")), admin)
        detail = await svc.add_purchase(PurchaseRequest(supplier_id=sup.id, amount=D("1000"), bill_number="B-1", paid_now=D("400"), mode="cash"), admin)
        assert detail.balance == "700.00"  # 100 opening + 1000 bought - 400 paid now
        detail = await svc.add_payment(SupplierPaymentRequest(supplier_id=sup.id, amount=D("200"), mode="bank", reference="R1"), admin)
        assert detail.balance == "500.00" and detail.entries[0].balance == "500.00"
        with pytest.raises(ValidationError):
            await svc.add_purchase(PurchaseRequest(supplier_id=sup.id, amount=D("10"), paid_now=D("20")), admin)
        with pytest.raises(BusinessRuleError):  # has history -> can't delete
            await svc.delete_supplier(sup.id, admin)
        summary = await svc.summary()
        assert summary.total_due == "500.00"
    async with factory() as db:  # the cash payment shows in the cash book, the bank one in the bank book
        accounts = {a.kind: a for a in await BankService(db).list_accounts()}
        assert accounts["cash"].book_balance == "-400.00" and accounts["bank"].book_balance == "-200.00"


@pytest.mark.asyncio
async def test_payroll_attendance_salary_advance_recovery_and_idempotent_due(factory):
    ids = await seed(factory)
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    from app.schemas.payroll import AdvanceRequest, AttendanceMarkRequest, EmployeeRequest, PayRunRequest, RecurringRequest
    from app.services.payroll_service import PayrollService, ym_now
    from app.models.expense import Expense, ExpenseCategory

    ym = date.today().strftime("%Y-%m")
    async with factory() as db:
        svc = PayrollService(db)
        emp = await svc.save_employee(EmployeeRequest(name="Ravi", monthly_salary=D("3000"), by_attendance=True, weekly_off=-1, start_month=ym), admin)
        for d in (1, 2):
            await svc.mark_day(AttendanceMarkRequest(employee_id=emp.id, month=ym, day=d, status="P"), admin)
        row = await svc.mark_day(AttendanceMarkRequest(employee_id=emp.id, month=ym, day=3, status="H"), admin)
        days_in_month = row.days_in_month
        expected_basic = (D("3000") / days_in_month * D("2.5")).quantize(D("1"))
        # days after today count as 'future' and aren't paid; mark only past days when testing
        if date.today().day >= 3:
            assert D(row.basic) == expected_basic and row.present == 2 and row.half == 1
        adv = await svc.give_advance(AdvanceRequest(employee_id=emp.id, amount=D("500"), per_month=D("200")), admin)
        row = (await svc.salary_rows(ym))[0]
        assert D(row.advance_deduction) == min(D("200"), D(row.basic))
        if D(row.basic) > 0:
            paid = await svc.pay_salary(PayRunRequest(employee_id=emp.id, month=ym), admin)
            assert D(paid.net_paid) == D(row.basic) - D(row.advance_deduction)
            with pytest.raises(BusinessRuleError):
                await svc.pay_salary(PayRunRequest(employee_id=emp.id, month=ym), admin)
            assert (await svc.list_advances())[0].left == f"{D('500') - D(paid.advance_deducted):.2f}"
            await svc.undo_payrun(paid.id, admin)
            assert (await svc.list_advances())[0].left == "500.00"  # recovery reversed

        # fixed monthly salary + recurring expense post once, even if posted twice
        await svc.save_employee(EmployeeRequest(name="Clerk", monthly_salary=D("1000"), start_month=ym), admin)
        cat = (await db.execute(select(ExpenseCategory))).scalars().first() or ExpenseCategory(name="Rent")
        if cat.id is None:
            db.add(cat)
            await db.flush()
        await svc.save_recurring(RecurringRequest(category_id=cat.id, amount=D("700"), day_of_month=1, start_month=ym, note="Shop rent"), admin)
        due = await svc.due()
        assert {d.kind for d in due} == {"salary", "recurring"}
        first = await svc.post_due(admin)
        second = await svc.post_due(admin)
        assert first.posted == 2 and second.posted == 0
        assert (await db.execute(select(func.count()).select_from(Expense).where(Expense.auto_key.is_not(None)))).scalar_one() == 2
        assert ym_now() == ym


# ---------------------------------------------------------------------------
# reports, audit, import upsert, documents
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_outlet_sales_and_credit_by_salesman_reports(factory):
    ids = await seed(factory)
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    from app.services.report_ext_service import ReportExtService

    async with factory() as db:
        await PaymentService(db).create_payment(
            PaymentCreateRequest(customer_id=ids["mine"], sale_id=ids["sales"][0], amount=D("250"), payment_method="cash"), admin
        )
    async with factory() as db:
        rep = await ReportExtService(db).outlet_sales("all", None, None, None, None, None, None, "sales")
        mine = next(r for r in rep.rows if r.name == "Mine")
        assert (mine.bills, mine.net, mine.collected, mine.outstanding) == (2, "1500.00", "250.00", "1250.00")
        assert rep.rows[0].name == "Mine" and rep.total_net == "1800.00"
        assert round(mine.share_pct, 1) == round(1500 / 1800 * 100, 1)
        only = await ReportExtService(db).outlet_sales("all", None, None, ids["users"]["salesman"], None, None, None, "name")
        assert [r.name for r in only.rows] == ["Mine"]
        credit = await ReportExtService(db).credit_by_salesman()
        row = next(r for r in credit.rows if r.salesman_id == str(ids["users"]["salesman"]))
        assert (row.given, row.received, row.open) == ("1500.00", "250.00", "1250.00")
        assert credit.total_open == "1550.00"  # + the unassigned 300 shows as 'No salesman'


@pytest.mark.asyncio
async def test_actions_write_the_audit_log(factory):
    ids = await seed(factory)
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    async with factory() as db:
        await PaymentService(db).create_payment(
            PaymentCreateRequest(customer_id=ids["mine"], sale_id=ids["sales"][0], amount=D("10"), payment_method="cash"), admin
        )
    async with factory() as db:
        logs = (await db.execute(select(AuditLog))).scalars().all()
        assert len(logs) == 1 and logs[0].action == "payment.create" and logs[0].user_id == admin.id
        assert "Mine" in logs[0].message


@pytest.mark.asyncio
async def test_customer_excel_import_upserts_and_reads_master_columns(factory):
    ids = await seed(factory)
    wb = Workbook()
    ws = wb.active
    ws.append(["Code", "Name", "Phone", "Area", "Type", "GSTIN", "Credit limit", "Salesman", "Credit customer", "Opening balance"])
    ws.append(["C1", "Mine Renamed", "9000000001", "Kukatpally", "Kirana", "", 5000, "Salesman", "No", 120])  # existing code -> update
    ws.append(["C9", "Brand New", "9000000009", "Ameerpet", "Hotel", "36ABC", 1000, "", "Yes", 0])
    ws.append(["", "Bad Credit", "", "", "", "", "oops", "", "", ""])
    buf = io.BytesIO()
    wb.save(buf)
    from openpyxl import load_workbook

    async with factory() as db:
        job = ImportJob(file_name="c.xlsx", file_url="x", entity_type="customers", uploaded_by=ids["users"]["admin"])
        db.add(job)
        await db.flush()
        from app.services import import_service

        # _process_flat_import reads the workbook from bytes
        total, ok, bad, rows = await _process_flat_import(db, job, buf.getvalue())
        await db.commit()
    assert (total, ok, bad) == (3, 2, 1)
    async with factory() as db:
        c1 = (await db.execute(select(Customer).where(Customer.external_code == "C1"))).scalar_one()
        assert c1.id == ids["mine"] and c1.name == "Mine"  # name kept; matched by code, not duplicated
        assert (c1.route, c1.category, c1.credit_limit, c1.is_credit, c1.opening_balance) == ("Kukatpally", "Kirana", D("5000.00"), False, D("120.00"))
        new = (await db.execute(select(Customer).where(Customer.external_code == "C9"))).scalar_one()
        assert (new.category, new.gst_number, new.is_credit) == ("Hotel", "36ABC", True)
        assert (await db.execute(select(func.count()).select_from(Customer))).scalar_one() == 3


@pytest.mark.asyncio
async def test_pdf_receipts_and_whatsapp_messages(factory):
    ids = await seed(factory)
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    from app.schemas.settings import BusinessSettings
    from app.services.document_service import DocumentService
    from app.services.settings_service import SettingsService

    async with factory() as db:
        await SettingsService(db).save_business(BusinessSettings(business_name="Test Traders", short_name="TT", upi_id="test@upi", bank_name="BoB", account_number="123", ifsc="BARB0X"), admin)
        pay = await PaymentService(db).create_payment(
            PaymentCreateRequest(customer_id=ids["mine"], sale_id=ids["sales"][0], amount=D("200"), payment_method="upi"), admin
        )
    async with factory() as db:
        docs = DocumentService(db)
        _, sale_pdf = await docs.payment_receipt_pdf(pay.id, admin)
        assert sale_pdf.startswith(b"%PDF")
        msg = await docs.customer_message(ids["mine"], admin)
        assert "TT" in msg.text and "Outstanding" in msg.text and "test@upi" in msg.text
        pm = await docs.payment_message(pay.id, admin)
        assert "Received Rs 200.00" in pm.text
        with pytest.raises(PermissionDeniedError):
            salesman = cu(await load_user(factory, ids["users"]["delivery_agent"]), "salesman", "payments.create")
            await docs.payment_receipt_pdf(pay.id, salesman)


@pytest.mark.asyncio
async def test_register_profile_bootstraps_admin_then_pending(factory):
    from app.api.v1.auth import register_profile
    from app.core.security import TokenIdentity
    from app.schemas.auth import RegisterProfileRequest

    async with factory() as db:
        db.add_all([Role(name="admin"), Role(name="pending")])
        await db.commit()
    async with factory() as db:
        first = await register_profile(RegisterProfileRequest(full_name="Owner"), TokenIdentity(uuid.uuid4(), "o@x.com", None), db)
        assert first.role_name == "admin"
    ident = TokenIdentity(uuid.uuid4(), "p@x.com", "Pat")
    async with factory() as db:
        second = await register_profile(RegisterProfileRequest(), ident, db)
        assert (second.role_name, second.permissions, second.full_name) == ("pending", [], "Pat")
    async with factory() as db:  # idempotent
        again = await register_profile(RegisterProfileRequest(), ident, db)
        assert again.id == second.id
        assert (await db.execute(select(func.count()).select_from(User))).scalar_one() == 2


@pytest.mark.asyncio
async def test_fixed_salary_fully_absorbed_by_advance_is_recorded_once(factory):
    """Regression (found on real Postgres): a net pay of 0 can't be an expense
    (amount > 0) but must still be recorded as paid and never re-posted."""
    ids = await seed(factory)
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    from app.models.expense import Expense
    from app.models.staff import PayRun
    from app.schemas.payroll import AdvanceRequest, EmployeeRequest
    from app.services.payroll_service import PayrollService

    ym = date.today().strftime("%Y-%m")
    async with factory() as db:
        svc = PayrollService(db)
        emp = await svc.save_employee(EmployeeRequest(name="Peon", monthly_salary=D("100"), start_month=ym), admin)
        await svc.give_advance(
            AdvanceRequest(employee_id=emp.id, amount=D("500"), per_month=D("500"), advance_date=date.today().replace(day=1) - timedelta(days=1)), admin
        )  # an advance is only recovered from salaries dated on/after it
        first = await svc.post_due(admin)
        second = await svc.post_due(admin)
        assert (first.posted, second.posted) == (1, 0)
        run = (await db.execute(select(PayRun))).scalar_one()
        assert (run.net_paid, run.advance_deducted, run.expense_id) == (D("0.00"), D("100.00"), None)
        assert (await db.execute(select(func.count()).select_from(Expense))).scalar_one() == 0
        assert (await svc.list_advances())[0].left == "400.00"


# ---------------------------------------------------------------------------
# generic item-level picklist import, customer filters, dashboard panels
# ---------------------------------------------------------------------------
def items_xlsx():
    wb = Workbook()
    ws = wb.active
    ws.append(["Customer Code", "Product", "Qty", "Rate"])
    ws.append(["C1", "Rice 25kg", 2, 1000])      # existing customer (by code)
    ws.append(["C1", "Oil 1L", 10, 150])
    ws.append(["NEW9", "Rice 25kg", 1, 1000])    # unknown code -> customer created
    ws.append(["C2", "Salt", 0, 20])             # bad: quantity 0
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_generic_preview_suggests_the_mapping():
    from app.services.import_service import preview_generic_picklist

    prev = preview_generic_picklist(items_xlsx(), None)
    assert prev.has_header and prev.total_rows == 4 and prev.sheet == "Sheet"
    assert prev.mapping.model_dump() == {"code": 0, "product": 1, "qty": 2, "rate": 3, "by": "code"}
    assert prev.columns[1].label.endswith("Product")


@pytest.mark.asyncio
async def test_generic_import_builds_real_invoices_with_items(factory):
    from app.models.picklist import Picklist
    from app.models.product import Product
    from app.services.import_service import _process_generic_picklist_import

    ids = await seed(factory)
    options = {"mapping": {"code": 0, "product": 1, "qty": 2, "rate": 3, "by": "code"}, "has_header": True, "name": "Route Mon"}
    async with factory() as db:
        job = ImportJob(file_name="items.xlsx", file_url="x", entity_type="picklists_generic", uploaded_by=ids["users"]["admin"])
        db.add(job)
        await db.flush()
        total, ok, bad, rows = await _process_generic_picklist_import(db, job, items_xlsx(), ids["users"]["delivery_agent"], options, True)
        db.add_all(rows)
        await db.commit()
    assert (total, ok, bad) == (4, 3, 1)
    async with factory() as db:
        pl = (await db.execute(select(Picklist).where(Picklist.picklist_no == "Route Mon"))).scalar_one()
        assert pl.stage == "dispatched" and pl.total_amount == D("4500.00")  # C1: 2*1000 + 10*150 = 3500, NEW9: 1000
        by_name = {i.customer_name: i for i in pl.items}
        assert by_name["Mine"].amount_payable == D("3500.00") and by_name["NEW9"].amount_payable == D("1000.00")
        sale = (await db.execute(select(Sale).where(Sale.id == by_name["Mine"].sale_id))).scalar_one()
        assert len(sale.items) == 2 and sale.total_amount == D("3500.00")
        assert (await db.execute(select(func.count()).select_from(Product).where(Product.name == "Oil 1L"))).scalar_one() == 1
        inv = (await db.execute(select(Invoice).where(Invoice.sale_id == sale.id))).scalar_one()
        assert inv.invoice_number == by_name["Mine"].invoice_number and inv.invoice_number.startswith("SKE/")
        new_cust = (await db.execute(select(Customer).where(Customer.external_code == "NEW9"))).scalar_one()
        assert new_cust.name == "NEW9"


@pytest.mark.asyncio
async def test_customer_filters_and_monthly_sales_and_dashboard_panels(factory):
    ids = await seed(factory)
    admin = admin_user(await load_user(factory, ids["users"]["admin"]))
    from app.services.customer_service import CustomerService

    async with factory() as db:
        other = (await db.execute(select(Customer).where(Customer.id == ids["other"]))).scalar_one()
        other.is_credit = False  # a cash customer with 300 outstanding
        await db.commit()
    async with factory() as db:
        svc = CustomerService(db)
        page = SimpleNamespace(page=1, page_size=50, offset=0)
        everyone, total = await svc.list_customers(admin, page, None, None)
        credit, n_credit = await svc.list_customers(admin, page, None, None, credit_only=True)
        owing, n_owing = await svc.list_customers(admin, page, None, None, outstanding_only=True)
        assert (total, n_credit, n_owing) == (2, 1, 2) and credit[0].name == "Mine"
        months = await svc.sales_by_month(ids["mine"], admin)
        assert len(months) == 6 and months[0]["month"] == date.today().strftime("%Y-%m")

        from app.models.sales_return import SalesReturn
        db.add(SalesReturn(sale_id=ids["sales"][0], customer_id=ids["mine"], return_date=date.today(), total_return_amount=D("40"), status="completed"))
        await db.commit()
        summary = await DashboardService(db).get_summary("all", None, None, admin)
        assert summary.returns_total == "40.00" and summary.deliveries_total == 0
