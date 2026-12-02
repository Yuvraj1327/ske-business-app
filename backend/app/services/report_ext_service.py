"""Outlet-sales and credit-by-salesman reports (reference-project reports),
computed server-side like every other SKE report."""
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.customer import Customer
from app.models.payment import Payment
from app.models.sale import Sale
from app.models.sales_return import SalesReturn
from app.models.user import User
from app.schemas.common import money_str
from app.schemas.report import CreditBySalesmanReport, CreditBySalesmanRow, OutletSalesReport, OutletSalesRow
from app.services.balance import outstanding_map
from app.utils.date_ranges import resolve_range

ZERO = Decimal("0")


class ReportExtService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def outlet_sales(
        self,
        range_key: str,
        custom_from: date | None,
        custom_to: date | None,
        salesman_id: uuid.UUID | None,
        route: str | None,
        category: str | None,
        search: str | None,
        sort: str,
        only_without_sales: bool = False,
    ) -> OutletSalesReport:
        start, end = resolve_range(range_key, custom_from, custom_to)
        stmt = select(Customer).where(Customer.is_active.is_(True))
        if salesman_id:
            stmt = stmt.where(Customer.assigned_salesman_id == salesman_id)
        if route:
            stmt = stmt.where(Customer.route == route)
        if category:
            stmt = stmt.where(Customer.category == category)
        if search:
            like = f"%{search.strip().lower()}%"
            stmt = stmt.where(
                or_(func.lower(Customer.name).like(like), func.lower(func.coalesce(Customer.external_code, "")).like(like),
                    func.lower(func.coalesce(Customer.route, "")).like(like))
            )
        customers = list((await self.db.execute(stmt)).scalars().all())
        ids = [c.id for c in customers]

        sales_rows = {}
        pay_rows = {}
        ret_rows = {}
        if ids:
            for cid, n, gross, disc, net, last in (
                await self.db.execute(
                    select(
                        Sale.customer_id,
                        func.count(Sale.id),
                        func.coalesce(func.sum(Sale.subtotal), 0),
                        func.coalesce(func.sum(Sale.discount_amount), 0),
                        func.coalesce(func.sum(Sale.total_amount), 0),
                        func.max(Sale.sale_date),
                    )
                    .where(Sale.customer_id.in_(ids), Sale.status == "active", Sale.sale_date >= start, Sale.sale_date <= end)
                    .group_by(Sale.customer_id)
                )
            ).all():
                sales_rows[cid] = (n, Decimal(gross), Decimal(disc), Decimal(net), last)
            for cid, total in (
                await self.db.execute(
                    select(Payment.customer_id, func.coalesce(func.sum(Payment.amount), 0))
                    .where(Payment.customer_id.in_(ids), Payment.status == "cleared", Payment.payment_date >= start, Payment.payment_date <= end)
                    .group_by(Payment.customer_id)
                )
            ).all():
                pay_rows[cid] = Decimal(total)
            for cid, total in (
                await self.db.execute(
                    select(SalesReturn.customer_id, func.coalesce(func.sum(SalesReturn.total_return_amount), 0))
                    .join(Sale, Sale.id == SalesReturn.sale_id)
                    .where(SalesReturn.customer_id.in_(ids), SalesReturn.status == "completed", Sale.status == "active",
                           Sale.sale_date >= start, Sale.sale_date <= end)
                    .group_by(SalesReturn.customer_id)
                )
            ).all():
                ret_rows[cid] = Decimal(total)
        balances = await outstanding_map(self.db, ids)
        sm_names = {
            uid: name
            for uid, name in (
                await self.db.execute(select(User.id, User.full_name).where(User.id.in_({c.assigned_salesman_id for c in customers if c.assigned_salesman_id})))
            ).all()
        } if customers else {}

        raw = []
        for c in customers:
            n, gross, disc, net, last = sales_rows.get(c.id, (0, ZERO, ZERO, ZERO, None))
            raw.append((c, n, gross, disc + ret_rows.get(c.id, ZERO), net, pay_rows.get(c.id, ZERO), balances.get(c.id, ZERO), last))
        if only_without_sales:
            raw = [r for r in raw if r[1] == 0]
        key = {
            "low": lambda r: r[4],
            "out": lambda r: -r[6],
            "name": lambda r: r[0].name.lower(),
        }.get(sort, lambda r: -r[4])
        raw.sort(key=key)

        total_net = sum((r[4] for r in raw), ZERO)
        rows = [
            OutletSalesRow(
                customer_id=str(c.id),
                code=c.external_code,
                name=c.name,
                category=c.category,
                route=c.route,
                salesman_id=str(c.assigned_salesman_id) if c.assigned_salesman_id else None,
                salesman_name=sm_names.get(c.assigned_salesman_id),
                bills=n,
                gross=money_str(gross),
                deductions=money_str(ded),
                net=money_str(net),
                collected=money_str(col),
                outstanding=money_str(owed),
                last_bill=last,
                share_pct=round(float(net / total_net * 100), 1) if total_net > 0 else 0.0,
            )
            for c, n, gross, ded, net, col, owed, last in raw
        ]
        all_customers = list((await self.db.execute(select(Customer.route, Customer.category).where(Customer.is_active.is_(True)))).all())
        return OutletSalesReport(
            range_start=start,
            range_end=end,
            outlets=len(rows),
            active_outlets=sum(1 for r in raw if r[1] > 0),
            total_net=money_str(total_net),
            total_collected=money_str(sum((r[5] for r in raw), ZERO)),
            total_outstanding=money_str(sum((r[6] for r in raw), ZERO)),
            rows=rows[:500],
            routes=sorted({r for r, _ in all_customers if r}),
            categories=sorted({c for _, c in all_customers if c}),
        )

    async def credit_by_salesman(self) -> CreditBySalesmanReport:
        owner = func.coalesce(Sale.salesman_id, Customer.assigned_salesman_id)
        grouped = (
            await self.db.execute(
                select(
                    owner,
                    func.count(Sale.id),
                    func.coalesce(func.sum(Sale.total_amount), 0),
                    func.coalesce(func.sum(Sale.paid_amount), 0),
                )
                .join(Customer, Customer.id == Sale.customer_id)
                .where(Sale.status == "active")
                .group_by(owner)
            )
        ).all()
        salesmen = {uid: name for uid, name in (await self.db.execute(select(User.id, User.full_name).join(User.role).where(User.role.has(name="salesman")))).all()}
        by_owner = {oid: (n, Decimal(given), Decimal(paid)) for oid, n, given, paid in grouped}
        cust_rows = (await self.db.execute(select(Customer.id, Customer.assigned_salesman_id).where(Customer.is_active.is_(True)))).all()
        balances = await outstanding_map(self.db, [cid for cid, _ in cust_rows])
        cust_by_sm: dict[uuid.UUID | None, list[uuid.UUID]] = {}
        for cid, sid in cust_rows:
            cust_by_sm.setdefault(sid, []).append(cid)

        keys = set(salesmen) | set(by_owner) | {k for k in cust_by_sm if k}
        rows = []
        for oid in keys:
            n, given, paid = by_owner.get(oid, (0, ZERO, ZERO))
            owed = sum((balances.get(c, ZERO) for c in cust_by_sm.get(oid, [])), ZERO)
            rows.append(
                CreditBySalesmanRow(
                    salesman_id=str(oid) if oid else None,
                    salesman_name=salesmen.get(oid) or (await self._name(oid)),
                    credit_entries=n,
                    given=money_str(given),
                    received=money_str(paid),
                    open=money_str(given - paid),
                    customers=len(cust_by_sm.get(oid, [])),
                    customer_outstanding=money_str(owed),
                )
            )
        rows.sort(key=lambda r: Decimal(r.open), reverse=True)
        return CreditBySalesmanReport(
            rows=rows,
            total_given=money_str(sum((Decimal(r.given) for r in rows), ZERO)),
            total_received=money_str(sum((Decimal(r.received) for r in rows), ZERO)),
            total_open=money_str(sum((Decimal(r.open) for r in rows), ZERO)),
        )

    async def _name(self, user_id: uuid.UUID | None) -> str:
        if user_id is None:
            return "No salesman"
        name = (await self.db.execute(select(User.full_name).where(User.id == user_id))).scalar_one_or_none()
        return name or "Unknown"
