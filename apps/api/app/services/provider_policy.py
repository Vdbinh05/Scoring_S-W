"""Provider availability and consent policy helpers shared by capabilities, submissions, and worker."""
from __future__ import annotations

from app.config import Settings

CLOUD_PROVIDER_IDS: frozenset[str] = frozenset({"groq", "gemini", "openrouter", "claude"})
KNOWN_PROVIDER_IDS: frozenset[str] = frozenset(
    {"groq", "gemini", "openrouter", "claude", "ollama_local", "deterministic-synthetic-stub"}
)


def has_configured_cloud_provider(settings: Settings) -> bool:
    gemini_ready = settings.gemini_api_key is not None and (
        settings.gemini_tier.lower() != "free" or settings.allow_training_tier_providers
    )
    claude_ready = settings.enable_claude_provider and settings.claude_api_key is not None
    return any(
        (
            settings.groq_api_key is not None,
            settings.openrouter_api_key is not None,
            gemini_ready,
            claude_ready,
        )
    )


def has_enabled_non_cloud_provider(settings: Settings) -> bool:
    ollama_ready = settings.enable_ollama_local and bool(settings.ollama_model)
    return bool(ollama_ready or settings.enable_deterministic_fixture_examiner)
