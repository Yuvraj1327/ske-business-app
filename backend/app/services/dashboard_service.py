import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import CurrentUser
from app.models.payment import Payment
from app.repositories.dashboard_repo import DashboardRepository
from app.schemas.common import money_str
from app.schemas.dashboard import DailyPoint, DashboardSummaryResponse, TopOutstanding
from app.utils.date_ranges import resolve_range


def dashboard_scope(user: CurrentUser | None) -> uuid.UUID | None:
    """A salesman (who can only see their assigned customers) gets a
    dashboard limited to them; admin / manager / anyone with view_all sees the
    company-wide figures."""
    if user is None or user.is_admin or user.has_permission("customers.view_all"):
        return None
    return user.id


class DashboardService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.repo = DashboardRepository(db)

    async def get_summary(
        self,
        range_key: str,
        custom_from: date | None,
        custom_to: date | None,
        current_user: CurrentUser | None = None,
    ) -> DashboardSummaryResponse:
        start, end = resolve_range(range_key, custom_from, custom_to)
        sid = dashboard_scope(current_user)

        total_customers = await self.repo.count_customers(sid)
        sales_count, sales_total = await self.repo.sales_summary(start, end, sid)
        payments_received = await self.repo.payments_received(start, end, sid)
        outstanding_total = await self.repo.outstanding_total(sid)
        # Expenses and the cash book are office figures: not shown to salesmen.
        expenses_total = await self.repo.expenses_total(start, end) if sid is None else Decimal("0")
        cash_in, cash_out = await self.repo.cash_flow(start, end) if sid is None else (Decimal("0"), Decimal("0"))

        returns = discounts = shortage = Decimal("0")
        pl_count = pl_total = pl_done = 0
        if sid is None:
            returns, discounts, shortage = await self.repo.deductions(start, end)
            pl_count, pl_total, pl_done = await self.repo.delivery_progress(start, end)

        pending = 0
        if current_user is not None and (current_user.is_admin or current_user.has_permission("payments.approve")):
            pending = (
                await self.db.execute(select(func.count()).select_from(Payment).where(Payment.status == "awaiting_approval"))
            ).scalar_one()

        daily = [
            DailyPoint(day=d, sales=money_str(s), collected=money_str(c))
            for d, s, c in await self.repo.last_days(7, sid)
        ]
        top = [
            TopOutstanding(customer_id=str(cid), name=name, code=code, outstanding=money_str(v))
            for cid, name, code, v in await self.repo.top_outstanding(5, sid)
        ]
        return DashboardSummaryResponse(
            range_key=range_key,
            range_start=start,
            range_end=end,
            total_customers=total_customers,
            sales_count=sales_count,
            sales_total=money_str(sales_total),
            payments_received=money_str(payments_received),
            outstanding_total=money_str(outstanding_total),
            expenses_total=money_str(expenses_total),
            scoped=sid is not None,
            pending_approvals=pending,
            cash_in=money_str(cash_in),
            cash_out=money_str(cash_out),
            returns_total=money_str(returns),
            discount_total=money_str(discounts),
            shortage_total=money_str(shortage),
            picklists_count=pl_count,
            deliveries_total=pl_total,
            deliveries_done=pl_done,
            last_7_days=daily,
            top_outstanding=top,
        )
