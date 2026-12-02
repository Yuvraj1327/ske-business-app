import uuid
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.customer import Customer
from app.models.delivery_ext import AgentLedgerEntry
from app.models.picklist import Picklist, PicklistItem
from app.models.sales_return import SalesReturn
from app.models.expense import Expense
from app.models.payment import Payment
from app.models.sale import Sale
from app.models.supplier import SupplierPayment
from app.models.transaction import Transaction
from app.services.balance import outstanding_map


class DashboardRepository:
    """Every figure takes an optional `salesman_id`: when set the numbers are
    limited to that salesman's customers (sales: the ones they made)."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def count_customers(self, salesman_id: uuid.UUID | None = None) -> int:
        stmt = select(func.count()).select_from(Customer).where(Customer.is_active.is_(True))
        if salesman_id:
            stmt = stmt.where(Customer.assigned_salesman_id == salesman_id)
        return (await self.db.execute(stmt)).scalar_one()

    async def sales_summary(self, start: date, end: date, salesman_id: uuid.UUID | None = None) -> tuple[int, Decimal]:
        stmt = select(func.count(Sale.id), func.coalesce(func.sum(Sale.total_amount), 0)).where(
            Sale.status == "active", Sale.sale_date >= start, Sale.sale_date <= end
        )
        if salesman_id:
            stmt = stmt.where(Sale.salesman_id == salesman_id)
        count, total = (await self.db.execute(stmt)).one()
        return count, Decimal(total)

    async def payments_received(self, start: date, end: date, salesman_id: uuid.UUID | None = None) -> Decimal:
        stmt = select(func.coalesce(func.sum(Payment.amount), 0)).where(
            Payment.status == "cleared", Payment.payment_date >= start, Payment.payment_date <= end
        )
        if salesman_id:
            stmt = stmt.join(Customer, Customer.id == Payment.customer_id).where(
                Customer.assigned_salesman_id == salesman_id
            )
        return Decimal((await self.db.execute(stmt)).scalar_one())

    async def outstanding_total(self, salesman_id: uuid.UUID | None = None) -> Decimal:
        """Point-in-time snapshot across all active customers (opening
        balances included) — not scoped to a date range."""
        ids = None
        if salesman_id:
            ids = list(
                (await self.db.execute(select(Customer.id).where(Customer.assigned_salesman_id == salesman_id)))
                .scalars()
                .all()
            )
        balances = await outstanding_map(self.db, ids)
        return sum(balances.values(), Decimal("0"))

    async def expenses_total(self, start: date, end: date) -> Decimal:
        result = await self.db.execute(
            select(func.coalesce(func.sum(Expense.amount), 0)).where(
                Expense.status == "active", Expense.expense_date >= start, Expense.expense_date <= end
            )
        )
        return Decimal(result.scalar_one())

    async def cash_flow(self, start: date, end: date) -> tuple[Decimal, Decimal]:
        """Cash-only transactions (the cash book) in the range: (in, out)."""
        rows = await self.db.execute(
            select(Transaction.direction, func.coalesce(func.sum(Transaction.amount), 0))
            .where(
                Transaction.transaction_type == "cash",
                Transaction.transaction_date >= start,
                Transaction.transaction_date <= end,
            )
            .group_by(Transaction.direction)
        )
        totals = {d: Decimal(v) for d, v in rows.all()}
        supplier_cash = (
            await self.db.execute(
                select(func.coalesce(func.sum(SupplierPayment.amount), 0)).where(
                    SupplierPayment.mode == "cash", SupplierPayment.payment_date >= start, SupplierPayment.payment_date <= end
                )
            )
        ).scalar_one()
        return totals.get("in", Decimal("0")), totals.get("out", Decimal("0")) + Decimal(supplier_cash)

    async def last_days(self, days: int, salesman_id: uuid.UUID | None = None) -> list[tuple[date, Decimal, Decimal]]:
        today = date.today()
        start = today - timedelta(days=days - 1)
        sales_stmt = (
            select(Sale.sale_date, func.coalesce(func.sum(Sale.total_amount), 0))
            .where(Sale.status == "active", Sale.sale_date >= start)
            .group_by(Sale.sale_date)
        )
        pay_stmt = (
            select(Payment.payment_date, func.coalesce(func.sum(Payment.amount), 0))
            .where(Payment.status == "cleared", Payment.payment_date >= start)
            .group_by(Payment.payment_date)
        )
        if salesman_id:
            sales_stmt = sales_stmt.where(Sale.salesman_id == salesman_id)
            pay_stmt = pay_stmt.join(Customer, Customer.id == Payment.customer_id).where(
                Customer.assigned_salesman_id == salesman_id
            )
        sales = {d: Decimal(v) for d, v in (await self.db.execute(sales_stmt)).all()}
        pays = {d: Decimal(v) for d, v in (await self.db.execute(pay_stmt)).all()}
        return [
            (start + timedelta(days=i), sales.get(start + timedelta(days=i), Decimal("0")), pays.get(start + timedelta(days=i), Decimal("0")))
            for i in range(days)
        ]

    async def top_outstanding(self, limit: int, salesman_id: uuid.UUID | None = None):
        stmt = select(Customer.id, Customer.name, Customer.external_code).where(Customer.is_active.is_(True))
        if salesman_id:
            stmt = stmt.where(Customer.assigned_salesman_id == salesman_id)
        customers = {cid: (name, code) for cid, name, code in (await self.db.execute(stmt)).all()}
        balances = await outstanding_map(self.db, list(customers))
        ranked = sorted(((v, cid) for cid, v in balances.items() if v > 0), reverse=True)[:limit]
        return [(cid, customers[cid][0], customers[cid][1], v) for v, cid in ranked]

    async def deductions(self, start: date, end: date) -> tuple[Decimal, Decimal, Decimal]:
        """(returns, discounts, agent shortage) recorded in the range."""
        returns = (
            await self.db.execute(
                select(func.coalesce(func.sum(SalesReturn.total_return_amount), 0)).where(
                    SalesReturn.status == "completed", SalesReturn.return_date >= start, SalesReturn.return_date <= end
                )
            )
        ).scalar_one()
        discounts = (
            await self.db.execute(
                select(func.coalesce(func.sum(Sale.discount_amount), 0)).where(
                    Sale.status == "active", Sale.sale_date >= start, Sale.sale_date <= end
                )
            )
        ).scalar_one()
        shortage = (
            await self.db.execute(
                select(func.coalesce(func.sum(AgentLedgerEntry.amount), 0)).where(
                    AgentLedgerEntry.kind == "shortage", AgentLedgerEntry.entry_date >= start, AgentLedgerEntry.entry_date <= end
                )
            )
        ).scalar_one()
        return Decimal(returns), Decimal(discounts), Decimal(shortage)

    async def delivery_progress(self, start: date, end: date) -> tuple[int, int, int]:
        """(picklists, items, items already recorded) for picklists dated in the range."""
        day = func.coalesce(Picklist.delivery_date, func.date(Picklist.created_at))
        picklists = (await self.db.execute(select(func.count()).select_from(Picklist).where(day >= start, day <= end))).scalar_one()
        total = (
            await self.db.execute(
                select(func.count(PicklistItem.id)).join(Picklist, Picklist.id == PicklistItem.picklist_id).where(day >= start, day <= end)
            )
        ).scalar_one()
        done = (
            await self.db.execute(
                select(func.count(PicklistItem.id))
                .join(Picklist, Picklist.id == PicklistItem.picklist_id)
                .where(day >= start, day <= end, PicklistItem.status != "pending")
            )
        ).scalar_one()
        return picklists, total, done
