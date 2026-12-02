"""
Authentication core: verifies Supabase-issued JWTs and resolves the app's
internal `User` row (with role/permissions) for each request.

Flow:
  1. Flutter authenticates against Supabase Auth directly and receives a JWT.
  2. Flutter sends that JWT as `Authorization: Bearer <token>` to FastAPI.
  3. FastAPI verifies the JWT signature/expiry. Supabase projects sign JWTs
     either with the legacy shared secret (HS256, via SUPABASE_JWT_SECRET) or,
     for projects with "JWT Signing Keys" enabled, asymmetrically (ES256 or
     RS256) — those are verified against the project's public JWKS instead.
  4. FastAPI looks up the internal `users` row by `auth_user_id` (the JWT's
     `sub` claim) to load role + permissions.

We NEVER trust a role/permission claim sent by the client — role always comes
from our own `users`/`roles` tables, resolved server-side on every request.

DIAGNOSTIC LOGGING: every 401 branch below logs its specific reason (via
loguru, at WARNING level) including the auth_user_id where available. This
does not change the response sent to the client — it exists so a real
"why did this login fail" question can be answered from server logs alone,
without weakening the actual security check.
"""
import time
import uuid
from dataclasses import dataclass, field

import httpx
from fastapi import Depends, Header
from jose import JWTError, jwt
from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.config import get_settings
from app.core.exceptions import UnauthorizedError
from app.db.session import get_db
from app.models.role import Role
from app.models.user import User

settings = get_settings()

# Algorithms Supabase is known to sign project JWTs with. Anything outside
# this allowlist is rejected before we even look at a key, so a token can
# never steer us into verifying itself with an unintended algorithm.
_ALLOWED_ALGORITHMS = {"HS256", "ES256", "RS256"}

_JWKS_URL = f"{settings.SUPABASE_URL}/auth/v1/.well-known/jwks.json"
_JWKS_CACHE_TTL_SECONDS = 3600
_jwks_cache: dict[str, dict] = {}
_jwks_fetched_at: float = 0.0


async def _fetch_jwks() -> None:
    global _jwks_cache, _jwks_fetched_at
    async with httpx.AsyncClient(timeout=5.0) as client:
        response = await client.get(_JWKS_URL)
        response.raise_for_status()
    _jwks_cache = {key["kid"]: key for key in response.json().get("keys", [])}
    _jwks_fetched_at = time.time()


async def _get_jwk(kid: str) -> dict:
    """Return the JWK for `kid`, refreshing the cache if it's stale or missing."""
    if kid not in _jwks_cache or time.time() - _jwks_fetched_at > _JWKS_CACHE_TTL_SECONDS:
        await _fetch_jwks()
    if kid not in _jwks_cache:
        raise JWTError(f"No JWKS key found for kid={kid}")
    return _jwks_cache[kid]


@dataclass
class CurrentUser:
    """Lightweight, request-scoped representation of the authenticated user."""

    id: uuid.UUID
    auth_user_id: uuid.UUID
    full_name: str
    role_name: str
    is_active: bool
    email: str | None = None
    permission_keys: set[str] = field(default_factory=set)

    def has_permission(self, key: str) -> bool:
        return key in self.permission_keys

    @property
    def is_admin(self) -> bool:
        return self.role_name == "admin"

    @property
    def is_picklist_agent(self) -> bool:
        """Delivery-Agent-style access: works only their own assigned
        picklists (picklists.view_assigned) rather than managing all of them."""
        return (
            not self.is_admin
            and self.has_permission("picklists.view_assigned")
            and not self.has_permission("picklists.manage")
        )


async def _decode_supabase_jwt(token: str) -> dict:
    try:
        alg = jwt.get_unverified_header(token).get("alg")
        if alg not in _ALLOWED_ALGORITHMS:
            raise JWTError(f"The specified alg value is not allowed: {alg}")

        if alg == "HS256":
            # Legacy Supabase projects: shared secret.
            key = settings.SUPABASE_JWT_SECRET
        else:
            # Projects with JWT Signing Keys enabled sign asymmetrically
            # (ES256/RS256); verify against the project's public JWKS.
            kid = jwt.get_unverified_header(token).get("kid")
            if not kid:
                raise JWTError("Token header missing 'kid' for asymmetric algorithm")
            key = await _get_jwk(kid)

        # `audience` is typically "authenticated" for logged-in users.
        payload = jwt.decode(
            token,
            key,
            algorithms=[alg],
            audience="authenticated",
            options={"verify_aud": True},
        )
        return payload
    except JWTError as exc:
        # Logging exc's class name (not the token itself) tells us WHICH
        # jose failure fired: ExpiredSignatureError (token genuinely
        # expired), JWTClaimsError (wrong audience — often means the
        # project uses a non-default JWT template), or a generic
        # JWTError (wrong SUPABASE_JWT_SECRET, wrong/missing JWKS key, or
        # an algorithm outside our allowlist).
        logger.warning(f"JWT verification failed: {type(exc).__name__}: {exc}")
        raise UnauthorizedError("Invalid or expired authentication token") from exc


@dataclass
class TokenIdentity:
    """A verified Supabase identity that may not have an app profile (yet)."""

    auth_user_id: uuid.UUID
    email: str | None
    full_name: str | None


async def get_token_identity(authorization: str | None = Header(default=None)) -> TokenIdentity:
    """Verifies the bearer JWT only — no `users` row required. Used solely by
    self-signup (`POST /auth/register-profile`), where the caller has a valid
    Supabase account but no profile row yet."""
    payload = await _verified_payload(authorization)
    return TokenIdentity(
        auth_user_id=_subject_uuid(payload),
        email=payload.get("email"),
        full_name=(payload.get("user_metadata") or {}).get("full_name"),
    )


async def _verified_payload(authorization: str | None) -> dict:
    if not authorization or not authorization.lower().startswith("bearer "):
        logger.warning("Auth failed: missing or malformed Authorization header")
        raise UnauthorizedError("Missing or malformed Authorization header")
    token = authorization.split(" ", 1)[1].strip()
    return await _decode_supabase_jwt(token)


def _subject_uuid(payload: dict) -> uuid.UUID:
    auth_user_id_str = payload.get("sub")
    if not auth_user_id_str:
        logger.warning("Auth failed: JWT payload has no 'sub' claim")
        raise UnauthorizedError("Token missing subject claim")
    try:
        return uuid.UUID(auth_user_id_str)
    except ValueError as exc:
        logger.warning(f"Auth failed: 'sub' claim '{auth_user_id_str}' is not a valid UUID")
        raise UnauthorizedError("Malformed subject claim") from exc


async def get_current_user(
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> CurrentUser:
    payload = await _verified_payload(authorization)
    auth_user_id = _subject_uuid(payload)

    # Eager-load role + permissions in the same query (instead of the model's
    # default selectin chain = 3 sequential round trips on every request).
    result = await db.execute(
        select(User)
        .options(joinedload(User.role).joinedload(Role.permissions))
        .where(User.auth_user_id == auth_user_id)
    )
    user = result.unique().scalar_one_or_none()

    if user is None:
        # This is the case most likely to be hit by an account created
        # directly in Supabase Auth (or the SQL Editor) without a matching
        # INSERT into public.users — see database/migrations/001_initial_schema.sql
        # and the README's "create your first admin user" step for the
        # pattern this requires.
        logger.warning(
            f"Auth failed: no public.users row for auth_user_id={auth_user_id} "
            f"(Supabase Auth session is valid, but there's no matching app profile)"
        )
        raise UnauthorizedError("No application profile found for this account")

    if not user.is_active:
        logger.warning(f"Auth failed: user {user.id} (auth_user_id={auth_user_id}) is deactivated")
        raise UnauthorizedError("This account has been deactivated")

    permission_keys = {perm.key for perm in user.role.permissions}

    logger.info(f"Auth OK: user {user.id} ({user.role.name}), {len(permission_keys)} permissions")

    return CurrentUser(
        id=user.id,
        auth_user_id=user.auth_user_id,
        full_name=user.full_name,
        role_name=user.role.name,
        is_active=user.is_active,
        email=payload.get("email"),
        permission_keys=permission_keys,
    )
