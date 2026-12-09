"""Environment-driven settings with safe loopback defaults and zero hardcoded secrets."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app._paths import REPO_ROOT

DEPLOYED_PROD_LIKE_ENVS: frozenset[str] = frozenset({"production", "staging", "prod"})
DEV_SEED_ALLOWED_ENVS: frozenset[str] = frozenset({"development", "dev", "test", "review"})
DEFAULT_DEV_DB_PASSWORD_MARKER = "sw_dev_loopback_only_change_me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=None,
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = Field(default="development", alias="APP_ENV")
    host: str = Field(default="127.0.0.1", alias="HOST")
    port: int = Field(default=8000, alias="PORT")

    database_url: str = Field(
        default="postgresql+asyncpg://sw_app:sw_dev_loopback_only_change_me@127.0.0.1:5432/scoring_sw",
        alias="DATABASE_URL",
    )
    redis_url: str = Field(default="redis://127.0.0.1:6379/0", alias="REDIS_URL")

    session_cookie_name: str = Field(default="sw_session", alias="SESSION_COOKIE_NAME")
    pre_csrf_cookie_name: str = Field(default="sw_csrf_pre", alias="PRE_CSRF_COOKIE_NAME")
    session_ttl_seconds: int = Field(default=86400, ge=60, alias="SESSION_TTL_SECONDS")
    cookie_secure: bool = Field(default=False, alias="COOKIE_SECURE")
    cors_allowed_origins_raw: str = Field(
        default="http://127.0.0.1:3000,http://localhost:3000,http://127.0.0.1:5173,http://localhost:5173",
        alias="CORS_ALLOWED_ORIGINS",
    )
    max_body_size_bytes: int = Field(default=65536, ge=1024, le=10_485_760, alias="MAX_BODY_SIZE_BYTES")
    max_visual_upload_bytes: int = Field(
        default=5_242_880, ge=1024, le=20_971_520, alias="MAX_VISUAL_UPLOAD_BYTES"
    )
    max_audio_upload_bytes: int = Field(
        default=26_214_400, ge=1024, le=52_428_800, alias="MAX_AUDIO_UPLOAD_BYTES"
    )
    media_retention_days: int = Field(default=30, ge=1, le=3650, alias="MEDIA_RETENTION_DAYS")
    private_storage_dir: Path = Field(
        default=REPO_ROOT / "storage" / "private",
        alias="PRIVATE_STORAGE_DIR",
    )

    chart_tesseract_path: Path | None = Field(default=None, alias="SW_CHART_TESSERACT_PATH")
    chart_tessdata_dir: Path | None = Field(default=None, alias="SW_CHART_TESSDATA_DIR")

    # Rate limit defaults (per user or client IP window)
    rate_limit_requests_per_minute: int = Field(default=120, ge=1, alias="RATE_LIMIT_RPM")

    # Scoring & Calibration Honesty
    calibration_version: str | None = Field(default=None, alias="CALIBRATION_VERSION")
    enable_dual_examiner: bool = Field(default=False, alias="ENABLE_DUAL_EXAMINER")
    enable_deterministic_fixture_examiner: bool = Field(
        default=False, alias="ENABLE_DETERMINISTIC_FIXTURE_EXAMINER"
    )
    enable_writing_task1_local_vertical: bool = Field(
        default=False, alias="ENABLE_WRITING_TASK1_LOCAL_VERTICAL"
    )

    # Provider Governance & Privacy Gates (Free-Only by Default)
    allow_paid_providers: bool = Field(default=False, alias="ALLOW_PAID_PROVIDERS")
    allow_training_tier_providers: bool = Field(
        default=False, alias="ALLOW_TRAINING_TIER_PROVIDERS"
    )
    groq_free_tier_verified: bool = Field(default=False, alias="GROQ_FREE_TIER_VERIFIED")
    gemini_tier_verified: bool = Field(default=False, alias="GEMINI_TIER_VERIFIED")
    enable_claude_provider: bool = Field(default=False, alias="ENABLE_CLAUDE_PROVIDER")
    enable_ollama_local: bool = Field(default=False, alias="ENABLE_OLLAMA_LOCAL")

    groq_api_key: SecretStr | None = Field(default=None, alias="GROQ_API_KEY")
    groq_model: str = Field(default="openai/gpt-oss-120b", alias="GROQ_MODEL")
    groq_vision_model: str = Field(default="qwen/qwen3.8-27b", alias="GROQ_VISION_MODEL")
    groq_whisper_model: str = Field(default="whisper-large-v3-turbo", alias="GROQ_WHISPER_MODEL")
    groq_whisper_min_billed_seconds: int = Field(
        default=10, ge=1, le=300, alias="GROQ_WHISPER_MIN_BILLED_SECONDS"
    )
    groq_free_tier_model_allowlist_raw: str = Field(
        default="openai/gpt-oss-120b,openai/gpt-oss-20b,qwen/qwen3.8-27b",
        alias="GROQ_FREE_TIER_MODEL_ALLOWLIST",
    )

    gemini_api_key: SecretStr | None = Field(default=None, alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-3.8-flash", alias="GEMINI_MODEL")
    gemini_tier: str = Field(default="free", alias="GEMINI_TIER")
    gemini_model_allowlist_raw: str = Field(
        default="gemini-3.8-flash,gemini-3.6-flash,gemini-3.5-flash-lite,gemini-3.1-pro,gemini-4-hydrogen,gemini-4-neon,gemini-4-carbon",
        alias="GEMINI_MODEL_ALLOWLIST",
    )

    openrouter_api_key: SecretStr | None = Field(default=None, alias="OPENROUTER_API_KEY")
    openrouter_model: str = Field(
        default="google/gemma-4-31b-it:free", alias="OPENROUTER_MODEL"
    )
    openrouter_free_model_allowlist_raw: str = Field(
        default="google/gemma-4-31b-it:free,google/gemma-4-26b-a4b-it:free,openai/gpt-oss-120b:free,openai/gpt-oss-20b:free,qwen/qwen3-coder:free,meta-llama/llama-3.3-70b-instruct:free,openrouter/free",
        alias="OPENROUTER_FREE_MODEL_ALLOWLIST",
    )

    claude_api_key: SecretStr | None = Field(default=None, alias="CLAUDE_API_KEY")
    ollama_base_url: str = Field(default="http://127.0.0.1:11434", alias="OLLAMA_BASE_URL")
    ollama_model: str | None = Field(default=None, alias="OLLAMA_MODEL")

    azure_speech_key: SecretStr | None = Field(default=None, alias="AZURE_SPEECH_KEY")
    azure_speech_region: str | None = Field(default=None, alias="AZURE_SPEECH_REGION")
    azure_speech_free_tier_verified: bool = Field(
        default=False, alias="AZURE_SPEECH_FREE_TIER_VERIFIED"
    )
    enable_scoped_eval_cache: bool = Field(default=True, alias="ENABLE_SCOPED_EVAL_CACHE")

    # Worker Pipeline Timeout, Lease TTL, & Runtime Quota Admission Knobs (`BE-12-009`)
    quota_budget_limit: int = Field(default=100, ge=0, alias="QUOTA_BUDGET_LIMIT")
    quota_max_concurrent: int = Field(default=2, ge=1, alias="QUOTA_MAX_CONCURRENT")
    worker_call_timeout_seconds: float = Field(
        default=110.0,
        ge=1.0,
        le=3600.0,
        alias="WORKER_CALL_TIMEOUT_SECONDS",
    )
    worker_lease_ttl_seconds: int = Field(
        default=150,
        ge=5,
        le=7200,
        alias="WORKER_LEASE_TTL_SECONDS",
    )

    # B4 BYOK Master Key (base64-encoded 32-byte key stored strictly outside DB) & Feature Gates
    byok_master_key_b64: SecretStr | None = Field(default=None, alias="BYOK_MASTER_KEY_B64")
    enable_learning_features: bool = Field(default=False, alias="ENABLE_LEARNING_FEATURES")
    enable_privacy_self_service: bool = Field(default=False, alias="ENABLE_PRIVACY_SELF_SERVICE")
    max_custom_questions_per_user: int = Field(
        default=200, ge=1, le=10000, alias="MAX_CUSTOM_QUESTIONS_PER_USER"
    )

    @field_validator(
        "calibration_version",
        "ollama_model",
        "azure_speech_region",
        mode="before",
    )
    @classmethod
    def _empty_str_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator(
        "groq_api_key",
        "gemini_api_key",
        "openrouter_api_key",
        "claude_api_key",
        "azure_speech_key",
        "byok_master_key_b64",
        mode="before",
    )
    @classmethod
    def _empty_secret_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _enforce_prod_like_fail_closed_guards(self) -> Settings:
        if self.worker_lease_ttl_seconds < self.worker_call_timeout_seconds + 30:
            raise ValueError(
                "WORKER_LEASE_TTL_SECONDS must be >= WORKER_CALL_TIMEOUT_SECONDS + 30 "
                "to prevent premature lease expiry during multi-call scoring pipelines."
            )
        env_norm = self.app_env.strip().lower()
        if env_norm in DEPLOYED_PROD_LIKE_ENVS:
            if not self.cookie_secure:
                raise ValueError(
                    f"OPS-001: COOKIE_SECURE must be true when APP_ENV='{self.app_env}'."
                )
            if self.enable_deterministic_fixture_examiner:
                raise ValueError(
                    f"OPS-001: ENABLE_DETERMINISTIC_FIXTURE_EXAMINER must be false when APP_ENV='{self.app_env}'."
                )
            if self.enable_writing_task1_local_vertical:
                raise ValueError(
                    f"OPS-001: ENABLE_WRITING_TASK1_LOCAL_VERTICAL must be false when APP_ENV='{self.app_env}'."
                )
            if DEFAULT_DEV_DB_PASSWORD_MARKER in self.database_url:
                raise ValueError(
                    f"OPS-001: Default loopback development database password is forbidden when APP_ENV='{self.app_env}'."
                )
        return self

    @property
    def groq_free_tier_model_allowlist(self) -> frozenset[str]:
        return frozenset(
            item.strip()
            for item in self.groq_free_tier_model_allowlist_raw.split(",")
            if item.strip()
        )

    @property
    def gemini_model_allowlist(self) -> frozenset[str]:
        return frozenset(
            item.strip()
            for item in self.gemini_model_allowlist_raw.split(",")
            if item.strip()
        )

    @property
    def openrouter_free_model_allowlist(self) -> frozenset[str]:
        return frozenset(
            item.strip()
            for item in self.openrouter_free_model_allowlist_raw.split(",")
            if item.strip()
        )

    @property
    def cors_allowed_origins(self) -> list[str]:
        origins = [item.strip() for item in self.cors_allowed_origins_raw.split(",") if item.strip()]
        for origin in origins:
            if origin == "*":
                raise ValueError("Wildcard '*' CORS origin is forbidden when credentials/cookies are enabled")
        return origins


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
