"""Cheque register: in hand -> deposited -> cleared / bounced."""
import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import require_any_permission, require_permission
from app.core.security import CurrentUser
from app.db.session import get_db
from app.schemas.payment import (
    ChequeBounceRequest,
    ChequeClearRequest,
    ChequeDepositRequest,
    ChequeListResponse,
    PaymentResponse,
)
from app.services.payment_service import PaymentService
from app.utils.pagination import PaginationParams, pagination_params

router = APIRouter(prefix="/cheques", tags=["cheques"])

_manage = require_permission("payments.manage_cheque_status")


@router.get("", response_model=ChequeListResponse)
async def list_cheques(
    status: str = Query(default="all", pattern="^(all|received|pdc|deposited|cleared|bounced)$"),
    search: str | None = Query(default=None),
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_any_permission("payments.create", "payments.manage_cheque_status")),
) -> ChequeListResponse:
    return await PaymentService(db).list_cheques(pagination, status, search, current_user)


@router.post("/{payment_id}/deposit", response_model=PaymentResponse)
async def deposit_cheque(
    payment_id: uuid.UUID,
    payload: ChequeDepositRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(_manage),
) -> PaymentResponse:
    return await PaymentService(db).deposit_cheque(payment_id, payload.account_id, payload.deposit_date, current_user)


@router.post("/{payment_id}/clear", response_model=PaymentResponse)
async def clear_cheque(
    payment_id: uuid.UUID,
    payload: ChequeClearRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(_manage),
) -> PaymentResponse:
    return await PaymentService(db).clear_cheque(payment_id, payload.cleared_date, current_user)


@router.post("/{payment_id}/bounce", response_model=PaymentResponse)
async def bounce_cheque(
    payment_id: uuid.UUID,
    payload: ChequeBounceRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(_manage),
) -> PaymentResponse:
    return await PaymentService(db).bounce_cheque(
        payment_id, payload.bounce_date, payload.note, payload.fee, current_user
    )
