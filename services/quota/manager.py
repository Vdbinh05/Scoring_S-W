"""Atomic quota reservation, concurrency cap, overage accounting, and pre/post-dispatch timeout reconciliation (`#20 B4`, `BE-007`, `BE-008`).

Guarantees:
1. Metered by `(stable_resource_key, modality_meter, period_bucket, user_id)` — NEVER hashes raw API secrets!
2. Separate `modality_meter`s: `writing_text`, `tts_audio`, `speech_audio`.
3. `app_observed_usage` tracked distinctly from `provider_reported_usage`; `reset_at=None` (`unknown`) supported.
4. Decoupled admission cap vs post-dispatch actual/overage recording (`BE-007`):
   - Admission (`reserve`) enforces `app_observed_usage + reserved_usage + unknown_reconcile_usage + amount <= budget_limit`.
   - Settlement (`commit_usage`) records full `actual_units` (`0`, `< amount`, `> amount`, or `> budget_limit` overage)
     and releases exact reserved `amount` without clipping. Subsequent `reserve()` calls are blocked whenever observed
     + reserved + unknown usage meets or exceeds `budget_limit`.
5. Multi-process DB-transactional atomicity (`BE-008`):
   - Zero reliance on in-process `asyncio.Lock`.
   - Consistent lock ordering (`QuotaLedger` row `FOR UPDATE` on PostgreSQL first, then conditional atomic `UPDATE`
     on `QuotaReservation` + atomic SQL delta `UPDATE` on `QuotaLedger`), preventing lost updates and deadlocks under
     PostgreSQL Read Committed across worker processes.
6. Pre-dispatch failure (`dispatch_started_at is None`): cleanly releases `reserved_usage` (`released_pre_dispatch`) with 0 charge.
7. Post-dispatch timeout / network error / crash (`dispatch_started_at is not None`): transitions to
   `reconcile_pending_unknown_usage` (`unknown_reconcile_usage += amount`) — NEVER blindly refunds quota!
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from app.db.models import AssessmentJob, QuotaLedger, QuotaReservation, UsageEvent
from app.ids import utc_now, uuid7_str
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

VALID_MODALITY_METERS: tuple[str, ...] = (
    "writing_text",
    "tts_audio",
    "speech_audio",
    "speech_stt_audio",
    "speech_pa_audio",
)
ModalityMeter = Literal[
    "writing_text",
    "tts_audio",
    "speech_audio",
    "speech_stt_audio",
    "speech_pa_audio",
]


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


def _validate_non_neg_int(value: int | None, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be an integer >= 0")
    return int(value)


def lease_nonce_from_token(lease_token: str | None) -> str:
    """Derive a deterministic 16-hex-char per-claim nonce from `lease_token` (`VARCHAR(128)` safe)."""
    cleaned = (lease_token or "").strip()
    if not cleaned:
        return ""
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:16]


class QuotaManager:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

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
        if modality_meter not in VALID_MODALITY_METERS:
            raise ValueError(f"Unsupported modality_meter {modality_meter!r}; expected one of {VALID_MODALITY_METERS}.")
        now = utc_now()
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
                ledger_id = (
                    await session.execute(
                        select(QuotaLedger.id).where(
                            QuotaLedger.stable_resource_key == stable_resource_key,
                            QuotaLedger.modality_meter == modality_meter,
                            QuotaLedger.period_bucket == period_bucket,
                            QuotaLedger.user_id == user_id,
                        )
                    )
                ).scalar_one()
                return int(ledger_id)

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
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 1:
            raise ValueError("amount must be >= 1")
        now = utc_now()

        try:
            async with self._session_factory() as session:
                async with session.begin():
                    dialect = session.bind.dialect.name if session.bind is not None else "sqlite"

                    # Consistent lock hierarchy on PostgreSQL: lock QuotaLedger(ledger_id) FIRST!
                    if dialect == "postgresql":
                        await session.execute(
                            select(QuotaLedger.id).where(QuotaLedger.id == ledger_id).with_for_update()
                        )

                    existing_stmt = select(QuotaReservation).where(
                        QuotaReservation.usage_event_key == usage_event_key
                    )
                    if dialect == "postgresql":
                        existing_stmt = existing_stmt.with_for_update()
                    existing = (await session.execute(existing_stmt)).scalar_one_or_none()

                    if existing is not None:
                        if (
                            existing.user_id != user_id
                            or existing.ledger_id != ledger_id
                            or existing.amount != amount
                        ):
                            raise QuotaError(
                                "usage_event_key_conflict",
                                "usage_event_key conflicts with existing user, quota ledger, or reserved amount.",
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
                            claim_res = await session.execute(
                                update(QuotaReservation)
                                .where(
                                    QuotaReservation.id == existing.id,
                                    QuotaReservation.state == "reconcile_pending_unknown_usage",
                                )
                                .values(
                                    state="reserved",
                                    dispatch_started_at=None,
                                    updated_at=now,
                                )
                                .execution_options(synchronize_session=False)
                            )
                            if claim_res.rowcount != 1:
                                raise QuotaConcurrencyError()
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
                                .execution_options(synchronize_session=False)
                            )
                            res_reuse = await session.execute(upd_reuse)
                            if res_reuse.rowcount != 1:
                                raise QuotaConcurrencyError()
                            return ReservationHandle(
                                reservation_id=existing.id,
                                ledger_id=existing.ledger_id,
                                usage_event_key=existing.usage_event_key,
                                amount=existing.amount,
                                state="reserved",
                                reused_existing=True,
                            )
                        if existing.state == "released_pre_dispatch":
                            claim_pre = await session.execute(
                                update(QuotaReservation)
                                .where(
                                    QuotaReservation.id == existing.id,
                                    QuotaReservation.state == "released_pre_dispatch",
                                )
                                .values(
                                    state="reserved",
                                    dispatch_started_at=None,
                                    updated_at=now,
                                )
                                .execution_options(synchronize_session=False)
                            )
                            if claim_pre.rowcount != 1:
                                raise QuotaConcurrencyError()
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
                                .execution_options(synchronize_session=False)
                            )
                            res_reacq = await session.execute(upd_reacq)
                            if res_reacq.rowcount != 1:
                                ledger_snap = (
                                    await session.execute(
                                        select(QuotaLedger)
                                        .where(QuotaLedger.id == ledger_id)
                                        .execution_options(populate_existing=True)
                                    )
                                ).scalar_one()
                                total_committed_or_held = (
                                    ledger_snap.app_observed_usage
                                    + ledger_snap.reserved_usage
                                    + ledger_snap.unknown_reconcile_usage
                                )
                                if total_committed_or_held + existing.amount > ledger_snap.budget_limit:
                                    raise QuotaExhaustedError()
                                if ledger_snap.active_in_flight >= ledger_snap.max_concurrent:
                                    raise QuotaConcurrencyError()
                                raise QuotaExhaustedError()
                            return ReservationHandle(
                                reservation_id=existing.id,
                                ledger_id=existing.ledger_id,
                                usage_event_key=existing.usage_event_key,
                                amount=existing.amount,
                                state="reserved",
                                reused_existing=True,
                            )

                    # Atomic single-statement budget + concurrency admission gate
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
                        .execution_options(synchronize_session=False)
                    )
                    res = await session.execute(upd)
                    if res.rowcount != 1:
                        ledger_snap = (
                            await session.execute(
                                select(QuotaLedger)
                                .where(QuotaLedger.id == ledger_id)
                                .execution_options(populate_existing=True)
                            )
                        ).scalar_one()
                        total_committed_or_held = (
                            ledger_snap.app_observed_usage
                            + ledger_snap.reserved_usage
                            + ledger_snap.unknown_reconcile_usage
                        )
                        if total_committed_or_held + amount > ledger_snap.budget_limit:
                            raise QuotaExhaustedError()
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
        except IntegrityError as exc:
            # Handle race where two non-FOR-UPDATE sessions inserted identical usage_event_key concurrently
            async with self._session_factory() as session:
                raced = (
                    await session.execute(
                        select(QuotaReservation).where(QuotaReservation.usage_event_key == usage_event_key)
                    )
                ).scalar_one_or_none()
                if raced is not None:
                    if raced.user_id != user_id or raced.ledger_id != ledger_id or raced.amount != amount:
                        raise QuotaError(
                            "usage_event_key_conflict",
                            "usage_event_key conflicts with existing user, quota ledger, or reserved amount.",
                        ) from exc
                    if raced.state in {"reserved", "committed"}:
                        return ReservationHandle(
                            reservation_id=raced.id,
                            ledger_id=raced.ledger_id,
                            usage_event_key=raced.usage_event_key,
                            amount=raced.amount,
                            state=raced.state,
                            reused_existing=True,
                        )
            raise

    async def mark_dispatch_started(self, reservation_id: str) -> None:
        now = utc_now()
        async with self._session_factory() as session:
            async with session.begin():
                upd = await session.execute(
                    update(QuotaReservation)
                    .where(
                        QuotaReservation.id == reservation_id,
                        QuotaReservation.state == "reserved",
                        QuotaReservation.dispatch_started_at.is_(None),
                    )
                    .values(dispatch_started_at=now, updated_at=now)
                    .execution_options(synchronize_session=False)
                )
                if upd.rowcount != 1:
                    row = (
                        await session.execute(
                            select(
                                QuotaReservation.state,
                                QuotaReservation.dispatch_started_at,
                            ).where(QuotaReservation.id == reservation_id)
                        )
                    ).one()
                    if row.state == "reserved" and row.dispatch_started_at is not None:
                        return
                    raise QuotaError(
                        "invalid_reservation_state",
                        f"Cannot mark dispatch started for reservation in state {row.state!r}.",
                    )

    async def commit_usage(
        self,
        reservation_id: str,
        *,
        actual_units: int | None = None,
        provider_reported_units: int | None = None,
    ) -> None:
        validated_actual = _validate_non_neg_int(actual_units, "actual_units")
        validated_provider = _validate_non_neg_int(provider_reported_units, "provider_reported_units")
        now = utc_now()

        async with self._session_factory() as session:
            async with session.begin():
                dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
                r_meta = (
                    await session.execute(
                        select(QuotaReservation).where(QuotaReservation.id == reservation_id)
                    )
                ).scalar_one()
                res_id_val = str(r_meta.id)
                ledger_id_val = int(r_meta.ledger_id)
                user_id_val = str(r_meta.user_id)
                usage_key_val = str(r_meta.usage_event_key)
                res_amount = int(r_meta.amount)

                # Consistent lock hierarchy on PostgreSQL: lock QuotaLedger(ledger_id_val) FIRST!
                if dialect == "postgresql":
                    await session.execute(
                        select(QuotaLedger.id).where(QuotaLedger.id == ledger_id_val).with_for_update()
                    )

                upd_res = await session.execute(
                    update(QuotaReservation)
                    .where(
                        QuotaReservation.id == reservation_id,
                        QuotaReservation.state == "reserved",
                    )
                    .values(state="committed", updated_at=now)
                    .execution_options(synchronize_session=False)
                )
                if upd_res.rowcount != 1:
                    latest = (
                        await session.execute(
                            select(QuotaReservation)
                            .where(QuotaReservation.id == reservation_id)
                            .execution_options(populate_existing=True)
                        )
                    ).scalar_one()
                    if latest.state == "committed":
                        return
                    raise QuotaError(
                        "invalid_reservation_state",
                        f"Cannot commit reservation in state {latest.state!r}.",
                    )

                charged = res_amount if validated_actual is None else validated_actual
                ledger_modality = (
                    await session.execute(
                        select(QuotaLedger.modality_meter).where(QuotaLedger.id == ledger_id_val)
                    )
                ).scalar_one()

                ledger_values: dict[str, Any] = {
                    "reserved_usage": QuotaLedger.reserved_usage - res_amount,
                    "app_observed_usage": QuotaLedger.app_observed_usage + charged,
                    "active_in_flight": case(
                        (QuotaLedger.active_in_flight > 0, QuotaLedger.active_in_flight - 1),
                        else_=0,
                    ),
                    "updated_at": now,
                }
                if validated_provider is not None:
                    ledger_values["provider_reported_usage"] = (
                        func.coalesce(QuotaLedger.provider_reported_usage, 0) + validated_provider
                    )

                upd_ledger = await session.execute(
                    update(QuotaLedger)
                    .where(
                        QuotaLedger.id == ledger_id_val,
                        QuotaLedger.reserved_usage >= res_amount,
                    )
                    .values(**ledger_values)
                    .execution_options(synchronize_session=False)
                )
                if upd_ledger.rowcount != 1:
                    raise QuotaError(
                        "ledger_invariant_violation",
                        "Ledger reserved_usage underflow prevented during atomic commit.",
                    )

                session.add(
                    UsageEvent(
                        usage_event_id=usage_key_val,
                        ledger_id=ledger_id_val,
                        reservation_id=res_id_val,
                        user_id=user_id_val,
                        modality_meter=ledger_modality,
                        app_observed_units=charged,
                        provider_reported_units=validated_provider,
                        created_at=now,
                    )
                )

    async def release_pre_dispatch(self, reservation_id: str) -> str:
        """Release reservation ONLY if outbound dispatch has strictly NOT started (`dispatch_started_at IS NULL`)."""
        now = utc_now()
        async with self._session_factory() as session:
            async with session.begin():
                dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
                r_meta = (
                    await session.execute(
                        select(QuotaReservation).where(QuotaReservation.id == reservation_id)
                    )
                ).scalar_one()
                ledger_id_val = int(r_meta.ledger_id)
                res_amount = int(r_meta.amount)

                if dialect == "postgresql":
                    await session.execute(
                        select(QuotaLedger.id).where(QuotaLedger.id == ledger_id_val).with_for_update()
                    )

                upd_pre = await session.execute(
                    update(QuotaReservation)
                    .where(
                        QuotaReservation.id == reservation_id,
                        QuotaReservation.state == "reserved",
                        QuotaReservation.dispatch_started_at.is_(None),
                    )
                    .values(state="released_pre_dispatch", updated_at=now)
                    .execution_options(synchronize_session=False)
                )
                if upd_pre.rowcount != 1:
                    latest = (
                        await session.execute(
                            select(QuotaReservation)
                            .where(QuotaReservation.id == reservation_id)
                            .execution_options(populate_existing=True)
                        )
                    ).scalar_one()
                    if latest.state == "released_pre_dispatch":
                        return "released_pre_dispatch"
                    if latest.dispatch_started_at is not None:
                        raise QuotaError(
                            "post_dispatch_release_forbidden",
                            "Cannot release reservation pre-dispatch after mark_dispatch_started.",
                        )
                    raise QuotaError(
                        "invalid_reservation_state",
                        f"Cannot release reservation pre-dispatch from state {latest.state!r}.",
                    )

                upd_ledger = await session.execute(
                    update(QuotaLedger)
                    .where(
                        QuotaLedger.id == ledger_id_val,
                        QuotaLedger.reserved_usage >= res_amount,
                    )
                    .values(
                        reserved_usage=QuotaLedger.reserved_usage - res_amount,
                        active_in_flight=case(
                            (QuotaLedger.active_in_flight > 0, QuotaLedger.active_in_flight - 1),
                            else_=0,
                        ),
                        updated_at=now,
                    )
                    .execution_options(synchronize_session=False)
                )
                if upd_ledger.rowcount != 1:
                    raise QuotaError(
                        "ledger_invariant_violation",
                        "Ledger reserved_usage underflow prevented during pre-dispatch release.",
                    )
                return "released_pre_dispatch"

    async def halt_on_provider_auth_error(self, reservation_id: str) -> str:
        """Permanently halt reservation lineage after upstream 401/403 authentication rejection."""
        return await self.reconcile_failure_or_crash(reservation_id, auth_rejected_401_403=True)

    async def reconcile_failure_or_crash(
        self,
        reservation_id: str,
        *,
        auth_rejected_401_403: bool = False,
    ) -> str:
        """Reconcile interrupted reservation honestly with atomic DB state transitions:
        - Linearization point (`C13-BE-03`): acquiring `QuotaLedger` `FOR UPDATE` + conditional `UPDATE` CAS on
          `QuotaReservation(state='reserved')`. All Core `UPDATE`s use `synchronize_session=False` and post-CAS
          reads use `populate_existing=True` (never stale ORM identity map).
        - If `auth_rejected_401_403`: transitions to `provider_auth_halted`.
        - If `dispatch_started_at is None` (crashed BEFORE outbound provider call):
          releases `reserved_usage` cleanly (`released_pre_dispatch`).
        - If `dispatch_started_at is not None` (timeout / network error / crash AFTER outbound request left process):
          transitions to `reconcile_pending_unknown_usage` and holds `unknown_reconcile_usage` (ZERO blind refund!).
        """
        now = utc_now()
        async with self._session_factory() as session:
            async with session.begin():
                dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
                r_meta = (
                    await session.execute(
                        select(QuotaReservation).where(QuotaReservation.id == reservation_id)
                    )
                ).scalar_one()
                ledger_id_val = int(r_meta.ledger_id)
                res_amount = int(r_meta.amount)

                if dialect == "postgresql":
                    await session.execute(
                        select(QuotaLedger.id).where(QuotaLedger.id == ledger_id_val).with_for_update()
                    )

                if auth_rejected_401_403:
                    upd_auth = await session.execute(
                        update(QuotaReservation)
                        .where(
                            QuotaReservation.id == reservation_id,
                            QuotaReservation.state == "reserved",
                        )
                        .values(state="provider_auth_halted", updated_at=now)
                        .execution_options(synchronize_session=False)
                    )
                    if upd_auth.rowcount == 1:
                        upd_ledger = await session.execute(
                            update(QuotaLedger)
                            .where(
                                QuotaLedger.id == ledger_id_val,
                                QuotaLedger.reserved_usage >= res_amount,
                            )
                            .values(
                                reserved_usage=QuotaLedger.reserved_usage - res_amount,
                                active_in_flight=case(
                                    (QuotaLedger.active_in_flight > 0, QuotaLedger.active_in_flight - 1),
                                    else_=0,
                                ),
                                updated_at=now,
                            )
                            .execution_options(synchronize_session=False)
                        )
                        if upd_ledger.rowcount != 1:
                            raise QuotaError(
                                "ledger_invariant_violation",
                                "Ledger reserved_usage underflow prevented during auth-halt reconciliation.",
                            )
                        return "provider_auth_halted"
                else:
                    upd_post = await session.execute(
                        update(QuotaReservation)
                        .where(
                            QuotaReservation.id == reservation_id,
                            QuotaReservation.state == "reserved",
                            QuotaReservation.dispatch_started_at.is_not(None),
                        )
                        .values(state="reconcile_pending_unknown_usage", updated_at=now)
                        .execution_options(synchronize_session=False)
                    )
                    if upd_post.rowcount == 1:
                        upd_ledger = await session.execute(
                            update(QuotaLedger)
                            .where(
                                QuotaLedger.id == ledger_id_val,
                                QuotaLedger.reserved_usage >= res_amount,
                            )
                            .values(
                                reserved_usage=QuotaLedger.reserved_usage - res_amount,
                                unknown_reconcile_usage=QuotaLedger.unknown_reconcile_usage + res_amount,
                                active_in_flight=case(
                                    (QuotaLedger.active_in_flight > 0, QuotaLedger.active_in_flight - 1),
                                    else_=0,
                                ),
                                updated_at=now,
                            )
                            .execution_options(synchronize_session=False)
                        )
                        if upd_ledger.rowcount != 1:
                            raise QuotaError(
                                "ledger_invariant_violation",
                                "Ledger reserved_usage underflow prevented during post-dispatch reconciliation.",
                            )
                        return "reconcile_pending_unknown_usage"

                    upd_pre = await session.execute(
                        update(QuotaReservation)
                        .where(
                            QuotaReservation.id == reservation_id,
                            QuotaReservation.state == "reserved",
                            QuotaReservation.dispatch_started_at.is_(None),
                        )
                        .values(state="released_pre_dispatch", updated_at=now)
                        .execution_options(synchronize_session=False)
                    )
                    if upd_pre.rowcount == 1:
                        upd_ledger = await session.execute(
                            update(QuotaLedger)
                            .where(
                                QuotaLedger.id == ledger_id_val,
                                QuotaLedger.reserved_usage >= res_amount,
                            )
                            .values(
                                reserved_usage=QuotaLedger.reserved_usage - res_amount,
                                active_in_flight=case(
                                    (QuotaLedger.active_in_flight > 0, QuotaLedger.active_in_flight - 1),
                                    else_=0,
                                ),
                                updated_at=now,
                            )
                            .execution_options(synchronize_session=False)
                        )
                        if upd_ledger.rowcount != 1:
                            raise QuotaError(
                                "ledger_invariant_violation",
                                "Ledger reserved_usage underflow prevented during pre-dispatch reconciliation.",
                            )
                        return "released_pre_dispatch"

                latest = (
                    await session.execute(
                        select(QuotaReservation)
                        .where(QuotaReservation.id == reservation_id)
                        .execution_options(populate_existing=True)
                    )
                ).scalar_one()
                return str(latest.state)

    async def reconcile_job_reservations_in_session(
        self,
        session: AsyncSession,
        *,
        job_id: str,
        attempt_count: int | None = None,
        now: datetime,
        lease_owner: str | None = None,
    ) -> bool:
        """Atomically reconcile all in-flight `reserved` rows for `job_id` within an active transaction
        (caller must already hold `AssessmentJob` lock if applicable) and return `True` if ANY reservation
        for `job_id` entered post-dispatch ambiguity (`dispatch_started_at IS NOT NULL`) or already consumed
        non-zero units on the active claim (`attempt_count` + `lease_owner`).
        """
        dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
        ledger_ids = sorted(
            {
                int(lid)
                for lid in (
                    await session.execute(
                        select(QuotaReservation.ledger_id).where(QuotaReservation.job_id == job_id)
                    )
                )
                .scalars()
                .all()
            }
        )
        if dialect == "postgresql" and ledger_ids:
            await session.execute(
                select(QuotaLedger.id)
                .where(QuotaLedger.id.in_(ledger_ids))
                .order_by(QuotaLedger.id.asc())
                .with_for_update()
            )

        res_stmt = (
            select(QuotaReservation)
            .where(QuotaReservation.job_id == job_id)
            .order_by(QuotaReservation.ledger_id.asc(), QuotaReservation.id.asc())
            .execution_options(populate_existing=True)
        )
        if dialect == "postgresql":
            res_stmt = res_stmt.with_for_update()
        reservations = list((await session.execute(res_stmt)).scalars().all())

        had_post_dispatch = False
        lease_nonce = lease_nonce_from_token(lease_owner)
        leased_attempt_prefix = (
            f"job:{job_id}:att:{attempt_count}:lease:{lease_nonce}:"
            if (attempt_count is not None and lease_nonce)
            else None
        )
        legacy_attempt_prefix = f"job:{job_id}:att:{attempt_count}:" if attempt_count is not None else None

        for r_meta in reservations:
            if r_meta.state == "reserved":
                if r_meta.dispatch_started_at is not None:
                    upd_post = await session.execute(
                        update(QuotaReservation)
                        .where(
                            QuotaReservation.id == r_meta.id,
                            QuotaReservation.state == "reserved",
                            QuotaReservation.dispatch_started_at.is_not(None),
                        )
                        .values(state="reconcile_pending_unknown_usage", updated_at=now)
                        .execution_options(synchronize_session=False)
                    )
                    if upd_post.rowcount == 1:
                        upd_ledger = await session.execute(
                            update(QuotaLedger)
                            .where(
                                QuotaLedger.id == r_meta.ledger_id,
                                QuotaLedger.reserved_usage >= r_meta.amount,
                            )
                            .values(
                                reserved_usage=QuotaLedger.reserved_usage - r_meta.amount,
                                unknown_reconcile_usage=QuotaLedger.unknown_reconcile_usage + r_meta.amount,
                                active_in_flight=case(
                                    (QuotaLedger.active_in_flight > 0, QuotaLedger.active_in_flight - 1),
                                    else_=0,
                                ),
                                updated_at=now,
                            )
                            .execution_options(synchronize_session=False)
                        )
                        if upd_ledger.rowcount != 1:
                            raise QuotaError(
                                "ledger_invariant_violation",
                                "Ledger reserved_usage underflow prevented during post-dispatch job reconciliation.",
                            )
                    had_post_dispatch = True
                else:
                    upd_pre = await session.execute(
                        update(QuotaReservation)
                        .where(
                            QuotaReservation.id == r_meta.id,
                            QuotaReservation.state == "reserved",
                            QuotaReservation.dispatch_started_at.is_(None),
                        )
                        .values(state="released_pre_dispatch", updated_at=now)
                        .execution_options(synchronize_session=False)
                    )
                    if upd_pre.rowcount == 1:
                        upd_ledger = await session.execute(
                            update(QuotaLedger)
                            .where(
                                QuotaLedger.id == r_meta.ledger_id,
                                QuotaLedger.reserved_usage >= r_meta.amount,
                            )
                            .values(
                                reserved_usage=QuotaLedger.reserved_usage - r_meta.amount,
                                active_in_flight=case(
                                    (QuotaLedger.active_in_flight > 0, QuotaLedger.active_in_flight - 1),
                                    else_=0,
                                ),
                                updated_at=now,
                            )
                            .execution_options(synchronize_session=False)
                        )
                        if upd_ledger.rowcount != 1:
                            raise QuotaError(
                                "ledger_invariant_violation",
                                "Ledger reserved_usage underflow prevented during pre-dispatch job reconciliation.",
                            )
            elif r_meta.state in {"reconcile_pending_unknown_usage", "provider_auth_halted"}:
                had_post_dispatch = True
            elif r_meta.state == "committed" and attempt_count is not None:
                matches_active_claim = (
                    r_meta.usage_event_key.startswith(leased_attempt_prefix)
                    if (leased_attempt_prefix is not None and ":lease:" in r_meta.usage_event_key)
                    else (legacy_attempt_prefix is not None and r_meta.usage_event_key.startswith(legacy_attempt_prefix))
                )
                if matches_active_claim:
                    ev_units = (
                        await session.execute(
                            select(UsageEvent.app_observed_units).where(UsageEvent.reservation_id == r_meta.id)
                        )
                    ).scalar_one_or_none()
                    if ev_units is not None and int(ev_units) > 0:
                        had_post_dispatch = True

        return had_post_dispatch

    async def reconcile_job_reservations(
        self,
        job_id: str,
        *,
        expected_lease_owner: str | None = None,
    ) -> list[str]:
        """Atomically reconcile in-flight `reserved` quota reservations for `job_id` while refusing
        to touch reservations belonging to an active unmatching `processing` lease (`CHAL-12-P2-B-02`).
        """
        now = utc_now()
        async with self._session_factory() as session:
            async with session.begin():
                dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
                job_stmt = select(AssessmentJob).where(AssessmentJob.id == job_id)
                if dialect == "postgresql":
                    job_stmt = job_stmt.with_for_update()
                job_row = (await session.execute(job_stmt)).scalar_one_or_none()
                if job_row is not None and job_row.state == "processing":
                    if expected_lease_owner is None or job_row.lease_owner != expected_lease_owner:
                        return []

                target_ids = sorted(
                    str(rid)
                    for rid in (
                        await session.execute(
                            select(QuotaReservation.id).where(
                                QuotaReservation.job_id == job_id,
                                QuotaReservation.state == "reserved",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                if not target_ids:
                    return []

                await self.reconcile_job_reservations_in_session(
                    session,
                    job_id=job_id,
                    attempt_count=job_row.attempt_count if job_row is not None else None,
                    now=now,
                    lease_owner=expected_lease_owner,
                )
                rows = (
                    await session.execute(
                        select(QuotaReservation.state)
                        .where(QuotaReservation.id.in_(target_ids))
                        .order_by(QuotaReservation.id.asc())
                    )
                ).scalars().all()
                return [str(s) for s in rows]

    async def reconcile_orphaned_reservations(self) -> list[str]:
        """Idempotently sweep any `QuotaReservation(state='reserved')` linked to a non-`processing`
        (or missing) `AssessmentJob`, preventing leaked `reserved_usage` or `active_in_flight` slots
        after partial crashes (`BE-12-004`).
        """
        async with self._session_factory() as session:
            orphan_ids = list(
                (
                    await session.execute(
                        select(QuotaReservation.id)
                        .outerjoin(AssessmentJob, QuotaReservation.job_id == AssessmentJob.id)
                        .where(
                            QuotaReservation.state == "reserved",
                            QuotaReservation.job_id.is_not(None),
                            or_(AssessmentJob.id.is_(None), AssessmentJob.state != "processing"),
                        )
                    )
                )
                .scalars()
                .all()
            )
        states: list[str] = []
        for rid in orphan_ids:
            states.append(await self.reconcile_failure_or_crash(rid))
        return states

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
                "overage_usage": ledger.overage_usage,
                "provider_reported_usage": ledger.provider_reported_usage,
                "active_in_flight": ledger.active_in_flight,
                "reset_at": ledger.reset_at.isoformat() if ledger.reset_at else None,
            }
