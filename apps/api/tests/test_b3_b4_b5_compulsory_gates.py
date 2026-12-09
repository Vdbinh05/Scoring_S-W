"""Compulsory Milestone B3, B4, and B5 verification gate tests (`#20`)."""
from __future__ import annotations

import asyncio
import base64
import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from app._paths import REPO_ROOT
from app.cli import seed_ephemeral_dev_users
from app.config import Settings
from app.db.base import Base
from app.db.models import Assessment, AssessmentJob, ByokConnection, Submission
from app.ids import utc_now, uuid7_str
from app.main import create_app
from app.security import sha256_hex
from sqlalchemy import select
from tests.conftest import authenticate_client

from services.benchmark.cli import run_benchmark
from services.benchmark.metrics import (
    BenchmarkItemRecord,
    compute_paired_accuracy_block,
    compute_quadratic_weighted_kappa,
    render_benchmark_markdown,
    summarize_benchmark_run,
)
from services.benchmark.validator import (
    ManifestValidationError,
    load_and_validate_manifest,
)
from services.byok.vault import (
    ByokOwnershipError,
    ByokPolicyError,
    ByokSsrfBlockedError,
    ByokTamperError,
    ByokVaultService,
    validate_azure_speech_endpoint,
)
from services.quota.manager import (
    QuotaConcurrencyError,
    QuotaExhaustedError,
    QuotaManager,
    ReservationHandle,
)
from services.scoring.speaking_guards import (
    LinearAzureMappingForbiddenError,
    RawTranscriptSegment,
    build_transcript_pair,
    evaluate_speaking_submission_guards,
    reject_linear_azure_score_mapping,
)
from services.scoring.writing_composite import (
    compute_full_writing_composite,
    evaluate_academic_task1_visual_guard,
    evaluate_gt_task1_register,
)


# ==============================================================================
# MILESTONE B3 — Benchmark Manifest Leakage, Hand-Computed Metrics & Honesty
# ==============================================================================
@pytest.mark.unit
def test_b3_manifest_validator_blocks_writer_prompt_and_duplicate_split_leakage(tmp_path: Path) -> None:
    canonical_manifest_path = REPO_ROOT / "datasets" / "synthetic" / "task2_benchmark_manifest.json"
    valid_doc = load_and_validate_manifest(canonical_manifest_path)
    assert len(valid_doc["items"]) == 3

    # 1. Writer group leakage between development and locked_test -> rejected
    leaked_writer = json.loads(canonical_manifest_path.read_text(encoding="utf-8"))
    leaked_writer["items"][2]["writer_group"] = leaked_writer["items"][0]["writer_group"]
    p1 = tmp_path / "leak_writer.json"
    p1.write_text(json.dumps(leaked_writer), encoding="utf-8")
    with pytest.raises(ManifestValidationError, match="writer_group"):
        load_and_validate_manifest(p1)

    # 2. Prompt group leakage -> rejected
    leaked_prompt = json.loads(canonical_manifest_path.read_text(encoding="utf-8"))
    leaked_prompt["items"][2]["prompt_group"] = leaked_prompt["items"][0]["prompt_group"]
    p2 = tmp_path / "leak_prompt.json"
    p2.write_text(json.dumps(leaked_prompt), encoding="utf-8")
    with pytest.raises(ManifestValidationError, match="prompt_group"):
        load_and_validate_manifest(p2)

    # 3. Near-duplicate / exact answer leakage -> rejected
    leaked_dup = json.loads(canonical_manifest_path.read_text(encoding="utf-8"))
    leaked_dup["items"][2]["answer"] = leaked_dup["items"][0]["answer"] + " Extra word."
    p3 = tmp_path / "leak_dup.json"
    p3.write_text(json.dumps(leaked_dup), encoding="utf-8")
    with pytest.raises(ManifestValidationError, match="duplicate"):
        load_and_validate_manifest(p3)

    # 4. Self-report or synthetic item attempting to claim human_labels -> rejected!
    fake_human = json.loads(canonical_manifest_path.read_text(encoding="utf-8"))
    fake_human["items"][0]["source_kind"] = "self_report"
    fake_human["items"][0]["human_labels"] = {"overall": 7.5, "criteria": {"TR": 7.5}}
    p4 = tmp_path / "fake_human.json"
    p4.write_text(json.dumps(fake_human), encoding="utf-8")
    with pytest.raises(ManifestValidationError, match="cannot claim human_labels"):
        load_and_validate_manifest(p4)


@pytest.mark.unit
async def test_b3_hand_computed_metrics_zero_human_not_measured_and_cli_flags(tmp_path: Path) -> None:
    # 1. Hand-computed vector:
    # Pairs (pred, human): (7.0, 7.0) [diff=0], (6.5, 6.0) [diff=+0.5], (5.5, 6.5) [diff=-1.0], (8.0, 8.0) [diff=0]
    # Exact Agreement = 2/4 = 0.5000
    # Within 0.5 = 3/4 = 0.7500
    # MAE = (0 + 0.5 + 1.0 + 0) / 4 = 0.3750
    # Signed Bias = (0 + 0.5 - 1.0 + 0) / 4 = -0.1250
    # RMSE = sqrt((0 + 0.25 + 1.0 + 0) / 4) = sqrt(0.3125) = 0.5590
    # |error| >= 1.0 = 1/4 = 0.2500
    pairs = [(7.0, 7.0), (6.5, 6.0), (5.5, 6.5), (8.0, 8.0)]
    block = compute_paired_accuracy_block(pairs)
    assert block["status"] == "measured"
    assert block["exact_agreement"] == 0.5
    assert block["within_0_5"] == 0.75
    assert block["mae"] == 0.375
    assert block["signed_bias"] == -0.125
    assert block["rmse"] == 0.559
    assert block["large_error_rate_ge_1_0"] == 0.25
    assert block["qwk"] is not None and 0.6 < block["qwk"] < 1.0

    # Perfect agreement QWK == 1.0
    assert compute_quadratic_weighted_kappa([(6.0, 6.0), (7.5, 7.5), (8.5, 8.5)]) == 1.0

    # Criterion labels NEVER derived from overall when human_criteria is empty
    rec_overall_only = BenchmarkItemRecord(
        item_id="h1",
        split="calibration",
        source_kind="human_scored_sample",
        task="task2",
        execution_status="scored",
        cache_mode="live_rerun",
        quality="provisional",
        predicted_overall=7.0,
        predicted_criteria={"TR": 7.0, "CC": 7.0, "LR": 7.0, "GRA": 7.0},
        human_overall=7.0,
        human_criteria={},  # Overall only!
    )
    summary_ov_only = summarize_benchmark_run([rec_overall_only], dataset_id="ds-h1", dry_run=False)
    assert summary_ov_only["stratified"]["by_criterion"] == {}

    # 2. Zero human labels (synthetic manifest): MUST output `not_measured` / None, NEVER 0.0 or 100%!
    manifest_path = REPO_ROOT / "datasets" / "synthetic" / "task2_benchmark_manifest.json"
    cache_dir = tmp_path / "bench_cache"
    out_json = tmp_path / "bench_out.json"
    out_md = tmp_path / "bench_out.md"

    import subprocess
    import sys

    proc_dry = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "services" / "benchmark" / "cli.py"),
            "run",
            str(manifest_path),
            "--dry-run",
            "--output-json",
            str(out_json),
            "--output-md",
            str(out_md),
        ],
        cwd=str(REPO_ROOT),
        check=True,
        capture_output=True,
        text=True,
    )
    assert proc_dry.returncode == 0
    dry_doc = json.loads(out_json.read_text(encoding="utf-8"))
    assert dry_doc["accuracy_status"] == "not_measured"
    assert dry_doc["counts"]["labeled_human_count"] == 0
    assert dry_doc["counts"]["scored_count"] == 0
    assert dry_doc["overall_accuracy"]["exact_agreement"] is None
    assert "not_measured" in render_benchmark_markdown(dry_doc)

    # Run with fixture examiner + cache -> fixture_simulation=3 (live_rerun=0, BE-012), then cached rerun -> cache_hit=3, then --no-cache -> fixture_simulation=2
    run1 = await run_benchmark(manifest_path, cache_dir=cache_dir, allow_fixture_examiner=True)
    assert run1["accuracy_status"] == "not_measured"  # Always not_measured for fixture runs and 0 human labels!
    assert run1["overall_accuracy"]["mae"] is None
    assert run1["counts"]["live_rerun_count"] == 0
    assert run1["counts"]["fixture_simulation_count"] == 3
    assert run1["counts"]["cache_hit_count"] == 0

    run2_cached = await run_benchmark(manifest_path, cache_dir=cache_dir, allow_fixture_examiner=True)
    assert run2_cached["counts"]["cache_hit_count"] == 3
    assert run2_cached["counts"]["live_rerun_count"] == 0

    run3_nocache = await run_benchmark(
        manifest_path, cache_dir=cache_dir, no_cache=True, max_requests=2, allow_fixture_examiner=True
    )
    assert run3_nocache["counts"]["live_rerun_count"] == 0
    assert run3_nocache["counts"]["fixture_simulation_count"] == 2
    assert run3_nocache["counts"]["skipped_count"] == 1
    assert run3_nocache["counts"]["skip_reasons"]["max_requests_budget_reached"] == 1


# ==============================================================================
# MILESTONE B4 — Writing Task 1 / Composite & Speaking Guards
# ==============================================================================
@pytest.mark.unit
def test_b4_writing_task1_visual_guard_register_and_1_to_2_composite() -> None:
    # No chart image / visual_asset_id -> incomplete, no data confirmation!
    no_chart = evaluate_academic_task1_visual_guard(visual_asset_id=None, tentative_overall=Decimal("7.0"))
    assert no_chart.can_verify_factual_chart_numbers is False
    assert no_chart.quality == "incomplete"
    assert no_chart.overall_estimate is None

    with_chart = evaluate_academic_task1_visual_guard(
        visual_asset_id="asset-chart-001", tentative_overall=Decimal("6.5")
    )
    assert with_chart.can_verify_factual_chart_numbers is True
    assert with_chart.overall_estimate == Decimal("6.5")

    # GT Task 1 register check
    formal_res = evaluate_gt_task1_register(
        answer="Dear Sir or Madam, I am writing to request an adjustment to my lease. Yours faithfully, Minh.",
        expected_register="formal",
    )
    assert formal_res.matches_expected is True

    mismatch_res = evaluate_gt_task1_register(
        answer="Hey Alex, I can't make it tonight! Cheers!",
        expected_register="formal",
    )
    assert mismatch_res.matches_expected is False

    # Full Writing 1:2 composite (`(T1 + 2*T2)/3` + `sw-rounding-v1`)
    # T1=6.0, T2=6.5 -> (6.0 + 13.0)/3 = 6.333... -> 6.5
    comp = compute_full_writing_composite(task1_band=6.0, task2_band=6.5)
    assert comp.writing_band_estimate == Decimal("6.5")
    assert comp.is_four_skill_ielts_overall is False

    # T1=6.0, T2=7.0 -> (6.0 + 14.0)/3 = 6.666... -> 6.5 (6.666*2 + 0.5 = 13.833 -> int 13 -> 6.5)
    comp2 = compute_full_writing_composite(task1_band=6.0, task2_band=7.0)
    assert comp2.writing_band_estimate == Decimal("6.5")

    # T1=6.5, T2=7.0 -> (6.5 + 14.0)/3 = 6.833... -> 7.0 (6.833*2 + 0.5 = 14.166 -> int 14 -> 7.0)
    comp3 = compute_full_writing_composite(task1_band=6.5, task2_band=7.0)
    assert comp3.writing_band_estimate == Decimal("7.0")

    # Missing T1 -> None (never 0)
    comp_incomplete = compute_full_writing_composite(task1_band=None, task2_band=7.0)
    assert comp_incomplete.writing_band_estimate is None


@pytest.mark.unit
def test_b4_speaking_no_audio_no_pronunciation_and_no_linear_azure_mapping() -> None:
    pair = build_transcript_pair(
        [
            RawTranscriptSegment(part="part1", verbatim_text="Um I usually commute by bus uh every day.", start_ms=200, end_ms=3400)
        ]
    )
    assert "Um" in pair.raw_transcript[0].verbatim_text
    assert "Um" not in pair.normalized_transcript
    assert "uh" not in pair.normalized_transcript

    # Linear Azure 0-100 mapping strictly prohibited
    with pytest.raises(LinearAzureMappingForbiddenError):
        reject_linear_azure_score_mapping(84.0)

    # No audio -> NO Pronunciation band (`P=None`) and NO Speaking overall (`overall_estimate=None`)!
    no_audio = evaluate_speaking_submission_guards(
        mode="daily",
        has_raw_audio=False,
        audio_duration_ms=0,
        present_parts={"part1", "part2", "part3"},
        candidate_criteria={"FC": 6.5, "LR": 6.5, "GRA": 6.5, "P": 7.0},
    )
    assert no_audio.quality == "incomplete"
    assert no_audio.criteria_bands["P"] is None
    assert no_audio.overall_estimate is None

    # Missing Part 2/3 -> incomplete, overall_estimate=None
    missing_parts = evaluate_speaking_submission_guards(
        mode="daily",
        has_raw_audio=True,
        audio_duration_ms=45_000,
        present_parts={"part1"},
        candidate_criteria={"FC": 6.5, "LR": 6.5, "GRA": 6.5, "P": 6.5},
    )
    assert missing_parts.quality == "incomplete"
    assert missing_parts.overall_estimate is None

    # Unvalidated mock Speaking -> deferred preserving submission
    mock_unval = evaluate_speaking_submission_guards(
        mode="mock",
        has_raw_audio=True,
        audio_duration_ms=600_000,
        present_parts={"part1", "part2", "part3"},
        candidate_criteria={"FC": 7.0, "LR": 7.0, "GRA": 7.0, "P": 7.0},
        speaking_calibration_validated=False,
    )
    assert mock_unval.defer_job is True
    assert mock_unval.reason_code == "mock_speaking_unvalidated"


# ==============================================================================
# MILESTONE B4 & B5 — Personal Azure BYOK Vault, SSRF, Rotation & Disconnect
# ==============================================================================
@pytest.mark.security
async def test_b4_byok_aead_isolation_ssrf_rotation_keeps_meter_and_disconnect_cleans_jobs(
    tmp_path: Path,
) -> None:
    master_b64 = base64.b64encode(os.urandom(32)).decode("ascii")
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'byok_quota.db').as_posix()}"
    settings = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        BYOK_MASTER_KEY_B64=master_b64,
        ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=True,
    )
    app = create_app(settings)
    async with app.state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    accounts = {
        a["email"]: a
        for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
    }
    u1 = accounts["learner1@example.invalid"]  # User A
    u2 = accounts["learner2@example.invalid"]  # User B
    admin = accounts["admin@example.invalid"]

    # 1. SSRF endpoint validation blocks loopback/IMDS/HTTP/custom ports/foreign hosts
    assert (
        validate_azure_speech_endpoint(
            endpoint_url="https://southeastasia.stt.speech.microsoft.com",
            region="southeastasia",
        )
        == "southeastasia.stt.speech.microsoft.com"
    )
    for bad_url in (
        "http://southeastasia.stt.speech.microsoft.com",
        "https://127.0.0.1",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/speech",
        "https://southeastasia.stt.speech.microsoft.com:8443",
        "https://evil.attacker.invalid",
        "https://eastus.stt.speech.microsoft.com",  # region mismatch vs southeastasia!
    ):
        with pytest.raises(ByokSsrfBlockedError):
            validate_azure_speech_endpoint(endpoint_url=bad_url, region="southeastasia")

    plain_secret_b = "az_speech_secret_user_b_0000111122223333"
    rotated_secret_b = "az_speech_secret_user_b_ROTATED_99998888"

    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as c_a,
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as c_b,
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as c_admin,
    ):
        await authenticate_client(c_a, u1["email"], u1["password"])
        csrf_b = await authenticate_client(c_b, u2["email"], u2["password"])
        await authenticate_client(c_admin, admin["email"], admin["password"])

        # Paid S0 tier & paid prosody rejected!
        s0_res = await c_b.post(
            "/api/v1/byok/connections",
            headers={"X-CSRF-Token": csrf_b},
            json={
                "region": "southeastasia",
                "resource_slug": "learnerb-f0-speech",
                "endpoint_url": "https://southeastasia.stt.speech.microsoft.com",
                "api_key": plain_secret_b,
                "tier": "S0",
                "enable_paid_prosody": True,
            },
        )
        assert s0_res.status_code == 422
        assert s0_res.json()["error"]["code"] == "paid_s0_prosody_blocked"

        # User B stores F0 personal Azure BYOK key
        create_res = await c_b.post(
            "/api/v1/byok/connections",
            headers={"X-CSRF-Token": csrf_b},
            json={
                "region": "southeastasia",
                "resource_slug": "learnerb-f0-speech",
                "endpoint_url": "https://southeastasia.stt.speech.microsoft.com",
                "api_key": plain_secret_b,
                "tier": "F0",
                "enable_paid_prosody": False,
            },
        )
        assert create_res.status_code == 201
        conn_id = create_res.json()["connection_id"]
        stable_res_key = create_res.json()["stable_resource_key"]
        assert create_res.json()["masked_key"] == "****"
        assert create_res.json()["guaranteed_pa"] is False
        assert plain_secret_b not in create_res.text

        # User A CANNOT read User B's BYOK metadata (404), and Admin gets ONLY masked "****" (NEVER plain key!)
        assert (await c_a.get(f"/api/v1/byok/connections/{conn_id}")).status_code == 404
        admin_view = await c_admin.get(f"/api/v1/byok/connections/{conn_id}")
        assert admin_view.status_code == 200
        assert admin_view.json()["masked_key"] == "****"
        assert plain_secret_b not in admin_view.text

        # Verify DB stores ciphertext (not plaintext), AAD tamper fails, and User A cannot borrow User B's key
        vault = ByokVaultService(master_key_bytes=base64.b64decode(master_b64))
        async with app.state.session_factory() as db:
            row = (await db.execute(select(ByokConnection).where(ByokConnection.id == conn_id))).scalar_one()
            assert row.ciphertext_b64 is not None and plain_secret_b not in row.ciphertext_b64

            # Key borrowing blocked for User A!
            with pytest.raises(ByokOwnershipError, match="borrowing"):
                await vault.decrypt_for_owner_execution(
                    db, connection_id=conn_id, job_owner_user_id=u1["user_id"]
                )

            # Owner decryption returns RedactedSecret whose repr/str never reveals plaintext
            redacted = await vault.decrypt_for_owner_execution(
                db, connection_id=conn_id, job_owner_user_id=u2["user_id"]
            )
            assert plain_secret_b not in repr(redacted)
            assert plain_secret_b not in str(redacted)
            assert redacted.reveal_for_outbound_header_only() == plain_secret_b

            # Cross-user AAD binding check: swapping `user_id` on ciphertext fails GCM authentication tag!
            orig_uid = row.user_id
            row.user_id = u1["user_id"]
            with pytest.raises(ByokTamperError):
                await vault.decrypt_for_owner_execution(
                    db, connection_id=conn_id, job_owner_user_id=u1["user_id"]
                )
            row.user_id = orig_uid

        # Record usage on stable_resource_key, then ROTATE key -> meter MUST NOT reset!
        qm = QuotaManager(app.state.session_factory)
        ledger_id = await qm.ensure_ledger(
            stable_resource_key=stable_res_key,
            modality_meter="speech_audio",
            period_bucket="2026-12",
            user_id=u2["user_id"],
            budget_limit=300,
        )
        h_before = await qm.reserve(
            ledger_id=ledger_id,
            user_id=u2["user_id"],
            usage_event_key="speech-ev-before-rotate",
            amount=15,
        )
        await qm.mark_dispatch_started(h_before.reservation_id)
        await qm.commit_usage(h_before.reservation_id, actual_units=15, provider_reported_units=16)

        rot_res = await c_b.post(
            "/api/v1/byok/connections",
            headers={"X-CSRF-Token": csrf_b},
            json={
                "region": "southeastasia",
                "resource_slug": "learnerb-f0-speech",
                "endpoint_url": "https://southeastasia.stt.speech.microsoft.com",
                "api_key": rotated_secret_b,
                "tier": "F0",
            },
        )
        assert rot_res.status_code == 201
        assert rot_res.json()["connection_id"] == conn_id
        assert rot_res.json()["key_version"] == 2
        assert rot_res.json()["stable_resource_key"] == stable_res_key

        snap_after_rot = await qm.get_ledger_snapshot(ledger_id)
        assert snap_after_rot["app_observed_usage"] == 15  # Meter preserved across rotation!
        assert snap_after_rot["provider_reported_usage"] == 16  # Tracked distinctly!

        # Create a queued job for User B referencing `conn_id`, and a queued job for User A -> disconnect `conn_id`!
        now = utc_now()
        job_b_id = uuid7_str()
        job_a_id = uuid7_str()
        async with app.state.session_factory() as db:
            async with db.begin():
                for uid, jid, cid in ((u2["user_id"], job_b_id, conn_id), (u1["user_id"], job_a_id, None)):
                    sid = uuid7_str()
                    aid = uuid7_str()
                    txt = "[synthetic_input; not an accuracy measurement] Test."
                    db.add(
                        Submission(
                            id=sid,
                            user_id=uid,
                            skill="writing",
                            task="task2",
                            mode="daily",
                            prompt=txt,
                            answer=txt,
                            answer_sha256=sha256_hex(txt),
                            answer_code_points=len(txt),
                            consent_cloud_text=False,
                            created_at=now,
                        )
                    )
                    await db.flush()
                    db.add(
                        Assessment(
                            id=aid,
                            user_id=uid,
                            submission_id=sid,
                            is_materialized=False,
                            limitations_json="[]",
                            created_at=now,
                        )
                    )
                    await db.flush()
                    db.add(
                        AssessmentJob(
                            id=jid,
                            user_id=uid,
                            assessment_id=aid,
                            byok_connection_id=cid,
                            state="queued",
                            attempt_count=0,
                            max_attempts=3,
                            reconciled_count=0,
                            created_at=now,
                            updated_at=now,
                        )
                    )

        disc_res = await c_b.post(
            f"/api/v1/byok/connections/{conn_id}/disconnect",
            headers={"X-CSRF-Token": csrf_b},
        )
        assert disc_res.status_code == 200
        assert disc_res.json()["status"] == "disconnected"
        assert disc_res.json()["cancelled_pending_jobs"] == 1

        async with app.state.session_factory() as db:
            row_after = (await db.execute(select(ByokConnection).where(ByokConnection.id == conn_id))).scalar_one()
            assert row_after.ciphertext_b64 is None and row_after.nonce_b64 is None
            jb = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == job_b_id))).scalar_one()
            ja = (await db.execute(select(AssessmentJob).where(AssessmentJob.id == job_a_id))).scalar_one()
            assert jb.state == "cancelled" and jb.reason_code == "byok_disconnected"
            assert ja.state == "queued"  # User A's job untouched!

            with pytest.raises(ByokPolicyError, match="disconnected"):
                await vault.decrypt_for_owner_execution(
                    db, connection_id=conn_id, job_owner_user_id=u2["user_id"]
                )

    await app.state.engine.dispose()


# ==============================================================================
# MILESTONE B4 & B5 — Last-1-Quota Race, Pre/Post-Dispatch Crash Reconciliation & Deny-by-Default
# ==============================================================================
@pytest.mark.integration
async def test_b5_last_quota_unit_race_and_pre_vs_post_dispatch_crash_reconciliation(
    test_env: dict[str, Any],
) -> None:
    app = test_env["app"]
    u1 = test_env["accounts"]["learner1@example.invalid"]
    qm = QuotaManager(app.state.session_factory)

    # 1. Separate modality meters (`writing_text` vs `tts_audio`) with `reset_at=None` valid
    writing_ledger = await qm.ensure_ledger(
        stable_resource_key="groq:org-default",
        modality_meter="writing_text",
        period_bucket="2026-12-07",
        user_id=u1["user_id"],
        budget_limit=1,  # LAST 1 QUOTA UNIT!
        max_concurrent=10,
        reset_at=None,
    )
    tts_ledger = await qm.ensure_ledger(
        stable_resource_key="groq:org-default",
        modality_meter="tts_audio",
        period_bucket="2026-12-07",
        user_id=u1["user_id"],
        budget_limit=5,
        max_concurrent=2,
        reset_at=None,
    )
    assert writing_ledger != tts_ledger

    # 2. Concurrent race of 10 coroutines on the LAST 1 quota unit -> EXACTLY 1 winner!
    async def _try_reserve(idx: int) -> ReservationHandle | None:
        try:
            return await qm.reserve(
                ledger_id=writing_ledger,
                user_id=u1["user_id"],
                usage_event_key=f"race-key-{idx}",
                amount=1,
            )
        except (QuotaExhaustedError, QuotaConcurrencyError):
            return None

    outcomes = await asyncio.gather(*(_try_reserve(i) for i in range(10)))
    winners = [w for w in outcomes if w is not None]
    assert len(winners) == 1
    winning_handle = winners[0]

    # 3. Worker crashes BEFORE outbound call (`dispatch_started_at is None`) -> clean release (`0` charged)!
    state_pre = await qm.reconcile_failure_or_crash(winning_handle.reservation_id)
    assert state_pre == "released_pre_dispatch"
    snap_pre = await qm.get_ledger_snapshot(writing_ledger)
    assert snap_pre["app_observed_usage"] == 0
    assert snap_pre["reserved_usage"] == 0
    assert snap_pre["unknown_reconcile_usage"] == 0

    # 4. Re-acquire that 1 unit, mark `dispatch_started`, then simulate timeout/crash AFTER outbound call started!
    retry_pre = await qm.reserve(
        ledger_id=writing_ledger,
        user_id=u1["user_id"],
        usage_event_key=winning_handle.usage_event_key,
        amount=1,
    )
    await qm.mark_dispatch_started(retry_pre.reservation_id)
    state_post = await qm.reconcile_failure_or_crash(retry_pre.reservation_id)
    assert state_post == "reconcile_pending_unknown_usage"

    snap_post = await qm.get_ledger_snapshot(writing_ledger)
    # ZERO blind refund: the 1 unit is held in `unknown_reconcile_usage` so another job cannot overspend!
    assert snap_post["unknown_reconcile_usage"] == 1
    assert snap_post["reserved_usage"] == 0
    with pytest.raises(QuotaExhaustedError):
        await qm.reserve(
            ledger_id=writing_ledger,
            user_id=u1["user_id"],
            usage_event_key="different-job-blocked",
            amount=1,
        )

    # 5. Retrying the SAME job (`winning_handle.usage_event_key`) reuses the reconciled unit WITHOUT double-charging!
    reused = await qm.reserve(
        ledger_id=writing_ledger,
        user_id=u1["user_id"],
        usage_event_key=winning_handle.usage_event_key,
        amount=1,
    )
    assert reused.reused_existing is True
    await qm.mark_dispatch_started(reused.reservation_id)
    await qm.commit_usage(reused.reservation_id, actual_units=1)

    snap_final = await qm.get_ledger_snapshot(writing_ledger)
    assert snap_final["app_observed_usage"] == 1
    assert snap_final["unknown_reconcile_usage"] == 0
    assert snap_final["reserved_usage"] == 0


@pytest.mark.security
async def test_b4_learning_privacy_and_admin_deny_by_default(test_env: dict[str, Any]) -> None:
    app = test_env["app"]
    u1 = test_env["accounts"]["learner1@example.invalid"]
    admin = test_env["accounts"]["admin@example.invalid"]

    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as c_anon,
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as c_user,
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as c_admin,
    ):
        csrf_u = await authenticate_client(c_user, u1["email"], u1["password"])
        csrf_adm = await authenticate_client(c_admin, admin["email"], admin["password"])

        # Unauthenticated -> 401 across all gated routes
        for route in ("/api/v1/learning/questions", "/api/v1/learning/analytics", "/api/v1/admin/providers"):
            assert (await c_anon.get(route)).status_code == 401

        # Non-admin learner accessing /api/v1/admin/* -> 403 forbidden
        assert (await c_user.get("/api/v1/admin/providers")).status_code == 403
        assert (await c_user.get("/api/v1/admin/audit")).status_code == 403
        assert (
            await c_user.post("/api/v1/admin/invitations", headers={"X-CSRF-Token": csrf_u})
        ).status_code == 403

        # Authenticated learner on disabled learning/privacy modules -> 503 capability_disabled (zero fake data!)
        for route in ("/api/v1/learning/questions", "/api/v1/learning/vocab", "/api/v1/learning/analytics"):
            res = await c_user.get(route)
            assert res.status_code == 503
            assert res.json()["error"]["code"] == "capability_disabled"

        for p_route in ("/api/v1/privacy/export", "/api/v1/privacy/delete"):
            res = await c_user.post(p_route, headers={"X-CSRF-Token": csrf_u})
            assert res.status_code == 503
            assert res.json()["error"]["code"] == "capability_disabled"

        # Authenticated admin on unenabled admin registry -> 503 capability_disabled
        adm_res = await c_admin.get("/api/v1/admin/providers")
        assert adm_res.status_code == 503
        assert adm_res.json()["error"]["code"] == "capability_disabled"
        adm_inv = await c_admin.post("/api/v1/admin/invitations", headers={"X-CSRF-Token": csrf_adm})
        assert adm_inv.status_code == 503


# ==============================================================================
# CAMPAIGN 12 C2 — BYOK Rotation Opt-In Revocation, Region AAD, & Audio/Tempfile Guards
# ==============================================================================
def _build_pcm16_wav(*, sample_rate: int = 16000, channels: int = 1, duration_ms: int = 1000) -> bytes:
    import struct

    num_frames = int(sample_rate * (duration_ms / 1000.0))
    bits_per_sample = 16
    block_align = channels * (bits_per_sample // 8)
    byte_rate = sample_rate * block_align
    pcm_bytes = b"\x00\x00" * (num_frames * channels)
    data_size = len(pcm_bytes)
    riff_size = 36 + data_size
    return (
        struct.pack(
            "<4sI4s4sIHHIIHH4sI",
            b"RIFF",
            riff_size,
            b"WAVE",
            b"fmt ",
            16,
            1,  # PCM
            channels,
            sample_rate,
            byte_rate,
            block_align,
            bits_per_sample,
            b"data",
            data_size,
        )
        + pcm_bytes
    )


@pytest.mark.security
async def test_be12_021_byok_rotation_revokes_shared_f0_opt_in_syncs_host_binds_region_aad_and_guards_audio_tempfiles(
    tmp_path: Path,
) -> None:
    from services.byok.vault import build_azure_stt_endpoint
    from services.storage.guards import (
        AZURE_SHORT_PA_MAX_DURATION_MS,
        ManagedTempAudioFile,
        StorageGuardError,
        inspect_and_validate_audio_bytes,
        verify_audio_magic_bytes,
    )

    # 1. Official regional endpoint builder rejects unallowlisted / injected regions
    assert build_azure_stt_endpoint(region="eastus") == "https://eastus.stt.speech.microsoft.com"
    with pytest.raises(ByokPolicyError):
        build_azure_stt_endpoint(region="eastus.evil.attacker.invalid")

    # 2. BYOK rotation updates shared_f0_opt_in (opt-in revocation!) & endpoint_host while preserving STT/PA meters
    master_b64 = base64.b64encode(os.urandom(32)).decode("ascii")
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'be12_021_byok.db').as_posix()}"
    settings = Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        BYOK_MASTER_KEY_B64=master_b64,
        PRIVATE_STORAGE_DIR=tmp_path / "priv_audio",
    )
    app = create_app(settings)
    try:
        async with app.state.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        accounts = {
            a["email"]: a
            for a in await seed_ephemeral_dev_users(database_url=db_url, create_schema_if_sqlite=False)
        }
        u1 = accounts["learner1@example.invalid"]
        key_v1 = "az_byok_key_version_1_0000111122223333"
        key_v2 = "az_byok_key_version_2_4444555566667777"

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            csrf = await authenticate_client(client, u1["email"], u1["password"])
            r1 = await client.post(
                "/api/v1/byok/connections",
                headers={"X-CSRF-Token": csrf},
                json={
                    "region": "eastus",
                    "resource_slug": "learner1-f0-eastus",
                    "endpoint_url": "https://eastus.api.cognitive.microsoft.com",
                    "api_key": key_v1,
                    "tier": "F0",
                    "shared_f0_opt_in": True,
                },
            )
            assert r1.status_code == 201, r1.text
            conn_id = r1.json()["connection_id"]
            stable_key = r1.json()["stable_resource_key"]
            assert r1.json()["shared_f0_opt_in"] is True
            assert r1.json()["endpoint_host"] == "eastus.api.cognitive.microsoft.com"
            assert r1.json()["masked_key"] == "****"

            # Separate speech_stt_audio vs speech_pa_audio meters on the same stable_resource_key
            qm = QuotaManager(app.state.session_factory)
            stt_ledger = await qm.ensure_ledger(
                stable_resource_key=stable_key,
                modality_meter="speech_stt_audio",
                period_bucket="2026-12",
                user_id=u1["user_id"],
                budget_limit=18000,
            )
            pa_ledger = await qm.ensure_ledger(
                stable_resource_key=stable_key,
                modality_meter="speech_pa_audio",
                period_bucket="2026-12",
                user_id=u1["user_id"],
                budget_limit=18000,
            )
            assert stt_ledger != pa_ledger
            h_pa = await qm.reserve(
                ledger_id=pa_ledger,
                user_id=u1["user_id"],
                usage_event_key="pa-call-1",
                amount=20,
            )
            await qm.mark_dispatch_started(h_pa.reservation_id)
            await qm.commit_usage(h_pa.reservation_id, actual_units=20, provider_reported_units=19)

            # Rotate key AND revoke shared_f0_opt_in -> False AND switch to stt.speech.microsoft.com host
            r2 = await client.post(
                "/api/v1/byok/connections",
                headers={"X-CSRF-Token": csrf},
                json={
                    "region": "eastus",
                    "resource_slug": "learner1-f0-eastus",
                    "endpoint_url": "https://eastus.stt.speech.microsoft.com",
                    "api_key": key_v2,
                    "tier": "F0",
                    "shared_f0_opt_in": False,
                },
            )
            assert r2.status_code == 201, r2.text
            assert r2.json()["connection_id"] == conn_id
            assert r2.json()["key_version"] == 2
            assert r2.json()["shared_f0_opt_in"] is False
            assert r2.json()["endpoint_host"] == "eastus.stt.speech.microsoft.com"
            assert r2.json()["stable_resource_key"] == stable_key

            meta_get = await client.get(f"/api/v1/byok/connections/{conn_id}")
            assert meta_get.status_code == 200
            assert meta_get.json()["shared_f0_opt_in"] is False
            assert meta_get.json()["endpoint_host"] == "eastus.stt.speech.microsoft.com"
            assert meta_get.json()["masked_key"] == "****"

            pa_snap = await qm.get_ledger_snapshot(pa_ledger)
            assert pa_snap["app_observed_usage"] == 20
            assert pa_snap["provider_reported_usage"] == 19

            # Verify region is cryptographically bound in AES-256-GCM AAD
            vault = ByokVaultService(master_key_bytes=base64.b64decode(master_b64))
            async with app.state.session_factory() as db:
                row = (await db.execute(select(ByokConnection).where(ByokConnection.id == conn_id))).scalar_one()
                row.region = "westus"
                row.endpoint_host = "westus.stt.speech.microsoft.com"
                with pytest.raises(ByokTamperError):
                    await vault.decrypt_for_owner_execution(
                        db, connection_id=conn_id, job_owner_user_id=u1["user_id"]
                    )
                row.region = "eastus"
                row.endpoint_host = "eastus.stt.speech.microsoft.com"
    finally:
        await app.state.engine.dispose()

    # 3. Strict audio container, PCM duration, and size guards
    # Reject empty 12-byte WAV, 44-byte 0-frame WAV, fake 0xFF 0xFF MP3, and Matroska video container
    with pytest.raises(StorageGuardError):
        verify_audio_magic_bytes(b"RIFF\x00\x00\x00\x00WAVE", "audio/wav")
    with pytest.raises(StorageGuardError):
        verify_audio_magic_bytes(_build_pcm16_wav(duration_ms=0), "audio/wav")
    with pytest.raises(StorageGuardError):
        verify_audio_magic_bytes(b"\xff\xff" + (b"\x00" * 32), "audio/mpeg")
    with pytest.raises(StorageGuardError):
        verify_audio_magic_bytes(b"\x1a\x45\xdf\xa3\x42\x82\x88matroska" + (b"\x00" * 32), "audio/webm")

    valid_wav_1s = _build_pcm16_wav(sample_rate=16000, channels=1, duration_ms=1000)
    meta = inspect_and_validate_audio_bytes(
        valid_wav_1s,
        "audio/wav",
        min_duration_ms=250,
        max_duration_ms=AZURE_SHORT_PA_MAX_DURATION_MS,
        require_pcm_16khz_mono=True,
    )
    assert meta.content_type == "audio/wav"
    assert meta.duration_ms == 1000
    assert meta.sample_rate == 16000
    assert meta.channels == 1

    # Reject > 30s WAV when Azure short-audio REST PA ceiling is enforced
    wav_31s = _build_pcm16_wav(sample_rate=16000, channels=1, duration_ms=31_000)
    with pytest.raises(StorageGuardError) as exc_dur:
        inspect_and_validate_audio_bytes(
            wav_31s,
            "audio/wav",
            max_duration_ms=AZURE_SHORT_PA_MAX_DURATION_MS,
            require_pcm_16khz_mono=True,
        )
    assert exc_dur.value.code == "audio_duration_exceeded"

    # Reject oversized payload
    with pytest.raises(StorageGuardError) as exc_big:
        inspect_and_validate_audio_bytes(valid_wav_1s, "audio/wav", max_bytes=1024)
    assert exc_big.value.code == "audio_payload_too_large"

    # 4. RAII ManagedTempAudioFile confined inside PRIVATE_STORAGE_DIR and guaranteed unlink on exit or exception
    priv_root = tmp_path / "managed_priv_audio"
    with ManagedTempAudioFile(priv_root, valid_wav_1s, suffix=".wav") as tmp_audio:
        created_path = tmp_audio.path
        assert created_path.exists()
        assert created_path.parent == priv_root.resolve()
        assert created_path.read_bytes() == valid_wav_1s
    assert not created_path.exists()

    leaked_path: Path | None = None
    with pytest.raises(RuntimeError, match="boom"):
        async with ManagedTempAudioFile(priv_root, valid_wav_1s, suffix=".wav") as tmp_err:
            leaked_path = tmp_err.path
            assert leaked_path.exists()
            raise RuntimeError("boom")
    assert leaked_path is not None and not leaked_path.exists()
