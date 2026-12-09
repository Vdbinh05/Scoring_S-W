"""V2 custom-practice representation selection and idempotency fingerprinting."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Annotated, Any, Literal

from fastapi import Depends, Header
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError

from app.errors import AppError, ValidationDetail

API_PROFILE_HEADER = "X-SW-API-Profile"
CUSTOM_PRACTICE_PROFILE = "custom-practice-v1"
ApiProfile = Literal["custom-practice-v1"] | None


def read_api_profile(
    values: Annotated[list[str] | None, Header(alias=API_PROFILE_HEADER)] = None,
) -> ApiProfile:
    if values is None:
        return None
    if values == [CUSTOM_PRACTICE_PROFILE]:
        return CUSTOM_PRACTICE_PROFILE
    raise AppError(
        status_code=422,
        code="unsupported_api_profile",
        message=f"Use {API_PROFILE_HEADER}: {CUSTOM_PRACTICE_PROFILE} or omit the header.",
    )


ApiProfileDep = Annotated[ApiProfile, Depends(read_api_profile)]


def require_custom_profile(profile: ApiProfile, fields: Iterable[str]) -> None:
    if profile is not None:
        return
    required_fields = sorted(fields)
    if required_fields:
        raise AppError(
            status_code=422,
            code="api_profile_required",
            message=f"Send {API_PROFILE_HEADER}: {CUSTOM_PRACTICE_PROFILE} to use these fields.",
            details=[ValidationDetail(field=field, issue="Requires custom-practice-v1.") for field in required_fields],
        )


def profile_request_payload(profile: ApiProfile, payload: dict[str, Any]) -> dict[str, Any]:
    if profile is None:
        return payload
    return {**payload, "_api_profile": profile}


def validate_profile_body[ModelT: BaseModel](model: type[ModelT], body: Any) -> ModelT:
    try:
        return model.model_validate(body)
    except ValidationError as exc:
        errors = [{**error, "loc": ("body", *error["loc"])} for error in exc.errors()]
        raise RequestValidationError(errors) from exc


def profile_response[LegacyT: BaseModel, ExtendedT: BaseModel](
    profile: ApiProfile,
    legacy_model: type[LegacyT],
    extended: ExtendedT,
) -> LegacyT | ExtendedT:
    if profile is not None:
        return extended
    return legacy_model.model_validate(extended, from_attributes=True)
