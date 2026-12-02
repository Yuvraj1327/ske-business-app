"""
Customer balance helpers shared by customers, payments, reports and the
dashboard, so "outstanding" is computed one way everywhere:

    outstanding = opening_balance
                + Σ (active sale total − paid via that sale)
                − Σ (cleared on-account payments NOT tied to a sale)
                + Σ (cleared allocations of those payments)   # already counted in sale.paid_amount
    floored at 0.

A payment either targets one sale (`payments.sale_id`), is split across several
bills (`payment_allocations`, `sale_id` NULL), or is plain on-account.
"""
import uuid
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.customer import Customer
from app.models.payment import Payment, PaymentAllocation
from app.models.sale import Sale

ZERO = Decimal("0")


async def outstanding_map(db: AsyncSession, customer_ids: list[uuid.UUID] | None = None) -> dict[uuid.UUID, Decimal]:
    """Outstanding per customer (every customer when `customer_ids` is None)."""
    cust_stmt = select(Customer.id, Customer.opening_balance)
    if customer_ids is not None:
        if not customer_ids:
            return {}
        cust_stmt = cust_stmt.where(Customer.id.in_(customer_ids))
    openings = {cid: Decimal(ob or 0) for cid, ob in (await db.execute(cust_stmt)).all()}

    sale_stmt = (
        select(Sale.customer_id, func.coalesce(func.sum(Sale.total_amount - Sale.paid_amount), 0))
        .where(Sale.status == "active")
        .group_by(Sale.customer_id)
    )
    unalloc_stmt = (
        select(Payment.customer_id, func.coalesce(func.sum(Payment.amount), 0))
        .where(Payment.status == "cleared", Payment.sale_id.is_(None))
        .group_by(Payment.customer_id)
    )
    alloc_stmt = (
        select(Payment.customer_id, func.coalesce(func.sum(PaymentAllocation.amount), 0))
        .join(Payment, Payment.id == PaymentAllocation.payment_id)
        .where(Payment.status == "cleared")
        .group_by(Payment.customer_id)
    )
    if customer_ids is not None:
        sale_stmt = sale_stmt.where(Sale.customer_id.in_(customer_ids))
        unalloc_stmt = unalloc_stmt.where(Payment.customer_id.in_(customer_ids))
        alloc_stmt = alloc_stmt.where(Payment.customer_id.in_(customer_ids))

    open_sales = {cid: Decimal(v) for cid, v in (await db.execute(sale_stmt)).all()}
    unalloc = {cid: Decimal(v) for cid, v in (await db.execute(unalloc_stmt)).all()}
    alloc = {cid: Decimal(v) for cid, v in (await db.execute(alloc_stmt)).all()}

    result: dict[uuid.UUID, Decimal] = {}
    for cid, opening in openings.items():
        value = opening + open_sales.get(cid, ZERO) - (unalloc.get(cid, ZERO) - alloc.get(cid, ZERO))
        result[cid] = value if value > 0 else ZERO
    return result


async def customer_outstanding(db: AsyncSession, customer_id: uuid.UUID) -> Decimal:
    return (await outstanding_map(db, [customer_id])).get(customer_id, ZERO)
