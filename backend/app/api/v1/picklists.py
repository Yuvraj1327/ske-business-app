import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import CurrentUser, get_current_user
from app.db.session import get_db
from app.schemas.picklist import PicklistDetailResponse, PicklistItemConfirmRequest, PicklistItemResponse, PicklistListResponse
from app.services.picklist_service import PicklistService
from app.utils.pagination import PaginationParams, pagination_params

router = APIRouter(prefix="/picklists", tags=["picklists"])

# Note: these routes use plain get_current_user rather than
# require_permission(...), because visibility is a mix of "view everything"
# (picklists.manage) vs. "view only your own" (picklists.view_assigned) —
# the same two-tier pattern already used by GET /tasks and PATCH
# /tasks/{id}/status (see api/v1/salesmen.py). The actual authorization
# decision is made inside PicklistService, which raises PermissionDeniedError
# for a user with neither permission, or who isn't the assigned agent for a
# specific picklist.


@router.get("", response_model=PicklistListResponse)
async def list_picklists(
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> PicklistListResponse:
    service = PicklistService(db)
    items, total = await service.list_picklists(current_user, pagination)
    return PicklistListResponse(
        items=items,
        total=total,
        page=pagination.page,
        page_size=pagination.page_size,
        total_pages=max(1, -(-total // pagination.page_size)),
    )


@router.get("/{picklist_id}", response_model=PicklistDetailResponse)
async def get_picklist(
    picklist_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> PicklistDetailResponse:
    service = PicklistService(db)
    return await service.get_picklist(picklist_id, current_user)


@router.patch("/items/{item_id}/confirm", response_model=PicklistItemResponse)
async def confirm_picklist_item(
    item_id: uuid.UUID,
    payload: PicklistItemConfirmRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> PicklistItemResponse:
    """The Delivery Agent's (or Admin's) confirm action: Cash / Online /
    Credit (with `salesman_id`) / Cheque (with `cheque_amount`) for one delivery. See
    PicklistService.confirm_item for what each outcome does."""
    service = PicklistService(db)
    return await service.confirm_item(
        item_id,
        payload.status,
        current_user,
        payload.cheque_amount,
        payload.salesman_id,
        payload.lat,
        payload.lng,
        payload.accuracy,
    )


# ---------------------------------------------------------------------------
# Delivery stages, hold, QR scan, settlement (see services/delivery_service.py)
# ---------------------------------------------------------------------------
from fastapi import Response  # noqa: E402

from app.schemas.picklist import (  # noqa: E402
    PicklistHoldRequest,
    PicklistScanRequest,
    PicklistScanResponse,
    PicklistSettleRequest,
    PicklistSubmitRequest,
)
from app.services.delivery_service import DeliveryService  # noqa: E402


async def _detail(db: AsyncSession, picklist_id: uuid.UUID, user: CurrentUser) -> PicklistDetailResponse:
    return await PicklistService(db).get_picklist(picklist_id, user)


@router.post("/{picklist_id}/dispatch", response_model=PicklistDetailResponse)
async def dispatch_picklist(
    picklist_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> PicklistDetailResponse:
    """assigned -> dispatched (office)."""
    await DeliveryService(db).dispatch(picklist_id, current_user)
    return await _detail(db, picklist_id, current_user)


@router.post("/{picklist_id}/finish-deliveries", response_model=PicklistDetailResponse)
async def finish_deliveries(
    picklist_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> PicklistDetailResponse:
    """dispatched -> delivered (agent or office); nothing may be left pending unless held."""
    await DeliveryService(db).finish_deliveries(picklist_id, current_user)
    return await _detail(db, picklist_id, current_user)


@router.post("/{picklist_id}/submit-accounts", response_model=PicklistDetailResponse)
async def submit_accounts(
    picklist_id: uuid.UUID,
    payload: PicklistSubmitRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> PicklistDetailResponse:
    """delivered -> submitted: the agent hands their accounts to the office."""
    await DeliveryService(db).submit_accounts(picklist_id, payload.denominations, current_user)
    return await _detail(db, picklist_id, current_user)


@router.post("/{picklist_id}/settle", response_model=PicklistDetailResponse)
async def settle_picklist(
    picklist_id: uuid.UUID,
    payload: PicklistSettleRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> PicklistDetailResponse:
    """delivered/submitted -> settled: handover reconciliation + agent shortage."""
    await DeliveryService(db).settle(picklist_id, payload, current_user)
    return await _detail(db, picklist_id, current_user)


@router.post("/{picklist_id}/undo-settle", response_model=PicklistDetailResponse)
async def undo_settle_picklist(
    picklist_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> PicklistDetailResponse:
    await DeliveryService(db).undo_settle(picklist_id, current_user)
    return await _detail(db, picklist_id, current_user)


@router.post("/{picklist_id}/scan", response_model=PicklistScanResponse)
async def scan_bill(
    picklist_id: uuid.UUID,
    payload: PicklistScanRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> PicklistScanResponse:
    """Bill QR scan (or typed invoice number): stamps the item delivered here."""
    return await DeliveryService(db).scan(picklist_id, payload, current_user)


@router.get("/{picklist_id}/qr-labels")
async def qr_labels(
    picklist_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> Response:
    """Printable A4 sheet of one QR label per bill (office only)."""
    picklist, pdf = await DeliveryService(db).qr_labels_pdf(picklist_id, current_user)
    name = "".join(c if c.isalnum() or c in "._-" else "_" for c in picklist.picklist_no)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="qr-labels-{name}.pdf"'},
    )


@router.patch("/items/{item_id}/hold", response_model=PicklistItemResponse)
async def hold_item(
    item_id: uuid.UUID,
    payload: PicklistHoldRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> PicklistItemResponse:
    """Put a delivery on hold (customer closed today); carried to a next-day picklist at settle."""
    item = await DeliveryService(db).hold_item(item_id, payload.hold, current_user)
    return PicklistItemResponse.from_model(item)
