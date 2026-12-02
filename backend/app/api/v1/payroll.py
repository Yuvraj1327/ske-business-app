import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import require_permission
from app.core.security import CurrentUser
from app.db.session import get_db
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
from app.services.payroll_service import PayrollService, ym_now

router = APIRouter(prefix="/payroll", tags=["payroll"])
_perm = require_permission("payroll.manage")
_MONTH = Query(default=None, pattern="^\\d{4}-(0[1-9]|1[0-2])$")


@router.get("/employees", response_model=list[EmployeeResponse])
async def list_employees(include_inactive: bool = False, db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_perm)):
    return await PayrollService(db).list_employees(include_inactive)


@router.post("/employees", response_model=EmployeeResponse, status_code=201)
async def create_employee(payload: EmployeeRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await PayrollService(db).save_employee(payload, user)


@router.put("/employees/{employee_id}", response_model=EmployeeResponse)
async def update_employee(employee_id: uuid.UUID, payload: EmployeeRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await PayrollService(db).save_employee(payload, user, employee_id)


@router.delete("/employees/{employee_id}", status_code=204)
async def delete_employee(employee_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)) -> None:
    await PayrollService(db).delete_employee(employee_id, user)


@router.get("/attendance", response_model=list[SalaryRow])
async def attendance_month(month: str | None = _MONTH, db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_perm)):
    """Attendance + the salary it works out to, for every attendance-paid staff member."""
    return await PayrollService(db).salary_rows(month or ym_now())


@router.put("/attendance", response_model=SalaryRow)
async def mark_attendance(payload: AttendanceMarkRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await PayrollService(db).mark_day(payload, user)


@router.post("/attendance/bulk", response_model=list[SalaryRow])
async def mark_all_attendance(payload: AttendanceBulkRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await PayrollService(db).mark_all(payload, user)


@router.get("/payruns", response_model=list[PayRunResponse])
async def list_payruns(month: str | None = _MONTH, db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_perm)):
    return await PayrollService(db).list_payruns(month)


@router.post("/payruns", response_model=PayRunResponse, status_code=201)
async def pay_salary(payload: PayRunRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await PayrollService(db).pay_salary(payload, user)


@router.delete("/payruns/{payrun_id}", status_code=204)
async def undo_payrun(payrun_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)) -> None:
    await PayrollService(db).undo_payrun(payrun_id, user)


@router.get("/advances", response_model=list[AdvanceResponse])
async def list_advances(db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_perm)):
    return await PayrollService(db).list_advances()


@router.post("/advances", response_model=AdvanceResponse, status_code=201)
async def give_advance(payload: AdvanceRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await PayrollService(db).give_advance(payload, user)


@router.delete("/advances/{advance_id}", status_code=204)
async def delete_advance(advance_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)) -> None:
    await PayrollService(db).delete_advance(advance_id, user)


@router.get("/recurring", response_model=list[RecurringResponse])
async def list_recurring(db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_perm)):
    return await PayrollService(db).list_recurring()


@router.post("/recurring", response_model=RecurringResponse, status_code=201)
async def create_recurring(payload: RecurringRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await PayrollService(db).save_recurring(payload, user)


@router.put("/recurring/{rid}", response_model=RecurringResponse)
async def update_recurring(rid: uuid.UUID, payload: RecurringRequest, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    return await PayrollService(db).save_recurring(payload, user, rid)


@router.delete("/recurring/{rid}", status_code=204)
async def delete_recurring(rid: uuid.UUID, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)) -> None:
    await PayrollService(db).delete_recurring(rid, user)


@router.post("/recurring/{rid}/skip", response_model=RecurringResponse)
async def skip_month(rid: uuid.UUID, month: str = Query(pattern="^\\d{4}-(0[1-9]|1[0-2])$"), db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_perm)):
    return await PayrollService(db).skip_month(rid, month)


@router.get("/due", response_model=list[DueItem])
async def due_this_month(db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_perm)):
    """Monthly salaries / fixed costs that are due but not yet posted to Expenses."""
    return await PayrollService(db).due()


@router.post("/due/post", response_model=PostDueResponse)
async def post_due(db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_perm)):
    """Posts every due item to Expenses (idempotent: each month posts once)."""
    return await PayrollService(db).post_due(user)
