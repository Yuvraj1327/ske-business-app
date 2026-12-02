from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import log_action
from app.core.security import CurrentUser
from app.models.app_setting import AppSetting
from app.schemas.settings import BusinessSettings, GeneralSettings


class SettingsService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _get(self, key: str) -> dict:
        row = (await self.db.execute(select(AppSetting).where(AppSetting.key == key))).scalar_one_or_none()
        return dict(row.value) if row else {}

    async def _put(self, key: str, value: dict, actor: CurrentUser) -> None:
        row = (await self.db.execute(select(AppSetting).where(AppSetting.key == key))).scalar_one_or_none()
        if row is None:
            self.db.add(AppSetting(key=key, value=value, updated_by=actor.id))
        else:
            row.value = value
            row.updated_by = actor.id

    async def business(self) -> BusinessSettings:
        return BusinessSettings(**await self._get("business"))

    async def general(self) -> GeneralSettings:
        return GeneralSettings(**await self._get("general"))

    async def save_business(self, payload: BusinessSettings, actor: CurrentUser) -> BusinessSettings:
        await self._put("business", payload.model_dump(), actor)
        log_action(self.db, actor, "settings.business", "Business details updated", "settings")
        await self.db.commit()
        return payload

    async def save_general(self, payload: GeneralSettings, actor: CurrentUser) -> GeneralSettings:
        await self._put("general", payload.model_dump(), actor)
        log_action(self.db, actor, "settings.general", "General settings updated", "settings")
        await self.db.commit()
        return payload
