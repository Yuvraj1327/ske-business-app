"""
Staff, attendance-based salary, advances, recurring monthly expenses.

Everything that costs money lands in the existing Expenses (category
'Salaries' for pay) plus a matching cash / UPI / bank transaction, exactly
like a hand-entered expense — so reports, the dashboard and the cash book pick
it up with no special cases. Auto-posted rows carry `expenses.auto_key`, a
unique key, which makes posting idempotent (never double-pays a month).
"""
import calendar
import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import log_action
from app.core.exceptions import BusinessRuleError, NotFoundError, ValidationError
from app.core.security import CurrentUser
from app.models.expense import Expense, ExpenseCategory
from app.models.picklist import Picklist, PicklistItem
from app.models.staff import AdvanceRecovery, Attendance, Employee, PayRun, RecurringExpense, StaffAdvance
from app.models.transaction import Transaction
from app.models.user import User
from app.schemas.common import money_str
from app.schemas.payroll import (
    AdvanceRequest,
    AdvanceResponse,
    AttendanceBulkRequest,
    AttendanceMarkRequest,
    DueItem,
    EmployeeRequest,
    EmployeeResponse,
    PayRunRequest,
    PayRunResponse,
    PostDueResponse,
    RecurringRequest,
    RecurringResponse,
    SalaryRow,
)

ZERO = Decimal("0")
Q = Decimal("0.01")


def ym_now() -> str:
    return date.today().strftime("%Y-%m")


def month_label(ym: str) -> str:
    return date(int(ym[:4]), int(ym[5:7]), 1).strftime("%b %Y")


def next_month(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7]) + 1
    return f"{y + 1}-01" if m > 12 else f"{y}-{m:02d}"


class PayrollService:
    def __init__(self, db: AsyncSession):
        self.db = db

    # ------------------------------------------------------------------
    # employees
    # ------------------------------------------------------------------
    async def _emp(self, employee_id: uuid.UUID) -> Employee:
        e = (await self.db.execute(select(Employee).where(Employee.id == employee_id))).scalar_one_or_none()
        if e is None:
            raise NotFoundError("Employee not found")
        return e

    async def _advance_left(self, advance: StaffAdvance) -> Decimal:
        rec = (await self.db.execute(select(func.coalesce(func.sum(AdvanceRecovery.amount), 0)).where(AdvanceRecovery.advance_id == advance.id))).scalar_one()
        return advance.amount - Decimal(rec)

    async def _emp_advance_balance(self, employee_id: uuid.UUID) -> Decimal:
        total = ZERO
        for a in (await self.db.execute(select(StaffAdvance).where(StaffAdvance.employee_id == employee_id))).scalars().all():
            total += await self._advance_left(a)
        return total

    async def _emp_resp(self, e: Employee) -> EmployeeResponse:
        agent_name = None
        if e.agent_user_id:
            agent_name = (await self.db.execute(select(User.full_name).where(User.id == e.agent_user_id))).scalar_one_or_none()
        return EmployeeResponse(
            id=e.id, name=e.name, phone=e.phone, job_title=e.job_title, monthly_salary=money_str(e.monthly_salary),
            pay_mode=e.pay_mode, by_attendance=e.by_attendance, weekly_off=e.weekly_off, commission_pct=str(e.commission_pct),
            agent_user_id=e.agent_user_id, agent_name=agent_name, start_month=e.start_month, is_active=e.is_active,
            advance_balance=money_str(await self._emp_advance_balance(e.id)),
        )

    async def list_employees(self, include_inactive: bool = False) -> list[EmployeeResponse]:
        stmt = select(Employee).order_by(Employee.name)
        if not include_inactive:
            stmt = stmt.where(Employee.is_active.is_(True))
        return [await self._emp_resp(e) for e in (await self.db.execute(stmt)).scalars().all()]

    async def save_employee(self, payload: EmployeeRequest, actor: CurrentUser, employee_id: uuid.UUID | None = None) -> EmployeeResponse:
        e = await self._emp(employee_id) if employee_id else Employee(name=payload.name)
        for field, value in payload.model_dump().items():
            setattr(e, field, value.strip() if field == "name" else value)
        if employee_id is None:
            e.start_month = payload.start_month or ym_now()
            self.db.add(e)
        await self.db.flush()
        log_action(self.db, actor, "employee.save", f"Staff {'updated' if employee_id else 'added'}: {e.name}", "employee", e.id)
        await self.db.commit()
        return await self._emp_resp(e)

    async def delete_employee(self, employee_id: uuid.UUID, actor: CurrentUser) -> None:
        e = await self._emp(employee_id)
        has_runs = (await self.db.execute(select(func.count()).select_from(PayRun).where(PayRun.employee_id == e.id))).scalar_one()
        if has_runs:
            raise BusinessRuleError("This person has salary history. Mark them inactive instead of deleting.")
        log_action(self.db, actor, "employee.delete", f"Staff removed: {e.name}", "employee", e.id)
        await self.db.delete(e)
        await self.db.commit()

    # ------------------------------------------------------------------
    # attendance + salary
    # ------------------------------------------------------------------
    async def _att(self, employee_id: uuid.UUID, month: str) -> Attendance | None:
        return (await self.db.execute(select(Attendance).where(Attendance.employee_id == employee_id, Attendance.month == month))).scalar_one_or_none()

    async def mark_day(self, payload: AttendanceMarkRequest, actor: CurrentUser) -> SalaryRow:
        e = await self._emp(payload.employee_id)
        y, m = int(payload.month[:4]), int(payload.month[5:7])
        if payload.day > calendar.monthrange(y, m)[1]:
            raise ValidationError("That day is not in the month.", field="day")
        rec = await self._att(e.id, payload.month)
        if rec is None:
            rec = Attendance(employee_id=e.id, month=payload.month, days={})
            self.db.add(rec)
        days = dict(rec.days or {})
        key = f"{payload.day:02d}"
        if payload.status:
            days[key] = payload.status
        else:
            days.pop(key, None)
        rec.days = days  # reassign so the JSON column change is detected
        await self.db.commit()
        return await self.salary_row(e, payload.month)

    async def mark_all(self, payload: AttendanceBulkRequest, actor: CurrentUser) -> list[SalaryRow]:
        ym, key = payload.day.strftime("%Y-%m"), f"{payload.day.day:02d}"
        for e in (await self.db.execute(select(Employee).where(Employee.is_active.is_(True), Employee.by_attendance.is_(True)))).scalars().all():
            rec = await self._att(e.id, ym)
            if rec is None:
                rec = Attendance(employee_id=e.id, month=ym, days={})
                self.db.add(rec)
            days = dict(rec.days or {})
            if payload.only_unmarked and key in days:
                continue
            days[key] = payload.status
            rec.days = days
        log_action(self.db, actor, "attendance.bulk", f"Attendance marked for {payload.day.isoformat()}: {payload.status}", "attendance")
        await self.db.commit()
        return await self.salary_rows(ym)

    async def _commission_base(self, agent_user_id: uuid.UUID | None, month: str) -> Decimal:
        """Value of deliveries the agent completed in the month (confirmed items)."""
        if agent_user_id is None:
            return ZERO
        start = date(int(month[:4]), int(month[5:7]), 1)
        end = date(start.year + (start.month == 12), (start.month % 12) + 1, 1)
        total = (
            await self.db.execute(
                select(func.coalesce(func.sum(PicklistItem.amount_payable), 0))
                .join(Picklist, Picklist.id == PicklistItem.picklist_id)
                .where(Picklist.delivery_agent_id == agent_user_id, PicklistItem.status != "pending",
                       PicklistItem.collected_at >= start, PicklistItem.collected_at < end)
            )
        ).scalar_one()
        return Decimal(total)

    async def salary_row(self, e: Employee, month: str) -> SalaryRow:
        y, m = int(month[:4]), int(month[5:7])
        n = calendar.monthrange(y, m)[1]
        rec = await self._att(e.id, month)
        days = dict(rec.days) if rec and rec.days else {}
        today = date.today()
        c = {"P": 0, "H": 0, "A": 0, "L": 0, "W": 0, "un": 0, "fut": 0}
        for d in range(1, n + 1):
            iso_day = date(y, m, d)
            st = days.get(f"{d:02d}")
            if iso_day > today:
                c["fut"] += 1
            elif st:
                c[st] += 1
            elif e.weekly_off != -1 and ((iso_day.weekday() + 1) % 7) == e.weekly_off:  # python Mon=0 -> JS-style Sun=0
                c["W"] += 1
            else:
                c["un"] += 1
        paid_days = Decimal(c["P"]) + Decimal(c["H"]) * Decimal("0.5") + c["L"] + c["W"]
        basic = (e.monthly_salary / n * paid_days).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        base = await self._commission_base(e.agent_user_id, month)
        commission = (base * e.commission_pct / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        run = (await self.db.execute(select(PayRun).where(PayRun.employee_id == e.id, PayRun.month == month))).scalar_one_or_none()
        adv = ZERO
        for a in (await self.db.execute(select(StaffAdvance).where(StaffAdvance.employee_id == e.id, StaffAdvance.advance_date <= date(y, m, n)))).scalars().all():
            left = await self._advance_left(a)
            adv += min(left, a.per_month if a.per_month > 0 else left)
        adv = min(adv, basic + commission)
        return SalaryRow(
            employee_id=e.id, name=e.name, job_title=e.job_title, month=month, days_in_month=n,
            present=c["P"], half=c["H"], absent=c["A"], leave=c["L"], weekly_off=c["W"], unmarked=c["un"], future=c["fut"],
            paid_days=float(paid_days), monthly_salary=money_str(e.monthly_salary), basic=money_str(basic),
            commission_base=money_str(base), commission=money_str(commission),
            advance_deduction=money_str(run.advance_deducted if run else adv),
            net=money_str(run.net_paid if run else basic + commission - adv),
            paid=run is not None, payrun_id=run.id if run else None, days=days,
        )

    async def salary_rows(self, month: str) -> list[SalaryRow]:
        emps = (
            await self.db.execute(
                select(Employee).where(Employee.is_active.is_(True), Employee.by_attendance.is_(True)).order_by(Employee.name)
            )
        ).scalars().all()
        return [await self.salary_row(e, month) for e in emps if (e.start_month or month) <= month]

    # ------------------------------------------------------------------
    # expense posting helper (expense + ledger transaction)
    # ------------------------------------------------------------------
    async def _category(self, name: str) -> ExpenseCategory:
        cat = (await self.db.execute(select(ExpenseCategory).where(func.lower(ExpenseCategory.name) == name.lower()))).scalar_one_or_none()
        if cat is None:
            cat = ExpenseCategory(name=name, is_active=True)
            self.db.add(cat)
            await self.db.flush()
        return cat

    async def _post_expense(self, auto_key: str, category_id: uuid.UUID, amount: Decimal, when: date, mode: str, note: str, actor: CurrentUser) -> Expense | None:
        if amount <= 0:
            # Fully absorbed by an advance recovery: nothing leaves the till,
            # and expenses.amount must be > 0, so only the pay run is recorded.
            return None
        exp = Expense(category_id=category_id, amount=amount, expense_date=when, description=note, status="active", auto_key=auto_key, created_by=actor.id)
        self.db.add(exp)
        await self.db.flush()
        self.db.add(Transaction(transaction_type=mode, direction="out", amount=amount, transaction_date=when, related_expense_id=exp.id, created_by=actor.id))
        await self.db.flush()
        return exp

    # ------------------------------------------------------------------
    # pay runs (attendance-based salary)
    # ------------------------------------------------------------------
    async def pay_salary(self, payload: PayRunRequest, actor: CurrentUser) -> PayRunResponse:
        e = await self._emp(payload.employee_id)
        if not e.by_attendance:
            raise BusinessRuleError("This person's fixed salary is posted automatically each month (see Due this month).")
        existing = (await self.db.execute(select(PayRun).where(PayRun.employee_id == e.id, PayRun.month == payload.month))).scalar_one_or_none()
        if existing is not None:
            raise BusinessRuleError(f"{month_label(payload.month)} salary has already been paid.")
        row = await self.salary_row(e, payload.month)
        gross = Decimal(row.basic) + Decimal(row.commission)
        advance = Decimal(row.advance_deduction)
        net = gross - advance
        if net < 0:
            raise BusinessRuleError("Net pay is negative.")
        mode = payload.pay_mode or e.pay_mode
        try:
            cat = await self._category("Salaries")
            exp = await self._post_expense(f"payrun-{e.id}-{payload.month}", cat.id, net, date.today(), mode, f"{e.name} · salary {month_label(payload.month)}", actor)
            run = PayRun(employee_id=e.id, month=payload.month, basic=Decimal(row.basic), commission=Decimal(row.commission), advance_deducted=advance, net_paid=net, pay_mode=mode, expense_id=exp.id if exp else None, paid_by=actor.id)
            self.db.add(run)
            await self.db.flush()
            await self._recover_advances(e.id, payload.month, advance)
            log_action(self.db, actor, "payroll.pay", f"Salary paid: {e.name} {month_label(payload.month)} · Rs {money_str(net)}", "employee", e.id)
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        return PayRunResponse(id=run.id, employee_id=e.id, employee_name=e.name, month=run.month, basic=money_str(run.basic), commission=money_str(run.commission), advance_deducted=money_str(advance), net_paid=money_str(net), pay_mode=mode)

    async def _recover_advances(self, employee_id: uuid.UUID, month: str, amount: Decimal) -> None:
        left_to_take = amount
        advances = (await self.db.execute(select(StaffAdvance).where(StaffAdvance.employee_id == employee_id).order_by(StaffAdvance.advance_date))).scalars().all()
        for a in advances:
            if left_to_take <= 0:
                break
            left = await self._advance_left(a)
            take = min(left, a.per_month if a.per_month > 0 else left, left_to_take)
            if take > 0:
                self.db.add(AdvanceRecovery(advance_id=a.id, month=month, amount=take))
                left_to_take -= take

    async def undo_payrun(self, payrun_id: uuid.UUID, actor: CurrentUser) -> None:
        run = (await self.db.execute(select(PayRun).where(PayRun.id == payrun_id))).scalar_one_or_none()
        if run is None:
            raise NotFoundError("Pay run not found")
        e = await self._emp(run.employee_id)
        for rec in (
            await self.db.execute(
                select(AdvanceRecovery).join(StaffAdvance, StaffAdvance.id == AdvanceRecovery.advance_id)
                .where(StaffAdvance.employee_id == e.id, AdvanceRecovery.month == run.month)
            )
        ).scalars().all():
            await self.db.delete(rec)
        expense_id = run.expense_id
        await self.db.delete(run)  # the pay run references the expense, so it goes first
        await self.db.flush()
        if expense_id:
            for t in (await self.db.execute(select(Transaction).where(Transaction.related_expense_id == expense_id))).scalars().all():
                await self.db.delete(t)
            exp = (await self.db.execute(select(Expense).where(Expense.id == expense_id))).scalar_one_or_none()
            if exp is not None:
                await self.db.delete(exp)
        log_action(self.db, actor, "payroll.undo", f"Pay run undone: {e.name} {month_label(run.month)}", "employee", e.id)
        await self.db.commit()

    async def list_payruns(self, month: str | None) -> list[PayRunResponse]:
        stmt = select(PayRun, Employee.name).join(Employee, Employee.id == PayRun.employee_id).order_by(PayRun.paid_at.desc()).limit(100)
        if month:
            stmt = stmt.where(PayRun.month == month)
        return [
            PayRunResponse(id=r.id, employee_id=r.employee_id, employee_name=name, month=r.month, basic=money_str(r.basic), commission=money_str(r.commission), advance_deducted=money_str(r.advance_deducted), net_paid=money_str(r.net_paid), pay_mode=r.pay_mode)
            for r, name in (await self.db.execute(stmt)).all()
        ]

    # ------------------------------------------------------------------
    # advances
    # ------------------------------------------------------------------
    async def give_advance(self, payload: AdvanceRequest, actor: CurrentUser) -> AdvanceResponse:
        e = await self._emp(payload.employee_id)
        when = payload.advance_date or date.today()
        adv = StaffAdvance(employee_id=e.id, advance_date=when, amount=payload.amount, per_month=payload.per_month, note=payload.note, created_by=actor.id)
        self.db.add(adv)
        await self.db.flush()
        # The money leaves the business now; it is recovered from salary later.
        self.db.add(Transaction(transaction_type=payload.pay_mode, direction="out", amount=payload.amount, transaction_date=when, reference_note=f"Advance to {e.name}", created_by=actor.id))
        log_action(self.db, actor, "payroll.advance", f"Advance given: {e.name} · Rs {money_str(payload.amount)}", "employee", e.id)
        await self.db.commit()
        return await self._adv_resp(adv, e.name)

    async def _adv_resp(self, a: StaffAdvance, name: str) -> AdvanceResponse:
        return AdvanceResponse(id=a.id, employee_id=a.employee_id, employee_name=name, advance_date=a.advance_date, amount=money_str(a.amount), per_month=money_str(a.per_month), left=money_str(await self._advance_left(a)), note=a.note)

    async def list_advances(self) -> list[AdvanceResponse]:
        rows = (await self.db.execute(select(StaffAdvance, Employee.name).join(Employee, Employee.id == StaffAdvance.employee_id).order_by(StaffAdvance.advance_date.desc()))).all()
        return [await self._adv_resp(a, n) for a, n in rows]

    async def delete_advance(self, advance_id: uuid.UUID, actor: CurrentUser) -> None:
        a = (await self.db.execute(select(StaffAdvance).where(StaffAdvance.id == advance_id))).scalar_one_or_none()
        if a is None:
            raise NotFoundError("Advance not found")
        if await self._advance_left(a) != a.amount:
            raise BusinessRuleError("Part of this advance has already been recovered from salary.")
        log_action(self.db, actor, "payroll.advance.delete", f"Advance removed: Rs {money_str(a.amount)}", "employee", a.employee_id)
        await self.db.delete(a)
        await self.db.commit()

    # ------------------------------------------------------------------
    # recurring expenses + monthly posting of fixed salaries
    # ------------------------------------------------------------------
    async def _rec_resp(self, r: RecurringExpense) -> RecurringResponse:
        name = (await self.db.execute(select(ExpenseCategory.name).where(ExpenseCategory.id == r.category_id))).scalar_one()
        return RecurringResponse(id=r.id, category_id=r.category_id, category_name=name, amount=money_str(r.amount), day_of_month=r.day_of_month, start_month=r.start_month, pay_mode=r.pay_mode, note=r.note, skipped_months=list(r.skipped_months or []), is_active=r.is_active)

    async def list_recurring(self) -> list[RecurringResponse]:
        return [await self._rec_resp(r) for r in (await self.db.execute(select(RecurringExpense).order_by(RecurringExpense.created_at))).scalars().all()]

    async def save_recurring(self, payload: RecurringRequest, actor: CurrentUser, rid: uuid.UUID | None = None) -> RecurringResponse:
        cat = (await self.db.execute(select(ExpenseCategory).where(ExpenseCategory.id == payload.category_id))).scalar_one_or_none()
        if cat is None:
            raise ValidationError("Expense category not found.", field="category_id")
        r = RecurringExpense(skipped_months=[]) if rid is None else (await self.db.execute(select(RecurringExpense).where(RecurringExpense.id == rid))).scalar_one_or_none()
        if r is None:
            raise NotFoundError("Recurring expense not found")
        for field, value in payload.model_dump().items():
            setattr(r, field, value)
        if rid is None:
            r.start_month = payload.start_month or ym_now()
            self.db.add(r)
        await self.db.flush()
        log_action(self.db, actor, "recurring.save", f"Monthly expense saved: {cat.name} · Rs {money_str(payload.amount)}", "recurring", r.id)
        await self.db.commit()
        return await self._rec_resp(r)

    async def delete_recurring(self, rid: uuid.UUID, actor: CurrentUser) -> None:
        r = (await self.db.execute(select(RecurringExpense).where(RecurringExpense.id == rid))).scalar_one_or_none()
        if r is None:
            raise NotFoundError("Recurring expense not found")
        await self.db.delete(r)
        log_action(self.db, actor, "recurring.delete", "Monthly expense removed", "recurring", rid)
        await self.db.commit()

    async def skip_month(self, rid: uuid.UUID, month: str) -> RecurringResponse:
        r = (await self.db.execute(select(RecurringExpense).where(RecurringExpense.id == rid))).scalar_one_or_none()
        if r is None:
            raise NotFoundError("Recurring expense not found")
        if month not in (r.skipped_months or []):
            r.skipped_months = [*(r.skipped_months or []), month]
        await self.db.commit()
        return await self._rec_resp(r)

    @staticmethod
    def _due_months(start_month: str | None, day: int, skipped: list[str]) -> list[tuple[str, date]]:
        out, cur, today = [], ym_now(), date.today()
        m = start_month or cur
        guard = 0
        while m <= cur and guard < 60:
            guard += 1
            d = date(int(m[:4]), int(m[5:7]), max(1, min(28, day)))
            if d <= today and m not in skipped:
                out.append((m, d))
            m = next_month(m)
        return out

    async def due(self) -> list[DueItem]:
        posted = set((await self.db.execute(select(Expense.auto_key).where(Expense.auto_key.is_not(None)))).scalars().all())
        paid_runs = {(eid, m) for eid, m in (await self.db.execute(select(PayRun.employee_id, PayRun.month))).all()}
        items: list[DueItem] = []
        for e in (await self.db.execute(select(Employee).where(Employee.is_active.is_(True), Employee.by_attendance.is_(False), Employee.monthly_salary > 0))).scalars().all():
            for m, d in self._due_months(e.start_month, 1, []):
                key = f"salary-{e.id}-{m}"
                if key not in posted and (e.id, m) not in paid_runs:
                    ded = await self._advance_for_month(e, d)
                    items.append(DueItem(key=key, kind="salary", title=f"{e.name} · salary {month_label(m)}", month=m, date=d, amount=money_str(e.monthly_salary), after_advance=money_str(e.monthly_salary - ded) if ded else None))
        for r in (await self.db.execute(select(RecurringExpense).where(RecurringExpense.is_active.is_(True)))).scalars().all():
            name = (await self.db.execute(select(ExpenseCategory.name).where(ExpenseCategory.id == r.category_id))).scalar_one()
            for m, d in self._due_months(r.start_month, r.day_of_month, list(r.skipped_months or [])):
                key = f"recurring-{r.id}-{m}"
                if key not in posted:
                    items.append(DueItem(key=key, kind="recurring", title=f"{r.note or name} · {month_label(m)}", month=m, date=d, amount=money_str(r.amount)))
        items.sort(key=lambda i: (i.date, i.key))
        return items

    async def _advance_for_month(self, e: Employee, when: date) -> Decimal:
        total = ZERO
        for a in (await self.db.execute(select(StaffAdvance).where(StaffAdvance.employee_id == e.id, StaffAdvance.advance_date <= when))).scalars().all():
            left = await self._advance_left(a)
            total += min(left, a.per_month if a.per_month > 0 else left)
        return min(total, e.monthly_salary)

    async def post_due(self, actor: CurrentUser) -> PostDueResponse:
        items = await self.due()
        total = ZERO
        try:
            salaries_cat = await self._category("Salaries")
            for it in items:
                if it.kind == "salary":
                    emp_id = uuid.UUID(it.key.split("-", 1)[1].rsplit("-", 2)[0])
                    e = await self._emp(emp_id)
                    ded = await self._advance_for_month(e, it.date)
                    amount = e.monthly_salary - ded
                    note = it.title + (f" · after advance recovery {money_str(ded)}" if ded else "")
                    exp = await self._post_expense(it.key, salaries_cat.id, amount, it.date, e.pay_mode, note, actor)
                    self.db.add(
                        PayRun(employee_id=e.id, month=it.month, basic=e.monthly_salary, commission=ZERO, advance_deducted=ded,
                               net_paid=amount, pay_mode=e.pay_mode, expense_id=exp.id if exp else None, paid_by=actor.id)
                    )
                    await self.db.flush()
                    if ded:
                        await self._recover_advances(e.id, it.month, ded)
                    total += amount
                else:
                    rid = uuid.UUID(it.key.split("-", 1)[1].rsplit("-", 2)[0])
                    r = (await self.db.execute(select(RecurringExpense).where(RecurringExpense.id == rid))).scalar_one()
                    await self._post_expense(it.key, r.category_id, r.amount, it.date, r.pay_mode, it.title, actor)
                    total += r.amount
            if items:
                log_action(self.db, actor, "payroll.post_due", f"Monthly expenses posted: {len(items)} entries · Rs {money_str(total)}", "payroll")
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        return PostDueResponse(posted=len(items), total=money_str(total))
