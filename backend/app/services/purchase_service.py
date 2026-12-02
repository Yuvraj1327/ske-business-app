"""Purchases & suppliers: bills from suppliers, payments to them, and what is owed."""
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import log_action
from app.core.exceptions import BusinessRuleError, NotFoundError, ValidationError
from app.core.security import CurrentUser
from app.models.supplier import Purchase, Supplier, SupplierPayment
from app.schemas.common import money_str
from app.schemas.purchases import (
    LedgerEntryResponse,
    PurchaseRequest,
    PurchaseSummaryResponse,
    SupplierDetailResponse,
    SupplierPaymentRequest,
    SupplierRequest,
    SupplierResponse,
)

ZERO = Decimal("0")


class PurchaseService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _supplier(self, supplier_id: uuid.UUID) -> Supplier:
        s = (await self.db.execute(select(Supplier).where(Supplier.id == supplier_id))).scalar_one_or_none()
        if s is None:
            raise NotFoundError("Supplier not found")
        return s

    async def _totals(self) -> dict[uuid.UUID, tuple[Decimal, Decimal, int]]:
        bought = {
            sid: (Decimal(t), n)
            for sid, t, n in (
                await self.db.execute(select(Purchase.supplier_id, func.coalesce(func.sum(Purchase.amount), 0), func.count()).group_by(Purchase.supplier_id))
            ).all()
        }
        paid = {
            sid: Decimal(t)
            for sid, t in (
                await self.db.execute(select(SupplierPayment.supplier_id, func.coalesce(func.sum(SupplierPayment.amount), 0)).group_by(SupplierPayment.supplier_id))
            ).all()
        }
        ids = set(bought) | set(paid)
        return {i: (bought.get(i, (ZERO, 0))[0], paid.get(i, ZERO), bought.get(i, (ZERO, 0))[1]) for i in ids}

    def _resp(self, s: Supplier, totals: dict) -> SupplierResponse:
        b, p, n = totals.get(s.id, (ZERO, ZERO, 0))
        return SupplierResponse(
            id=s.id, name=s.name, phone=s.phone, opening_balance=money_str(s.opening_balance),
            bought=money_str(s.opening_balance + b), paid=money_str(p), balance=money_str(s.opening_balance + b - p),
            bills=n, is_active=s.is_active,
        )

    async def list_suppliers(self, include_inactive: bool = False) -> list[SupplierResponse]:
        stmt = select(Supplier).order_by(Supplier.name)
        if not include_inactive:
            stmt = stmt.where(Supplier.is_active.is_(True))
        totals = await self._totals()
        return [self._resp(s, totals) for s in (await self.db.execute(stmt)).scalars().all()]

    async def create_supplier(self, payload: SupplierRequest, actor: CurrentUser) -> SupplierResponse:
        s = Supplier(name=payload.name.strip(), phone=payload.phone, opening_balance=payload.opening_balance, is_active=payload.is_active)
        self.db.add(s)
        await self.db.flush()
        log_action(self.db, actor, "supplier.create", f"Supplier added: {s.name}", "supplier", s.id)
        await self.db.commit()
        return self._resp(s, {})

    async def update_supplier(self, supplier_id: uuid.UUID, payload: SupplierRequest, actor: CurrentUser) -> SupplierResponse:
        s = await self._supplier(supplier_id)
        s.name, s.phone, s.opening_balance, s.is_active = payload.name.strip(), payload.phone, payload.opening_balance, payload.is_active
        log_action(self.db, actor, "supplier.update", f"Supplier updated: {s.name}", "supplier", s.id)
        await self.db.commit()
        return self._resp(s, await self._totals())

    async def delete_supplier(self, supplier_id: uuid.UUID, actor: CurrentUser) -> None:
        s = await self._supplier(supplier_id)
        used = (await self.db.execute(select(func.count()).select_from(Purchase).where(Purchase.supplier_id == s.id))).scalar_one() + \
               (await self.db.execute(select(func.count()).select_from(SupplierPayment).where(SupplierPayment.supplier_id == s.id))).scalar_one()
        if used:
            raise BusinessRuleError("This supplier has bills or payments. Mark it inactive instead of deleting it.")
        log_action(self.db, actor, "supplier.delete", f"Supplier deleted: {s.name}", "supplier", s.id)
        await self.db.delete(s)
        await self.db.commit()

    async def detail(self, supplier_id: uuid.UUID) -> SupplierDetailResponse:
        s = await self._supplier(supplier_id)
        resp = self._resp(s, await self._totals())
        events: list[tuple[date, int, LedgerEntryResponse]] = []
        for p in (await self.db.execute(select(Purchase).where(Purchase.supplier_id == s.id))).scalars().all():
            events.append((p.purchase_date, 1, LedgerEntryResponse(kind="bill", entry_id=p.id, entry_date=p.purchase_date, title="Purchase" + (f" · Bill {p.bill_number}" if p.bill_number else ""), note=p.note, amount=money_str(p.amount), balance="0")))
        for q in (await self.db.execute(select(SupplierPayment).where(SupplierPayment.supplier_id == s.id))).scalars().all():
            events.append((q.payment_date, 2, LedgerEntryResponse(kind="payment", entry_id=q.id, entry_date=q.payment_date, title=f"Paid · {q.mode.title()}" + (f" · {q.reference}" if q.reference else ""), note=q.note, amount=money_str(-q.amount), balance="0")))
        events.sort(key=lambda e: (e[0], e[1]))
        run = s.opening_balance
        entries = []
        if s.opening_balance:
            entries.append(LedgerEntryResponse(kind="opening", entry_id=None, entry_date=None, title="Opening balance", note=None, amount=money_str(s.opening_balance), balance=money_str(run)))
        for _, _, e in events:
            run += Decimal(e.amount)
            e.balance = money_str(run)
            entries.append(e)
        return SupplierDetailResponse(**resp.model_dump(), entries=entries[::-1])

    async def add_purchase(self, payload: PurchaseRequest, actor: CurrentUser) -> SupplierDetailResponse:
        s = await self._supplier(payload.supplier_id)
        if payload.paid_now > payload.amount:
            raise ValidationError("'Paid now' cannot be more than the bill amount.", field="paid_now")
        when = payload.purchase_date or date.today()
        bill = Purchase(supplier_id=s.id, purchase_date=when, bill_number=payload.bill_number, amount=payload.amount, note=payload.note, created_by=actor.id)
        self.db.add(bill)
        await self.db.flush()
        if payload.paid_now > 0:
            self.db.add(SupplierPayment(supplier_id=s.id, payment_date=when, amount=payload.paid_now, mode=payload.mode, note="Paid with the bill", purchase_id=bill.id, created_by=actor.id))
        log_action(self.db, actor, "purchase.create", f"Purchase from {s.name}: Rs {money_str(payload.amount)}", "purchase", bill.id)
        await self.db.commit()
        return await self.detail(s.id)

    async def add_payment(self, payload: SupplierPaymentRequest, actor: CurrentUser) -> SupplierDetailResponse:
        s = await self._supplier(payload.supplier_id)
        self.db.add(SupplierPayment(supplier_id=s.id, payment_date=payload.payment_date or date.today(), amount=payload.amount, mode=payload.mode, reference=payload.reference, note=payload.note, created_by=actor.id))
        log_action(self.db, actor, "supplier.payment", f"Paid {s.name}: Rs {money_str(payload.amount)} ({payload.mode})", "supplier", s.id)
        await self.db.commit()
        return await self.detail(s.id)

    async def delete_bill(self, purchase_id: uuid.UUID, actor: CurrentUser) -> None:
        p = (await self.db.execute(select(Purchase).where(Purchase.id == purchase_id))).scalar_one_or_none()
        if p is None:
            raise NotFoundError("Purchase not found")
        for q in (await self.db.execute(select(SupplierPayment).where(SupplierPayment.purchase_id == p.id))).scalars().all():
            await self.db.delete(q)
        log_action(self.db, actor, "purchase.delete", f"Purchase bill removed: Rs {money_str(p.amount)}", "purchase", p.id)
        await self.db.delete(p)
        await self.db.commit()

    async def delete_payment(self, payment_id: uuid.UUID, actor: CurrentUser) -> None:
        q = (await self.db.execute(select(SupplierPayment).where(SupplierPayment.id == payment_id))).scalar_one_or_none()
        if q is None:
            raise NotFoundError("Payment not found")
        log_action(self.db, actor, "supplier.payment.delete", f"Supplier payment removed: Rs {money_str(q.amount)}", "supplier", q.supplier_id)
        await self.db.delete(q)
        await self.db.commit()

    async def summary(self) -> PurchaseSummaryResponse:
        month_start = date.today().replace(day=1)
        bought = (await self.db.execute(select(func.coalesce(func.sum(Purchase.amount), 0)).where(Purchase.purchase_date >= month_start))).scalar_one()
        paid = (await self.db.execute(select(func.coalesce(func.sum(SupplierPayment.amount), 0)).where(SupplierPayment.payment_date >= month_start))).scalar_one()
        suppliers = await self.list_suppliers()
        recent_rows = (await self.db.execute(select(Purchase, Supplier.name).join(Supplier, Supplier.id == Purchase.supplier_id).order_by(Purchase.purchase_date.desc(), Purchase.created_at.desc()).limit(10))).all()
        recent = [
            LedgerEntryResponse(kind="bill", entry_id=p.id, entry_date=p.purchase_date, title=name, note=(f"Bill {p.bill_number}" if p.bill_number else None), amount=money_str(p.amount), balance="")
            for p, name in recent_rows
        ]
        return PurchaseSummaryResponse(
            purchases_this_month=money_str(bought), paid_this_month=money_str(paid),
            total_due=money_str(sum((Decimal(s.balance) for s in suppliers), ZERO)), suppliers=suppliers, recent=recent,
        )
