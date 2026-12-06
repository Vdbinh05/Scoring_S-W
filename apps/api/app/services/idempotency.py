"""Atomic Idempotency-Key persistence and canonical payload SHA-256 hashing."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import IdempotencyRecord
from app.errors import AppError
from app.ids import utc_now


def canonical_payload_sha256(payload: dict[str, Any]) -> str:
    """Key-order invariant, byte-exact string-preserving canonical JSON SHA-256."""
    serialized = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


async def execute_idempotent(
    *,
    session: AsyncSession,
    user_id: str,
    route_key: str,
    idempotency_key: str,
    request_payload: dict[str, Any],
    expected_status: int,
    action: Callable[[], Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    """Execute `action()` atomically under `(user_id, route_key, idempotency_key)`.

    - Same `(user_id, route_key, idempotency_key)` + identical `request_sha256` -> replays stored JSON response.
    - Same `(user_id, route_key, idempotency_key)` + different `request_sha256` -> raises `409 idempotency_conflict`.
    - Concurrent in-flight duplicate (`response_json IS NULL`) -> raises `409 idempotency_in_progress` (`retryable=True`).
    """
    req_hash = canonical_payload_sha256(request_payload)
    dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
    ins_fn = pg_insert if dialect == "postgresql" else sqlite_insert

    stmt = (
        ins_fn(IdempotencyRecord)
        .values(
            user_id=user_id,
            route_key=route_key,
            idempotency_key=idempotency_key,
            request_sha256=req_hash,
            status_code=None,
            response_json=None,
            created_at=utc_now(),
        )
        .on_conflict_do_nothing(index_elements=["user_id", "route_key", "idempotency_key"])
    )
    res = await session.execute(stmt)
    if res.rowcount == 0:
        existing = (
            await session.execute(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.user_id == user_id,
                    IdempotencyRecord.route_key == route_key,
                    IdempotencyRecord.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one()
        if existing.request_sha256 != req_hash:
            raise AppError(
                status_code=409,
                code="idempotency_conflict",
                message="Idempotency-Key was already used by this user with a different request payload.",
                retryable=False,
            )
        if existing.response_json is None:
            raise AppError(
                status_code=409,
                code="idempotency_in_progress",
                message="A request with this Idempotency-Key is currently in progress; retry shortly.",
                retryable=True,
            )
        return json.loads(existing.response_json)

    response_dict = await action()
    record = (
        await session.execute(
            select(IdempotencyRecord).where(
                IdempotencyRecord.user_id == user_id,
                IdempotencyRecord.route_key == route_key,
                IdempotencyRecord.idempotency_key == idempotency_key,
            )
        )
    ).scalar_one()
    record.status_code = expected_status
    record.response_json = json.dumps(response_dict, ensure_ascii=False)
    return response_dict
