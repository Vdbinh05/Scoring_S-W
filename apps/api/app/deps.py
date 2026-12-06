"""FastAPI Annotated dependencies for DB sessions, invitation session auth, CSRF, rate limits, and Idempotency-Key."""
from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import AuthSession, User
from app.errors import AppError
from app.ids import utc_now
from app.security import (
    SlidingWindowRateLimiter,
    constant_time_equals,
    sha256_hex,
)

_IDEMPOTENCY_KEY_RE = re.compile(r"^[\x21-\x7E]{1,128}$")


@dataclass(slots=True)
class AuthenticatedContext:
    user: User
    session: AuthSession


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = request.app.state.session_factory
    async with factory() as db:
        yield db


def check_rate_limit(request: Request) -> None:
    """Enforce client-IP rate limit unconditionally BEFORE auth (`BE-TKT-001`).

    Never keys on raw unverified `Cookie: sw_session=...` headers, preventing forged-cookie bypass
    and unbounded bucket allocation. Verified per-user bucket is enforced additionally in `require_auth`.
    """
    limiter: SlidingWindowRateLimiter = request.app.state.rate_limiter
    client_host = request.client.host if request.client else "loopback"
    limiter.check(f"ip:{client_host}")


def _verify_origin_if_present(request: Request, settings: Settings) -> None:
    origin = request.headers.get("origin")
    if not origin:
        return
    allowed = set(settings.cors_allowed_origins) | {
        f"http://{settings.host}:{settings.port}",
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://testserver",
    }
    if origin not in allowed:
        raise AppError(
            status_code=403,
            code="origin_not_allowed",
            message="Request Origin is not in the configured CORS allowlist.",
            retryable=False,
        )


async def get_optional_auth(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> AuthenticatedContext | None:
    raw_token = request.cookies.get(settings.session_cookie_name)
    if not raw_token:
        return None
    token_hash = sha256_hex(raw_token)
    row = (
        await db.execute(
            select(AuthSession, User)
            .join(User, User.id == AuthSession.user_id)
            .where(AuthSession.token_sha256 == token_hash)
        )
    ).first()
    if row is None:
        return None
    sess, user = row
    now = utc_now()
    exp = sess.expires_at if sess.expires_at.tzinfo else sess.expires_at.replace(tzinfo=UTC)
    if sess.revoked_at is not None or exp <= now or not user.is_active:
        return None
    return AuthenticatedContext(user=user, session=sess)


async def require_auth(
    request: Request,
    ctx: Annotated[AuthenticatedContext | None, Depends(get_optional_auth)],
) -> AuthenticatedContext:
    if ctx is None:
        raise AppError(
            status_code=401,
            code="unauthenticated",
            message="Valid invitation session cookie is required.",
            retryable=False,
        )
    # Enforce verified per-user rate limit bucket after DB authentication (`BE-TKT-001`)
    limiter: SlidingWindowRateLimiter = request.app.state.rate_limiter
    limiter.check(f"user:{ctx.user.id}")
    return ctx


async def require_csrf_authenticated(
    request: Request,
    ctx: Annotated[AuthenticatedContext, Depends(require_auth)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> AuthenticatedContext:
    _verify_origin_if_present(request, settings)
    if not constant_time_equals(x_csrf_token, ctx.session.csrf_token):
        raise AppError(
            status_code=403,
            code="csrf_invalid",
            message="Missing or invalid X-CSRF-Token header for state-changing request.",
            retryable=False,
        )
    return ctx


async def require_csrf_for_login(
    request: Request,
    ctx: Annotated[AuthenticatedContext | None, Depends(get_optional_auth)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> None:
    _verify_origin_if_present(request, settings)
    pre_cookie = request.cookies.get(settings.pre_csrf_cookie_name)
    valid_session_csrf = ctx is not None and constant_time_equals(x_csrf_token, ctx.session.csrf_token)
    valid_pre_csrf = constant_time_equals(x_csrf_token, pre_cookie)
    if not (valid_session_csrf or valid_pre_csrf):
        raise AppError(
            status_code=403,
            code="csrf_invalid",
            message="Missing or invalid X-CSRF-Token header; call GET /api/v1/auth/csrf first.",
            retryable=False,
        )


def require_idempotency_key(
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> str:
    if idempotency_key is None or not _IDEMPOTENCY_KEY_RE.match(idempotency_key):
        raise AppError(
            status_code=400,
            code="bad_request",
            message="Missing or malformed Idempotency-Key header (1..128 visible ASCII characters required).",
            retryable=False,
        )
    return idempotency_key


DbSessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
AuthDep = Annotated[AuthenticatedContext, Depends(require_auth)]
OptionalAuthDep = Annotated[AuthenticatedContext | None, Depends(get_optional_auth)]
CsrfAuthDep = Annotated[AuthenticatedContext, Depends(require_csrf_authenticated)]
RateLimitDep = Annotated[None, Depends(check_rate_limit)]
IdempotencyKeyDep = Annotated[str, Depends(require_idempotency_key)]
