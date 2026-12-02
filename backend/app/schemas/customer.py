import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import money_str


class CustomerCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    phone: str | None = Field(default=None, max_length=20)
    email: str | None = Field(default=None, max_length=200)
    address: str | None = None
    gst_number: str | None = Field(default=None, max_length=30)
    # Settlement Sheet's "Customer Code" — reuses the existing
    # customers.external_code column (see database/migrations/
    # 003_add_picklist_workflow.sql) rather than a new field, so a code
    # assigned here also matches an existing picklist import for the same
    # customer, and vice versa.
    external_code: str | None = Field(default=None, max_length=50)
    assigned_salesman_id: uuid.UUID | None = None
    route: str | None = Field(default=None, max_length=100)
    category: str | None = Field(default=None, max_length=100)
    credit_limit: Decimal | None = Field(default=None, ge=0)
    is_credit: bool | None = None
    opening_balance: Decimal | None = Field(default=None, ge=0)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name cannot be blank")
        return v


class CustomerUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    phone: str | None = Field(default=None, max_length=20)
    email: str | None = Field(default=None, max_length=200)
    address: str | None = None
    gst_number: str | None = Field(default=None, max_length=30)
    external_code: str | None = Field(default=None, max_length=50)
    assigned_salesman_id: uuid.UUID | None = None
    is_active: bool | None = None
    route: str | None = Field(default=None, max_length=100)
    category: str | None = Field(default=None, max_length=100)
    credit_limit: Decimal | None = Field(default=None, ge=0)
    is_credit: bool | None = None
    opening_balance: Decimal | None = Field(default=None, ge=0)


class CustomerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    phone: str | None
    email: str | None
    address: str | None
    gst_number: str | None
    external_code: str | None = None
    assigned_salesman_id: uuid.UUID | None
    assigned_salesman_name: str | None = None
    route: str | None = None
    category: str | None = None
    credit_limit: str = "0.00"
    is_credit: bool = True
    opening_balance: str = "0.00"
    outstanding: str | None = None
    over_credit_limit: bool = False
    is_active: bool
    created_at: datetime

    @classmethod
    def from_model(cls, customer) -> "CustomerResponse":
        return cls(
            id=customer.id,
            name=customer.name,
            phone=customer.phone,
            email=customer.email,
            address=customer.address,
            gst_number=customer.gst_number,
            external_code=customer.external_code,
            assigned_salesman_id=customer.assigned_salesman_id,
            assigned_salesman_name=None,
            route=customer.route,
            category=customer.category,
            credit_limit=money_str(customer.credit_limit),
            is_credit=customer.is_credit,
            opening_balance=money_str(customer.opening_balance),
            is_active=customer.is_active,
            created_at=customer.created_at,
        )


class CustomerListResponse(BaseModel):
    items: list[CustomerResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class CustomerOutstandingResponse(BaseModel):
    customer_id: uuid.UUID
    total_sales: str
    total_paid: str
    total_returned: str
    outstanding: str


class LedgerEntry(BaseModel):
    entry_date: datetime
    entry_type: str  # 'opening' | 'sale' | 'payment' | 'return'
    reference_id: uuid.UUID
    reference_label: str
    debit: str   # increases outstanding (sales)
    credit: str  # decreases outstanding (payments, returns)


class CustomerLedgerResponse(BaseModel):
    customer_id: uuid.UUID
    entries: list[LedgerEntry]
    outstanding: str
