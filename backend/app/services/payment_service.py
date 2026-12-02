"""
Payments, collection approval, pay-against-bills and the cheque register.

Money rules (all server-side, Decimal):
  * Cash / UPI / bank-transfer payments are cleared the moment they are
    recorded and post straight to the unified `transactions` ledger.
  * A user WITHOUT `payments.approve` (a salesman) records a *collection*: it
    starts as `awaiting_approval`, counts for nothing, and is only posted when
    a manager / admin approves it (or discarded when rejected).
  * A cheque is `pending` (cheque_status received -> deposited) until it
    clears; only a cleared cheque counts toward a sale and posts a bank
    transaction. A bounce after clearing reverses that transaction.
  * A payment may be tied to one sale (`sale_id`), split across several
    invoices (`payment_allocations`), or be plain on-account. Each sale's
    paid_amount is always recomputed from its cleared payments + allocations
    (see sale_service.recompute_sale_paid_amount).
"""
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import log_action
from app.core.exceptions import BusinessRuleError, NotFoundError, PermissionDeniedError, ValidationError
from app.core.security import CurrentUser
from app.models.bank import BankAccount, BankEntry
from app.models.customer import Customer
from app.models.invoice import Invoice
from app.models.payment import ChequeDetail, Payment, PaymentAllocation
from app.models.sale import Sale
from app.models.transaction import Transaction
from app.models.user import User
from app.repositories.payment_repo import PaymentRepository
from app.schemas.common import money_str
from app.schemas.payment import (
    ChequeDetailResponse,
    ChequeListResponse,
    ChequeSummary,
    PaymentBillResponse,
    PaymentCreateRequest,
    PaymentResponse,
)
from app.services.sale_service import recompute_sale_paid_amount
from app.utils.pagination import PaginationParams

# Cash/UPI/bank-transfer payments post straight to the unified transactions
# ledger. Cheques only post once cleared, which is why "cheque" has no entry.
_METHOD_TO_TRANSACTION_TYPE = {"cash": "cash", "upi": "upi", "bank_transfer": "bank"}

ZERO = Decimal("0")


def _can_approve(user: CurrentUser) -> bool:
    return user.is_admin or user.has_permission("payments.approve")


class PaymentService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.payments = PaymentRepository(db)

    # ------------------------------------------------------------------
    # Create
    # ------------------------------------------------------------------
    async def create_payment(self, payload: PaymentCreateRequest, current_user: CurrentUser) -> PaymentResponse:
        customer_result = await self.db.execute(select(Customer).where(Customer.id == payload.customer_id))
        customer = customer_result.scalar_one_or_none()
        if customer is None:
            raise ValidationError("Customer does not exist.", field="customer_id")

        approver = _can_approve(current_user)
        if not approver and customer.assigned_salesman_id != current_user.id:
            raise PermissionDeniedError("You can only record collections for customers assigned to you.")

        sale: Sale | None = None
        if payload.sale_id is not None:
            sale_result = await self.db.execute(select(Sale).where(Sale.id == payload.sale_id))
            sale = sale_result.scalar_one_or_none()
            if sale is None:
                raise ValidationError("Sale does not exist.", field="sale_id")
            if sale.customer_id != customer.id:
                raise ValidationError("Sale does not belong to this customer.", field="sale_id")
            if sale.status != "active":
                raise BusinessRuleError("Cannot record a payment against a cancelled sale.")

        allocations = await self._plan_allocations(payload, customer.id, sale)

        payment_date = payload.payment_date or date.today()
        if not approver:
            initial_status = "awaiting_approval"
        elif payload.payment_method == "cheque":
            initial_status = "pending"
        else:
            initial_status = "cleared"

        payment = Payment(
            customer_id=customer.id,
            sale_id=sale.id if sale else None,
            amount=payload.amount,
            payment_method=payload.payment_method,
            payment_date=payment_date,
            status=initial_status,
            received_by=current_user.id,
            notes=payload.notes,
        )
        if approver:
            payment.approved_by = current_user.id
            payment.approved_at = datetime.utcnow()

        try:
            payment = await self.payments.create(payment)
            await self.db.flush()  # assigns payment.id
            if payload.payment_method == "cheque":
                self.db.add(
                    ChequeDetail(
                        payment_id=payment.id,
                        cheque_number=payload.cheque_number,
                        cheque_date=payload.cheque_date,
                        bank_name=payload.bank_name,
                        cheque_status="received",
                    )
                )
            for sale_id, amount in allocations:
                self.db.add(PaymentAllocation(payment_id=payment.id, sale_id=sale_id, amount=amount))
            await self.db.flush()

            if initial_status == "cleared":
                await self._post_cleared(payment, current_user)

            log_action(
                self.db,
                current_user,
                "payment.create",
                f"Payment {'recorded' if approver else 'collected (awaiting approval)'}: "
                f"{customer.name} · {payload.payment_method} · {money_str(payload.amount)}",
                "payment",
                payment.id,
            )
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        return (await self._build_responses([payment]))[0]

    async def _plan_allocations(
        self, payload: PaymentCreateRequest, customer_id: uuid.UUID, sale: Sale | None
    ) -> list[tuple[uuid.UUID, Decimal]]:
        """Validates an explicit bill split, or builds an oldest-first one."""
        if sale is not None:
            return []
        if payload.bills:
            plan: list[tuple[uuid.UUID, Decimal]] = []
            for bill in payload.bills:
                sale_row = (await self.db.execute(select(Sale).where(Sale.id == bill.sale_id))).scalar_one_or_none()
                if sale_row is None or sale_row.customer_id != customer_id:
                    raise ValidationError("A selected bill does not belong to this customer.", field="bills")
                if sale_row.status != "active":
                    raise BusinessRuleError("Cannot pay against a cancelled sale.")
                open_amount = sale_row.total_amount - sale_row.paid_amount
                if bill.amount > open_amount:
                    raise ValidationError(
                        f"Bill amount {money_str(bill.amount)} is more than its open balance {money_str(open_amount)}.",
                        field="bills",
                    )
                plan.append((sale_row.id, bill.amount))
            return plan
        if payload.auto_allocate:
            open_sales = await self.db.execute(
                select(Sale)
                .where(Sale.customer_id == customer_id, Sale.status == "active", Sale.total_amount > Sale.paid_amount)
                .order_by(Sale.sale_date, Sale.created_at)
            )
            left = payload.amount
            plan = []
            for s in open_sales.scalars().all():
                if left <= 0:
                    break
                take = min(left, s.total_amount - s.paid_amount)
                if take > 0:
                    plan.append((s.id, take))
                    left -= take
            return plan
        return []

    async def _post_cleared(self, payment: Payment, actor: CurrentUser) -> None:
        """Effects of a payment becoming cleared: ledger transaction (non
        cheque) + recompute of every sale it pays. Does not commit."""
        if payment.payment_method != "cheque":
            self.db.add(
                Transaction(
                    transaction_type=_METHOD_TO_TRANSACTION_TYPE[payment.payment_method],
                    direction="in",
                    amount=payment.amount,
                    transaction_date=payment.payment_date,
                    related_payment_id=payment.id,
                    created_by=actor.id,
                )
            )
            await self.db.flush()
        await self._recompute_affected(payment)

    async def _recompute_affected(self, payment: Payment) -> None:
        sale_ids: set[uuid.UUID] = set()
        if payment.sale_id is not None:
            sale_ids.add(payment.sale_id)
        alloc = await self.db.execute(select(PaymentAllocation.sale_id).where(PaymentAllocation.payment_id == payment.id))
        sale_ids.update(alloc.scalars().all())
        await self.db.flush()
        for sid in sale_ids:
            await recompute_sale_paid_amount(self.db, sid)

    # ------------------------------------------------------------------
    # Collection approval
    # ------------------------------------------------------------------
    async def approve_payment(self, payment_id: uuid.UUID, actor: CurrentUser) -> PaymentResponse:
        payment = await self._get_or_404(payment_id)
        if payment.status != "awaiting_approval":
            raise BusinessRuleError(f"This payment is '{payment.status}', not awaiting approval.")
        try:
            # Re-check bill balances: something else may have been paid since.
            for alloc in await self._allocations(payment.id):
                sale = (await self.db.execute(select(Sale).where(Sale.id == alloc.sale_id))).scalar_one()
                if sale.status != "active":
                    raise BusinessRuleError("A bill on this collection has been cancelled. Reject it instead.")
                if alloc.amount > sale.total_amount - sale.paid_amount:
                    raise BusinessRuleError(
                        "A bill on this collection has already been paid in the meantime. Reject it instead."
                    )
            payment.approved_by = actor.id
            payment.approved_at = datetime.utcnow()
            if payment.payment_method == "cheque":
                payment.status = "pending"  # now sits in the cheque register as 'received'
            else:
                payment.status = "cleared"
                await self._post_cleared(payment, actor)
            customer = (await self.db.execute(select(Customer).where(Customer.id == payment.customer_id))).scalar_one()
            log_action(
                self.db, actor, "payment.approve",
                f"Collection approved: {customer.name} · {money_str(payment.amount)}", "payment", payment.id,
            )
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        return (await self._build_responses([payment]))[0]

    async def reject_payment(self, payment_id: uuid.UUID, note: str | None, actor: CurrentUser) -> PaymentResponse:
        payment = await self._get_or_404(payment_id)
        if payment.status != "awaiting_approval":
            raise BusinessRuleError(f"This payment is '{payment.status}', not awaiting approval.")
        payment.status = "rejected"
        payment.approved_by = actor.id
        payment.approved_at = datetime.utcnow()
        payment.approval_note = note
        customer = (await self.db.execute(select(Customer).where(Customer.id == payment.customer_id))).scalar_one()
        log_action(
            self.db, actor, "payment.reject",
            f"Collection rejected: {customer.name} · {money_str(payment.amount)}", "payment", payment.id,
        )
        await self.db.commit()
        return (await self._build_responses([payment]))[0]

    # ------------------------------------------------------------------
    # Cheque lifecycle
    # ------------------------------------------------------------------
    async def _cheque(self, payment_id: uuid.UUID) -> tuple[Payment, ChequeDetail]:
        payment = await self._get_or_404(payment_id)
        if payment.payment_method != "cheque":
            raise BusinessRuleError("Only cheque payments have a cheque status.")
        cheque = (
            await self.db.execute(select(ChequeDetail).where(ChequeDetail.payment_id == payment_id))
        ).scalar_one()
        if payment.status == "awaiting_approval":
            raise BusinessRuleError("Approve this collection before handling the cheque.")
        return payment, cheque

    async def _default_bank(self) -> BankAccount | None:
        result = await self.db.execute(
            select(BankAccount).where(BankAccount.kind == "bank", BankAccount.is_active.is_(True)).order_by(BankAccount.created_at)
        )
        return result.scalars().first()

    async def deposit_cheque(
        self, payment_id: uuid.UUID, account_id: uuid.UUID | None, deposit_date: date | None, actor: CurrentUser
    ) -> PaymentResponse:
        payment, cheque = await self._cheque(payment_id)
        if cheque.cheque_status != "received" or payment.status != "pending":
            raise BusinessRuleError(f"This cheque is already {cheque.cheque_status} and cannot be deposited.")
        account = None
        if account_id is not None:
            account = (await self.db.execute(select(BankAccount).where(BankAccount.id == account_id))).scalar_one_or_none()
            if account is None or account.kind != "bank":
                raise ValidationError("Choose a bank account to deposit into.", field="account_id")
        else:
            account = await self._default_bank()
        cheque.cheque_status = "deposited"
        cheque.deposit_date = deposit_date or date.today()
        cheque.deposit_account_id = account.id if account else None
        log_action(self.db, actor, "cheque.deposit", f"Cheque #{cheque.cheque_number} deposited", "payment", payment.id)
        await self.db.commit()
        return (await self._build_responses([payment]))[0]

    async def clear_cheque(self, payment_id: uuid.UUID, cleared_date: date | None, actor: CurrentUser) -> PaymentResponse:
        payment, cheque = await self._cheque(payment_id)
        if cheque.cheque_status not in {"received", "deposited"} or payment.status != "pending":
            raise BusinessRuleError(f"This cheque is already {cheque.cheque_status} and cannot be cleared.")
        try:
            when = cleared_date or date.today()
            payment.status = "cleared"
            cheque.cheque_status = "cleared"
            cheque.cleared_date = when
            if cheque.deposit_date is None:
                cheque.deposit_date = when
            if cheque.deposit_account_id is None:
                default = await self._default_bank()
                cheque.deposit_account_id = default.id if default else None
            self.db.add(
                Transaction(
                    transaction_type="bank",
                    direction="in",
                    amount=payment.amount,
                    transaction_date=when,
                    related_payment_id=payment.id,
                    reference_note=f"Cheque #{cheque.cheque_number} cleared",
                    created_by=actor.id,
                )
            )
            await self.db.flush()
            await self._recompute_affected(payment)
            log_action(self.db, actor, "cheque.clear", f"Cheque #{cheque.cheque_number} cleared", "payment", payment.id)
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        return (await self._build_responses([payment]))[0]

    async def bounce_cheque(
        self, payment_id: uuid.UUID, bounce_date: date | None, note: str | None, fee: Decimal, actor: CurrentUser
    ) -> PaymentResponse:
        payment, cheque = await self._cheque(payment_id)
        if cheque.cheque_status == "bounced":
            raise BusinessRuleError("This cheque is already marked bounced.")
        was_cleared = cheque.cheque_status == "cleared" and payment.status == "cleared"
        try:
            when = bounce_date or date.today()
            payment.status = "bounced"
            cheque.cheque_status = "bounced"
            cheque.bounce_date = when
            cheque.bounce_note = note
            cheque.bounce_fee = fee or ZERO
            if was_cleared:
                # The bank took the money back: reverse the ledger entry made
                # when it cleared, and re-open the sale(s) it had paid.
                self.db.add(
                    Transaction(
                        transaction_type="bank",
                        direction="out",
                        amount=payment.amount,
                        transaction_date=when,
                        related_payment_id=payment.id,
                        reference_note=f"Cheque #{cheque.cheque_number} bounced",
                        created_by=actor.id,
                    )
                )
            await self.db.flush()
            await self._recompute_affected(payment)
            if fee and fee > 0 and cheque.deposit_account_id is not None:
                self.db.add(
                    BankEntry(
                        kind="charge",
                        entry_date=when,
                        from_account_id=cheque.deposit_account_id,
                        amount=fee,
                        reference=cheque.cheque_number,
                        note=f"Cheque return charges · #{cheque.cheque_number}",
                        created_by=actor.id,
                    )
                )
            log_action(
                self.db, actor, "cheque.bounce",
                f"Cheque #{cheque.cheque_number} bounced · {money_str(payment.amount)} back on the customer's balance",
                "payment", payment.id,
            )
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        return (await self._build_responses([payment]))[0]

    async def update_cheque_status(self, payment_id: uuid.UUID, new_status: str, current_user: CurrentUser) -> PaymentResponse:
        """Legacy endpoint (PATCH /payments/{id}/status): kept so existing
        clients keep working. `cleared` = clear the cheque; `cancelled` marks
        it returned without a bounce charge."""
        if new_status not in {"cleared", "cancelled"}:
            raise ValidationError("status must be 'cleared' or 'cancelled'.", field="status")
        payment = await self._get_or_404(payment_id)
        if payment.payment_method != "cheque":
            raise BusinessRuleError("Only cheque payments have a clearable status.")
        if payment.status != "pending":
            raise BusinessRuleError(f"This cheque is already {payment.status} and cannot be changed.")
        if new_status == "cleared":
            return await self.clear_cheque(payment_id, None, current_user)
        # cancelled: no financial effect (a pending cheque never counted).
        cheque = (await self.db.execute(select(ChequeDetail).where(ChequeDetail.payment_id == payment_id))).scalar_one()
        payment.status = "cancelled"
        cheque.cheque_status = "bounced"
        cheque.bounce_date = date.today()
        log_action(self.db, current_user, "cheque.cancel", f"Cheque #{cheque.cheque_number} cancelled", "payment", payment.id)
        await self.db.commit()
        return (await self._build_responses([payment]))[0]

    async def list_cheques(
        self,
        pagination: PaginationParams,
        cheque_filter: str,
        search: str | None,
        current_user: CurrentUser,
    ) -> ChequeListResponse:
        """`cheque_filter`: all | received | pdc | deposited | cleared | bounced."""
        today = date.today()
        conds = [Payment.status.notin_(["awaiting_approval", "rejected"])]
        if not _can_approve(current_user) and not current_user.has_permission("payments.manage_cheque_status"):
            conds.append(or_(Customer.assigned_salesman_id == current_user.id, Payment.received_by == current_user.id))
        if search:
            like = f"%{search.strip().lower()}%"
            conds.append(
                or_(
                    func.lower(Customer.name).like(like),
                    func.lower(ChequeDetail.cheque_number).like(like),
                    func.lower(ChequeDetail.bank_name).like(like),
                )
            )

        def joined(stmt):
            return stmt.select_from(Payment).join(ChequeDetail, ChequeDetail.payment_id == Payment.id).join(
                Customer, Customer.id == Payment.customer_id
            )

        # Summary over the unfiltered (but scoped / searched) set.
        sums = {"received": (0, ZERO), "deposited": (0, ZERO), "cleared": (0, ZERO), "bounced": (0, ZERO)}
        summary_rows = await self.db.execute(
            joined(select(ChequeDetail.cheque_status, func.count(), func.coalesce(func.sum(Payment.amount), 0)))
            .where(*conds)
            .group_by(ChequeDetail.cheque_status)
        )
        for st, n, total in summary_rows.all():
            sums[st] = (n, Decimal(total))

        extra = []
        if cheque_filter == "pdc":
            extra = [ChequeDetail.cheque_status == "received", ChequeDetail.cheque_date > today]
        elif cheque_filter in {"received", "deposited", "cleared", "bounced"}:
            extra = [ChequeDetail.cheque_status == cheque_filter]
        filtered = joined(select(Payment)).where(*conds, *extra)
        total = (await self.db.execute(select(func.count()).select_from(filtered.subquery()))).scalar_one()
        rows = (
            await self.db.execute(
                filtered.order_by(Payment.payment_date.desc(), Payment.created_at.desc())
                .offset(pagination.offset)
                .limit(pagination.page_size)
            )
        ).scalars().all()
        items = await self._build_responses(list(rows))
        return ChequeListResponse(
            items=items,
            total=total,
            page=pagination.page,
            page_size=pagination.page_size,
            total_pages=max(1, -(-total // pagination.page_size)),
            summary=ChequeSummary(
                received_count=sums["received"][0], received_amount=money_str(sums["received"][1]),
                deposited_count=sums["deposited"][0], deposited_amount=money_str(sums["deposited"][1]),
                cleared_count=sums["cleared"][0], cleared_amount=money_str(sums["cleared"][1]),
                bounced_count=sums["bounced"][0], bounced_amount=money_str(sums["bounced"][1]),
            ),
        )

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------
    async def _get_or_404(self, payment_id: uuid.UUID) -> Payment:
        payment = await self.payments.get_by_id(payment_id)
        if payment is None:
            raise NotFoundError("Payment not found")
        return payment

    async def _allocations(self, payment_id: uuid.UUID) -> list[PaymentAllocation]:
        result = await self.db.execute(select(PaymentAllocation).where(PaymentAllocation.payment_id == payment_id))
        return list(result.scalars().all())

    async def list_payments(
        self,
        pagination: PaginationParams,
        customer_id: uuid.UUID | None,
        sale_id: uuid.UUID | None,
        payment_method: str | None,
        status: str | None,
        current_user: CurrentUser | None = None,
    ):
        # Salesmen only see collections for their own customers (or ones they
        # recorded); managers / admins see everything.
        scope_user_id = None
        if current_user is not None and not _can_approve(current_user):
            scope_user_id = current_user.id
        items, total = await self.payments.list_payments(
            pagination, customer_id, sale_id, payment_method, status, scope_user_id
        )
        return await self._build_responses(list(items)), total

    async def pending_approval_count(self) -> int:
        result = await self.db.execute(select(func.count()).where(Payment.status == "awaiting_approval"))
        return result.scalar_one()

    async def _build_responses(self, payments: list[Payment]) -> list[PaymentResponse]:
        if not payments:
            return []
        ids = [p.id for p in payments]
        customers = {
            c.id: c
            for c in (
                await self.db.execute(select(Customer).where(Customer.id.in_({p.customer_id for p in payments})))
            ).scalars().all()
        }
        user_ids = {p.received_by for p in payments if p.received_by} | {p.approved_by for p in payments if p.approved_by}
        users = {}
        if user_ids:
            users = {u.id: u.full_name for u in (await self.db.execute(select(User).where(User.id.in_(user_ids)))).scalars().all()}
        cheques = {
            c.payment_id: c
            for c in (await self.db.execute(select(ChequeDetail).where(ChequeDetail.payment_id.in_(ids)))).scalars().all()
        }
        account_ids = {c.deposit_account_id for c in cheques.values() if c.deposit_account_id}
        accounts = {}
        if account_ids:
            accounts = {
                a.id: a.name
                for a in (await self.db.execute(select(BankAccount).where(BankAccount.id.in_(account_ids)))).scalars().all()
            }
        bills_rows = (
            await self.db.execute(
                select(PaymentAllocation.payment_id, PaymentAllocation.sale_id, PaymentAllocation.amount, Invoice.invoice_number)
                .outerjoin(Invoice, Invoice.sale_id == PaymentAllocation.sale_id)
                .where(PaymentAllocation.payment_id.in_(ids))
            )
        ).all()
        bills: dict[uuid.UUID, list[PaymentBillResponse]] = {}
        for pid, sid, amt, inv in bills_rows:
            bills.setdefault(pid, []).append(PaymentBillResponse(sale_id=sid, invoice_number=inv, amount=money_str(amt)))

        today = date.today()
        out = []
        for p in payments:
            cheque_resp = None
            cheque = cheques.get(p.id)
            if cheque is not None:
                cheque_resp = ChequeDetailResponse(
                    cheque_number=cheque.cheque_number,
                    cheque_date=cheque.cheque_date,
                    bank_name=cheque.bank_name,
                    cleared_date=cheque.cleared_date,
                    cheque_status=cheque.cheque_status,
                    deposit_date=cheque.deposit_date,
                    deposit_account_id=cheque.deposit_account_id,
                    deposit_account_name=accounts.get(cheque.deposit_account_id),
                    bounce_date=cheque.bounce_date,
                    bounce_note=cheque.bounce_note,
                    bounce_fee=money_str(cheque.bounce_fee),
                    is_post_dated=cheque.cheque_status == "received" and cheque.cheque_date > today,
                )
            customer = customers.get(p.customer_id)
            out.append(
                PaymentResponse(
                    id=p.id,
                    customer_id=p.customer_id,
                    customer_name=customer.name if customer else "",
                    sale_id=p.sale_id,
                    amount=money_str(p.amount),
                    payment_method=p.payment_method,
                    payment_date=p.payment_date,
                    status=p.status,
                    notes=p.notes,
                    cheque_detail=cheque_resp,
                    received_by=p.received_by,
                    received_by_name=users.get(p.received_by),
                    approved_by_name=users.get(p.approved_by),
                    approval_note=p.approval_note,
                    bills=bills.get(p.id, []),
                    created_at=p.created_at,
                )
            )
        return out
