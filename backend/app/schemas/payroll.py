import uuid
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field

MONTH = "^\\d{4}-(0[1-9]|1[0-2])$"
MODE = "^(cash|upi|bank)$"


class EmployeeRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=30)
    job_title: str | None = Field(default=None, max_length=80)
    monthly_salary: Decimal = Field(default=Decimal("0"), ge=0, max_digits=12, decimal_places=2)
    pay_mode: str = Field(default="cash", pattern=MODE)
    by_attendance: bool = False
    weekly_off: int = Field(default=0, ge=-1, le=6)
    commission_pct: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    agent_user_id: uuid.UUID | None = None  # delivery agent whose delivered value earns commission
    start_month: str | None = Field(default=None, pattern=MONTH)
    is_active: bool = True


class EmployeeResponse(BaseModel):
    id: uuid.UUID
    name: str
    phone: str | None
    job_title: str | None
    monthly_salary: str
    pay_mode: str
    by_attendance: bool
    weekly_off: int
    commission_pct: str
    agent_user_id: uuid.UUID | None
    agent_name: str | None
    start_month: str | None
    is_active: bool
    advance_balance: str


class AttendanceMarkRequest(BaseModel):
    employee_id: uuid.UUID
    month: str = Field(pattern=MONTH)
    day: int = Field(ge=1, le=31)
    status: str = Field(pattern="^(P|H|A|L|)$")  # '' clears the mark


class AttendanceBulkRequest(BaseModel):
    day: date
    status: str = Field(default="P", pattern="^(P|H|A|L)$")
    only_unmarked: bool = True


class SalaryRow(BaseModel):
    employee_id: uuid.UUID
    name: str
    job_title: str | None
    month: str
    days_in_month: int
    present: int
    half: int
    absent: int
    leave: int
    weekly_off: int
    unmarked: int
    future: int
    paid_days: float
    monthly_salary: str
    basic: str
    commission_base: str
    commission: str
    advance_deduction: str
    net: str
    paid: bool
    payrun_id: uuid.UUID | None
    days: dict[str, str]


class PayRunRequest(BaseModel):
    employee_id: uuid.UUID
    month: str = Field(pattern=MONTH)
    pay_mode: str | None = Field(default=None, pattern=MODE)


class PayRunResponse(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    employee_name: str
    month: str
    basic: str
    commission: str
    advance_deducted: str
    net_paid: str
    pay_mode: str


class AdvanceRequest(BaseModel):
    employee_id: uuid.UUID
    advance_date: date | None = None
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    per_month: Decimal = Field(default=Decimal("0"), ge=0, max_digits=12, decimal_places=2)
    note: str | None = Field(default=None, max_length=300)
    pay_mode: str = Field(default="cash", pattern=MODE)


class AdvanceResponse(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    employee_name: str
    advance_date: date
    amount: str
    per_month: str
    left: str
    note: str | None


class RecurringRequest(BaseModel):
    category_id: uuid.UUID
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    day_of_month: int = Field(default=1, ge=1, le=28)
    start_month: str | None = Field(default=None, pattern=MONTH)
    pay_mode: str = Field(default="cash", pattern=MODE)
    note: str | None = Field(default=None, max_length=200)
    is_active: bool = True


class RecurringResponse(BaseModel):
    id: uuid.UUID
    category_id: uuid.UUID
    category_name: str
    amount: str
    day_of_month: int
    start_month: str | None
    pay_mode: str
    note: str | None
    skipped_months: list[str]
    is_active: bool


class DueItem(BaseModel):
    key: str
    kind: str  # salary | recurring
    title: str
    month: str
    date: date
    amount: str
    after_advance: str | None = None


class PostDueResponse(BaseModel):
    posted: int
    total: str
