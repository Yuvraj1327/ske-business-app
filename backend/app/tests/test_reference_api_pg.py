"""HTTP-level end-to-end test of the reference-project endpoints.

Runs the real FastAPI app (routing, permission dependencies, request parsing,
response models, multipart uploads, PDFs / xlsx) with real signed JWTs against
a Postgres that has migrations 001-013 applied. Skipped unless
TEST_DATABASE_URL is set — it empties the database first, so point it at a
disposable one:

    TEST_DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:5432/skeval pytest app/tests/test_reference_api_pg.py
"""
import importlib
import io
import os
import pkgutil
import time
import uuid
from datetime import date, timedelta
from decimal import Decimal

import httpx
import pytest
import pytest_asyncio
from jose import jwt
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models as models_pkg
from app.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app as fastapi_app
from app.models.bank import BankAccount
from app.models.customer import Customer
from app.models.invoice import Invoice
from app.models.role import Permission, Role
from app.models.sale import Sale
from app.models.user import User

PG_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not PG_URL, reason="set TEST_DATABASE_URL to run the Postgres API test")

ALL = [
    "users.manage", "roles.manage", "customers.view_all", "customers.view_assigned", "customers.create", "customers.edit",
    "products.manage", "sales.create", "sales.view_all", "sales.view_assigned", "sales.cancel", "invoices.view",
    "payments.create", "payments.manage_cheque_status", "payments.approve", "returns.create", "transactions.manage",
    "expenses.manage", "salesmen.manage", "reports.view", "imports.manage", "dashboard.view", "picklists.manage",
    "picklists.view_assigned", "picklists.settle", "settlements.manage", "settlements.view_assigned", "audit.view",
    "settings.manage", "bank.manage", "purchases.manage", "payroll.manage", "agents.track", "backup.export",
]
ROLE_PERMS = {
    "admin": ALL,
    # mirrors migration 013: no user/role management, settings, audit log or backup
    "manager": [p for p in ALL if p not in ("users.manage", "roles.manage", "settings.manage", "audit.view", "backup.export")],
    "salesman": ["customers.view_assigned", "customers.create", "customers.edit", "sales.create", "sales.view_assigned",
                 "invoices.view", "payments.create", "returns.create", "dashboard.view", "settlements.view_assigned"],
    "delivery_agent": ["dashboard.view", "customers.view_assigned", "sales.view_assigned", "invoices.view",
                       "picklists.view_assigned", "settlements.view_assigned", "customers.create", "returns.create"],
    "pending": [],
}


def token(auth_id: uuid.UUID, email: str = "x@example.com") -> dict:
    secret = get_settings().SUPABASE_JWT_SECRET
    t = jwt.encode({"sub": str(auth_id), "aud": "authenticated", "email": email, "exp": int(time.time()) + 3600}, secret, algorithm="HS256")
    return {"Authorization": f"Bearer {t}"}


@pytest_asyncio.fixture
async def env():
    for mod in pkgutil.iter_modules(models_pkg.__path__):
        importlib.import_module(f"app.models.{mod.name}")
    engine = create_async_engine(PG_URL)
    async with engine.begin() as conn:
        names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
        await conn.exec_driver_sql(f"TRUNCATE {names} RESTART IDENTITY CASCADE")
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

    async with factory() as db:
        perms = {k: Permission(key=k, module=k.split(".")[0]) for k in ALL}
        db.add_all(perms.values())
        roles = {n: Role(name=n, permissions=[perms[k] for k in keys]) for n, keys in ROLE_PERMS.items()}
        db.add_all(roles.values())
        await db.flush()
        auth = {n: uuid.uuid4() for n in ("admin", "manager", "salesman", "delivery_agent")}
        users = {n: User(auth_user_id=auth[n], full_name=n.replace("_", " ").title(), role_id=roles[n].id, phone="9000000001") for n in auth}
        db.add_all(users.values())
        await db.flush()
        mine = Customer(name="Mine", external_code="C1", assigned_salesman_id=users["salesman"].id, phone="9876543210")
        other = Customer(name="Other", external_code="C2")
        db.add_all([mine, other, BankAccount(name="Cash in hand", kind="cash"), BankAccount(name="Bank account", kind="bank")])
        await db.flush()
        sale_ids = []
        for cust, amt, when in ((mine, "1000", date.today() - timedelta(days=3)), (mine, "500", date.today()), (other, "300", date.today())):
            s = Sale(customer_id=cust.id, salesman_id=users["salesman"].id if cust is mine else None, sale_date=when, subtotal=Decimal(amt),
                     discount_amount=Decimal("0"), total_amount=Decimal(amt), paid_amount=Decimal("0"), payment_status="unpaid", status="active")
            s.items = []
            db.add(s)
            sale_ids.append(s)
        await db.flush()
        for i, s in enumerate(sale_ids):
            db.add(Invoice(sale_id=s.id, invoice_number=f"INV-{i + 1}", invoice_date=s.sale_date, status="generated"))
        await db.commit()
        ids = {"mine": mine.id, "other": other.id, "sales": [s.id for s in sale_ids], "users": {n: u.id for n, u in users.items()}}

    async def _db():
        async with factory() as session:
            yield session

    fastapi_app.dependency_overrides[get_db] = _db
    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, {n: token(a, f"{n}@example.com") for n, a in auth.items()}, ids, factory
    fastapi_app.dependency_overrides.pop(get_db, None)
    await engine.dispose()


@pytest.mark.asyncio
async def test_signup_pending_collection_approval_and_scoping(env):
    c, tok, ids, _ = env
    # self sign-up: a brand-new Supabase identity gets a 'pending' profile with no permissions
    new = token(uuid.uuid4(), "new@example.com")
    r = await c.post("/api/v1/auth/register-profile", json={"full_name": "Newbie"}, headers=new)
    assert r.status_code == 201 and r.json()["role_name"] == "pending" and r.json()["permissions"] == []
    assert (await c.get("/api/v1/customers", headers=new)).status_code == 403  # no access until an admin gives a role
    assert (await c.get("/api/v1/auth/me", headers=new)).json()["role_name"] == "pending"

    # salesman collection -> awaiting approval; only an approver can approve
    r = await c.post("/api/v1/payments", headers=tok["salesman"], json={"customer_id": str(ids["mine"]), "sale_id": str(ids["sales"][0]), "amount": "400", "payment_method": "cash"})
    assert r.status_code == 201 and r.json()["status"] == "awaiting_approval", r.text
    pid = r.json()["id"]
    assert (await c.post(f"/api/v1/payments/{pid}/approve", headers=tok["salesman"])).status_code == 403
    assert (await c.get("/api/v1/payments/pending-approval/count", headers=tok["manager"])).json() == {"count": 1}
    r = await c.post(f"/api/v1/payments/{pid}/approve", headers=tok["manager"])
    assert r.status_code == 200 and r.json()["status"] == "cleared"
    assert (await c.get("/api/v1/payments/pending-approval/count", headers=tok["manager"])).json() == {"count": 0}

    # a salesman can't record for someone else's customer
    r = await c.post("/api/v1/payments", headers=tok["salesman"], json={"customer_id": str(ids["other"]), "amount": "5", "payment_method": "cash"})
    assert r.status_code == 403

    # dashboard: scoped for the salesman, company-wide for the admin
    mine = (await c.get("/api/v1/dashboard/summary?range=all", headers=tok["salesman"])).json()
    full = (await c.get("/api/v1/dashboard/summary?range=all", headers=tok["admin"])).json()
    assert mine["scoped"] is True and mine["total_customers"] == 1 and full["scoped"] is False and full["total_customers"] == 2
    # customers carry outstanding + master fields; filters work
    cust = (await c.get("/api/v1/customers?outstanding_only=true", headers=tok["admin"])).json()
    assert cust["total"] == 2 and {x["name"] for x in cust["items"]} == {"Mine", "Other"}
    assert (await c.get(f"/api/v1/customers/{ids['mine']}/sales-by-month", headers=tok["admin"])).json()[0]["bills"] >= 1

    # activity log: admin only, and it recorded the above
    assert (await c.get("/api/v1/audit", headers=tok["salesman"])).status_code == 403
    log = (await c.get("/api/v1/audit", headers=tok["admin"])).json()
    assert log["total"] >= 3 and any("approved" in (e["message"] or "") for e in log["items"])

    # admin sets a user's password through Supabase -> our test has no Supabase: it must fail cleanly, not 500
    r = await c.post(f"/api/v1/users/{ids['users']['salesman']}/reset-password", headers=tok["admin"], json={"new_password": "abcdef"})
    assert r.status_code in (200, 204, 422, 400)


@pytest.mark.asyncio
async def test_cheques_bank_purchases_payroll_settings_reports_documents(env):
    c, tok, ids, _ = env
    admin = tok["admin"]
    # cheque lifecycle over HTTP
    r = await c.post("/api/v1/payments", headers=admin, json={"customer_id": str(ids["mine"]), "sale_id": str(ids["sales"][0]), "amount": "600", "payment_method": "cheque",
                                                              "cheque_number": "445566", "cheque_date": str(date.today()), "bank_name": "SBI"})
    assert r.status_code == 201 and r.json()["cheque_detail"]["cheque_status"] == "received", r.text
    pid = r.json()["id"]
    assert (await c.post(f"/api/v1/cheques/{pid}/deposit", headers=admin, json={})).json()["cheque_detail"]["cheque_status"] == "deposited"
    assert (await c.post(f"/api/v1/cheques/{pid}/clear", headers=admin, json={})).json()["status"] == "cleared"
    page = (await c.get("/api/v1/cheques?status=cleared", headers=admin)).json()
    assert page["total"] == 1 and page["summary"]["cleared_count"] == 1
    assert (await c.post(f"/api/v1/cheques/{pid}/bounce", headers=admin, json={"note": "no funds", "fee": "50"})).json()["status"] == "bounced"
    assert (await c.post(f"/api/v1/cheques/{pid}/bounce", headers=admin, json={})).status_code == 400  # already bounced

    # pay against bills
    r = await c.post("/api/v1/payments", headers=admin, json={"customer_id": str(ids["mine"]), "amount": "1200", "payment_method": "bank_transfer", "auto_allocate": True})
    assert r.status_code == 201 and len(r.json()["bills"]) == 2

    # bank & cash book
    accts = (await c.get("/api/v1/bank/accounts", headers=admin)).json()
    bank = next(a for a in accts if a["kind"] == "bank")
    cash = next(a for a in accts if a["kind"] == "cash")
    assert (await c.post("/api/v1/bank/entries", headers=admin, json={"kind": "contra", "from_account_id": cash["id"], "to_account_id": bank["id"], "amount": "100"})).status_code == 201
    assert (await c.post("/api/v1/bank/entries", headers=admin, json={"kind": "contra", "from_account_id": cash["id"], "to_account_id": cash["id"], "amount": "1"})).status_code == 422
    ledger = (await c.get(f"/api/v1/bank/accounts/{bank['id']}/ledger", headers=admin)).json()
    assert float(ledger["account"]["book_balance"]) > 0 and ledger["lines"]
    count = await c.post("/api/v1/bank/cash-counts", headers=admin, json={"denominations": {"500": 2, "100": 1}})
    assert count.status_code == 201 and count.json()["total"] == "1100.00"
    wb = Workbook()
    ws = wb.active
    ws.append(["Date", "Narration", "Withdrawal", "Deposit", "Balance"])
    ws.append([date.today().strftime("%d/%m/%Y"), "credit", None, 100, 100])
    buf = io.BytesIO()
    wb.save(buf)
    r = await c.post(f"/api/v1/bank/accounts/{bank['id']}/statement", headers=admin, files={"file": ("s.xlsx", buf.getvalue(), "application/octet-stream")})
    assert r.status_code == 200 and r.json()["matched"] >= 1, r.text
    assert (await c.get("/api/v1/bank/accounts", headers=tok["salesman"])).status_code == 403

    # purchases
    sup = (await c.post("/api/v1/purchases/suppliers", headers=admin, json={"name": "ACME", "opening_balance": "50"})).json()
    bill = await c.post("/api/v1/purchases/bills", headers=admin, json={"supplier_id": sup["id"], "amount": "500", "paid_now": "100", "mode": "cash"})
    assert bill.status_code == 201 and bill.json()["balance"] == "450.00"
    assert (await c.get("/api/v1/purchases/summary", headers=admin)).json()["total_due"] == "450.00"

    # payroll
    month = date.today().strftime("%Y-%m")
    emp = await c.post("/api/v1/payroll/employees", headers=admin, json={"name": "Clerk", "monthly_salary": "1000", "by_attendance": False, "start_month": month})
    assert emp.status_code == 201, emp.text
    assert len((await c.get("/api/v1/payroll/due", headers=admin)).json()) == 1
    assert (await c.post("/api/v1/payroll/due/post", headers=admin)).json()["posted"] == 1
    assert (await c.post("/api/v1/payroll/due/post", headers=admin)).json()["posted"] == 0
    assert (await c.get(f"/api/v1/payroll/attendance?month={month}", headers=admin)).status_code == 200

    # settings / documents / reports / backup
    r = await c.put("/api/v1/settings/business", headers=admin, json={"business_name": "Test Traders", "short_name": "TT", "upi_id": "t@upi"})
    assert r.status_code == 200 and (await c.get("/api/v1/settings/business", headers=tok["salesman"])).json()["upi_id"] == "t@upi"
    assert (await c.put("/api/v1/settings/business", headers=tok["salesman"], json={})).status_code == 403
    pdf = await c.get(f"/api/v1/receipts/payment/{pid}", headers=admin)
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf" and pdf.content.startswith(b"%PDF")
    assert (await c.get(f"/api/v1/receipts/sale/{ids['sales'][0]}", headers=admin)).content.startswith(b"%PDF")
    msg = (await c.get(f"/api/v1/messages/customer/{ids['mine']}", headers=admin)).json()
    assert msg["phone"] == "919876543210" and "TT" in msg["text"]
    outlets = (await c.get("/api/v1/reports/outlet-sales?range=all&sort=out", headers=admin)).json()
    assert outlets["outlets"] == 2 and outlets["rows"][0]["name"] in {"Mine", "Other"}
    export = await c.get("/api/v1/reports/outlet-sales/export?range=all", headers=admin)
    assert export.status_code == 200 and "spreadsheetml" in export.headers["content-type"]
    assert (await c.get("/api/v1/reports/credit-by-salesman", headers=admin)).json()["rows"]
    backup = await c.get("/api/v1/admin/backup", headers=admin)
    assert backup.status_code == 200 and backup.content[:2] == b"PK"
    assert (await c.get("/api/v1/admin/backup", headers=tok["manager"])).status_code == 403

    # imports: template + generic preview over multipart
    assert (await c.get("/api/v1/imports/template/customers", headers=admin)).content[:2] == b"PK"
    wb = Workbook()
    ws = wb.active
    ws.append(["Customer Code", "Product", "Qty", "Rate"])
    ws.append(["C1", "Rice", 2, 100])
    buf = io.BytesIO()
    wb.save(buf)
    r = await c.post("/api/v1/imports/picklist-preview", headers=admin, files={"file": ("i.xlsx", buf.getvalue(), "application/octet-stream")})
    assert r.status_code == 200 and r.json()["mapping"]["rate"] == 3


@pytest.mark.asyncio
async def test_delivery_over_http_stages_scan_qr_ledger_and_location(env):
    c, tok, ids, factory = env
    admin, agent, manager = tok["admin"], tok["delivery_agent"], tok["manager"]
    # import a picklist through the real service code, assigned (not yet dispatched)
    from app.models.import_job import ImportJob
    from app.services.import_service import _process_picklist_import

    wb = Workbook()
    ws = wb.active
    ws.append(["Picklist No", "PL-HTTP"])
    ws.append(["No.", "Invoice Number", "Customer Code", "Customer Name", "Amount Payable"])
    for i in range(1, 3):
        ws.append([i, f"HTTP-{i}", f"H{i}", f"Outlet {i}", 1000])
    buf = io.BytesIO()
    wb.save(buf)
    async with factory() as db:
        job = ImportJob(file_name="p.xlsx", file_url="x", entity_type="picklists", uploaded_by=ids["users"]["admin"])
        db.add(job)
        await db.flush()
        _, ok, bad, rows = await _process_picklist_import(db, job, buf.getvalue(), ids["users"]["delivery_agent"], False)
        db.add_all(rows)
        await db.commit()
    assert (ok, bad) == (2, 0)

    lst = (await c.get("/api/v1/picklists", headers=agent)).json()
    pl = lst["items"][0]
    assert pl["stage"] == "assigned"
    item_ids = [i["id"] for i in (await c.get(f"/api/v1/picklists/{pl['id']}", headers=agent)).json()["items"]]
    r = await c.patch(f"/api/v1/picklists/items/{item_ids[0]}/confirm", headers=agent, json={"status": "cash"})
    assert r.status_code == 400  # not dispatched yet
    assert (await c.post(f"/api/v1/picklists/{pl['id']}/dispatch", headers=agent)).status_code == 403
    assert (await c.post(f"/api/v1/picklists/{pl['id']}/dispatch", headers=manager)).json()["stage"] == "dispatched"

    scan = await c.post(f"/api/v1/picklists/{pl['id']}/scan", headers=agent, json={"code": f"SKE|{pl['id']}|HTTP-1", "lat": 17.4, "lng": 78.4})
    assert scan.status_code == 200 and scan.json()["already_delivered"] is False
    assert (await c.patch(f"/api/v1/picklists/items/{item_ids[0]}/confirm", headers=agent, json={"status": "cash", "lat": 17.4, "lng": 78.4})).status_code == 200
    assert (await c.patch(f"/api/v1/picklists/items/{item_ids[1]}/hold", headers=agent, json={"hold": True})).json()["is_held"] is True
    assert (await c.post(f"/api/v1/picklists/{pl['id']}/finish-deliveries", headers=agent)).json()["stage"] == "delivered"
    assert (await c.post(f"/api/v1/picklists/{pl['id']}/submit-accounts", headers=agent, json={"denominations": {"500": 2}})).json()["stage"] == "submitted"
    settled = await c.post(f"/api/v1/picklists/{pl['id']}/settle", headers=manager, json={"handed_cash": "900", "stock_shortage": "0"})
    assert settled.status_code == 200 and settled.json()["settlement"]["shortage_total"] == "100.00" and settled.json()["carried_to_id"]

    mine = (await c.get("/api/v1/agents/me/account", headers=agent)).json()
    assert mine["balance_due"] == "100.00"
    assert (await c.post(f"/api/v1/agents/{ids['users']['delivery_agent']}/recovery", headers=manager, json={"amount": "40"})).json()["balance_due"] == "60.00"
    assert (await c.get("/api/v1/agents", headers=manager)).json()[0]["agent_name"] == "Delivery Agent"
    assert (await c.post("/api/v1/agents/me/location", headers=agent, json={"lat": 17.1, "lng": 78.2, "accuracy": 10})).status_code == 204
    locs = (await c.get("/api/v1/agents/locations", headers=manager)).json()
    assert locs[0]["is_live"] is True and locs[0]["lat"] == 17.1
    assert (await c.get("/api/v1/agents/locations", headers=agent)).status_code == 403
    assert (await c.get(f"/api/v1/picklists/{pl['id']}/qr-labels", headers=agent)).status_code == 403
    labels = await c.get(f"/api/v1/picklists/{pl['id']}/qr-labels", headers=manager)
    assert labels.status_code == 200 and labels.content.startswith(b"%PDF")
    assert (await c.post(f"/api/v1/picklists/{pl['id']}/undo-settle", headers=manager)).json()["stage"] == "submitted"
    assert (await c.get(f"/api/v1/messages/agent/{ids['users']['delivery_agent']}", headers=manager)).status_code == 200
