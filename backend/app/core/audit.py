"""
Activity log writer.

`log_action` only ADDS a row to the caller's session — it never commits, so
the log entry lives and dies with the business change it describes (a rolled
back payment leaves no "payment recorded" entry). Call it just before the
service's `commit()`.
"""
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import CurrentUser
from app.models.audit_log import AuditLog


def log_action(
    db: AsyncSession,
    user: CurrentUser | None,
    action: str,
    message: str,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    meta: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuditLog(
            user_id=user.id if user else None,
            action=action,
            message=message[:300],
            entity_type=entity_type,
            entity_id=entity_id,
            meta=meta if meta is not None else ({"role": user.role_name} if user else None),
        )
    )
