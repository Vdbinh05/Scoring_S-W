"""Atomic quota reservation, concurrency cap, and pre/post-dispatch timeout reconciliation (`#20 B4`).

Guarantees:
1. Metered by `(stable_resource_key, modality_meter, period_bucket, user_id)` — NEVER hashes raw API secrets!
2. Separate `modality_meter`s: `writing_text`, `tts_audio`, `speech_audio`.
3. `app_observed_usage` tracked distinctly from `provider_reported_usage`; `reset_at=None` (`unknown`) supported.
4. Atomic reservation: on concurrent race for the last 1 quota unit, exact 1 caller wins (`QuotaExhaustedError` for others).
5. Pre-dispatch crash (`dispatch_started_at is None`): cleanly releases `reserved_usage` (`released_pre_dispatch`) with 0 charge.
6. Post-dispatch timeout / 5xx / crash (`dispatch_started_at is not None`): transitions to `reconcile_pending_unknown_usage`
   (`unknown_reconcile_usage += amount`) — NEVER blindly refunds quota! Subsequent retry of the same `usage_event_key`
   reuses the existing reconciled lineage without double-charging!
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from app.db.models import QuotaLedger, QuotaReservation, UsageEvent
from app.ids import utc_now, uuid7_str
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ModalityMeter = Literal["writing_text", "tts_audio", "speech_audio"]


class QuotaError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class QuotaExhaustedError(QuotaError):
    def __init__(self, message: str = "Quota budget exhausted for current period.") -> None:
        super().__init__("quota_exhausted", message)


class QuotaConcurrencyError(QuotaError):
    def __init__(self, message: str = "Maximum concurrent requests reached for resource.") -> None:
        super().__init__("quota_concurrency_exceeded", message)


@dataclass(slots=True, frozen=True)
class ReservationHandle:
    reservation_id: str
    ledger_id: int
    usage_event_key: str
    amount: int
    state: str
    reused_existing: bool = False


class QuotaManager:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._local_lock = asyncio.Lock()

    async def ensure_ledger(
        self,
        *,
        stable_resource_key: str,
        modality_meter: ModalityMeter,
        period_bucket: str,
        user_id: str,
        budget_limit: int,
        max_concurrent: int = 2,
        reset_at: datetime | None = None,
    ) -> int:
        if any(tok in stable_resource_key for tok in ("gsk_", "AIza", "sk-or-v1-")):
            raise ValueError("stable_resource_key must NEVER contain or derive from raw secret API keys.")
        now = utc_now()
        async with self._local_lock:
            async with self._session_factory() as session:
                async with session.begin():
                    dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
                    ins_fn = pg_insert if dialect == "postgresql" else sqlite_insert
                    stmt = (
                        ins_fn(QuotaLedger)
                        .values(
                            stable_resource_key=stable_resource_key,
                            modality_meter=modality_meter,
                            period_bucket=period_bucket,
                            user_id=user_id,
                            budget_limit=budget_limit,
                            app_observed_usage=0,
                            reserved_usage=0,
                            unknown_reconcile_usage=0,
                            provider_reported_usage=None,
                            active_in_flight=0,
                            max_concurrent=max_concurrent,
                            reset_at=reset_at,
                            updated_at=now,
                        )
                        .on_conflict_do_nothing(
                            index_elements=["stable_resource_key", "modality_meter", "period_bucket", "user_id"]
                        )
                    )
                    await session.execute(stmt)
                    ledger = (
                        await session.execute(
                            select(QuotaLedger).where(
                                QuotaLedger.stable_resource_key == stable_resource_key,
                                QuotaLedger.modality_meter == modality_meter,
                                QuotaLedger.period_bucket == period_bucket,
                                QuotaLedger.user_id == user_id,
                            )
                        )
                    ).scalar_one()
                    return int(ledger.id)

    async def reserve(
        self,
        *,
        ledger_id: int,
        user_id: str,
        usage_event_key: str,
        amount: int = 1,
        job_id: str | None = None,
    ) -> ReservationHandle:
        """Atomically reserve `amount` units (or reuse prior reconciled lineage for the same `usage_event_key` without double-charging)."""
        if amount < 1:
            raise ValueError("amount must be >= 1")
        now = utc_now()

        async with self._local_lock:
            async with self._session_factory() as session:
                async with session.begin():
                    dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
                    existing = (
                        await session.execute(
                            select(QuotaReservation).where(QuotaReservation.usage_event_key == usage_event_key)
                        )
                    ).scalar_one_or_none()

                    if existing is not None:
                        if existing.user_id != user_id or existing.ledger_id != ledger_id:
                            raise QuotaError(
                                "usage_event_key_conflict",
                                "usage_event_key belongs to a different user or quota ledger.",
                            )
                        if existing.state == "provider_auth_halted":
                            raise QuotaError(
                                "provider_auth_halted",
                                "Reservation was permanently halted after upstream 401/403 authentication rejection.",
                            )
                        if existing.state in {"reserved", "committed"}:
                            return ReservationHandle(
                                reservation_id=existing.id,
                                ledger_id=existing.ledger_id,
                                usage_event_key=existing.usage_event_key,
                                amount=existing.amount,
                                state=existing.state,
                                reused_existing=True,
                            )
                        if existing.state == "reconcile_pending_unknown_usage":
                            # Retry of same job after post-dispatch timeout: reuse held unknown_reconcile_usage
                            # without double-charging a second quota unit!
                            upd_reuse = (
                                update(QuotaLedger)
                                .where(
                                    QuotaLedger.id == ledger_id,
                                    QuotaLedger.unknown_reconcile_usage >= existing.amount,
                                    QuotaLedger.active_in_flight < QuotaLedger.max_concurrent,
                                )
                                .values(
                                    unknown_reconcile_usage=QuotaLedger.unknown_reconcile_usage - existing.amount,
                                    reserved_usage=QuotaLedger.reserved_usage + existing.amount,
                                    active_in_flight=QuotaLedger.active_in_flight + 1,
                                    updated_at=now,
                                )
                            )
                            res_reuse = await session.execute(upd_reuse)
                            if res_reuse.rowcount != 1:
                                raise QuotaConcurrencyError()
                            existing.state = "reserved"
                            existing.dispatch_started_at = None
                            existing.updated_at = now
                            return ReservationHandle(
                                reservation_id=existing.id,
                                ledger_id=existing.ledger_id,
                                usage_event_key=existing.usage_event_key,
                                amount=existing.amount,
                                state="reserved",
                                reused_existing=True,
                            )
                        if existing.state == "released_pre_dispatch":
                            # Pre-dispatch crash released cleanly; re-acquire fresh budget unit on same reservation record
                            upd_reacq = (
                                update(QuotaLedger)
                                .where(
                                    QuotaLedger.id == ledger_id,
                                    (
                                        QuotaLedger.app_observed_usage
                                        + QuotaLedger.reserved_usage
                                        + QuotaLedger.unknown_reconcile_usage
                                        + existing.amount
                                    )
                                    <= QuotaLedger.budget_limit,
                                    QuotaLedger.active_in_flight < QuotaLedger.max_concurrent,
                                )
                                .values(
                                    reserved_usage=QuotaLedger.reserved_usage + existing.amount,
                                    active_in_flight=QuotaLedger.active_in_flight + 1,
                                    updated_at=now,
                                )
                            )
                            res_reacq = await session.execute(upd_reacq)
                            if res_reacq.rowcount != 1:
                                raise QuotaExhaustedError()
                            existing.state = "reserved"
                            existing.dispatch_started_at = None
                            existing.updated_at = now
                            return ReservationHandle(
                                reservation_id=existing.id,
                                ledger_id=existing.ledger_id,
                                usage_event_key=existing.usage_event_key,
                                amount=existing.amount,
                                state="reserved",
                                reused_existing=True,
                            )

                    if dialect == "postgresql":
                        await session.execute(
                            select(QuotaLedger).where(QuotaLedger.id == ledger_id).with_for_update()
                        )

                    # Atomic single-statement budget + concurrency check
                    upd = (
                        update(QuotaLedger)
                        .where(
                            QuotaLedger.id == ledger_id,
                            (
                                QuotaLedger.app_observed_usage
                                + QuotaLedger.reserved_usage
                                + QuotaLedger.unknown_reconcile_usage
                                + amount
                            )
                            <= QuotaLedger.budget_limit,
                            QuotaLedger.active_in_flight < QuotaLedger.max_concurrent,
                        )
                        .values(
                            reserved_usage=QuotaLedger.reserved_usage + amount,
                            active_in_flight=QuotaLedger.active_in_flight + 1,
                            updated_at=now,
                        )
                    )
                    res = await session.execute(upd)
                    if res.rowcount != 1:
                        ledger_snap = (
                            await session.execute(select(QuotaLedger).where(QuotaLedger.id == ledger_id))
                        ).scalar_one()
                        if ledger_snap.active_in_flight >= ledger_snap.max_concurrent:
                            raise QuotaConcurrencyError()
                        raise QuotaExhaustedError()

                    res_id = uuid7_str()
                    session.add(
                        QuotaReservation(
                            id=res_id,
                            ledger_id=ledger_id,
                            user_id=user_id,
                            job_id=job_id,
                            usage_event_key=usage_event_key,
                            amount=amount,
                            state="reserved",
                            dispatch_started_at=None,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    return ReservationHandle(
                        reservation_id=res_id,
                        ledger_id=ledger_id,
                        usage_event_key=usage_event_key,
                        amount=amount,
                        state="reserved",
                        reused_existing=False,
                    )

    async def mark_dispatch_started(self, reservation_id: str) -> None:
        now = utc_now()
        async with self._local_lock:
            async with self._session_factory() as session:
                async with session.begin():
                    r = (
                        await session.execute(
                            select(QuotaReservation).where(QuotaReservation.id == reservation_id)
                        )
                    ).scalar_one()
                    if r.state == "reserved" and r.dispatch_started_at is None:
                        r.dispatch_started_at = now
                        r.updated_at = now

    async def commit_usage(
        self,
        reservation_id: str,
        *,
        actual_units: int | None = None,
        provider_reported_units: int | None = None,
    ) -> None:
        now = utc_now()
        async with self._local_lock:
            async with self._session_factory() as session:
                async with session.begin():
                    r = (
                        await session.execute(
                            select(QuotaReservation).where(QuotaReservation.id == reservation_id)
                        )
                    ).scalar_one()
                    if r.state == "committed":
                        return
                    if r.state != "reserved":
                        raise QuotaError("invalid_reservation_state", f"Cannot commit reservation in state {r.state!r}.")

                    ledger = (
                        await session.execute(select(QuotaLedger).where(QuotaLedger.id == r.ledger_id))
                    ).scalar_one()
                    charged = r.amount if actual_units is None else min(r.amount, max(0, actual_units))
                    ledger.reserved_usage -= r.amount
                    ledger.app_observed_usage += charged
                    if provider_reported_units is not None:
                        ledger.provider_reported_usage = (ledger.provider_reported_usage or 0) + provider_reported_units
                    ledger.active_in_flight = max(0, ledger.active_in_flight - 1)
                    ledger.updated_at = now

                    r.state = "committed"
                    r.updated_at = now

                    session.add(
                        UsageEvent(
                            usage_event_id=r.usage_event_key,
                            ledger_id=ledger.id,
                            reservation_id=r.id,
                            user_id=r.user_id,
                            modality_meter=ledger.modality_meter,
                            app_observed_units=charged,
                            provider_reported_units=provider_reported_units,
                            created_at=now,
                        )
                    )

    async def reconcile_failure_or_crash(
        self,
        reservation_id: str,
        *,
        auth_rejected_401_403: bool = False,
    ) -> str:
        """Reconcile interrupted reservation honestly:
        - If `dispatch_started_at is None` (crashed BEFORE outbound provider call) or `401/403` auth halt:
          releases `reserved_usage` cleanly (`released_pre_dispatch` / `provider_auth_halted`).
        - If `dispatch_started_at is not None` (timeout / 5xx / crash AFTER outbound request left process):
          transitions to `reconcile_pending_unknown_usage` and holds `unknown_reconcile_usage` (ZERO blind refund!).
        """
        now = utc_now()
        async with self._local_lock:
            async with self._session_factory() as session:
                async with session.begin():
                    r = (
                        await session.execute(
                            select(QuotaReservation).where(QuotaReservation.id == reservation_id)
                        )
                    ).scalar_one()
                    if r.state != "reserved":
                        return r.state

                    ledger = (
                        await session.execute(select(QuotaLedger).where(QuotaLedger.id == r.ledger_id))
                    ).scalar_one()

                    ledger.reserved_usage -= r.amount
                    ledger.active_in_flight = max(0, ledger.active_in_flight - 1)
                    ledger.updated_at = now

                    if auth_rejected_401_403:
                        r.state = "provider_auth_halted"
                    elif r.dispatch_started_at is None:
                        r.state = "released_pre_dispatch"
                    else:
                        ledger.unknown_reconcile_usage += r.amount
                        r.state = "reconcile_pending_unknown_usage"

                    r.updated_at = now
                    return r.state

    async def get_ledger_snapshot(self, ledger_id: int) -> dict[str, int | str | None]:
        async with self._session_factory() as session:
            ledger = (
                await session.execute(select(QuotaLedger).where(QuotaLedger.id == ledger_id))
            ).scalar_one()
            return {
                "ledger_id": int(ledger.id),
                "stable_resource_key": ledger.stable_resource_key,
                "modality_meter": ledger.modality_meter,
                "period_bucket": ledger.period_bucket,
                "budget_limit": ledger.budget_limit,
                "app_observed_usage": ledger.app_observed_usage,
                "reserved_usage": ledger.reserved_usage,
                "unknown_reconcile_usage": ledger.unknown_reconcile_usage,
                "provider_reported_usage": ledger.provider_reported_usage,
                "active_in_flight": ledger.active_in_flight,
                "reset_at": ledger.reset_at.isoformat() if ledger.reset_at else None,
            }
