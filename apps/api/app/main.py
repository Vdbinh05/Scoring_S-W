"""FastAPI modular monolith entrypoint (`sw-api-v1`)."""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app._paths import REPO_ROOT
from app.config import Settings, get_settings
from app.db.session import build_async_engine, build_session_factory
from app.errors import AppError
from app.logging_utils import configure_safe_logging
from app.middleware import RequestIdAndBodyLimitMiddleware, generate_request_id
from app.routers import assessments, auth, capabilities, disputes, gated, jobs, submissions
from app.security import SlidingWindowRateLimiter
from app.services.provider_policy import has_configured_cloud_provider
from services.providers.adapters import (
    DisabledProviderAdapter,
    GeminiAdapter,
    GroqAdapter,
    OpenRouterAdapter,
)
from services.providers.base import (
    ExaminerPort,
    ProviderMissingCredentialsError,
    ProviderPolicyError,
)
from services.providers.circuit_breaker import CircuitBreakerRegistry
from services.providers.fixture_examiner import DeterministicFixtureExaminer
from services.scoring.retrieval import SafeBM25Retriever

logger = configure_safe_logging()


def build_examiner_resolver(
    settings: Settings,
    *,
    breakers: CircuitBreakerRegistry | None = None,
) -> Any:
    cb = breakers or CircuitBreakerRegistry()

    def _resolve(provider_id: str | None, *, consent_cloud_text: bool = False) -> ExaminerPort:
        chosen = provider_id
        if chosen is None:
            if consent_cloud_text:
                if settings.groq_api_key is not None:
                    chosen = "groq"
                elif settings.openrouter_api_key is not None:
                    chosen = "openrouter"
                elif settings.gemini_api_key is not None and (
                    settings.gemini_tier.lower() != "free" or settings.allow_training_tier_providers
                ):
                    chosen = "gemini"
                elif settings.enable_claude_provider and settings.claude_api_key is not None:
                    chosen = "claude"
                elif settings.enable_ollama_local and settings.ollama_model:
                    chosen = "ollama_local"
                elif settings.enable_deterministic_fixture_examiner:
                    chosen = "deterministic-synthetic-stub"
                else:
                    raise ProviderMissingCredentialsError("default")
            else:
                # BE-TKT-003: Never select a cloud provider when consent_cloud_text is False!
                if settings.enable_ollama_local and settings.ollama_model:
                    chosen = "ollama_local"
                elif settings.enable_deterministic_fixture_examiner:
                    chosen = "deterministic-synthetic-stub"
                elif has_configured_cloud_provider(settings):
                    raise ProviderPolicyError(
                        "default",
                        "consent_required",
                        "consent.cloud_text=true is required because only cloud LLM providers are configured.",
                    )
                else:
                    raise ProviderMissingCredentialsError("default")

        if chosen == "deterministic-synthetic-stub":
            if not settings.enable_deterministic_fixture_examiner:
                raise ProviderMissingCredentialsError("deterministic-synthetic-stub")
            return DeterministicFixtureExaminer()
        if chosen == "groq":
            return GroqAdapter(
                api_key_getter=lambda: settings.groq_api_key.get_secret_value() if settings.groq_api_key else None,
                model=settings.groq_model,
                breakers=cb,
            )
        if chosen == "gemini":
            return GeminiAdapter(
                api_key_getter=lambda: settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else None,
                model=settings.gemini_model,
                tier=settings.gemini_tier,
                allow_training_tier=settings.allow_training_tier_providers,
                breakers=cb,
            )
        if chosen == "openrouter":
            return OpenRouterAdapter(
                api_key_getter=lambda: (
                    settings.openrouter_api_key.get_secret_value() if settings.openrouter_api_key else None
                ),
                model=settings.openrouter_model,
                breakers=cb,
            )
        if chosen == "claude":
            return DisabledProviderAdapter("claude", "ENABLE_CLAUDE_PROVIDER is false by policy.")
        if chosen == "ollama_local":
            return DisabledProviderAdapter("ollama_local", "ENABLE_OLLAMA_LOCAL is false by policy.")
        raise ProviderMissingCredentialsError(chosen)

    return _resolve


def _req_id(request: Request) -> str:
    rid = getattr(request.state, "request_id", None)
    if isinstance(rid, str) and rid:
        return rid
    scope_state = request.scope.get("state") or {}
    if isinstance(scope_state, dict) and scope_state.get("request_id"):
        return str(scope_state["request_id"])
    return generate_request_id()


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        yield
        await app_instance.state.engine.dispose()

    app = FastAPI(
        title="IELTS AI Lab — Speaking & Writing Assessment API",
        version="1.0.0",
        summary="Canonical sw-api-v1 FastAPI modular monolith.",
        lifespan=lifespan,
    )

    engine = build_async_engine(cfg.database_url)
    session_factory = build_session_factory(engine)
    dataset_path = REPO_ROOT / "datasets" / "synthetic_writing_task2.json"
    retriever = SafeBM25Retriever(dataset_path) if dataset_path.exists() else None
    breakers = CircuitBreakerRegistry()

    app.state.settings = cfg
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.rate_limiter = SlidingWindowRateLimiter(cfg.rate_limit_requests_per_minute)
    app.state.retriever = retriever
    app.state.breakers = breakers
    app.state.examiner_resolver = build_examiner_resolver(cfg, breakers=breakers)

    # Explicit CORS allowlist (never '*' with credentials)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "X-CSRF-Token",
            "Idempotency-Key",
            "X-Request-Id",
        ],
        expose_headers=["X-Request-Id", "Retry-After"],
    )
    app.add_middleware(
        RequestIdAndBodyLimitMiddleware,
        max_body_size_bytes=cfg.max_body_size_bytes,
    )

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        rid = _req_id(request)
        err_body: dict[str, Any] = {
            "code": exc.code,
            "message": exc.message,
            "retryable": exc.retryable,
            "request_id": rid,
        }
        if exc.details:
            err_body["details"] = [{"field": d.field, "issue": d.issue} for d in exc.details]
        headers = {"X-Request-Id": rid}
        if exc.retry_after is not None:
            headers["Retry-After"] = str(exc.retry_after)
        return JSONResponse(status_code=exc.status_code, content={"error": err_body}, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        rid = _req_id(request)
        details = []
        for item in exc.errors():
            loc_parts = [str(p) for p in item.get("loc", ()) if p != "body"]
            field_name = ".".join(loc_parts) or "request"
            details.append({"field": field_name, "issue": str(item.get("msg", "Invalid value"))})
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "Request payload failed schema validation.",
                    "retryable": False,
                    "request_id": rid,
                    "details": details,
                }
            },
            headers={"X-Request-Id": rid},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        rid = _req_id(request)
        code_map = {
            400: "bad_request",
            401: "unauthenticated",
            403: "forbidden",
            404: "not_found",
            405: "method_not_allowed",
            409: "conflict",
            422: "validation_error",
            429: "rate_limited",
            503: "service_unavailable",
        }
        status_code = exc.status_code if exc.status_code in code_map else 400
        return JSONResponse(
            status_code=status_code,
            content={
                "error": {
                    "code": code_map.get(status_code, "http_error"),
                    "message": str(exc.detail) if isinstance(exc.detail, str) else "HTTP request error.",
                    "retryable": status_code in {429, 503},
                    "request_id": rid,
                }
            },
            headers={"X-Request-Id": rid},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(request: Request, exc: Exception) -> JSONResponse:
        rid = _req_id(request)
        logger.error("Unhandled server error request_id=%s type=%s", rid, type(exc).__name__)
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": "service_unavailable",
                    "message": "Internal service error; please retry with X-Request-Id correlation.",
                    "retryable": True,
                    "request_id": rid,
                }
            },
            headers={"X-Request-Id": rid},
        )

    app.include_router(auth.router)
    app.include_router(capabilities.router)
    app.include_router(submissions.router)
    app.include_router(assessments.router)
    app.include_router(jobs.router)
    app.include_router(disputes.router)
    app.include_router(gated.router)

    return app


app = create_app()
