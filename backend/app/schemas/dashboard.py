from datetime import date

from pydantic import BaseModel


class DailyPoint(BaseModel):
    day: date
    sales: str
    collected: str


class TopOutstanding(BaseModel):
    customer_id: str
    name: str
    code: str | None
    outstanding: str


class DashboardSummaryResponse(BaseModel):
    range_key: str
    range_start: date
    range_end: date
    total_customers: int
    sales_count: int
    sales_total: str          # money as string — see app/schemas/common.py
    payments_received: str
    outstanding_total: str    # point-in-time snapshot, not scoped to the date range
    expenses_total: str
    # True when the figures are limited to the caller's own customers/sales
    # (a salesman), false for company-wide totals (admin / manager).
    scoped: bool = False
    pending_approvals: int = 0
    cash_in: str = "0.00"     # cash transactions in the range
    cash_out: str = "0.00"
    # Deductions in the range (office view): returns, discounts, agent shortage.
    returns_total: str = "0.00"
    discount_total: str = "0.00"
    shortage_total: str = "0.00"
    # Delivery progress for picklists dated in the range.
    picklists_count: int = 0
    deliveries_total: int = 0
    deliveries_done: int = 0
    last_7_days: list[DailyPoint] = []
    top_outstanding: list[TopOutstanding] = []
