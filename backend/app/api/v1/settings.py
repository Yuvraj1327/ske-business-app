from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import require_any_permission, require_permission
from app.core.security import CurrentUser
from app.db.session import get_db
from app.schemas.settings import BusinessSettings, GeneralSettings
from app.services.settings_service import SettingsService

router = APIRouter(prefix="/settings", tags=["settings"])

_readers = require_any_permission("settings.manage", "invoices.view", "payments.create", "reports.view")


@router.get("/business", response_model=BusinessSettings)
async def get_business_settings(
    db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_readers)
) -> BusinessSettings:
    return await SettingsService(db).business()


@router.put("/business", response_model=BusinessSettings)
async def put_business_settings(
    payload: BusinessSettings,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_permission("settings.manage")),
) -> BusinessSettings:
    return await SettingsService(db).save_business(payload, current_user)


@router.get("/general", response_model=GeneralSettings)
async def get_general_settings(
    db: AsyncSession = Depends(get_db), _: CurrentUser = Depends(_readers)
) -> GeneralSettings:
    return await SettingsService(db).general()


@router.put("/general", response_model=GeneralSettings)
async def put_general_settings(
    payload: GeneralSettings,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_permission("settings.manage")),
) -> GeneralSettings:
    return await SettingsService(db).save_general(payload, current_user)
