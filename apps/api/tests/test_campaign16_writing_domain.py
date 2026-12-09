"""Campaign 16 Writing Vertical unit, MockTransport, and ASGI router tests (`sw-api-v2`).

Covers:
1. `services/storage/image_guards.py`: PNG/JPEG/WebP binary header & dimension parsing, 5 MiB cap, polyglot
   and MIME-mismatch rejection, private storage SHA-256 tamper detection, and compensated outside-DB deletion.
2. `services/scoring/visual_grounding.py`: 6-item clean-room `APPROVED_VISUAL_STIMULI` catalog, grounded vs
   `missing_visual_incomplete` vs `unverified_incomplete` Academic Task 1 resolution, GT Task 1 everyday-noun
   (`table`, `map`, `figure`) isolation, and `GroqVisionExtractor` / `GeminiVisionExtractor` consent-first,
   SSRF allowlist, free-tier verification, `MockTransport` JSON validation, and `QuotaManager` settlement.
3. `apps/api/app/routers/v2_writing.py`: `/api/v2/writing/*` multipart upload, anti-BOLA, byte-exact CRLF/NFD/emoji
   submission intake, and `1:2` (`sw-writing-1to2-v1`, `sw-rounding-v1`) Full Writing composite guardrails.
"""
from __future__ import annotations

import json
import os
import struct
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from app.db.models import (
    Assessment,
    AssessmentCriterion,
    PrivacyReceipt,
    QuotaLedger,
    QuotaReservation,
    Submission,
    User,
    WritingVisualAsset,
)
from app.ids import utc_now, uuid7_str
from app.routers import v2_writing
from app.schemas_v2 import GtLetterContextDTO, StructuredVisualContextDTO
from sqlalchemy import select
from tests.conftest import authenticate_client

from services.providers.base import ExaminerOutputParseError, ProviderPolicyError, ProviderTransientError
from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.quota.manager import QuotaManager
from services.scoring.engine import execute_blind_writing_scoring
from services.scoring.visual_grounding import (
    APPROVED_VISUAL_STIMULI,
    FIXTURE_VISION_PROVENANCE,
    SYNTHETIC_PROVENANCE,
    DeterministicVisualFixtureExtractor,
    GeminiVisionExtractor,
    GroqVisionExtractor,
    build_grounded_writing_prompt,
    resolve_writing_visual_grounding,
)
from services.scoring.writing_composite import analyze_task1_prompt
from services.storage.guards import StorageGuardError
from services.storage.image_guards import (
    MAX_IMAGE_DIMENSION_PX,
    VISUAL_ASSET_MAX_BYTES,
    inspect_and_validate_image_bytes,
    read_private_visual_bytes,
    store_private_visual_bytes,
    synthesize_minimal_png,
    unlink_private_visual_compensated,
)


def _synthesize_minimal_jpeg(width: int = 320, height: int = 240, *, sof_marker: int = 0xC0) -> bytes:
    """Build a clean-room valid JPEG binary header (`SOI + APP0 + SOFn + SOS + EOI`)."""
    app0_payload = b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    app0 = b"\xff\xe0" + struct.pack(">H", len(app0_payload) + 2) + app0_payload
    sof_payload = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    sof = bytes([0xFF, sof_marker]) + struct.pack(">H", len(sof_payload) + 2) + sof_payload
    sos_payload = b"\x01\x01\x00\x00\x3f\x00"
    sos = b"\xff\xda" + struct.pack(">H", len(sos_payload) + 2) + sos_payload + b"\x7f\x00"
    return b"\xff\xd8" + app0 + sof + sos + b"\xff\xd9"


def _synthesize_webp_vp8_lossy(width: int = 400, height: int = 300) -> bytes:
    frame = b"\x00\x00\x00\x9d\x01\x2a" + struct.pack("<HH", width, height) + b"\x00\x00"
    riff_size = 4 + 8 + len(frame)
    return b"RIFF" + struct.pack("<I", riff_size) + b"WEBP" + b"VP8 " + struct.pack("<I", len(frame)) + frame


def _synthesize_webp_vp8l_lossless(width: int = 512, height: int = 256) -> bytes:
    packed = ((width - 1) & 0x3FFF) | (((height - 1) & 0x3FFF) << 14)
    payload = b"\x2f" + struct.pack("<I", packed) + b"\x00\x00\x00"
    riff_size = 4 + 8 + len(payload)
    return b"RIFF" + struct.pack("<I", riff_size) + b"WEBP" + b"VP8L" + struct.pack("<I", len(payload)) + payload


def _synthesize_webp_vp8x_extended(width: int = 1280, height: int = 720) -> bytes:
    w_bytes = (width - 1).to_bytes(3, "little")
    h_bytes = (height - 1).to_bytes(3, "little")
    payload = b"\x00\x00\x00\x00" + w_bytes + h_bytes
    riff_size = 4 + 8 + len(payload)
    return b"RIFF" + struct.pack("<I", riff_size) + b"WEBP" + b"VP8X" + struct.pack("<I", len(payload)) + payload


def _build_multipart_body(
    *,
    boundary: str,
    file_bytes: bytes,
    filename: str = "chart.png",
    file_content_type: str = "image/png",
    metadata: dict[str, Any] | None = None,
) -> bytes:
    parts: list[bytes] = []
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: {file_content_type}\r\n\r\n"
        ).encode()
        + file_bytes
        + b"\r\n"
    )
    if metadata is not None:
        meta_raw = json.dumps(metadata).encode("utf-8")
        parts.append(
            (
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="metadata_json"\r\n'
                "Content-Type: application/json\r\n\r\n"
            ).encode()
            + meta_raw
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts)


@pytest.mark.unit
def test_image_guards_png_jpeg_webp_dimensions_and_rejections() -> None:
    png_bytes = synthesize_minimal_png(640, 480)
    png_meta = inspect_and_validate_image_bytes(png_bytes, "image/png")
    assert png_meta.media_type == "image/png"
    assert png_meta.width_px == 640
    assert png_meta.height_px == 480
    assert png_meta.byte_length == len(png_bytes)
    assert len(png_meta.sha256) == 64

    jpeg_bytes = _synthesize_minimal_jpeg(1024, 768, sof_marker=0xC2)  # Progressive SOF2
    jpeg_meta = inspect_and_validate_image_bytes(jpeg_bytes, "image/jpg")
    assert jpeg_meta.media_type == "image/jpeg"
    assert jpeg_meta.width_px == 1024
    assert jpeg_meta.height_px == 768

    vp8_meta = inspect_and_validate_image_bytes(_synthesize_webp_vp8_lossy(400, 300), "image/webp")
    assert (vp8_meta.media_type, vp8_meta.width_px, vp8_meta.height_px) == ("image/webp", 400, 300)

    vp8l_meta = inspect_and_validate_image_bytes(_synthesize_webp_vp8l_lossless(512, 256), "image/webp")
    assert (vp8l_meta.media_type, vp8l_meta.width_px, vp8l_meta.height_px) == ("image/webp", 512, 256)

    vp8x_meta = inspect_and_validate_image_bytes(_synthesize_webp_vp8x_extended(1280, 720), "image/webp")
    assert (vp8x_meta.media_type, vp8x_meta.width_px, vp8x_meta.height_px) == ("image/webp", 1280, 720)

    # Empty / truncated (< 24 bytes)
    with pytest.raises(StorageGuardError) as exc_trunc:
        inspect_and_validate_image_bytes(b"\x89PNG\r\n\x1a\n", "image/png")
    assert exc_trunc.value.code == "invalid_media_bytes"

    # Oversized (> 5 MiB)
    oversized = png_bytes + (b"\x00" * (VISUAL_ASSET_MAX_BYTES + 1 - len(png_bytes)))
    with pytest.raises(StorageGuardError) as exc_large:
        inspect_and_validate_image_bytes(oversized, "image/png")
    assert exc_large.value.code == "payload_too_large"

    # MIME mismatch (PNG bytes claimed as image/jpeg)
    with pytest.raises(StorageGuardError) as exc_mime:
        inspect_and_validate_image_bytes(png_bytes, "image/jpeg")
    assert exc_mime.value.code == "mime_magic_mismatch"

    # Polyglots: leading MZ/HTML and trailing ZIP/script after IEND
    for bad_blob in (
        b"MZ" + b"\x00" * 40,
        b"<!DOCTYPE html><html><body>chart</body></html>",
        png_bytes + b"PK\x03\x04trailing_zip_polyglot",
        png_bytes + b"<script>alert(1)</script>",
    ):
        with pytest.raises(StorageGuardError) as exc_poly:
            inspect_and_validate_image_bytes(bad_blob, "image/png")
        assert exc_poly.value.code == "malicious_media_signature"

    # Dimension overflow (> 8192 px)
    bad_dim_png = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", MAX_IMAGE_DIMENSION_PX + 1, 100) + b"\x08\x00\x00\x00\x00"
    with pytest.raises(StorageGuardError) as exc_dim:
        inspect_and_validate_image_bytes(bad_dim_png, "image/png")
    assert exc_dim.value.code == "invalid_image_dimensions"


@pytest.mark.integration
async def test_private_visual_storage_sha256_tamper_and_compensated_delete(test_env: dict[str, Any]) -> None:
    storage_root: Path = test_env["settings"].private_storage_dir
    png_bytes = synthesize_minimal_png(64, 48)
    meta = inspect_and_validate_image_bytes(png_bytes, "image/png")
    asset_id = uuid7_str()

    object_key, path = store_private_visual_bytes(storage_root, asset_id, meta.media_type, png_bytes)
    assert object_key.startswith("vis_") and object_key.endswith(".png")
    assert path.exists()

    loaded = read_private_visual_bytes(storage_root, object_key, expected_sha256=meta.sha256)
    assert loaded == png_bytes

    # Tamper detection on disk
    path.write_bytes(synthesize_minimal_png(32, 32))
    with pytest.raises(StorageGuardError) as exc_tamper:
        read_private_visual_bytes(storage_root, object_key, expected_sha256=meta.sha256)
    assert exc_tamper.value.code == "visual_asset_corrupt_or_missing"

    # Compensated delete when os.unlink raises PermissionError -> pending_compensation_retry + PrivacyReceipt
    user_sha = "a" * 64
    async with test_env["app"].state.session_factory() as db:
        with patch("services.storage.image_guards.os.unlink", side_effect=PermissionError("WinError 32 file locked")):
            state = await unlink_private_visual_compensated(
                db,
                storage_root=storage_root,
                object_key=object_key,
                user_id_sha256=user_sha,
                asset_id=asset_id,
            )
        await db.commit()
        assert state == "pending_compensation_retry"

        receipt = (
            await db.execute(
                select(PrivacyReceipt).where(
                    PrivacyReceipt.user_id_sha256 == user_sha,
                    PrivacyReceipt.receipt_kind == "media_delete_compensation",
                )
            )
        ).scalar_one()
        assert receipt.status == "pending_compensation_retry"
        details = json.loads(receipt.details_json)
        assert details["asset_id"] == asset_id
        assert details["object_key"] == object_key
        assert details["error_type"] == "PermissionError"

        # Normal delete + idempotent FileNotFoundError delete
        assert await unlink_private_visual_compensated(
            db,
            storage_root=storage_root,
            object_key=object_key,
            user_id_sha256=user_sha,
            asset_id=asset_id,
        ) == "deleted"
        assert not path.exists()
        assert await unlink_private_visual_compensated(
            db,
            storage_root=storage_root,
            object_key=object_key,
            user_id_sha256=user_sha,
            asset_id=asset_id,
        ) == "deleted"


@pytest.mark.unit
async def test_approved_stimuli_visual_grounding_and_gt_everyday_noun_isolation(tmp_path: Path) -> None:
    expected_ids = {
        "acad-solar-bar-2018-2024-v1": "bar_chart",
        "acad-transit-line-2015-2025-v1": "line_graph",
        "acad-water-table-2024-v1": "table",
        "acad-harbor-map-redevelopment-v1": "map",
        "acad-glass-recycling-process-v1": "process_diagram",
        "acad-energy-pie-mix-v1": "pie_chart",
    }
    assert set(APPROVED_VISUAL_STIMULI.keys()) >= set(expected_ids.keys())
    for stim_id, expected_kind in expected_ids.items():
        ctx = APPROVED_VISUAL_STIMULI[stim_id]
        assert ctx.stimulus_kind == expected_kind
        assert len(ctx.facts) >= 1
        assert ctx.source_provenance == SYNTHETIC_PROVENANCE

    examiner = DeterministicFixtureExaminer()
    sample_report = (
        "[synthetic_input; not an accuracy measurement] Overall, the harbour waterfront underwent major "
        "redevelopment between 2005 and the planned layout. North Pier cargo warehouses were converted into a "
        "public promenade and transit plaza, while the West Dock vehicle ferry slip relocated south of the harbour "
        "mouth with a new pedestrian bridge across the inner basin. Meanwhile, the eastern coastal marshland was "
        "preserved as a green buffer zone without commercial construction, balancing public access and ecology across "
        "every zone of East Harbor."
    )

    # 1. Approved dataset (including qualitative map without numbers!) -> grounded -> TA scored & provisional
    res_map = await resolve_writing_visual_grounding(
        module="academic",
        task="task1",
        stimulus_source="approved_dataset",
        approved_stimulus_id="acad-harbor-map-redevelopment-v1",
    )
    assert res_map.grounding_status == "grounded"
    assert res_map.verified_facts_count == 3
    prompt_map = build_grounded_writing_prompt(
        "The maps show East Harbor in 2005 and the redevelopment plan.",
        module="academic",
        task="task1",
        resolved_visual=res_map,
    )
    scored_map = await execute_blind_writing_scoring(
        task="task1",
        prompt=prompt_map,
        answer=sample_report,
        mode="daily",
        locale="vi",
        consent_cloud_text=False,
        primary_examiner=examiner,
    )
    assert scored_map.quality == "provisional"
    assert scored_map.overall_estimate is not None
    assert next(c for c in scored_map.criteria if c.code == "TA").band is not None

    # 2. Academic Task 1 with stimulus_source='none' -> missing_visual_incomplete -> TA=None, overall=None, incomplete
    res_none = await resolve_writing_visual_grounding(
        module="academic",
        task="task1",
        stimulus_source="none",
    )
    assert res_none.grounding_status == "missing_visual_incomplete"
    assert res_none.verified_facts_count == 0
    prompt_none = build_grounded_writing_prompt(
        "The bar chart compares regional solar adoption.",
        module="academic",
        task="task1",
        resolved_visual=res_none,
    )
    scored_none = await execute_blind_writing_scoring(
        task="task1",
        prompt=prompt_none,
        answer=sample_report,
        mode="daily",
        locale="vi",
        consent_cloud_text=False,
        primary_examiner=examiner,
    )
    assert scored_none.quality == "incomplete"
    assert scored_none.overall_estimate is None
    assert next(c for c in scored_none.criteria if c.code == "TA").band is None

    # 3. Private upload: unverified without consent/extractor vs grounded via DeterministicVisualFixtureExtractor
    png_bytes = synthesize_minimal_png(80, 60)
    png_meta = inspect_and_validate_image_bytes(png_bytes, "image/png")
    vis_id = uuid7_str()
    obj_key, _ = store_private_visual_bytes(tmp_path, vis_id, "image/png", png_bytes)
    fake_row = WritingVisualAsset(
        id=vis_id,
        user_id=uuid7_str(),
        object_key=obj_key,
        media_type="image/png",
        byte_length=png_meta.byte_length,
        sha256=png_meta.sha256,
        width_px=png_meta.width_px,
        height_px=png_meta.height_px,
        stimulus_kind="bar_chart",
        created_at=utc_now(),
    )

    res_unverified = await resolve_writing_visual_grounding(
        module="academic",
        task="task1",
        stimulus_source="private_upload",
        visual_asset_row=fake_row,
        private_storage_dir=tmp_path,
        consent_cloud_image=False,
        extractor=None,
    )
    assert res_unverified.grounding_status == "unverified_incomplete"
    assert res_unverified.verified_facts_count == 0

    unbound_inline_ctx = StructuredVisualContextDTO(
        stimulus_kind="bar_chart",
        title="Unbound Inline Chart",
        unit="percent",
        time_points=["2021", "2024"],
        facts=["Region X rose from 20% to 35%"],
        stages=[],
        source_provenance=SYNTHETIC_PROVENANCE,
    )
    res_priv_unbound = await resolve_writing_visual_grounding(
        module="academic",
        task="task1",
        stimulus_source="private_upload",
        visual_asset_row=fake_row,
        private_storage_dir=tmp_path,
        structured_visual_context=unbound_inline_ctx,
        consent_cloud_image=False,
        extractor=None,
    )
    assert res_priv_unbound.grounding_status == "unverified_incomplete"
    assert res_priv_unbound.verified_facts_count == 0

    inline_ctx = StructuredVisualContextDTO(
        stimulus_kind="bar_chart",
        title="Verified Inline Chart",
        unit="percent",
        time_points=["2021", "2024"],
        facts=["Region X rose from 20% to 35%"],
        stages=[],
        source_provenance=f"asset_sha256:{png_meta.sha256}; {SYNTHETIC_PROVENANCE}",
    )
    res_priv_inline = await resolve_writing_visual_grounding(
        module="academic",
        task="task1",
        stimulus_source="private_upload",
        visual_asset_row=fake_row,
        private_storage_dir=tmp_path,
        structured_visual_context=inline_ctx,
        consent_cloud_image=False,
        extractor=None,
    )
    assert res_priv_inline.grounding_status == "grounded"
    assert res_priv_inline.extraction_provenance == "structured_visual_context+asset_sha256_verified"
    assert res_priv_inline.verified_facts_count == 1

    fix_ext = DeterministicVisualFixtureExtractor(enable_deterministic_fixture_examiner=True)
    res_fix = await resolve_writing_visual_grounding(
        module="academic",
        task="task1",
        stimulus_source="private_upload",
        visual_asset_row=fake_row,
        private_storage_dir=tmp_path,
        consent_cloud_image=False,
        extractor=fix_ext,
    )
    assert res_fix.grounding_status == "unverified_incomplete"
    assert res_fix.verified_facts_count == 0
    assert res_fix.extraction_provenance == FIXTURE_VISION_PROVENANCE
    assert res_fix.model_run is not None and res_fix.model_run.role == "visual_extractor"

    with pytest.raises(ProviderPolicyError) as exc_disabled_fix:
        DeterministicVisualFixtureExtractor(enable_deterministic_fixture_examiner=False)
    assert exc_disabled_fix.value.reason_code == "disabled_by_policy"

    # 4. GT Task 1 containing 'table', 'map', 'figure', 'table below' stays gt_letter when module='general_training'!
    raw_gt_prompt = (
        "You left a lost map on the table below the departure board at the train station and missed your figure "
        "skating club session in the community table tennis room."
    )
    gt_ctx = GtLetterContextDTO(
        purpose="Report lost map at train station and request assistance",
        required_bullets=[
            "Describe the map and table location",
            "Explain why you need it before your figure skating event",
            "Provide contact details",
        ],
        expected_register="formal",
    )
    grounded_gt = build_grounded_writing_prompt(
        raw_gt_prompt,
        module="general_training",
        task="task1",
        gt_letter_context=gt_ctx,
    )
    # Original prompt string is untouched; transient scoring prompt classifies strictly as gt_letter + formal!
    analysis_gt = analyze_task1_prompt(grounded_gt)
    assert analysis_gt.subtype == "gt_letter"
    assert analysis_gt.expected_register == "formal"


@pytest.mark.integration
async def test_cloud_multimodal_vision_extractors_consent_ssrf_tier_mocktransport_and_quota(
    test_env: dict[str, Any],
) -> None:
    png_bytes = synthesize_minimal_png(120, 90)
    quota_mgr = QuotaManager(test_env["app"].state.session_factory)
    learner_email = next(iter(test_env["accounts"]))
    async with test_env["app"].state.session_factory() as db:
        user_row = (await db.execute(select(User).where(User.email == learner_email))).scalar_one()
        user_id = user_row.id

    # 1. SSRF & model/tier policy checks
    for bad_url in (
        "http://api.groq.com/openai/v1/chat/completions",
        "https://evil.example.com/openai/v1/chat/completions",
        "https://127.0.0.1/openai/v1/chat/completions",
    ):
        with pytest.raises(ProviderPolicyError) as exc_ssrf:
            GroqVisionExtractor(api_key_getter=lambda: "test-key", base_url=bad_url)
        assert exc_ssrf.value.reason_code == "provider_url_not_allowlisted"

    with pytest.raises(ProviderPolicyError) as exc_groq_tier:
        GroqVisionExtractor(
            api_key_getter=lambda: "test-key",
            model="qwen/qwen3.8-27b",
            enforce_free_only=True,
            free_tier_verified=False,
        )
    assert exc_groq_tier.value.reason_code == "unverified_free_tier"

    with pytest.raises(ProviderPolicyError) as exc_gem_depr:
        GeminiVisionExtractor(
            api_key_getter=lambda: "test-key",
            model="gemini-2.5-flash",
            tier="free",
            allow_training_tier=True,
            tier_verified=True,
        )
    assert exc_gem_depr.value.reason_code == "deprecated_or_unallowlisted_model"

    # 2. Consent enforced BEFORE reading API key or base64 encoding!
    key_reads = 0

    def _spy_key_getter() -> str:
        nonlocal key_reads
        key_reads += 1
        return "synthetic-test-token-not-real"

    seen_requests: list[httpx.Request] = []

    def _groq_handler(req: httpx.Request) -> httpx.Response:
        seen_requests.append(req)
        payload = json.loads(req.content.decode("utf-8"))
        assert payload["model"] == "qwen/qwen3.8-27b"
        content_blocks = payload["messages"][1]["content"]
        assert any(b.get("type") == "image_url" and b["image_url"]["url"].startswith("data:image/png;base64,") for b in content_blocks)
        vision_json = json.dumps(
            {
                "stimulus_kind": "bar_chart",
                "title": "Regional Solar Share",
                "unit": "percent",
                "time_points": ["2020", "2024"],
                "facts": [
                    "North Region rose from 15% in 2020 to 34% in 2024",
                    "South Region increased from 22% in 2020 to 41% in 2024",
                ],
                "stages": [],
            }
        )
        return httpx.Response(
            200,
            json={
                "model": "qwen/qwen3.8-27b",
                "choices": [{"message": {"content": vision_json}}],
                "usage": {"total_tokens": 412},
            },
        )

    groq_ext = GroqVisionExtractor(
        api_key_getter=_spy_key_getter,
        model="qwen/qwen3.8-27b",
        enforce_free_only=True,
        free_tier_verified=True,
        quota_manager=quota_mgr,
        quota_budget_limit=10,
        transport=httpx.MockTransport(_groq_handler),
    )

    with pytest.raises(ProviderPolicyError) as exc_consent:
        await groq_ext.extract(png_bytes, media_type="image/png", consent_cloud_image=False, user_id=user_id)
    assert exc_consent.value.reason_code == "image_consent_required"
    assert key_reads == 0
    assert len(seen_requests) == 0

    # 3. Consented GroqVisionExtractor call succeeds and settles QuotaManager (1 observed unit, 412 tokens)
    groq_res = await groq_ext.extract(
        png_bytes,
        media_type="image/png",
        stimulus_kind="bar_chart",
        consent_cloud_image=True,
        user_id=user_id,
        usage_event_key="test-groq-vision-call-1",
    )
    assert key_reads == 1
    assert len(seen_requests) == 1
    assert groq_res.provider_id == "groq"
    assert groq_res.model_version == "qwen/qwen3.8-27b"
    assert len(groq_res.context.facts) == 2

    async with test_env["app"].state.session_factory() as db:
        ledger = (
            await db.execute(
                select(QuotaLedger).where(
                    QuotaLedger.user_id == user_id,
                    QuotaLedger.stable_resource_key == "provider:groq",
                )
            )
        ).scalar_one()
        assert ledger.app_observed_usage == 1
        assert ledger.reserved_usage == 0
        assert ledger.provider_reported_usage == 412

    # 4. GeminiVisionExtractor: training tier gate, valid extraction, placeholder rejection, and 500 unknown reconcile
    gem_blocked = GeminiVisionExtractor(
        api_key_getter=lambda: "synthetic-gemini-token",
        model="gemini-3.8-flash",
        tier="free",
        allow_training_tier=False,
        tier_verified=True,
    )
    with pytest.raises(ProviderPolicyError) as exc_train:
        await gem_blocked.extract(png_bytes, media_type="image/png", consent_cloud_image=True)
    assert exc_train.value.reason_code == "training_tier_blocked"

    gem_mode = {"mode": "ok"}

    def _gemini_handler(req: httpx.Request) -> httpx.Response:
        assert req.headers.get("x-goog-api-key") == "synthetic-gemini-token"
        if gem_mode["mode"] == "empty_facts":
            return httpx.Response(
                200,
                json={
                    "modelVersion": "gemini-3.8-flash-001",
                    "candidates": [{"content": {"parts": [{"text": '{"stimulus_kind":"table","facts":["unknown"]}'}]}}],
                    "usageMetadata": {"totalTokenCount": 95},
                },
            )
        if gem_mode["mode"] == "500":
            return httpx.Response(503, json={"error": "unavailable"})
        return httpx.Response(
            200,
            json={
                "modelVersion": "gemini-3.8-flash-001",
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "stimulus_kind": "line_graph",
                                            "title": "Transit Trips",
                                            "facts": ["Rail ridership grew from 40M to 62M"],
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ],
                "usageMetadata": {"totalTokenCount": 310},
            },
        )

    gem_ext = GeminiVisionExtractor(
        api_key_getter=lambda: "synthetic-gemini-token",
        model="gemini-3.8-flash",
        tier="free",
        allow_training_tier=True,
        tier_verified=True,
        quota_manager=quota_mgr,
        quota_budget_limit=10,
        transport=httpx.MockTransport(_gemini_handler),
    )
    gem_ok = await gem_ext.extract(
        png_bytes,
        media_type="image/png",
        stimulus_kind="line_graph",
        consent_cloud_image=True,
        user_id=user_id,
        usage_event_key="test-gem-vision-ok",
    )
    assert gem_ok.provider_id == "gemini"
    assert gem_ok.model_version == "gemini-3.8-flash-001"
    assert gem_ok.context.facts == ["Rail ridership grew from 40M to 62M"]

    gem_mode["mode"] = "empty_facts"
    with pytest.raises(ExaminerOutputParseError):
        await gem_ext.extract(
            png_bytes,
            media_type="image/png",
            consent_cloud_image=True,
            user_id=user_id,
            usage_event_key="test-gem-vision-placeholder",
        )

    gem_mode["mode"] = "500"
    with pytest.raises(ProviderTransientError):
        await gem_ext.extract(
            png_bytes,
            media_type="image/png",
            consent_cloud_image=True,
            user_id=user_id,
            usage_event_key="test-gem-vision-503",
        )

    async with test_env["app"].state.session_factory() as db:
        res_503 = (
            await db.execute(
                select(QuotaReservation).where(QuotaReservation.usage_event_key == "test-gem-vision-503")
            )
        ).scalar_one()
        assert res_503.state == "reconcile_pending_unknown_usage"


@pytest.mark.integration
async def test_v2_writing_router_assets_submissions_bola_and_composites(test_env: dict[str, Any]) -> None:
    app = test_env["app"]
    app.include_router(v2_writing.router)

    accounts = list(test_env["accounts"].values())
    user_a = accounts[0]
    user_b = accounts[1]

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client_a,
        httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client_b,
    ):
        csrf_a = await authenticate_client(client_a, user_a["email"], user_a["password"])
        csrf_b = await authenticate_client(client_b, user_b["email"], user_b["password"])

        # 1. Multipart upload + idempotency replay + conflict
        png_bytes = synthesize_minimal_png(320, 200)
        boundary = "----SwApiV2VisualBoundary"
        mp_body = _build_multipart_body(
            boundary=boundary,
            file_bytes=png_bytes,
            filename="solar.png",
            file_content_type="image/png",
            metadata={"stimulus_kind": "bar_chart"},
        )
        up_headers = {
            "X-CSRF-Token": csrf_a,
            "Idempotency-Key": "vis-up-key-1",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        }
        up_resp = await client_a.post("/api/v2/writing/visual-assets", headers=up_headers, content=mp_body)
        assert up_resp.status_code == 201, up_resp.text
        vis_json = up_resp.json()
        vis_id = vis_json["visual_asset_id"]
        assert vis_json["width_px"] == 320
        assert vis_json["height_px"] == 200
        assert vis_json["stimulus_kind"] == "bar_chart"

        # Replay identical key + payload -> same visual_asset_id
        up_replay = await client_a.post("/api/v2/writing/visual-assets", headers=up_headers, content=mp_body)
        assert up_replay.status_code == 201
        assert up_replay.json()["visual_asset_id"] == vis_id

        # Same key + different stimulus_kind -> 409 idempotency_conflict
        mp_conflict = _build_multipart_body(
            boundary=boundary,
            file_bytes=png_bytes,
            metadata={"stimulus_kind": "line_graph"},
        )
        conflict_resp = await client_a.post("/api/v2/writing/visual-assets", headers=up_headers, content=mp_conflict)
        assert conflict_resp.status_code == 409
        assert conflict_resp.json()["error"]["code"] == "idempotency_conflict"

        # Anti-BOLA: user_b cannot GET, reference, or DELETE user_a's visual asset -> 404 not_found
        assert (await client_b.get(f"/api/v2/writing/visual-assets/{vis_id}")).status_code == 404
        assert (
            await client_b.delete(
                f"/api/v2/writing/visual-assets/{vis_id}",
                headers={"X-CSRF-Token": csrf_b},
            )
        ).status_code == 404

        bola_sub = await client_b.post(
            "/api/v2/writing/submissions",
            headers={"X-CSRF-Token": csrf_b, "Idempotency-Key": "bola-sub-1"},
            json={
                "module": "academic",
                "task": "task1",
                "task_subtype": "academic_visual_report",
                "mode": "daily",
                "prompt": "The chart compares regional solar adoption.",
                "answer": "Overall, solar adoption increased.",
                "stimulus_source": "private_upload",
                "visual_asset_id": vis_id,
                "consent": {"cloud_text": False, "cloud_image": False},
            },
        )
        assert bola_sub.status_code == 404

        # 2. Cross-field validation checks on POST /api/v2/writing/submissions
        bad_stim = await client_a.post(
            "/api/v2/writing/submissions",
            headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "bad-stim-1"},
            json={
                "module": "academic",
                "task": "task1",
                "task_subtype": "academic_visual_report",
                "mode": "daily",
                "prompt": "The chart compares regional solar adoption.",
                "answer": "Overall, solar adoption increased.",
                "stimulus_source": "approved_dataset",
                "approved_stimulus_id": "non-existent-stimulus",
                "consent": {"cloud_text": False, "cloud_image": False},
            },
        )
        assert bad_stim.status_code == 422
        assert bad_stim.json()["error"]["code"] == "unknown_approved_stimulus"

        # 3. Byte-for-byte CRLF + NFD Vietnamese + Emoji preservation on submission intake
        raw_answer = (
            "[synthetic_input; not an accuracy measurement]\r\n"
            "📊 Ty\u0309 le\u0323\u0302 đie\u0323\u0302n ma\u0323\u0306t tro\u031b\u0300i rose from 18% to 44%.\r\n"
            "  Leading spaces and trailing CRLF preserved.\r\n"
        )
        sub1_resp = await client_a.post(
            "/api/v2/writing/submissions",
            headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "sub-acad-t1-1"},
            json={
                "module": "academic",
                "task": "task1",
                "task_subtype": "academic_visual_report",
                "mode": "daily",
                "prompt": "The bar chart compares regional solar adoption.",
                "answer": raw_answer,
                "stimulus_source": "private_upload",
                "visual_asset_id": vis_id,
                "session_id": "sess-acad-01",
                "consent": {"cloud_text": False, "cloud_image": False},
                "locale": "vi",
            },
        )
        assert sub1_resp.status_code == 201, sub1_resp.text
        sub1_id = sub1_resp.json()["submission_id"]

        sub2_resp = await client_a.post(
            "/api/v2/writing/submissions",
            headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "sub-acad-t2-1"},
            json={
                "module": "academic",
                "task": "task2",
                "task_subtype": "academic_essay",
                "mode": "daily",
                "prompt": "Some people prefer public transit investment over highways. Discuss both views.",
                "answer": "[synthetic_input; not an accuracy measurement] Public transit reduces urban congestion.",
                "stimulus_source": "none",
                "session_id": "sess-acad-01",
                "consent": {"cloud_text": False, "cloud_image": False},
                "locale": "vi",
            },
        )
        assert sub2_resp.status_code == 201, sub2_resp.text
        sub2_id = sub2_resp.json()["submission_id"]

        async with app.state.session_factory() as db:
            stored_sub1 = (await db.execute(select(Submission).where(Submission.id == sub1_id))).scalar_one()
            assert stored_sub1.answer == raw_answer
            assert stored_sub1.answer_code_points == len(raw_answer)

            # Seed materialized Task 1 (6.5) and Task 2 (7.0) assessments for composite verification
            user_a_row = (await db.execute(select(User).where(User.email == user_a["email"]))).scalar_one()
            now = utc_now()
            ass1_id = uuid7_str()
            ass2_id = uuid7_str()
            ass_inc_id = uuid7_str()

            ass1 = Assessment(
                id=ass1_id,
                user_id=user_a_row.id,
                submission_id=sub1_id,
                is_materialized=True,
                quality="provisional",
                overall_estimate=Decimal("6.5"),
                limitations_json="[]",
                version_rubric="sw-rubric-v1",
                version_protocol="sw-blind-protocol-v1",
                version_model="deterministic-synthetic-stub-v1",
                version_calibration=None,
                created_at=now,
                materialized_at=now,
            )
            ass2 = Assessment(
                id=ass2_id,
                user_id=user_a_row.id,
                submission_id=sub2_id,
                is_materialized=True,
                quality="calibrated",
                overall_estimate=Decimal("7.0"),
                limitations_json="[]",
                version_rubric="sw-rubric-v1",
                version_protocol="sw-blind-protocol-v1",
                version_model="groq:openai/gpt-oss-120b",
                version_calibration="sw-cal-2026-12",
                created_at=now,
                materialized_at=now,
            )
            ass_inc = Assessment(
                id=ass_inc_id,
                user_id=user_a_row.id,
                submission_id=sub1_id,
                is_materialized=True,
                quality="incomplete",
                overall_estimate=None,
                limitations_json="[]",
                version_rubric="sw-rubric-v1",
                version_protocol="sw-blind-protocol-v1",
                version_model="deterministic-synthetic-stub-v1",
                version_calibration=None,
                created_at=now,
                materialized_at=now,
            )
            db.add_all([ass1, ass2, ass_inc])
            await db.flush()
            for pos, code in enumerate(("TA", "CC", "LR", "GRA")):
                db.add(
                    AssessmentCriterion(
                        assessment_id=ass1_id,
                        position=pos,
                        code=code,
                        band=Decimal("6.5"),
                        rationale="Grounded criterion evaluation.",
                    )
                )
                db.add(
                    AssessmentCriterion(
                        assessment_id=ass_inc_id,
                        position=pos,
                        code=code,
                        band=None if code == "TA" else Decimal("6.0"),
                        rationale="Incomplete TA withheld.",
                    )
                )
            for pos, code in enumerate(("TR", "CC", "LR", "GRA")):
                db.add(
                    AssessmentCriterion(
                        assessment_id=ass2_id,
                        position=pos,
                        code=code,
                        band=Decimal("7.0"),
                        rationale="Grounded Task 2 criterion evaluation.",
                    )
                )
            await db.commit()

        # 4. Composite validation: swapped tasks -> 422, incomplete component -> 422, session mismatch -> 422
        swapped = await client_a.post(
            "/api/v2/writing/composites",
            headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "comp-swapped"},
            json={"task1_assessment_id": ass2_id, "task2_assessment_id": ass1_id},
        )
        assert swapped.status_code == 422
        assert swapped.json()["error"]["code"] == "invalid_composite_tasks"

        inc_comp = await client_a.post(
            "/api/v2/writing/composites",
            headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "comp-inc"},
            json={"task1_assessment_id": ass_inc_id, "task2_assessment_id": ass2_id},
        )
        assert inc_comp.status_code == 422
        assert inc_comp.json()["error"]["code"] == "component_quality_ineligible"

        sess_bad = await client_a.post(
            "/api/v2/writing/composites",
            headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "comp-sess-bad"},
            json={
                "task1_assessment_id": ass1_id,
                "task2_assessment_id": ass2_id,
                "session_id": "different-session-id",
            },
        )
        assert sess_bad.status_code == 422
        assert sess_bad.json()["error"]["code"] == "session_mismatch"

        # Valid 1:2 composite: (6.5 + 2*7.0)/3 = 20.5/3 = 6.833... -> 7.0; quality='provisional' (since T1 is provisional)
        comp_ok = await client_a.post(
            "/api/v2/writing/composites",
            headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "comp-ok-1"},
            json={
                "task1_assessment_id": ass1_id,
                "task2_assessment_id": ass2_id,
                "session_id": "sess-acad-01",
            },
        )
        assert comp_ok.status_code == 201, comp_ok.text
        comp_body = comp_ok.json()
        comp_id = comp_body["composite_id"]
        assert comp_body["task1_band"] == 6.5
        assert comp_body["task2_band"] == 7.0
        assert comp_body["writing_band_estimate"] == 7.0
        assert comp_body["quality"] == "provisional"
        assert comp_body["is_four_skill_ielts_overall"] is False
        assert any(lim["code"] == "writing_skill_composite_only" for lim in comp_body["limitations"])

        # GET owned composite vs BOLA 404
        assert (await client_a.get(f"/api/v2/writing/composites/{comp_id}")).status_code == 200
        assert (await client_b.get(f"/api/v2/writing/composites/{comp_id}")).status_code == 404

        # 5. DELETE visual asset nullifies Submission.visual_asset_id and cleans up file
        del_resp = await client_a.delete(
            f"/api/v2/writing/visual-assets/{vis_id}",
            headers={"X-CSRF-Token": csrf_a},
        )
        assert del_resp.status_code == 200, del_resp.text
        assert del_resp.json()["db_deleted"] is True
        assert del_resp.json()["storage_cleanup_state"] == "deleted"

        async with app.state.session_factory() as db:
            refreshed_sub1 = (await db.execute(select(Submission).where(Submission.id == sub1_id))).scalar_one()
            assert refreshed_sub1.visual_asset_id is None
        visual_dir = Path(test_env["settings"].private_storage_dir) / "visual"
        assert list(visual_dir.glob("*")) == [] or all(os.path.isfile(p) is False for p in visual_dir.glob("*"))

        # 6. Orphan-file cleanup if DB commit fails during POST /api/v2/writing/visual-assets
        mp_orphan = _build_multipart_body(
            boundary=boundary,
            file_bytes=synthesize_minimal_png(96, 64),
            filename="orphan.png",
            file_content_type="image/png",
            metadata={"stimulus_kind": "table"},
        )
        with patch("sqlalchemy.ext.asyncio.AsyncSession.commit", side_effect=RuntimeError("simulated commit failure")):
            err_resp = await client_a.post(
                "/api/v2/writing/visual-assets",
                headers={
                    "X-CSRF-Token": csrf_a,
                    "Idempotency-Key": "vis-orphan-cleanup-1",
                    "Content-Type": f"multipart/form-data; boundary={boundary}",
                },
                content=mp_orphan,
            )
        assert err_resp.status_code == 503
        assert list(visual_dir.glob("*")) == []

        # 7. Additional cross-field, consent, module_mismatch, result_not_ready, and dual-calibrated checks
        miss_vis = await client_a.post(
            "/api/v2/writing/submissions",
            headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "miss-vis-1"},
            json={
                "module": "academic",
                "task": "task1",
                "task_subtype": "academic_visual_report",
                "mode": "daily",
                "prompt": "The table compares freshwater use.",
                "answer": "Overall, agriculture consumed the largest share.",
                "stimulus_source": "private_upload",
                "consent": {"cloud_text": False, "cloud_image": False},
            },
        )
        assert miss_vis.status_code == 422
        assert miss_vis.json()["error"]["code"] == "missing_visual_asset_id"

        miss_inline = await client_a.post(
            "/api/v2/writing/submissions",
            headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "miss-inline-1"},
            json={
                "module": "academic",
                "task": "task1",
                "task_subtype": "academic_visual_report",
                "mode": "daily",
                "prompt": "The table compares freshwater use.",
                "answer": "Overall, agriculture consumed the largest share.",
                "stimulus_source": "structured_inline",
                "consent": {"cloud_text": False, "cloud_image": False},
            },
        )
        assert miss_inline.status_code == 422
        assert miss_inline.json()["error"]["code"] == "missing_structured_visual_context"

        no_text_consent = await client_a.post(
            "/api/v2/writing/submissions",
            headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "no-text-consent-1"},
            json={
                "module": "academic",
                "task": "task2",
                "task_subtype": "academic_essay",
                "mode": "daily",
                "prompt": "Discuss urban public transit investment.",
                "answer": "Public transit lowers emissions.",
                "provider_id": "groq",
                "consent": {"cloud_text": False, "cloud_image": False},
            },
        )
        assert no_text_consent.status_code == 422
        assert no_text_consent.json()["error"]["code"] == "consent_required"

        # Upload fresh visual asset and verify image_consent_required when fixture examiner is disabled
        up2 = await client_a.post(
            "/api/v2/writing/visual-assets",
            headers={
                "X-CSRF-Token": csrf_a,
                "Idempotency-Key": "vis-up-key-2",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
            },
            content=mp_body,
        )
        assert up2.status_code == 201
        vis2_id = up2.json()["visual_asset_id"]

        orig_fix_flag = app.state.settings.enable_deterministic_fixture_examiner
        app.state.settings.enable_deterministic_fixture_examiner = False
        try:
            no_img_consent = await client_a.post(
                "/api/v2/writing/submissions",
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "no-img-consent-1"},
                json={
                    "module": "academic",
                    "task": "task1",
                    "task_subtype": "academic_visual_report",
                    "mode": "daily",
                    "prompt": "The bar chart compares regional solar adoption.",
                    "answer": "Overall, solar adoption increased.",
                    "stimulus_source": "private_upload",
                    "visual_asset_id": vis2_id,
                    "provider_id": "groq",
                    "consent": {"cloud_text": True, "cloud_image": False},
                },
            )
            assert no_img_consent.status_code == 422
            assert no_img_consent.json()["error"]["code"] == "image_consent_required"
        finally:
            app.state.settings.enable_deterministic_fixture_examiner = orig_fix_flag

        # GT Task 1 submission + module_mismatch & result_not_ready & dual-calibrated composite check
        gt_sub_resp = await client_a.post(
            "/api/v2/writing/submissions",
            headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "sub-gt-t1-1"},
            json={
                "module": "general_training",
                "task": "task1",
                "task_subtype": "gt_letter",
                "mode": "daily",
                "prompt": "Write a letter to your local council about a community table tennis room.",
                "answer": "Dear Sir or Madam, I am writing to suggest repairs. Yours faithfully, Alex.",
                "gt_letter_context": {
                    "purpose": "Suggest community hall repairs",
                    "required_bullets": ["Describe issue", "Propose timetable"],
                    "expected_register": "formal",
                },
                "stimulus_source": "none",
                "consent": {"cloud_text": False, "cloud_image": False},
            },
        )
        assert gt_sub_resp.status_code == 201
        gt_sub_id = gt_sub_resp.json()["submission_id"]

        async with app.state.session_factory() as db:
            user_a_row = (await db.execute(select(User).where(User.email == user_a["email"]))).scalar_one()
            now2 = utc_now()
            ass_gt_id = uuid7_str()
            ass_unmat_id = uuid7_str()
            ass_cal1_id = uuid7_str()

            db.add_all(
                [
                    Assessment(
                        id=ass_gt_id,
                        user_id=user_a_row.id,
                        submission_id=gt_sub_id,
                        is_materialized=True,
                        quality="provisional",
                        overall_estimate=Decimal("6.5"),
                        limitations_json="[]",
                        version_rubric="sw-rubric-v1",
                        version_protocol="sw-blind-protocol-v1",
                        version_model="deterministic-synthetic-stub-v1",
                        created_at=now2,
                        materialized_at=now2,
                    ),
                    Assessment(
                        id=ass_unmat_id,
                        user_id=user_a_row.id,
                        submission_id=sub1_id,
                        is_materialized=False,
                        quality=None,
                        overall_estimate=None,
                        limitations_json="[]",
                        created_at=now2,
                        materialized_at=None,
                    ),
                    Assessment(
                        id=ass_cal1_id,
                        user_id=user_a_row.id,
                        submission_id=sub1_id,
                        is_materialized=True,
                        quality="calibrated",
                        overall_estimate=Decimal("6.0"),
                        limitations_json="[]",
                        version_rubric="sw-rubric-v1",
                        version_protocol="sw-blind-protocol-v1",
                        version_model="groq:openai/gpt-oss-120b",
                        version_calibration="sw-cal-2026-12",
                        created_at=now2,
                        materialized_at=now2,
                    ),
                ]
            )
            await db.flush()
            for pos, code in enumerate(("TA", "CC", "LR", "GRA")):
                db.add(
                    AssessmentCriterion(
                        assessment_id=ass_gt_id,
                        position=pos,
                        code=code,
                        band=Decimal("6.5"),
                        rationale="GT letter criterion.",
                    )
                )
                db.add(
                    AssessmentCriterion(
                        assessment_id=ass_cal1_id,
                        position=pos,
                        code=code,
                        band=Decimal("6.0"),
                        rationale="Calibrated Academic Task 1 criterion.",
                    )
                )
            await db.commit()

        mod_mis = await client_a.post(
            "/api/v2/writing/composites",
            headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "comp-mod-mis"},
            json={"task1_assessment_id": ass_gt_id, "task2_assessment_id": ass2_id},
        )
        assert mod_mis.status_code == 422
        assert mod_mis.json()["error"]["code"] == "module_mismatch"

        not_ready = await client_a.post(
            "/api/v2/writing/composites",
            headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "comp-not-ready"},
            json={"task1_assessment_id": ass_unmat_id, "task2_assessment_id": ass2_id},
        )
        assert not_ready.status_code == 409
        assert not_ready.json()["error"]["code"] == "result_not_ready"

        comp_cal = await client_a.post(
            "/api/v2/writing/composites",
            headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "comp-both-cal"},
            json={"task1_assessment_id": ass_cal1_id, "task2_assessment_id": ass2_id},
        )
        assert comp_cal.status_code == 201, comp_cal.text
        # (6.0 + 2*7.0)/3 = 20.0/3 = 6.666... -> 6.5 (since .666 >= .25 and < .75 -> .5)
        assert comp_cal.json()["writing_band_estimate"] == 6.5
        assert comp_cal.json()["quality"] == "calibrated"
