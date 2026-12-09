"""FastAPI modular monolith entrypoint (`sw-api-v1`)."""
from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app._paths import REPO_ROOT
from app.api_profile import API_PROFILE_HEADER
from app.config import Settings, get_settings
from app.db.session import build_async_engine, build_session_factory
from app.errors import AppError
from app.logging_utils import configure_safe_logging
from app.middleware import RequestIdAndBodyLimitMiddleware, generate_request_id
from app.routers import (
    assessments,
    auth,
    capabilities,
    disputes,
    gated,
    jobs,
    submissions,
    v2_common,
    v2_speaking_byok,
    v2_writing,
)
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


_HTTP_METHODS: frozenset[str] = frozenset({"get", "post", "put", "patch", "delete"})


def _rewrite_schema_refs(node: Any, renamed_schemas: dict[str, str]) -> Any:
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for k, v in node.items():
            if k == "$ref" and isinstance(v, str) and v.startswith("#/components/schemas/"):
                name = v.removeprefix("#/components/schemas/")
                out[k] = f"#/components/schemas/{renamed_schemas.get(name, name)}"
            else:
                out[k] = _rewrite_schema_refs(v, renamed_schemas)
        return out
    if isinstance(node, list):
        return [_rewrite_schema_refs(item, renamed_schemas) for item in node]
    return node


def _build_canonical_runtime_openapi(app_instance: FastAPI) -> dict[str, Any]:
    """Build route-parity-verified canonical OpenAPI 3.1.0 merging frozen `sw-api-v1` and `sw-api-v2` (`C20-BE-B05`)."""
    if app_instance.openapi_schema is not None:
        return app_instance.openapi_schema

    v1_path = REPO_ROOT / "packages" / "contracts" / "openapi.json"
    v2_path = REPO_ROOT / "packages" / "contracts" / "v2" / "openapi.json"
    v1_raw = v1_path.read_bytes()
    v2_raw = v2_path.read_bytes()
    v1_spec: dict[str, Any] = json.loads(v1_raw.decode("utf-8"))
    v2_spec: dict[str, Any] = json.loads(v2_raw.decode("utf-8"))

    # Verify live FastAPI registered routes match canonical v1 + v2 paths/methods 1:1
    live_schema = get_openapi(
        title=app_instance.title,
        version=app_instance.version,
        openapi_version=app_instance.openapi_version,
        summary=app_instance.summary,
        routes=app_instance.routes,
    )
    live_paths: dict[str, Any] = live_schema.get("paths", {})
    expected_paths: dict[str, Any] = {**v1_spec.get("paths", {}), **v2_spec.get("paths", {})}
    if set(live_paths.keys()) != set(expected_paths.keys()):
        raise RuntimeError(
            "Runtime FastAPI routes diverged from canonical v1/v2 OpenAPI contracts: "
            f"live_only={sorted(set(live_paths) - set(expected_paths))}, "
            f"canonical_only={sorted(set(expected_paths) - set(live_paths))}"
        )
    for route, methods_obj in expected_paths.items():
        canon_methods = {m.lower() for m in methods_obj if m.lower() in _HTTP_METHODS}
        reg_methods = {m.lower() for m in live_paths[route] if m.lower() in _HTTP_METHODS}
        if reg_methods != canon_methods:
            raise RuntimeError(f"Runtime HTTP methods diverged on {route}: {reg_methods} != {canon_methods}")

    # Merge components cleanly: preserve v2 names verbatim and namespace differing v1 schemas as V1_<Name>
    v1_comp = v1_spec.get("components", {})
    v2_comp = v2_spec.get("components", {})
    v1_schemas = v1_comp.get("schemas", {})
    v2_schemas = v2_comp.get("schemas", {})

    renamed_v1_schemas: dict[str, str] = {}
    merged_schemas: dict[str, Any] = copy.deepcopy(v2_schemas)
    for name, schema_obj in v1_schemas.items():
        if name in merged_schemas and merged_schemas[name] != schema_obj:
            renamed_v1_schemas[name] = f"V1_{name}"

    for name, schema_obj in v1_schemas.items():
        target_name = renamed_v1_schemas.get(name, name)
        if target_name not in merged_schemas:
            merged_schemas[target_name] = _rewrite_schema_refs(copy.deepcopy(schema_obj), renamed_v1_schemas)

    merged_components: dict[str, Any] = {
        "securitySchemes": {**copy.deepcopy(v1_comp.get("securitySchemes", {})), **copy.deepcopy(v2_comp.get("securitySchemes", {}))},
        "headers": {**copy.deepcopy(v1_comp.get("headers", {})), **copy.deepcopy(v2_comp.get("headers", {}))},
        "parameters": {**copy.deepcopy(v1_comp.get("parameters", {})), **copy.deepcopy(v2_comp.get("parameters", {}))},
        "responses": {**copy.deepcopy(v1_comp.get("responses", {})), **copy.deepcopy(v2_comp.get("responses", {}))},
        "schemas": merged_schemas,
    }

    merged_paths: dict[str, Any] = {}
    for route, methods_obj in v1_spec.get("paths", {}).items():
        merged_paths[route] = _rewrite_schema_refs(copy.deepcopy(methods_obj), renamed_v1_schemas)
    for route, methods_obj in v2_spec.get("paths", {}).items():
        merged_paths[route] = copy.deepcopy(methods_obj)

    merged_doc: dict[str, Any] = {
        "openapi": "3.1.0",
        "info": copy.deepcopy(v2_spec.get("info", {"title": app_instance.title, "version": app_instance.version})),
        "x-contract-versions": ["sw-api-v1", "sw-api-v2"],
        "x-v1-sha256": hashlib.sha256(v1_raw).hexdigest(),
        "x-v2-sha256": hashlib.sha256(v2_raw).hexdigest(),
        "paths": merged_paths,
        "components": merged_components,
    }
    if "x-api-profile" in v2_spec:
        merged_doc["x-api-profile"] = copy.deepcopy(v2_spec["x-api-profile"])
    app_instance.openapi_schema = merged_doc
    return merged_doc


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
        max_visual_upload_bytes=cfg.max_visual_upload_bytes,
        max_audio_upload_bytes=cfg.max_audio_upload_bytes,
    )
    # INT-008: Starlette `add_middleware` is LIFO, so adding CORSMiddleware LAST ensures it runs
    # OUTERMOST and attaches CORS headers even when RequestIdAndBodyLimitMiddleware fast-rejects oversized bodies.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "X-CSRF-Token",
            "Idempotency-Key",
            "X-Request-Id",
            API_PROFILE_HEADER,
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
    app.include_router(v2_common.router)
    app.include_router(v2_writing.router)
    app.include_router(v2_speaking_byok.router)

    app.openapi = lambda: _build_canonical_runtime_openapi(app)  # type: ignore[method-assign]

    return app


app = create_app()
