"""
Bank & cash book.

There is no second set of books: every ledger line is DERIVED from records the
app already keeps —
  * `transactions` (cash / UPI / bank money in & out — payments, expenses),
  * cheque lifecycle (a cheque is a bank line from the day it is deposited),
  * supplier payments,
  * `bank_entries` (contra transfers, bank charges, interest) — the only data
    this module owns, plus tick-marks used for statement reconciliation.
"""
import csv
import io
import re
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import log_action
from app.core.exceptions import BusinessRuleError, NotFoundError, ValidationError
from app.core.security import CurrentUser
from app.models.bank import BankAccount, BankEntry, BankReconciliation, CashCount
from app.models.customer import Customer
from app.models.expense import Expense, ExpenseCategory
from app.models.payment import ChequeDetail, Payment
from app.models.supplier import Supplier, SupplierPayment
from app.models.transaction import Transaction
from app.models.user import User
from app.schemas.bank import (
    BankAccountResponse,
    CashCountRequest,
    CashCountResponse,
    LedgerLine,
    LedgerResponse,
    RecordLineRequest,
    StatementLine,
    StatementResult,
)
from app.schemas.common import money_str

ZERO = Decimal("0")
DENOMS = [500, 200, 100, 50, 20, 10, 5, 2, 1]


class _Line:
    __slots__ = ("key", "date", "label", "sub", "inn", "out", "ref", "entry_id", "kind")

    def __init__(self, key, d, label, sub, inn=ZERO, out=ZERO, ref="", entry_id=None, kind=None):
        self.key, self.date, self.label, self.sub = key, d, label, sub
        self.inn, self.out, self.ref, self.entry_id, self.kind = inn, out, ref, entry_id, kind


class BankService:
    def __init__(self, db: AsyncSession):
        self.db = db

    # ------------------------------------------------------------------
    # accounts
    # ------------------------------------------------------------------
    async def accounts(self) -> list[BankAccount]:
        rows = await self.db.execute(select(BankAccount).order_by(BankAccount.kind.desc(), BankAccount.created_at))
        accounts = list(rows.scalars().all())
        if not any(a.kind == "cash" for a in accounts):  # seeded by migration 012; self-heal if missing
            cash = BankAccount(name="Cash in hand", kind="cash")
            self.db.add(cash)
            await self.db.flush()
            accounts.insert(0, cash)
        return accounts

    async def _get(self, account_id: uuid.UUID) -> BankAccount:
        acct = (await self.db.execute(select(BankAccount).where(BankAccount.id == account_id))).scalar_one_or_none()
        if acct is None:
            raise NotFoundError("Account not found")
        return acct

    async def _default_bank(self) -> BankAccount | None:
        return next((a for a in await self.accounts() if a.kind == "bank" and a.is_active), None)

    async def list_accounts(self) -> list[BankAccountResponse]:
        out = []
        for a in await self.accounts():
            lines = await self._lines(a)
            out.append(self._acct_response(a, a.opening_balance + sum((l.inn for l in lines), ZERO) - sum((l.out for l in lines), ZERO)))
        return out

    @staticmethod
    def _acct_response(a: BankAccount, book: Decimal) -> BankAccountResponse:
        return BankAccountResponse(
            id=a.id, name=a.name, kind=a.kind, opening_balance=money_str(a.opening_balance), book_balance=money_str(book),
            statement_balance=money_str(a.statement_balance) if a.statement_balance is not None else None,
            statement_date=a.statement_date, is_active=a.is_active,
        )

    async def create_account(self, name: str, opening: Decimal, actor: CurrentUser) -> BankAccountResponse:
        acct = BankAccount(name=name.strip(), kind="bank", opening_balance=opening)
        self.db.add(acct)
        log_action(self.db, actor, "bank.account", f"Bank account added: {acct.name}", "bank_account")
        await self.db.commit()
        return self._acct_response(acct, opening)

    async def update_account(self, account_id: uuid.UUID, payload, actor: CurrentUser) -> BankAccountResponse:
        acct = await self._get(account_id)
        if payload.name is not None:
            acct.name = payload.name.strip()
        if payload.opening_balance is not None:
            acct.opening_balance = payload.opening_balance
        if payload.is_active is not None:
            if acct.kind == "cash" and not payload.is_active:
                raise BusinessRuleError("The cash account can't be switched off.")
            acct.is_active = payload.is_active
        log_action(self.db, actor, "bank.account", f"Account updated: {acct.name}", "bank_account", acct.id)
        await self.db.commit()
        lines = await self._lines(acct)
        return self._acct_response(acct, acct.opening_balance + sum((l.inn for l in lines), ZERO) - sum((l.out for l in lines), ZERO))

    # ------------------------------------------------------------------
    # ledger derivation
    # ------------------------------------------------------------------
    async def _lines(self, acct: BankAccount) -> list[_Line]:
        is_cash = acct.kind == "cash"
        default_bank = await self._default_bank()
        is_default = default_bank is not None and default_bank.id == acct.id
        lines: list[_Line] = []

        cheque_payment_ids = set(
            (await self.db.execute(select(Payment.id).where(Payment.payment_method == "cheque"))).scalars().all()
        )
        # 1) transactions (cash / UPI / bank), cheque ones excluded (handled below)
        wanted = ("cash",) if is_cash else ("upi", "bank")
        if is_cash or is_default:
            tx_rows = (
                await self.db.execute(
                    select(Transaction, Customer.name, ExpenseCategory.name)
                    .outerjoin(Payment, Payment.id == Transaction.related_payment_id)
                    .outerjoin(Customer, Customer.id == Payment.customer_id)
                    .outerjoin(Expense, Expense.id == Transaction.related_expense_id)
                    .outerjoin(ExpenseCategory, ExpenseCategory.id == Expense.category_id)
                    .where(Transaction.transaction_type.in_(wanted))
                )
            ).all()
            for t, cust, cat in tx_rows:
                if t.related_payment_id in cheque_payment_ids:
                    continue
                label = cust or cat or (t.reference_note or "Entry")
                sub = ("Receipt" if t.direction == "in" and cust else "Expense" if cat else "Transaction") + f" · {t.transaction_type}"
                if t.reference_note:
                    sub += f" · {t.reference_note}"
                lines.append(
                    _Line(f"t{t.id}", t.transaction_date, label, sub,
                          inn=t.amount if t.direction == "in" else ZERO, out=t.amount if t.direction == "out" else ZERO,
                          ref=t.reference_note or "")
                )
        # 2) cheques: a bank line from deposit; a bounce after deposit is a debit
        if not is_cash:
            ch_rows = (
                await self.db.execute(
                    select(Payment, ChequeDetail, Customer.name)
                    .join(ChequeDetail, ChequeDetail.payment_id == Payment.id)
                    .join(Customer, Customer.id == Payment.customer_id)
                )
            ).all()
            for p, c, cust in ch_rows:
                if c.deposit_date is None:
                    continue
                target = c.deposit_account_id or (default_bank.id if default_bank else None)
                if target != acct.id:
                    continue
                lines.append(
                    _Line(f"p{p.id}", c.deposit_date, cust, f"Cheque deposited · #{c.cheque_number} · {c.bank_name}", inn=p.amount, ref=c.cheque_number)
                )
                if c.cheque_status == "bounced" and c.bounce_date:
                    lines.append(
                        _Line(f"pb{p.id}", c.bounce_date, cust, f"Cheque bounced · #{c.cheque_number}", out=p.amount, ref=c.cheque_number)
                    )
        # 3) supplier payments
        if is_cash or is_default:
            sp_rows = (
                await self.db.execute(
                    select(SupplierPayment, Supplier.name).join(Supplier, Supplier.id == SupplierPayment.supplier_id)
                )
            ).all()
            for sp, sname in sp_rows:
                if (sp.mode == "cash") != is_cash:
                    continue
                lines.append(_Line(f"s{sp.id}", sp.payment_date, sname, f"Supplier payment · {sp.mode}" + (f" · {sp.reference}" if sp.reference else ""), out=sp.amount, ref=sp.reference or ""))
        # 4) bank entries
        for e in (await self.db.execute(select(BankEntry))).scalars().all():
            other_to = e.to_account_id == acct.id
            other_from = e.from_account_id == acct.id
            if not (other_to or other_from):
                continue
            names = {a.id: a.name for a in await self.accounts()}
            label = {
                "contra": f"Contra · {'from ' + names.get(e.from_account_id, '?') if other_to else 'to ' + names.get(e.to_account_id, '?')}",
                "charge": "Bank charges",
                "interest": "Interest received",
            }[e.kind]
            sub = " · ".join(x for x in (e.reference, e.note) if x)
            lines.append(
                _Line(f"e{e.id}", e.entry_date, label, sub or e.kind, inn=e.amount if other_to else ZERO,
                      out=e.amount if other_from else ZERO, ref=e.reference or "", entry_id=e.id, kind=e.kind)
            )
        lines.sort(key=lambda l: (l.date, l.key))
        return lines

    async def ledger(self, account_id: uuid.UUID) -> LedgerResponse:
        acct = await self._get(account_id)
        lines = await self._lines(acct)
        marks = set(
            (await self.db.execute(select(BankReconciliation.entry_key).where(BankReconciliation.account_id == acct.id))).scalars().all()
        )
        run = acct.opening_balance
        out_lines = []
        for l in lines:
            run += l.inn - l.out
            out_lines.append(
                LedgerLine(
                    key=l.key, entry_date=l.date, label=l.label, sub=l.sub, money_in=money_str(l.inn), money_out=money_str(l.out),
                    balance=money_str(run), reconciled=l.key in marks, entry_id=l.entry_id, kind=l.kind,
                )
            )
        book = run
        un_in = sum((l.inn for l in lines if l.key not in marks), ZERO)
        un_out = sum((l.out for l in lines if l.key not in marks), ZERO)
        expected = book - un_in + un_out
        diff = (acct.statement_balance - expected) if acct.statement_balance is not None and acct.kind == "bank" else None
        return LedgerResponse(
            account=self._acct_response(acct, book),
            lines=out_lines[::-1],  # newest first
            total_in=money_str(sum((l.inn for l in lines), ZERO)),
            total_out=money_str(sum((l.out for l in lines), ZERO)),
            unreconciled_in=money_str(un_in),
            unreconciled_out=money_str(un_out),
            expected_statement_balance=money_str(expected),
            difference=money_str(diff) if diff is not None else None,
        )

    # ------------------------------------------------------------------
    # entries (contra / charge / interest)
    # ------------------------------------------------------------------
    async def create_entry(self, payload, actor: CurrentUser) -> None:
        for aid in (payload.from_account_id, payload.to_account_id):
            if aid is not None:
                await self._get(aid)
        entry = BankEntry(
            kind=payload.kind,
            entry_date=payload.entry_date or date.today(),
            from_account_id=payload.from_account_id if payload.kind in {"contra", "charge"} else None,
            to_account_id=payload.to_account_id if payload.kind in {"contra", "interest"} else None,
            amount=payload.amount,
            reference=payload.reference,
            note=payload.note,
            created_by=actor.id,
        )
        self.db.add(entry)
        log_action(self.db, actor, f"bank.{payload.kind}", f"{payload.kind.title()} entry: Rs {money_str(payload.amount)}", "bank_entry")
        await self.db.commit()

    async def delete_entry(self, entry_id: uuid.UUID, actor: CurrentUser) -> None:
        entry = (await self.db.execute(select(BankEntry).where(BankEntry.id == entry_id))).scalar_one_or_none()
        if entry is None:
            raise NotFoundError("Entry not found")
        log_action(self.db, actor, "bank.delete", f"{entry.kind.title()} entry removed: Rs {money_str(entry.amount)}", "bank_entry", entry.id)
        for acct_id in (entry.from_account_id, entry.to_account_id):
            if acct_id:
                marks = await self.db.execute(
                    select(BankReconciliation).where(BankReconciliation.account_id == acct_id, BankReconciliation.entry_key == f"e{entry.id}")
                )
                for m in marks.scalars().all():
                    await self.db.delete(m)
        await self.db.delete(entry)
        await self.db.commit()

    # ------------------------------------------------------------------
    # reconciliation
    # ------------------------------------------------------------------
    async def reconcile(self, account_id: uuid.UUID, payload, actor: CurrentUser) -> LedgerResponse:
        acct = await self._get(account_id)
        valid = {l.key for l in await self._lines(acct)}
        existing = {
            m.entry_key: m
            for m in (await self.db.execute(select(BankReconciliation).where(BankReconciliation.account_id == acct.id))).scalars().all()
        }
        for key in payload.cleared_keys:
            if key in valid and key not in existing:
                self.db.add(BankReconciliation(account_id=acct.id, entry_key=key, marked_by=actor.id))
        for key in payload.uncleared_keys:
            if key in existing:
                await self.db.delete(existing[key])
        if payload.statement_balance is not None:
            acct.statement_balance = payload.statement_balance
            acct.statement_date = payload.statement_date or date.today()
        await self.db.commit()
        return await self.ledger(account_id)

    # ------------------------------------------------------------------
    # statement upload + auto match
    # ------------------------------------------------------------------
    async def parse_and_match_statement(self, account_id: uuid.UUID, filename: str, data: bytes) -> StatementResult:
        acct = await self._get(account_id)
        if acct.kind != "bank":
            raise BusinessRuleError("Statements can only be matched against a bank account.")
        lines, closing = parse_statement(filename, data)
        if not lines:
            raise ValidationError("Could not find statement lines. Expected columns like Date, Description, Debit, Credit.")
        marks = set(
            (await self.db.execute(select(BankReconciliation.entry_key).where(BankReconciliation.account_id == acct.id))).scalars().all()
        )
        entries = [l for l in await self._lines(acct) if l.key not in marks]
        used: set[str] = set()
        for ln in lines:
            ln["keys"] = []
        for pass_no in (0, 1):  # pass 0: reference + amount, pass 1: amount near the date
            for ln in lines:
                if ln["keys"]:
                    continue
                amount = ln["credit"] if ln["credit"] > 0 else ln["debit"]
                inward = ln["credit"] > 0
                best = None
                for e in entries:
                    if e.key in used:
                        continue
                    ea = e.inn if inward else e.out
                    if ea != amount or ea <= 0:
                        continue
                    gap = abs((e.date - ln["date"]).days) if ln["date"] else 0
                    ref_hit = _ref_hit(ln, e)
                    if pass_no == 0 and not ref_hit:
                        continue
                    if pass_no == 1 and gap > 10:
                        continue
                    score = gap - (100 if ref_hit else 0)
                    if best is None or score < best[0]:
                        best = (score, e)
                if best:
                    ln["keys"] = [best[1].key]
                    used.add(best[1].key)
        result_lines = [
            StatementLine(
                index=i, line_date=ln["date"], description=ln["desc"], reference=ln["ref"],
                debit=money_str(ln["debit"]), credit=money_str(ln["credit"]), matched_keys=ln["keys"],
            )
            for i, ln in enumerate(lines)
        ]
        book_only = [
            LedgerLine(key=e.key, entry_date=e.date, label=e.label, sub=e.sub, money_in=money_str(e.inn), money_out=money_str(e.out),
                       balance="0.00", reconciled=False, entry_id=e.entry_id, kind=e.kind)
            for e in entries if e.key not in used
        ]
        return StatementResult(
            closing_balance=money_str(closing) if closing is not None else None,
            lines=result_lines,
            matched=sum(1 for l in result_lines if l.matched_keys),
            unmatched_lines=[l for l in result_lines if not l.matched_keys],
            book_only=book_only,
        )

    async def record_line(self, account_id: uuid.UUID, payload: RecordLineRequest, actor: CurrentUser) -> LedgerResponse:
        """Books a statement line that is missing from the app."""
        acct = await self._get(account_id)
        when = payload.line_date or date.today()
        if payload.kind in {"charge", "interest"}:
            self.db.add(
                BankEntry(
                    kind=payload.kind, entry_date=when,
                    from_account_id=acct.id if payload.kind == "charge" else None,
                    to_account_id=acct.id if payload.kind == "interest" else None,
                    amount=payload.amount, reference=payload.reference, note=payload.note, created_by=actor.id,
                )
            )
        elif payload.kind == "expense":
            if payload.category_id is None:
                raise ValidationError("Choose an expense category.", field="category_id")
            exp = Expense(category_id=payload.category_id, amount=payload.amount, expense_date=when, description=payload.note or payload.reference, status="active", created_by=actor.id)
            self.db.add(exp)
            await self.db.flush()
            self.db.add(Transaction(transaction_type="bank", direction="out", amount=payload.amount, transaction_date=when, related_expense_id=exp.id, reference_note=payload.reference, created_by=actor.id))
        else:  # receipt
            if payload.customer_id is None:
                raise ValidationError("Choose the customer this receipt is from.", field="customer_id")
            from app.schemas.payment import PaymentCreateRequest
            from app.services.payment_service import PaymentService

            await PaymentService(self.db).create_payment(
                PaymentCreateRequest(customer_id=payload.customer_id, amount=payload.amount, payment_method="bank_transfer", payment_date=when, notes=payload.reference or payload.note, auto_allocate=True),
                actor,
            )
        log_action(self.db, actor, f"bank.{payload.kind}", f"Statement line booked as {payload.kind}: Rs {money_str(payload.amount)}", "bank_account", acct.id)
        await self.db.commit()
        return await self.ledger(account_id)

    # ------------------------------------------------------------------
    # cash count
    # ------------------------------------------------------------------
    async def cash_book_balance(self) -> Decimal:
        cash = next(a for a in await self.accounts() if a.kind == "cash")
        lines = await self._lines(cash)
        return cash.opening_balance + sum((l.inn for l in lines), ZERO) - sum((l.out for l in lines), ZERO)

    async def count_cash(self, payload: CashCountRequest, actor: CurrentUser) -> CashCountResponse:
        total = Decimal(sum(int(k) * v for k, v in payload.denominations.items()))
        book = await self.cash_book_balance()
        row = CashCount(
            count_date=payload.count_date or date.today(), denominations=payload.denominations, total=total,
            book_balance=book, difference=total - book, note=payload.note, counted_by=actor.id,
        )
        self.db.add(row)
        await self.db.flush()
        log_action(self.db, actor, "cash.count", f"Cash counted: Rs {money_str(total)} (books Rs {money_str(book)})", "cash_count", row.id)
        await self.db.commit()
        return await self._count_response(row, actor.full_name)

    async def _count_response(self, c: CashCount, name: str | None) -> CashCountResponse:
        return CashCountResponse(
            id=c.id, count_date=c.count_date, denominations=c.denominations or {}, total=money_str(c.total),
            book_balance=money_str(c.book_balance) if c.book_balance is not None else None,
            difference=money_str(c.difference) if c.difference is not None else None,
            note=c.note, counted_by_name=name, created_at=c.created_at,
        )

    async def recent_counts(self, limit: int = 10) -> list[CashCountResponse]:
        rows = (
            await self.db.execute(
                select(CashCount, User.full_name).outerjoin(User, User.id == CashCount.counted_by)
                .order_by(CashCount.created_at.desc()).limit(limit)
            )
        ).all()
        return [await self._count_response(c, n) for c, n in rows]


# ----------------------------------------------------------------------
# statement parsing (xlsx / csv with a header row we recognise)
# ----------------------------------------------------------------------
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _num(v) -> Decimal:
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v))
    t = re.sub(r"[^0-9.\-]", "", str(v or ""))
    try:
        return Decimal(t) if t not in ("", "-", ".") else ZERO
    except InvalidOperation:
        return ZERO


def _date(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    t = str(v or "").strip()
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d-%m-%y", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(t[:10], fmt).date()
        except ValueError:
            pass
    m = re.match(r"^(\d{1,2})[\s\-/]([A-Za-z]{3})[a-z]*[\s\-/,]*(\d{2,4})", t)
    if m and m.group(2).lower() in _MONTHS:
        y = int(m.group(3))
        return date(y + 2000 if y < 100 else y, _MONTHS[m.group(2).lower()], int(m.group(1)))
    return None


def parse_statement(filename: str, data: bytes) -> tuple[list[dict], Decimal | None]:
    if filename.lower().endswith(".csv"):
        grid = list(csv.reader(io.StringIO(data.decode("utf-8-sig", errors="replace"))))
    else:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        grid = [list(r) for r in wb.active.iter_rows(values_only=True)]
    for hi, row in enumerate(grid[:60]):
        low = [str(c or "").strip().lower() for c in row]

        def at(rx):
            return next((i for i, c in enumerate(low) if re.search(rx, c)), -1)

        c_date, c_desc = at(r"^(txn |value |transaction )?date"), at(r"narration|description|particulars|details|remarks")
        c_dr, c_cr = at(r"withdraw|debit|\bdr\b"), at(r"deposit|credit|\bcr\b")
        c_ref, c_bal = at(r"ref|chq|cheque|utr"), at(r"balance")
        if c_date >= 0 and c_dr >= 0 and c_cr >= 0:
            lines, closing = [], None
            for r in grid[hi + 1:]:
                if not r or c_date >= len(r):
                    continue
                d = _date(r[c_date])
                dr, cr = _num(r[c_dr]) if c_dr < len(r) else ZERO, _num(r[c_cr]) if c_cr < len(r) else ZERO
                if c_bal >= 0 and c_bal < len(r) and str(r[c_bal] or "").strip():
                    closing = _num(r[c_bal])
                if d is None or (dr <= 0 and cr <= 0):
                    continue
                lines.append({
                    "date": d, "desc": str(r[c_desc] or "") if 0 <= c_desc < len(r) else "",
                    "ref": str(r[c_ref] or "") if 0 <= c_ref < len(r) else "", "debit": dr, "credit": cr,
                })
            return lines, closing
    return [], None


def _ref_hit(line: dict, entry: _Line) -> bool:
    ref = re.sub(r"\D", "", entry.ref or "")
    if len(ref) < 4:
        return False
    blob = re.sub(r"\D", "", f"{line['ref']} {line['desc']}")
    return ref in blob
