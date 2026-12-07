"""CLI utilities including `seed-dev-users` generating ephemeral Argon2id credentials (never hardcoded)."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
from datetime import timedelta

from sqlalchemy import select

from app.config import DEV_SEED_ALLOWED_ENVS, Settings, get_settings
from app.db.base import Base
from app.db.models import Invitation, User
from app.db.session import build_async_engine, build_session_factory
from app.ids import utc_now, uuid7_str
from app.security import hash_password, sha256_hex


def _enforce_dev_seed_env_allowed(app_env: str | None = None) -> str:
    effective = (
        app_env
        if app_env is not None
        else (os.environ.get("APP_ENV") or get_settings().app_env)
    ).strip().lower()
    if effective not in DEV_SEED_ALLOWED_ENVS:
        raise RuntimeError(
            f"OPS-001: Refusing to provision ephemeral dev users when APP_ENV='{effective}'. "
            f"Allowed environments: {sorted(DEV_SEED_ALLOWED_ENVS)}."
        )
    return effective


async def seed_ephemeral_dev_users(
    *,
    database_url: str,
    create_schema_if_sqlite: bool = False,
    app_env: str | None = None,
) -> list[dict[str, str]]:
    _enforce_dev_seed_env_allowed(app_env)
    engine = build_async_engine(database_url)
    if create_schema_if_sqlite and database_url.startswith("sqlite"):
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    factory = build_session_factory(engine)
    now = utc_now()
    accounts_spec = [
        ("learner1@example.invalid", "Learner One", "user", "vi"),
        ("learner2@example.invalid", "Learner Two", "user", "en"),
        ("admin@example.invalid", "Lab Admin", "admin", "vi"),
    ]
    provisioned: list[dict[str, str]] = []

    async with factory() as session:
        async with session.begin():
            for email, display_name, role, locale in accounts_spec:
                raw_password = f"SwDev!{secrets.token_urlsafe(16)}"
                raw_invite = f"INV-{secrets.token_hex(8).upper()}"
                pw_hash = hash_password(raw_password)

                existing = (
                    await session.execute(select(User).where(User.email == email))
                ).scalar_one_or_none()
                if existing is None:
                    user_id = uuid7_str()
                    user = User(
                        id=user_id,
                        email=email,
                        display_name=display_name,
                        password_hash=pw_hash,
                        role=role,
                        locale=locale,
                        is_active=True,
                        created_at=now,
                    )
                    session.add(user)
                else:
                    existing.password_hash = pw_hash
                    existing.role = role
                    existing.locale = locale
                    existing.is_active = True
                    user_id = existing.id

                session.add(
                    Invitation(
                        code_sha256=sha256_hex(raw_invite),
                        assigned_email=email,
                        role=role,
                        expires_at=now + timedelta(days=7),
                        redeemed_by_user_id=None,
                        redeemed_at=None,
                        created_at=now,
                    )
                )
                provisioned.append(
                    {
                        "user_id": user_id,
                        "email": email,
                        "password": raw_password,
                        "invitation_code": raw_invite,
                        "role": role,
                        "locale": locale,
                    }
                )

    await engine.dispose()
    return provisioned


def seed_dev_users_main() -> None:
    parser = argparse.ArgumentParser(
        description="Provision ephemeral invitation-only dev users with fresh random Argon2id passwords."
    )
    parser.add_argument(
        "--init-sqlite",
        action="store_true",
        help="Initialize tables automatically when DATABASE_URL uses disposable sqlite+aiosqlite.",
    )
    args = parser.parse_args()
    effective_env = _enforce_dev_seed_env_allowed(os.environ.get("APP_ENV"))
    settings = Settings()
    creds = asyncio.run(
        seed_ephemeral_dev_users(
            database_url=settings.database_url,
            create_schema_if_sqlite=args.init_sqlite,
            app_env=effective_env,
        )
    )
    print(json.dumps({"ephemeral_dev_accounts": creds}, indent=2))


if __name__ == "__main__":
    seed_dev_users_main()
