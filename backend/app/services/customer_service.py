import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import log_action
from app.core.exceptions import ConflictError, NotFoundError, PermissionDeniedError, ValidationError
from app.core.security import CurrentUser
from app.models.customer import Customer
from app.models.payment import Payment, PaymentAllocation
from app.models.sale import Sale
from app.models.sales_return import SalesReturn
from app.repositories.customer_repo import CustomerRepository
from app.services.balance import outstanding_map
from app.schemas.common import money_str
from app.schemas.customer import (
    CustomerCreateRequest,
    CustomerLedgerResponse,
    CustomerOutstandingResponse,
    CustomerResponse,
    CustomerUpdateRequest,
    LedgerEntry,
)
from app.utils.pagination import PaginationParams


class CustomerService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.customers = CustomerRepository(db)

    def _scope_salesman_id(self, current_user: CurrentUser) -> uuid.UUID | None:
        """
        Row-level scoping: a user with only `customers.view_assigned` (not
        `customers.view_all`) may only see customers assigned to them. Admins
        and anyone with `customers.view_all` see everyone. This is enforced
        here in the service layer, not just hidden in the UI.
        """
        if current_user.is_admin or current_user.has_permission("customers.view_all"):
            return None  # no restriction
        if current_user.has_permission("customers.view_assigned"):
            return current_user.id
        raise PermissionDeniedError("You do not have permission to view customers.")

    async def list_customers(
        self,
        current_user: CurrentUser,
        pagination: PaginationParams,
        search: str | None,
        is_active: bool | None,
        outstanding_only: bool = False,
        credit_only: bool = False,
    ):
        scoped_salesman_id = self._scope_salesman_id(current_user)
        only_ids = None
        if outstanding_only:
            balances = await outstanding_map(self.db)
            only_ids = [cid for cid, v in balances.items() if v > 0]
        items, total = await self.customers.list_customers(
            pagination, search, scoped_salesman_id, is_active, credit_only, only_ids
        )
        return await self._with_balances(items), total

    async def _with_balances(self, customers: list[Customer]) -> list[CustomerResponse]:
        """Responses carrying each customer's outstanding and whether it is
        over their credit limit (one grouped query set for the whole page)."""
        balances = await outstanding_map(self.db, [c.id for c in customers])
        out = []
        for c in customers:
            resp = CustomerResponse.from_model(c)
            owed = balances.get(c.id, Decimal("0"))
            resp.outstanding = money_str(owed)
            resp.over_credit_limit = bool(c.credit_limit and c.credit_limit > 0 and owed > c.credit_limit)
            out.append(resp)
        return out

    async def get_customer(self, customer_id: uuid.UUID, current_user: CurrentUser) -> CustomerResponse:
        customer = await self._get_scoped(customer_id, current_user)
        return (await self._with_balances([customer]))[0]

    async def lookup_by_external_code(self, external_code: str, current_user: CurrentUser) -> CustomerResponse:
        """Settlement Sheet's "Customer Code search + autofill". Raises
        NotFoundError (404) when no customer has this code, which the
        Flutter side treats as the trigger to offer "create a new
        customer" — same lookup-or-create shape as
        picklist_service.find_or_create_customer, just surfaced as an API
        the Admin drives interactively instead of an unattended import."""
        # Uses the same visibility scoping as get_customer — a Salesman-only
        # user (no settlements involvement) still can't fish for customers
        # outside their assignment via this endpoint.
        self._scope_salesman_id(current_user)
        customer = await self.customers.get_by_external_code(external_code)
        if customer is None:
            raise NotFoundError(f"No customer found with code '{external_code}'.")
        return CustomerResponse.from_model(customer)

    async def search_by_code(self, code: str, current_user: CurrentUser) -> list[CustomerResponse]:
        """Settlement Sheet's "Customer Code" search, relaxed version of
        lookup_by_external_code — matches on just the last few digits
        (e.g. the last 6) instead of requiring the full code, since a
        Delivery Agent reading codes off paper may only have the tail end
        handy. A plain suffix match also matches a full code, so this one
        endpoint covers both. Same permission check as lookup_by_external_code
        (not filtered further by assignment, for the same reason noted
        there)."""
        self._scope_salesman_id(current_user)
        code = code.strip()
        if len(code) < 3:
            raise ValidationError("Enter at least 3 characters to search by code.", field="code")
        customers = await self.customers.search_by_code_suffix(code)
        return [CustomerResponse.from_model(c) for c in customers]

    async def _get_scoped(self, customer_id: uuid.UUID, current_user: CurrentUser) -> Customer:
        customer = await self.customers.get_by_id(customer_id)
        if customer is None:
            raise NotFoundError("Customer not found")
        scoped_salesman_id = self._scope_salesman_id(current_user)
        if scoped_salesman_id is not None and customer.assigned_salesman_id != scoped_salesman_id:
            raise NotFoundError("Customer not found")
        return customer

    async def _ensure_external_code_available(
        self, external_code: str | None, exclude_customer_id: uuid.UUID | None = None
    ) -> None:
        if not external_code:
            return
        existing = await self.customers.get_by_external_code(external_code)
        if existing is not None and existing.id != exclude_customer_id:
            raise ConflictError(f"Customer code '{external_code}' is already used by another customer.")

    async def create_customer(self, payload: CustomerCreateRequest, current_user: CurrentUser) -> CustomerResponse:
        await self._ensure_external_code_available(payload.external_code)

        customer = Customer(
            name=payload.name,
            phone=payload.phone,
            email=payload.email,
            address=payload.address,
            gst_number=payload.gst_number,
            external_code=payload.external_code,
            assigned_salesman_id=payload.assigned_salesman_id,
            route=payload.route,
            category=payload.category,
            credit_limit=payload.credit_limit or Decimal("0"),
            is_credit=True if payload.is_credit is None else payload.is_credit,
            opening_balance=payload.opening_balance or Decimal("0"),
            created_by=current_user.id,
            is_active=True,
        )
        customer = await self.customers.create(customer)
        log_action(self.db, current_user, "customer.create", f"Customer added: {customer.name}", "customer", customer.id)
        await self.db.commit()
        return CustomerResponse.from_model(customer)

    async def update_customer(
        self, customer_id: uuid.UUID, payload: CustomerUpdateRequest, current_user: CurrentUser
    ) -> CustomerResponse:
        customer = await self._get_scoped(customer_id, current_user)

        if payload.name is not None:
            customer.name = payload.name.strip()
        if payload.phone is not None:
            customer.phone = payload.phone
        if payload.email is not None:
            customer.email = payload.email
        if payload.address is not None:
            customer.address = payload.address
        if payload.gst_number is not None:
            customer.gst_number = payload.gst_number
        if payload.external_code is not None:
            await self._ensure_external_code_available(payload.external_code, exclude_customer_id=customer.id)
            customer.external_code = payload.external_code
        if payload.assigned_salesman_id is not None:
            customer.assigned_salesman_id = payload.assigned_salesman_id
        if payload.is_active is not None:
            customer.is_active = payload.is_active

        customer = await self.customers.save(customer)
        await self.db.commit()
        return CustomerResponse.from_model(customer)

    async def get_outstanding(self, customer_id: uuid.UUID, current_user: CurrentUser) -> CustomerOutstandingResponse:
        await self._get_scoped(customer_id, current_user)

        sales_result = await self.db.execute(
            select(Sale.total_amount, Sale.paid_amount).where(Sale.customer_id == customer_id, Sale.status == "active")
        )
        rows = sales_result.all()
        total_sales = sum((r[0] for r in rows), Decimal("0"))
        total_paid_via_sales = sum((r[1] for r in rows), Decimal("0"))

        # Completed returns on active sales. A return has ALREADY lowered its
        # sale's total_amount (see SalesReturnService.create_return), so it is
        # added back here for the gross figure and is NOT deducted again from
        # outstanding.
        returns_result = await self.db.execute(
            select(SalesReturn.total_return_amount)
            .join(Sale, Sale.id == SalesReturn.sale_id)
            .where(
                SalesReturn.customer_id == customer_id,
                SalesReturn.status == "completed",
                Sale.status == "active",
            )
        )
        total_returned = sum((r[0] for r in returns_result.all()), Decimal("0"))

        # On-account cleared payments not tied to any sale reduce the
        # customer's aggregate outstanding but not any specific invoice. A
        # payment split across bills (payment_allocations) is already counted
        # in each sale's paid_amount, so only its UNALLOCATED remainder is
        # on-account.
        unallocated_result = await self.db.execute(
            select(Payment.amount).where(
                Payment.customer_id == customer_id, Payment.sale_id.is_(None), Payment.status == "cleared"
            )
        )
        allocated_result = await self.db.execute(
            select(func.coalesce(func.sum(PaymentAllocation.amount), 0))
            .join(Payment, Payment.id == PaymentAllocation.payment_id)
            .where(Payment.customer_id == customer_id, Payment.status == "cleared")
        )
        total_allocated = Decimal(allocated_result.scalar_one())
        total_unallocated_payments = sum((r[0] for r in unallocated_result.all()), Decimal("0")) - total_allocated
        opening_result = await self.db.execute(select(Customer.opening_balance).where(Customer.id == customer_id))
        opening = Decimal(opening_result.scalar_one() or 0)

        # total_sales is already net of returns (see above).
        outstanding = opening + total_sales - total_paid_via_sales - total_unallocated_payments
        if outstanding < 0:
            outstanding = Decimal("0")
        return CustomerOutstandingResponse(
            customer_id=customer_id,
            total_sales=money_str(total_sales + total_returned + opening),
            total_paid=money_str(total_paid_via_sales + total_unallocated_payments),
            total_returned=money_str(total_returned),
            outstanding=money_str(outstanding),
        )

    async def get_ledger(self, customer_id: uuid.UUID, current_user: CurrentUser) -> CustomerLedgerResponse:
        await self._get_scoped(customer_id, current_user)

        entries: list[LedgerEntry] = []

        opening_row = await self.db.execute(
            select(Customer.opening_balance, Customer.created_at).where(Customer.id == customer_id)
        )
        opening_balance, opening_at = opening_row.one()
        if opening_balance and opening_balance > 0:
            entries.append(
                LedgerEntry(
                    entry_date=opening_at,
                    entry_type="opening",
                    reference_id=customer_id,
                    reference_label="Opening balance",
                    debit=money_str(opening_balance),
                    credit=money_str(Decimal("0")),
                )
            )

        sales_result = await self.db.execute(
            select(Sale).where(Sale.customer_id == customer_id, Sale.status == "active").order_by(Sale.sale_date)
        )
        sales = list(sales_result.scalars().all())
        # sale.total_amount is net of returns; the ledger lists the return as
        # its own credit, so the sale's debit must be the original amount or
        # the return would be deducted twice.
        returned_by_sale: dict[uuid.UUID, Decimal] = {}
        if sales:
            returned_result = await self.db.execute(
                select(SalesReturn.sale_id, func.coalesce(func.sum(SalesReturn.total_return_amount), 0))
                .where(SalesReturn.sale_id.in_([x.id for x in sales]), SalesReturn.status == "completed")
                .group_by(SalesReturn.sale_id)
            )
            returned_by_sale = {sid: Decimal(amt) for sid, amt in returned_result.all()}
        for sale in sales:
            entries.append(
                LedgerEntry(
                    entry_date=sale.created_at,
                    entry_type="sale",
                    reference_id=sale.id,
                    reference_label=f"Sale on {sale.sale_date.isoformat()}",
                    debit=money_str(sale.total_amount + returned_by_sale.get(sale.id, Decimal("0"))),
                    credit=money_str(Decimal("0")),
                )
            )

        payments_result = await self.db.execute(
            select(Payment)
            .where(Payment.customer_id == customer_id, Payment.status == "cleared")
            .order_by(Payment.payment_date)
        )
        for payment in payments_result.scalars().all():
            entries.append(
                LedgerEntry(
                    entry_date=payment.created_at,
                    entry_type="payment",
                    reference_id=payment.id,
                    reference_label=f"{payment.payment_method.replace('_', ' ').title()} payment",
                    debit=money_str(Decimal("0")),
                    credit=money_str(payment.amount),
                )
            )

        returns_result = await self.db.execute(
            select(SalesReturn)
            .join(Sale, Sale.id == SalesReturn.sale_id)
            .where(
                SalesReturn.customer_id == customer_id,
                SalesReturn.status == "completed",
                Sale.status == "active",
            )
            .order_by(SalesReturn.return_date)
        )
        for ret in returns_result.scalars().all():
            entries.append(
                LedgerEntry(
                    entry_date=ret.created_at,
                    entry_type="return",
                    reference_id=ret.id,
                    reference_label=f"Return on {ret.return_date.isoformat()}",
                    debit=money_str(Decimal("0")),
                    credit=money_str(ret.total_return_amount),
                )
            )

        entries.sort(key=lambda e: e.entry_date)

        outstanding_response = await self.get_outstanding(customer_id, current_user)

        return CustomerLedgerResponse(
            customer_id=customer_id, entries=entries, outstanding=outstanding_response.outstanding
        )

    async def sales_by_month(self, customer_id: uuid.UUID, current_user: CurrentUser, months: int = 6) -> list[dict]:
        """Bills and net sales to this outlet for each of the last `months` months."""
        await self._get_scoped(customer_id, current_user)
        today = date.today()
        out = []
        for back in range(months):
            y, m = today.year, today.month - back
            while m <= 0:
                m += 12
                y -= 1
            start = date(y, m, 1)
            end = date(y + (m == 12), (m % 12) + 1, 1)
            row = (
                await self.db.execute(
                    select(func.count(Sale.id), func.coalesce(func.sum(Sale.total_amount), 0)).where(
                        Sale.customer_id == customer_id, Sale.status == "active", Sale.sale_date >= start, Sale.sale_date < end
                    )
                )
            ).one()
            out.append({"month": start.strftime("%Y-%m"), "label": start.strftime("%b %Y"), "bills": row[0], "total": money_str(row[1])})
        return out
