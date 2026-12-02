import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import require_any_permission, require_permission
from app.core.security import CurrentUser
from app.db.session import get_db
from app.schemas.customer import (
    CustomerCreateRequest,
    CustomerLedgerResponse,
    CustomerListResponse,
    CustomerOutstandingResponse,
    CustomerResponse,
    CustomerUpdateRequest,
)
from app.services.customer_service import CustomerService
from app.utils.pagination import PaginationParams, pagination_params

router = APIRouter(prefix="/customers", tags=["customers"])

_view_permission = require_any_permission("customers.view_all", "customers.view_assigned")


@router.get("", response_model=CustomerListResponse)
async def list_customers(
    search: str | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    outstanding_only: bool = Query(default=False, description="Only customers who owe money"),
    credit_only: bool = Query(default=False, description="Only credit customers"),
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(_view_permission),
) -> CustomerListResponse:
    service = CustomerService(db)
    items, total = await service.list_customers(current_user, pagination, search, is_active, outstanding_only, credit_only)
    return CustomerListResponse(
        items=items,
        total=total,
        page=pagination.page,
        page_size=pagination.page_size,
        total_pages=max(1, -(-total // pagination.page_size)),
    )


@router.post("", response_model=CustomerResponse, status_code=201)
async def create_customer(
    payload: CustomerCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_permission("customers.create")),
) -> CustomerResponse:
    service = CustomerService(db)
    return await service.create_customer(payload, current_user)


@router.get("/lookup/{external_code}", response_model=CustomerResponse)
async def lookup_customer_by_code(
    external_code: str,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(_view_permission),
) -> CustomerResponse:
    """Settlement Sheet's "Customer Code" search + autofill (see
    api/v1/settlements.py). Returns 404 when no customer has this code —
    the caller (Admin, building a settlement sheet) is expected to offer
    "create a new customer" at that point via the existing
    POST /customers, passing the same code."""
    service = CustomerService(db)
    return await service.lookup_by_external_code(external_code, current_user)


@router.get("/search-by-code", response_model=list[CustomerResponse])
async def search_customers_by_code(
    code: str = Query(min_length=3),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(_view_permission),
) -> list[CustomerResponse]:
    """Settlement Sheet's "Customer Code" search, relaxed to match on just
    the end of the code (e.g. the last 6 digits) — see
    CustomerService.search_by_code. Registered before /{customer_id} so it
    isn't shadowed."""
    service = CustomerService(db)
    return await service.search_by_code(code, current_user)


@router.get("/{customer_id}", response_model=CustomerResponse)
async def get_customer(
    customer_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(_view_permission),
) -> CustomerResponse:
    service = CustomerService(db)
    return await service.get_customer(customer_id, current_user)


@router.patch("/{customer_id}", response_model=CustomerResponse)
async def update_customer(
    customer_id: uuid.UUID,
    payload: CustomerUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_permission("customers.edit")),
) -> CustomerResponse:
    service = CustomerService(db)
    return await service.update_customer(customer_id, payload, current_user)


@router.get("/{customer_id}/outstanding", response_model=CustomerOutstandingResponse)
async def get_customer_outstanding(
    customer_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(_view_permission),
) -> CustomerOutstandingResponse:
    service = CustomerService(db)
    return await service.get_outstanding(customer_id, current_user)


@router.get("/{customer_id}/ledger", response_model=CustomerLedgerResponse)
async def get_customer_ledger(
    customer_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(_view_permission),
) -> CustomerLedgerResponse:
    service = CustomerService(db)
    return await service.get_ledger(customer_id, current_user)


@router.get("/{customer_id}/sales-by-month")
async def customer_sales_by_month(
    customer_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(_view_permission),
) -> list[dict]:
    """Sales to this outlet over the last 6 months (customer detail panel)."""
    return await CustomerService(db).sales_by_month(customer_id, current_user)
