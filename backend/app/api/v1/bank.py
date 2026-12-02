"""Bank & cash book, contra entries, reconciliation, cash count."""
import uuid

from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import require_permission
from app.core.security import CurrentUser
from app.db.session import get_db
from app.schemas.bank import (
    BankAccountCreateRequest,
    BankAccountResponse,
    BankAccountUpdateRequest,
    BankEntryCreateRequest,
    CashCountRequest,
    CashCountResponse,
    LedgerResponse,
    ReconcileRequest,
    RecordLineRequest,
    StatementResult,
)
from app.services.bank_service import BankService

router = APIRouter(prefix="/bank", tags=["bank"])
_perm = require_permission("bank.manage")


@router.get("/accounts", response_model=list[BankAccountResponse])
async def list_accounts(db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_perm)):
    return await BankService(db).list_accounts()


@router.post("/accounts", response_model=BankAccountResponse, status_code=201)
async def create_account(payload: BankAccountCreateRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await BankService(db).create_account(payload.name, payload.opening_balance, user)


@router.patch("/accounts/{account_id}", response_model=BankAccountResponse)
async def update_account(account_id: uuid.UUID, payload: BankAccountUpdateRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await BankService(db).update_account(account_id, payload, user)


@router.get("/accounts/{account_id}/ledger", response_model=LedgerResponse)
async def account_ledger(account_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_perm)):
    return await BankService(db).ledger(account_id)


@router.post("/accounts/{account_id}/reconcile", response_model=LedgerResponse)
async def reconcile(account_id: uuid.UUID, payload: ReconcileRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await BankService(db).reconcile(account_id, payload, user)


@router.post("/accounts/{account_id}/statement", response_model=StatementResult)
async def upload_statement(
    account_id: uuid.UUID, file: UploadFile = File(...), db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_perm)
):
    """Parses an uploaded bank statement (.xlsx / .csv) and proposes matches
    against your unreconciled ledger lines. Nothing is saved until you apply
    the matches with `/reconcile`."""
    return await BankService(db).parse_and_match_statement(account_id, file.filename or "statement.xlsx", await file.read())


@router.post("/accounts/{account_id}/record-line", response_model=LedgerResponse)
async def record_statement_line(account_id: uuid.UUID, payload: RecordLineRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await BankService(db).record_line(account_id, payload, user)


@router.post("/entries", status_code=201)
async def create_entry(payload: BankEntryCreateRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)) -> dict:
    await BankService(db).create_entry(payload, user)
    return {"ok": True}


@router.delete("/entries/{entry_id}", status_code=204)
async def delete_entry(entry_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)) -> None:
    await BankService(db).delete_entry(entry_id, user)


@router.get("/cash-counts", response_model=list[CashCountResponse])
async def list_cash_counts(db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_perm)):
    return await BankService(db).recent_counts()


@router.post("/cash-counts", response_model=CashCountResponse, status_code=201)
async def create_cash_count(payload: CashCountRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await BankService(db).count_cash(payload, user)
