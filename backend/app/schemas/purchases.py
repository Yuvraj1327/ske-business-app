import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field

MODE_PATTERN = "^(cash|upi|bank|cheque)$"


class SupplierRequest(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    phone: str | None = Field(default=None, max_length=30)
    opening_balance: Decimal = Field(default=Decimal("0"), ge=0, max_digits=12, decimal_places=2)
    is_active: bool = True


class SupplierResponse(BaseModel):
    id: uuid.UUID
    name: str
    phone: str | None
    opening_balance: str
    bought: str
    paid: str
    balance: str       # what we still owe them
    bills: int
    is_active: bool


class PurchaseRequest(BaseModel):
    supplier_id: uuid.UUID
    purchase_date: date | None = None
    bill_number: str | None = Field(default=None, max_length=60)
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    note: str | None = Field(default=None, max_length=300)
    paid_now: Decimal = Field(default=Decimal("0"), ge=0, max_digits=12, decimal_places=2)
    mode: str = Field(default="cash", pattern=MODE_PATTERN)


class SupplierPaymentRequest(BaseModel):
    supplier_id: uuid.UUID
    payment_date: date | None = None
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    mode: str = Field(default="bank", pattern=MODE_PATTERN)
    reference: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=300)


class LedgerEntryResponse(BaseModel):
    kind: str  # opening | bill | payment
    entry_id: uuid.UUID | None
    entry_date: date | None
    title: str
    note: str | None
    amount: str          # signed: bills increase what we owe (+), payments decrease (-)
    balance: str


class SupplierDetailResponse(SupplierResponse):
    entries: list[LedgerEntryResponse]


class PurchaseSummaryResponse(BaseModel):
    purchases_this_month: str
    paid_this_month: str
    total_due: str
    suppliers: list[SupplierResponse]
    recent: list[LedgerEntryResponse]
