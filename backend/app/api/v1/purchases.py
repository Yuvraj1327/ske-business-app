import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import require_permission
from app.core.security import CurrentUser
from app.db.session import get_db
from app.schemas.purchases import (
    PurchaseRequest,
    PurchaseSummaryResponse,
    SupplierDetailResponse,
    SupplierPaymentRequest,
    SupplierRequest,
    SupplierResponse,
)
from app.services.purchase_service import PurchaseService

router = APIRouter(prefix="/purchases", tags=["purchases"])
_perm = require_permission("purchases.manage")


@router.get("/summary", response_model=PurchaseSummaryResponse)
async def summary(db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_perm)):
    return await PurchaseService(db).summary()


@router.get("/suppliers", response_model=list[SupplierResponse])
async def list_suppliers(include_inactive: bool = Query(default=False), db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_perm)):
    return await PurchaseService(db).list_suppliers(include_inactive)


@router.post("/suppliers", response_model=SupplierResponse, status_code=201)
async def create_supplier(payload: SupplierRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await PurchaseService(db).create_supplier(payload, user)


@router.get("/suppliers/{supplier_id}", response_model=SupplierDetailResponse)
async def supplier_detail(supplier_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_perm)):
    return await PurchaseService(db).detail(supplier_id)


@router.put("/suppliers/{supplier_id}", response_model=SupplierResponse)
async def update_supplier(supplier_id: uuid.UUID, payload: SupplierRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await PurchaseService(db).update_supplier(supplier_id, payload, user)


@router.delete("/suppliers/{supplier_id}", status_code=204)
async def delete_supplier(supplier_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)) -> None:
    await PurchaseService(db).delete_supplier(supplier_id, user)


@router.post("/bills", response_model=SupplierDetailResponse, status_code=201)
async def add_bill(payload: PurchaseRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await PurchaseService(db).add_purchase(payload, user)


@router.delete("/bills/{purchase_id}", status_code=204)
async def delete_bill(purchase_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)) -> None:
    await PurchaseService(db).delete_bill(purchase_id, user)


@router.post("/payments", response_model=SupplierDetailResponse, status_code=201)
async def add_supplier_payment(payload: SupplierPaymentRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await PurchaseService(db).add_payment(payload, user)


@router.delete("/payments/{payment_id}", status_code=204)
async def delete_supplier_payment(payment_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)) -> None:
    await PurchaseService(db).delete_payment(payment_id, user)
