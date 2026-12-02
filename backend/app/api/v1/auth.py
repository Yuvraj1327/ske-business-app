"""
Auth endpoints.

Login itself is performed by the Flutter app talking directly to Supabase
Auth — FastAPI does not issue its own tokens. This router exposes:
  * GET  /auth/me                — the caller's role + permissions
  * POST /auth/register-profile  — self-signup: creates the app profile for a
    freshly signed-up Supabase account. The very first profile ever created
    becomes the admin (bootstrap); everyone after that is created as
    'pending' — a role with NO permissions — until an admin assigns a role.
"""
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.core.audit import log_action
from app.core.exceptions import ValidationError
from app.core.security import CurrentUser, TokenIdentity, get_current_user, get_token_identity
from app.db.session import get_db
from app.models.role import Role
from app.models.user import User
from app.schemas.auth import CurrentUserResponse, RegisterProfileRequest

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/me", response_model=CurrentUserResponse)
async def get_me(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUserResponse:
    return CurrentUserResponse(
        id=current_user.id,
        full_name=current_user.full_name,
        role_name=current_user.role_name,
        is_active=current_user.is_active,
        permissions=sorted(current_user.permission_keys),
    )


@router.post("/register-profile", response_model=CurrentUserResponse, status_code=201)
async def register_profile(
    payload: RegisterProfileRequest,
    identity: TokenIdentity = Depends(get_token_identity),
    db: AsyncSession = Depends(get_db),
) -> CurrentUserResponse:
    existing = (
        await db.execute(
            select(User).options(joinedload(User.role).joinedload(Role.permissions)).where(User.auth_user_id == identity.auth_user_id)
        )
    ).unique().scalar_one_or_none()
    if existing is None:
        users_count = (await db.execute(select(func.count()).select_from(User))).scalar_one()
        role_name = "admin" if users_count == 0 else "pending"
        role = (await db.execute(select(Role).where(Role.name == role_name))).scalar_one_or_none()
        if role is None:
            raise ValidationError(f"The '{role_name}' role is not set up. Run the latest database migrations.")
        name = (payload.full_name or identity.full_name or (identity.email or "New user").split("@")[0]).strip()
        user = User(auth_user_id=identity.auth_user_id, full_name=name, phone=payload.phone, role_id=role.id, is_active=True)
        db.add(user)
        await db.flush()
        log_action(
            db,
            None,
            "user.signup",
            f"New sign-up: {name} ({role_name})",
            entity_type="user",
            entity_id=user.id,
            meta={"email": identity.email, "role": role_name},
        )
        await db.commit()
        existing = (
            await db.execute(
                select(User).options(joinedload(User.role).joinedload(Role.permissions)).where(User.id == user.id)
            )
        ).unique().scalar_one()
    return CurrentUserResponse(
        id=existing.id,
        full_name=existing.full_name,
        role_name=existing.role.name,
        is_active=existing.is_active,
        permissions=sorted(p.key for p in existing.role.permissions),
    )
