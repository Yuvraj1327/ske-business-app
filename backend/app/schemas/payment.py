import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator



class PaymentBillRequest(BaseModel):
    """Part of a payment applied to one specific invoice (pay-against-bills)."""

    sale_id: uuid.UUID
    amount: Decimal = Field(gt=0)


class PaymentCreateRequest(BaseModel):
    customer_id: uuid.UUID
    sale_id: uuid.UUID | None = None
    amount: Decimal = Field(gt=0)
    payment_method: str  # cash | upi | bank_transfer | cheque
    payment_date: date | None = None
    notes: str | None = None

    # cheque-only fields
    cheque_number: str | None = None
    cheque_date: date | None = None
    bank_name: str | None = None
    # Pay-against-bills: explicit split across invoices, or let the server
    # apply the money to the oldest open invoices first.
    bills: list[PaymentBillRequest] = Field(default_factory=list)
    auto_allocate: bool = False

    @model_validator(mode="after")
    def validate_method_specific_fields(self) -> "PaymentCreateRequest":
        valid_methods = {"cash", "upi", "bank_transfer", "cheque"}
        if self.payment_method not in valid_methods:
            raise ValueError(f"payment_method must be one of {sorted(valid_methods)}")

        if self.payment_method == "cheque":
            missing = [
                name
                for name, val in (
                    ("cheque_number", self.cheque_number),
                    ("cheque_date", self.cheque_date),
                    ("bank_name", self.bank_name),
                )
                if not val
            ]
            if missing:
                raise ValueError(f"Cheque payments require: {', '.join(missing)}")
        if self.bills:
            if self.sale_id is not None:
                raise ValueError("Use either sale_id or bills, not both")
            if sum((b.amount for b in self.bills), Decimal("0")) > self.amount:
                raise ValueError("Bills add up to more than the payment amount")
            if len({b.sale_id for b in self.bills}) != len(self.bills):
                raise ValueError("Each bill can appear only once")
        return self


class ChequeStatusUpdateRequest(BaseModel):
    status: str  # cleared | cancelled


class ChequeDepositRequest(BaseModel):
    account_id: uuid.UUID | None = None
    deposit_date: date | None = None


class ChequeClearRequest(BaseModel):
    cleared_date: date | None = None


class ChequeBounceRequest(BaseModel):
    bounce_date: date | None = None
    note: str | None = Field(default=None, max_length=300)
    fee: Decimal = Field(default=Decimal("0"), ge=0)


class PaymentRejectRequest(BaseModel):
    note: str | None = Field(default=None, max_length=300)


class ChequeDetailResponse(BaseModel):
    cheque_number: str
    cheque_date: date
    bank_name: str
    cleared_date: date | None
    cheque_status: str = "received"
    deposit_date: date | None = None
    deposit_account_id: uuid.UUID | None = None
    deposit_account_name: str | None = None
    bounce_date: date | None = None
    bounce_note: str | None = None
    bounce_fee: str = "0.00"
    is_post_dated: bool = False


class PaymentBillResponse(BaseModel):
    sale_id: uuid.UUID
    invoice_number: str | None
    amount: str


class PaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    customer_id: uuid.UUID
    customer_name: str
    sale_id: uuid.UUID | None
    amount: str
    payment_method: str
    payment_date: date
    status: str
    notes: str | None
    cheque_detail: ChequeDetailResponse | None
    received_by: uuid.UUID | None = None
    received_by_name: str | None = None
    approved_by_name: str | None = None
    approval_note: str | None = None
    bills: list[PaymentBillResponse] = Field(default_factory=list)
    created_at: datetime


class PaymentListResponse(BaseModel):
    items: list[PaymentResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class ChequeSummary(BaseModel):
    received_count: int
    received_amount: str
    deposited_count: int
    deposited_amount: str
    cleared_count: int
    cleared_amount: str
    bounced_count: int
    bounced_amount: str


class ChequeListResponse(BaseModel):
    items: list[PaymentResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
    summary: ChequeSummary
