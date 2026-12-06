"""Auth, session, and CSRF endpoints (`/api/v1/auth/*`)."""
from __future__ import annotations

from datetime import UTC, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select

from app.db.models import AuthSession, Invitation, User
from app.deps import (
    AuthDep,
    CsrfAuthDep,
    DbSessionDep,
    OptionalAuthDep,
    RateLimitDep,
    SettingsDep,
    require_csrf_for_login,
)
from app.errors import AppError
from app.ids import utc_now, uuid7_str
from app.schemas import (
    AuthSessionResponse,
    CsrfResponse,
    LoginRequest,
    LogoutResponse,
    UserSummary,
)
from app.security import (
    generate_csrf_token,
    generate_session_token,
    sha256_hex,
    verify_password,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.get("/csrf", response_model=CsrfResponse)
async def get_csrf_token(
    response: Response,
    ctx: OptionalAuthDep,
    settings: SettingsDep,
    _rl: RateLimitDep,
) -> CsrfResponse:
    if ctx is not None:
        return CsrfResponse(csrf_token=ctx.session.csrf_token)
    token = generate_csrf_token()
    response.set_cookie(
        key=settings.pre_csrf_cookie_name,
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        max_age=3600,
        path="/",
    )
    return CsrfResponse(csrf_token=token)


@router.post("/login", response_model=AuthSessionResponse)
async def login_session(
    payload: LoginRequest,
    response: Response,
    db: DbSessionDep,
    settings: SettingsDep,
    _rl: RateLimitDep,
    _csrf: Annotated[None, Depends(require_csrf_for_login)],
) -> AuthSessionResponse:
    normalized_email = payload.email.strip().lower()
    user = (
        await db.execute(select(User).where(User.email == normalized_email))
    ).scalar_one_or_none()

    password_ok = verify_password(payload.password, user.password_hash if user else None)
    if user is None or not password_ok or not user.is_active:
        raise AppError(
            status_code=401,
            code="invalid_credentials",
            message="Invalid invitation email or password.",
            retryable=False,
        )

    now = utc_now()
    if payload.invitation_code is not None:
        inv_hash = sha256_hex(payload.invitation_code.strip())
        inv = (
            await db.execute(select(Invitation).where(Invitation.code_sha256 == inv_hash))
        ).scalar_one_or_none()
        if inv is None:
            raise AppError(
                status_code=403,
                code="invitation_required",
                message="Invalid invitation code.",
                retryable=False,
            )
        inv_exp = inv.expires_at if inv.expires_at.tzinfo else inv.expires_at.replace(tzinfo=UTC)
        if inv_exp <= now or (inv.assigned_email and inv.assigned_email.lower() != normalized_email):
            raise AppError(
                status_code=403,
                code="invitation_required",
                message="Invitation code has expired or is assigned to another email.",
                retryable=False,
            )
        if inv.redeemed_by_user_id is None:
            inv.redeemed_by_user_id = user.id
            inv.redeemed_at = now
        elif inv.redeemed_by_user_id != user.id:
            raise AppError(
                status_code=403,
                code="invitation_required",
                message="Invitation code was already redeemed.",
                retryable=False,
            )

    raw_session_token = generate_session_token()
    csrf_token = generate_csrf_token()
    expires_at = now + timedelta(seconds=settings.session_ttl_seconds)

    auth_sess = AuthSession(
        id=uuid7_str(),
        user_id=user.id,
        token_sha256=sha256_hex(raw_session_token),
        csrf_token=csrf_token,
        expires_at=expires_at,
        revoked_at=None,
        created_at=now,
    )
    db.add(auth_sess)
    await db.commit()

    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_session_token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        max_age=settings.session_ttl_seconds,
        path="/",
    )
    response.delete_cookie(key=settings.pre_csrf_cookie_name, path="/")

    return AuthSessionResponse(
        user=UserSummary(
            user_id=UUID(user.id),
            email=user.email,
            display_name=user.display_name,
            locale="vi" if user.locale == "vi" else "en",
        ),
        csrf_token=csrf_token,
        expires_at=expires_at,
    )


@router.post("/logout", response_model=LogoutResponse)
async def logout_session(
    response: Response,
    ctx: CsrfAuthDep,
    db: DbSessionDep,
    settings: SettingsDep,
    _rl: RateLimitDep,
) -> LogoutResponse:
    sess = (
        await db.execute(select(AuthSession).where(AuthSession.id == ctx.session.id))
    ).scalar_one()
    sess.revoked_at = utc_now()
    await db.commit()

    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
    return LogoutResponse(status="logged_out")


@router.get("/me", response_model=AuthSessionResponse)
async def get_current_session(
    ctx: AuthDep,
    _rl: RateLimitDep,
) -> AuthSessionResponse:
    exp = ctx.session.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=UTC)
    return AuthSessionResponse(
        user=UserSummary(
            user_id=UUID(ctx.user.id),
            email=ctx.user.email,
            display_name=ctx.user.display_name,
            locale="vi" if ctx.user.locale == "vi" else "en",
        ),
        csrf_token=ctx.session.csrf_token,
        expires_at=exp,
    )
