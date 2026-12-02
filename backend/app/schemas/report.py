import uuid
from datetime import date

from pydantic import BaseModel

from app.schemas.expense import ExpenseResponse
from app.schemas.payment import PaymentResponse
from app.schemas.sale import SaleListItemResponse


class SalesReportResponse(BaseModel):
    range_start: date
    range_end: date
    total_sales_count: int
    total_sales_amount: str
    total_discount: str
    items: list[SaleListItemResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class CustomerReportRow(BaseModel):
    customer_id: uuid.UUID
    customer_name: str
    sales_count: int
    sales_total: str
    outstanding: str


class CustomerReportResponse(BaseModel):
    items: list[CustomerReportRow]
    total: int
    page: int
    page_size: int
    total_pages: int


class PaymentMethodBreakdown(BaseModel):
    payment_method: str
    count: int
    total: str


class PaymentReportResponse(BaseModel):
    range_start: date
    range_end: date
    breakdown_by_method: list[PaymentMethodBreakdown]
    items: list[PaymentResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class OutstandingReportRow(BaseModel):
    customer_id: uuid.UUID
    customer_name: str
    phone: str | None
    outstanding: str


class OutstandingReportResponse(BaseModel):
    items: list[OutstandingReportRow]
    total: int
    page: int
    page_size: int
    total_pages: int
    grand_total_outstanding: str


class ExpenseCategoryBreakdown(BaseModel):
    category_name: str
    count: int
    total: str


class ExpenseReportResponse(BaseModel):
    range_start: date
    range_end: date
    breakdown_by_category: list[ExpenseCategoryBreakdown]
    items: list[ExpenseResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class SalesmanReportRow(BaseModel):
    salesman_id: uuid.UUID
    salesman_name: str
    customers_count: int
    sales_count: int
    sales_total: str
    outstanding_total: str


class SalesmanReportResponse(BaseModel):
    range_start: date
    range_end: date
    items: list[SalesmanReportRow]


class TransactionReportBreakdown(BaseModel):
    transaction_type: str
    direction: str
    count: int
    total: str


class TransactionReportResponse(BaseModel):
    range_start: date
    range_end: date
    breakdown: list[TransactionReportBreakdown]
    total_in: str
    total_out: str
    net: str


# --------------------------------------------------------------------------
# Reference-feature reports: outlet sales and credit by salesman
# --------------------------------------------------------------------------
class OutletSalesRow(BaseModel):
    customer_id: str
    code: str | None
    name: str
    category: str | None
    route: str | None
    salesman_id: str | None
    salesman_name: str | None
    bills: int
    gross: str            # sum of invoice subtotals
    deductions: str       # returns + discounts
    net: str              # what the customer was actually charged
    collected: str        # cleared payments received in the range
    outstanding: str      # right now (not range-bound)
    last_bill: date | None
    share_pct: float      # this outlet's share of the filtered net sales


class OutletSalesReport(BaseModel):
    range_start: date
    range_end: date
    outlets: int
    active_outlets: int
    total_net: str
    total_collected: str
    total_outstanding: str
    rows: list[OutletSalesRow]
    routes: list[str]
    categories: list[str]


class CreditBySalesmanRow(BaseModel):
    salesman_id: str | None
    salesman_name: str
    credit_entries: int
    given: str       # invoiced value
    received: str    # paid against those invoices
    open: str        # still to collect
    customers: int
    customer_outstanding: str  # customers' total outstanding incl. opening balances


class CreditBySalesmanReport(BaseModel):
    rows: list[CreditBySalesmanRow]
    total_given: str
    total_received: str
    total_open: str
