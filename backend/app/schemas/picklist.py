import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.common import money_str


class PicklistItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    row_no: int
    invoice_number: str
    customer_code: str | None
    customer_name: str
    salesman_label: str | None
    amount_payable: str
    customer_id: uuid.UUID | None
    sale_id: uuid.UUID | None
    status: str  # pending | cash | online | credit | cheque
    cheque_amount: str
    credit_salesman_id: uuid.UUID | None = None
    credit_salesman_name: str | None = None
    collected_at: datetime | None
    # Reference-feature fields (migration 012)
    is_held: bool = False
    is_carried: bool = False
    invoice_amount: str = "0.00"
    credit_note: str = "0.00"
    sales_route: str | None = None
    delivered_at: datetime | None = None
    delivered_lat: float | None = None
    delivered_lng: float | None = None

    @classmethod
    def from_model(cls, item) -> "PicklistItemResponse":
        return cls(
            id=item.id,
            row_no=item.row_no,
            invoice_number=item.invoice_number,
            customer_code=item.customer_code,
            customer_name=item.customer_name,
            salesman_label=item.salesman_label,
            amount_payable=money_str(item.amount_payable),
            customer_id=item.customer_id,
            sale_id=item.sale_id,
            status=item.status,
            cheque_amount=money_str(item.cheque_amount),
            credit_salesman_id=item.credit_salesman_id,
            credit_salesman_name=item.credit_salesman.full_name if item.credit_salesman else None,
            collected_at=item.collected_at,
            is_held=bool(getattr(item, "is_held", False)),
            is_carried=bool(getattr(item, "is_carried", False)),
            invoice_amount=money_str(getattr(item, "invoice_amount", None)),
            credit_note=money_str(getattr(item, "credit_note", None)),
            sales_route=getattr(item, "sales_route", None),
            delivered_at=getattr(item, "delivered_at", None),
            delivered_lat=getattr(item, "delivered_lat", None),
            delivered_lng=getattr(item, "delivered_lng", None),
        )


class PicklistSummaryCounts(BaseModel):
    total: int
    pending: int
    cash: int
    online: int
    credit: int
    cheque: int = 0
    held: int = 0


class PicklistResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    picklist_no: str
    delivery_agent_id: uuid.UUID
    delivery_agent_name: str
    psr_route: str | None
    total_amount: str
    # Totals saved on this picklist's rows, per collection mode — the values a
    # Settlement Sheet with this Pick Sheet No. starts its Cash / Online /
    # Credit Bills / Cheque from (cheque = sum of the cheque amounts entered).
    cash_total: str
    online_total: str
    credit_total: str
    cheque_total: str
    created_at: datetime
    counts: PicklistSummaryCounts
    stage: str = "dispatched"
    delivery_date: date | None = None
    warehouse: str | None = None
    carried_from_id: uuid.UUID | None = None
    carried_to_id: uuid.UUID | None = None
    settlement: "PicklistSettlementResponse | None" = None


class PicklistSettlementResponse(BaseModel):
    expected_cash: str
    expected_online: str
    expected_cheque: str
    handed_cash: str
    handed_online: str
    handed_cheque: str
    upi_reference: str | None
    stock_shortage: str
    shortage_total: str
    assigned_to_agent: bool
    denominations: dict | None
    note: str | None
    settled_by_name: str | None = None
    settled_at: datetime


PicklistResponse.model_rebuild()


class PicklistDetailResponse(PicklistResponse):
    items: list[PicklistItemResponse]


class PicklistListResponse(BaseModel):
    items: list[PicklistResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


PICKLIST_CONFIRM_STATUSES = {"cash", "online", "credit", "cheque"}


class PicklistItemConfirmRequest(BaseModel):
    status: str  # cash | online | credit | cheque
    # Required (and only allowed) when status is "cheque".
    cheque_amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    # Required (and only allowed) when status is "credit": the Salesman who
    # will handle this Credit/Udhaar customer.
    salesman_id: uuid.UUID | None = None
    # Optional GPS stamp of where the delivery happened (phone app).
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    accuracy: int | None = Field(default=None, ge=0)

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: str) -> str:
        if v not in PICKLIST_CONFIRM_STATUSES:
            raise ValueError(f"status must be one of: {', '.join(sorted(PICKLIST_CONFIRM_STATUSES))}")
        return v

    @model_validator(mode="after")
    def validate_cheque_amount(self) -> "PicklistItemConfirmRequest":
        if self.status == "cheque" and self.cheque_amount is None:
            raise ValueError("cheque_amount is required when status is 'cheque'")
        if self.status != "cheque" and self.cheque_amount is not None:
            raise ValueError("cheque_amount is only allowed when status is 'cheque'")
        if self.status == "credit" and self.salesman_id is None:
            raise ValueError("salesman_id is required when status is 'credit'")
        if self.status != "credit" and self.salesman_id is not None:
            raise ValueError("salesman_id is only allowed when status is 'credit'")
        return self


class PicklistSettleRequest(BaseModel):
    """Handover reconciliation entered by the manager when settling."""

    handed_cash: Decimal | None = Field(default=None, ge=0)
    handed_online: Decimal | None = Field(default=None, ge=0)
    handed_cheque: Decimal | None = Field(default=None, ge=0)
    upi_reference: str | None = Field(default=None, max_length=100)
    stock_shortage: Decimal = Field(default=Decimal("0"), ge=0)
    assign_to_agent: bool = True
    denominations: dict[str, int] | None = None
    note: str | None = Field(default=None, max_length=300)


class PicklistSubmitRequest(BaseModel):
    denominations: dict[str, int] | None = None


class PicklistHoldRequest(BaseModel):
    hold: bool = True


class PicklistScanRequest(BaseModel):
    code: str = Field(min_length=1, max_length=200)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    accuracy: int | None = Field(default=None, ge=0)


class PicklistScanResponse(BaseModel):
    already_delivered: bool
    item: PicklistItemResponse


class AgentLedgerEntryResponse(BaseModel):
    id: uuid.UUID
    kind: str
    amount: str
    entry_date: date
    note: str | None
    picklist_no: str | None
    created_by_name: str | None


class AgentAccountResponse(BaseModel):
    agent_id: uuid.UUID
    agent_name: str
    phone: str | None
    shortage_total: str
    recovery_total: str
    balance_due: str  # >0: agent owes the office, <0: office owes the agent
    picklists: int
    items_total: int
    items_delivered: int
    entries: list[AgentLedgerEntryResponse] = []


class AgentRecoveryRequest(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    entry_date: date | None = None
    note: str | None = Field(default=None, max_length=300)


class AgentLocationRequest(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    accuracy: int | None = Field(default=None, ge=0)


class AgentLocationResponse(BaseModel):
    agent_id: uuid.UUID
    agent_name: str
    lat: float | None
    lng: float | None
    accuracy: int | None
    updated_at: datetime | None
    is_live: bool  # updated within the last 30 minutes
