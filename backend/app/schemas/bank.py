import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field, model_validator


class BankAccountResponse(BaseModel):
    id: uuid.UUID
    name: str
    kind: str  # cash | bank
    opening_balance: str
    book_balance: str
    statement_balance: str | None
    statement_date: date | None
    is_active: bool


class BankAccountCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    opening_balance: Decimal = Field(default=Decimal("0"), max_digits=12, decimal_places=2)


class BankAccountUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    opening_balance: Decimal | None = Field(default=None, max_digits=12, decimal_places=2)
    is_active: bool | None = None


class LedgerLine(BaseModel):
    key: str
    entry_date: date
    label: str
    sub: str
    money_in: str
    money_out: str
    balance: str
    reconciled: bool
    entry_id: uuid.UUID | None = None  # set for editable bank entries (contra / charge / interest)
    kind: str | None = None


class LedgerResponse(BaseModel):
    account: BankAccountResponse
    lines: list[LedgerLine]
    total_in: str
    total_out: str
    # Reconciliation (bank accounts): book balance minus deposits not on the
    # statement yet plus payments not on it yet = what the statement should show.
    unreconciled_in: str
    unreconciled_out: str
    expected_statement_balance: str
    difference: str | None


class BankEntryCreateRequest(BaseModel):
    kind: str = Field(pattern="^(contra|charge|interest)$")
    entry_date: date | None = None
    from_account_id: uuid.UUID | None = None
    to_account_id: uuid.UUID | None = None
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    reference: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _accounts(self) -> "BankEntryCreateRequest":
        if self.kind == "contra":
            if not self.from_account_id or not self.to_account_id:
                raise ValueError("A contra entry needs both a 'from' and a 'to' account")
            if self.from_account_id == self.to_account_id:
                raise ValueError("'From' and 'to' must be different accounts")
        elif self.kind == "charge" and not self.from_account_id:
            raise ValueError("Bank charges need the account that was charged")
        elif self.kind == "interest" and not self.to_account_id:
            raise ValueError("Interest needs the account it was received in")
        return self


class ReconcileRequest(BaseModel):
    cleared_keys: list[str] = Field(default_factory=list)
    uncleared_keys: list[str] = Field(default_factory=list)
    statement_balance: Decimal | None = None
    statement_date: date | None = None


class StatementLine(BaseModel):
    index: int
    line_date: date | None
    description: str
    reference: str
    debit: str   # money out of the bank
    credit: str  # money into the bank
    matched_keys: list[str] = []


class StatementResult(BaseModel):
    closing_balance: str | None
    lines: list[StatementLine]
    matched: int
    unmatched_lines: list[StatementLine]
    book_only: list[LedgerLine]  # in your books, not on the statement


class RecordLineRequest(BaseModel):
    kind: str = Field(pattern="^(charge|interest|expense|receipt)$")
    line_date: date | None = None
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    reference: str | None = None
    note: str | None = None
    customer_id: uuid.UUID | None = None   # receipt
    category_id: uuid.UUID | None = None   # expense


class CashCountRequest(BaseModel):
    count_date: date | None = None
    denominations: dict[str, int] = Field(default_factory=dict)
    note: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _valid(self) -> "CashCountRequest":
        allowed = {"500", "200", "100", "50", "20", "10", "5", "2", "1"}
        for k, v in self.denominations.items():
            if k not in allowed:
                raise ValueError(f"Unknown denomination {k}")
            if v < 0:
                raise ValueError("Counts cannot be negative")
        return self


class CashCountResponse(BaseModel):
    id: uuid.UUID
    count_date: date
    denominations: dict
    total: str
    book_balance: str | None
    difference: str | None
    note: str | None
    counted_by_name: str | None
    created_at: datetime
