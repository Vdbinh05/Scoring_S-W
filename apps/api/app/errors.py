"""Domain and HTTP error hierarchy mapping cleanly to sw-api-v1 ErrorEnvelope."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class ValidationDetail:
    field: str
    issue: str


class AppError(Exception):
    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        retryable: bool = False,
        retry_after: int | None = None,
        details: list[ValidationDetail] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retryable = retryable
        self.retry_after = retry_after
        self.details = details
