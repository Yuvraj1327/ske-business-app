"""Receipt PDFs and WhatsApp-ready messages."""
import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import require_any_permission, require_permission
from app.core.security import CurrentUser, get_current_user
from app.db.session import get_db
from app.schemas.settings import MessageResponse
from app.services.document_service import DocumentService

router = APIRouter(tags=["documents"])


def _pdf(content: bytes, name: str) -> Response:
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)
    return Response(content=content, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{safe}.pdf"'})


@router.get("/receipts/sale/{sale_id}")
async def sale_receipt(
    sale_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_permission("invoices.view")),
) -> Response:
    number, pdf = await DocumentService(db).sale_receipt_pdf(sale_id, current_user)
    return _pdf(pdf, f"invoice-{number}")


@router.get("/receipts/payment/{payment_id}")
async def payment_receipt(
    payment_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_permission("payments.create")),
) -> Response:
    number, pdf = await DocumentService(db).payment_receipt_pdf(payment_id, current_user)
    return _pdf(pdf, f"receipt-{number}")


@router.get("/messages/customer/{customer_id}", response_model=MessageResponse)
async def customer_message(
    customer_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_any_permission("customers.view_all", "customers.view_assigned")),
) -> MessageResponse:
    return await DocumentService(db).customer_message(customer_id, current_user)


@router.get("/messages/payment/{payment_id}", response_model=MessageResponse)
async def payment_message(
    payment_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_permission("payments.create")),
) -> MessageResponse:
    return await DocumentService(db).payment_message(payment_id, current_user)


@router.get("/messages/salesman/{salesman_id}", response_model=MessageResponse)
async def salesman_message(
    salesman_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("salesmen.manage")),
) -> MessageResponse:
    return await DocumentService(db).salesman_message(salesman_id)


@router.get("/messages/agent/{agent_id}", response_model=MessageResponse)
async def agent_message(
    agent_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> MessageResponse:
    return await DocumentService(db).agent_message(agent_id, current_user)
