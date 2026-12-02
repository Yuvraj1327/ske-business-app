from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import require_admin, require_permission
from app.core.security import CurrentUser
from app.db.session import get_db
from app.schemas.admin import ResetDataRequest, ResetDataResponse
from app.services.admin_service import AdminService

router = APIRouter(prefix="/admin", tags=["admin"])


@router.post("/reset-data", response_model=ResetDataResponse)
async def reset_data(
    payload: ResetDataRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_admin()),
) -> ResetDataResponse:
    """
    Settings -> Reset Data. Requires the admin's current password
    (verified against Supabase Auth — see core/auth_verification.py) before
    any deletion happens. See app/services/admin_service.py for exactly
    what is and isn't cleared, and why the deletion order is safe.
    """
    service = AdminService(db)
    return await service.reset_business_data(current_user, payload.password)


@router.get("/backup")
async def download_backup(
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_permission("backup.export")),
) -> Response:
    """Lists & data -> Download all data (Excel): customers, sales, payments,
    expenses, ledger, picklists, suppliers, purchases and staff."""
    from datetime import date

    from app.core.audit import log_action
    from app.services.backup_service import BackupService
    from app.utils.xlsx_export import XLSX_MEDIA_TYPE

    content = await BackupService(db).build()
    log_action(db, current_user, "backup.export", "Excel backup downloaded", "backup")
    await db.commit()
    return Response(
        content=content,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="ske-backup-{date.today().isoformat()}.xlsx"'},
    )
