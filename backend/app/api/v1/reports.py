import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import require_permission
from app.core.security import CurrentUser
from app.db.session import get_db
from app.schemas.report import (
    CustomerReportResponse,
    ExpenseReportResponse,
    OutstandingReportResponse,
    PaymentReportResponse,
    SalesmanReportResponse,
    SalesReportResponse,
    TransactionReportResponse,
)
from app.services.report_service import ReportService
from app.utils.date_ranges import resolve_range
from app.utils.pagination import PaginationParams, pagination_params

router = APIRouter(prefix="/reports", tags=["reports"])


def _resolve(range_key: str, date_from: date | None, date_to: date | None) -> tuple[date, date]:
    return resolve_range(range_key, date_from, date_to)


@router.get("/sales", response_model=SalesReportResponse)
async def sales_report(
    range: str = Query(default="month"),
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    customer_id: uuid.UUID | None = Query(default=None),
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("reports.view")),
) -> SalesReportResponse:
    start, end = _resolve(range, date_from, date_to)
    service = ReportService(db)
    return await service.sales_report(pagination, start, end, customer_id)


@router.get("/customers", response_model=CustomerReportResponse)
async def customer_report(
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("reports.view")),
) -> CustomerReportResponse:
    service = ReportService(db)
    return await service.customer_report(pagination)


@router.get("/payments", response_model=PaymentReportResponse)
async def payment_report(
    range: str = Query(default="month"),
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("reports.view")),
) -> PaymentReportResponse:
    start, end = _resolve(range, date_from, date_to)
    service = ReportService(db)
    return await service.payment_report(pagination, start, end)


@router.get("/outstanding", response_model=OutstandingReportResponse)
async def outstanding_report(
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("reports.view")),
) -> OutstandingReportResponse:
    service = ReportService(db)
    return await service.outstanding_report(pagination)


@router.get("/expenses", response_model=ExpenseReportResponse)
async def expense_report(
    range: str = Query(default="month"),
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("reports.view")),
) -> ExpenseReportResponse:
    start, end = _resolve(range, date_from, date_to)
    service = ReportService(db)
    return await service.expense_report(pagination, start, end)


@router.get("/salesmen", response_model=SalesmanReportResponse)
async def salesman_report(
    range: str = Query(default="month"),
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("reports.view")),
) -> SalesmanReportResponse:
    start, end = _resolve(range, date_from, date_to)
    service = ReportService(db)
    return await service.salesman_report(start, end)


@router.get("/transactions", response_model=TransactionReportResponse)
async def transaction_report(
    range: str = Query(default="month"),
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("reports.view")),
) -> TransactionReportResponse:
    start, end = _resolve(range, date_from, date_to)
    service = ReportService(db)
    return await service.transaction_report(start, end)


# ---------------------------------------------------------------------------
# Outlet sales + credit by salesman
# ---------------------------------------------------------------------------
import io  # noqa: E402
import uuid  # noqa: E402
from datetime import date  # noqa: E402

from fastapi import Response  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.styles import Font  # noqa: E402

from app.schemas.report import CreditBySalesmanReport, OutletSalesReport  # noqa: E402
from app.services.report_ext_service import ReportExtService  # noqa: E402
from app.utils.xlsx_export import XLSX_MEDIA_TYPE  # noqa: E402


@router.get("/outlet-sales", response_model=OutletSalesReport)
async def outlet_sales_report(
    range: str = Query(default="month", description="today | week | month | lastm | all | custom"),
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    salesman_id: uuid.UUID | None = Query(default=None),
    route: str | None = Query(default=None),
    category: str | None = Query(default=None),
    search: str | None = Query(default=None),
    sort: str = Query(default="sales", pattern="^(sales|low|out|name)$"),
    without_sales: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("reports.view")),
) -> OutletSalesReport:
    return await ReportExtService(db).outlet_sales(
        range, date_from, date_to, salesman_id, route, category, search, sort, without_sales
    )


@router.get("/outlet-sales/export")
async def outlet_sales_export(
    range: str = Query(default="month"),
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    salesman_id: uuid.UUID | None = Query(default=None),
    route: str | None = Query(default=None),
    category: str | None = Query(default=None),
    search: str | None = Query(default=None),
    sort: str = Query(default="sales", pattern="^(sales|low|out|name)$"),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("reports.view")),
) -> Response:
    report = await ReportExtService(db).outlet_sales(range, date_from, date_to, salesman_id, route, category, search, sort)
    wb = Workbook()
    ws = wb.active
    ws.title = "Outlet sales"
    head = ["Code", "Outlet", "Type", "Route", "Salesman", "Bills", "Gross sales", "Returns & discounts", "Net sales", "Collected", "Outstanding now", "Last bill"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in report.rows:
        ws.append([r.code or "", r.name, r.category or "", r.route or "", r.salesman_name or "", r.bills,
                   float(r.gross), float(r.deductions), float(r.net), float(r.collected), float(r.outstanding),
                   r.last_bill.isoformat() if r.last_bill else ""])
    buf = io.BytesIO()
    wb.save(buf)
    name = f"outlet-sales-{report.range_start}-to-{report.range_end}.xlsx"
    return Response(content=buf.getvalue(), media_type=XLSX_MEDIA_TYPE, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/credit-by-salesman", response_model=CreditBySalesmanReport)
async def credit_by_salesman_report(
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("reports.view")),
) -> CreditBySalesmanReport:
    return await ReportExtService(db).credit_by_salesman()
