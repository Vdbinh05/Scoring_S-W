"""Truthful feature and provider capabilities matrix (`GET /api/v1/capabilities`)."""
from __future__ import annotations

from fastapi import APIRouter

from app.deps import RateLimitDep, SettingsDep
from app.schemas import (
    CapabilitiesResponse,
    FeatureCapability,
    PracticeMode,
    ProviderCapability,
)
from app.services.provider_policy import (
    first_cloud_policy_block_decision,
    has_ready_text_provider,
    is_task1_local_vertical_ready,
    is_task2_advanced_mode_ready,
    is_task2_mock_mode_ready,
    list_provider_policies,
    list_task1_ready_modes,
    list_task2_ready_modes,
)

router = APIRouter(prefix="/api/v1", tags=["capabilities"])


@router.get("/capabilities", response_model=CapabilitiesResponse)
async def get_capabilities(
    settings: SettingsDep,
    _rl: RateLimitDep,
) -> CapabilitiesResponse:
    has_live_text = has_ready_text_provider(settings)
    advanced_ready = is_task2_advanced_mode_ready(settings)
    mock_ready = is_task2_mock_mode_ready(settings)
    task2_modes: list[PracticeMode] = list_task2_ready_modes(settings)

    # BE-TKT-006, BE-011 & BE-RR-002: /capabilities advertises ONLY modes with a working worker execution path!
    if has_live_text:
        t2_status = "ready"
        if mock_ready:
            mode_detail = "(verified Mock calibration & distinct-family dual examiners active)."
        elif advanced_ready:
            mode_detail = (
                "(Daily & Advanced distinct-family scoring active; Mock mode closed until verified calibration artifact is active)."
            )
        else:
            mode_detail = (
                "(Daily single-examiner scoring active; Advanced & Mock closed until two distinct verified model families are active)."
            )
        t2_reason = (
            "Writing Task 2 intake, blind rubric scoring, and 0-based Unicode code-point verifier active "
            + mode_detail
        )
    elif settings.enable_deterministic_fixture_examiner:
        t2_status = "experimental"
        t2_reason = (
            "Explicit deterministic fixture examiner active for Daily local loopback practice (no cloud consent required); "
            "Advanced & Mock modes closed until distinct verified live cloud model families are ready."
        )
    else:
        t2_status = "unavailable"
        blocked = first_cloud_policy_block_decision(settings)
        if blocked is not None:
            t2_reason = blocked.reason
        else:
            t2_reason = (
                "missing_credentials: submission/outbox pipeline is active, but no scoring provider is configured."
            )

    task1_modes: list[PracticeMode] = list_task1_ready_modes(settings)
    if is_task1_local_vertical_ready(settings):
        t1_status = "experimental"
        t1_reason = (
            "Opt-in local deterministic fixture examiner active for Writing Task 1 Daily practice "
            "(General Training letter + grounded Academic Task 1; missing visual context returns incomplete; "
            "Advanced, Mock, and cloud Task 1 remain closed)."
        )
    elif settings.enable_writing_task1_local_vertical:
        t1_status = "unavailable"
        t1_reason = (
            "missing_credentials: ENABLE_WRITING_TASK1_LOCAL_VERTICAL=true requires "
            "ENABLE_DETERMINISTIC_FIXTURE_EXAMINER=true; live/cloud Task 1 remains closed until multimodal "
            "chart contract and Task 1 calibration exist."
        )
    else:
        t1_status = "unavailable"
        t1_reason = "Schema-ready (TA/CC/LR/GRA) in sw-api-v1; feature-gated outside Writing Task 2 vertical."

    features = [
        FeatureCapability(
            id="auth.invitation_session",
            skill="platform",
            task=None,
            status="ready",
            reason="Invitation-only Argon2id cookie session + X-CSRF-Token protection active.",
            modes=[],
        ),
        FeatureCapability(
            id="writing.task2.scoring",
            skill="writing",
            task="task2",
            status=t2_status,
            reason=t2_reason,
            modes=task2_modes,
        ),
        FeatureCapability(
            id="writing.task1.scoring",
            skill="writing",
            task="task1",
            status=t1_status,
            reason=t1_reason,
            modes=task1_modes,
        ),
        FeatureCapability(
            id="speaking.assessment",
            skill="speaking",
            task="speaking_full",
            status="unavailable",
            reason="Audio evidence & FC/LR/GRA/P schema defined; Speaking runtime is feature-gated in Milestone B2.",
            modes=["daily"],
        ),
        FeatureCapability(
            id="disputes.intake",
            skill="platform",
            task=None,
            status="ready",
            reason="Idempotent, owner-scoped dispute intake (self_report, human_same_submission, observable_error) active.",
            modes=[],
        ),
    ]

    providers: list[ProviderCapability] = [
        ProviderCapability(
            provider_id=d.provider_id,
            modality=d.modality,
            status=d.status,
            reason=d.reason,
            requires_cloud_consent=d.requires_cloud_consent,
            supports_byok=d.supports_byok,
        )
        for d in list_provider_policies(settings)
    ]

    return CapabilitiesResponse(
        contract_version="sw-api-v1",
        features=features,
        providers=providers,
    )
