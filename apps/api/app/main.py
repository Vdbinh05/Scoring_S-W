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
from app.services.provider_policy import (
    build_dual_examiner_resolvers,
    build_examiner_resolver,
)
from services.providers.circuit_breaker import CircuitBreakerRegistry
from services.scoring.retrieval import SafeBM25Retriever

logger = configure_safe_logging()

__all__ = [
    "app",
    "build_dual_examiner_resolvers",
    "build_examiner_resolver",
    "create_app",
]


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
    app.state.dual_examiner_resolvers = build_dual_examiner_resolvers(cfg, breakers=breakers)

    # Inner body-size cap & request-id correlation middleware
    app.add_middleware(
        RequestIdAndBodyLimitMiddleware,
        max_body_size_bytes=cfg.max_body_size_bytes,
    )
    # INT-008: Starlette `add_middleware` is LIFO, so adding CORSMiddleware LAST ensures it runs
    # OUTERMOST and attaches CORS headers even when RequestIdAndBodyLimitMiddleware fast-rejects oversized bodies.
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
