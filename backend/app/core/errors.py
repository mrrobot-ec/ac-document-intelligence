"""Three error classes, one HTTP mapping — the whole error architecture."""
from __future__ import annotations

from typing import Any


class AppError(Exception):
    status_code = 500
    code = "internal_error"

    def __init__(self, message: str, **context: Any) -> None:
        super().__init__(message)
        self.message = message
        self.context = context

    def to_problem(self) -> dict[str, Any]:
        extra = {"context": self.context} if self.context else {}
        return {"code": self.code, "message": self.message, **extra}


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"


class InvalidInputError(AppError):
    status_code = 422
    code = "invalid_input"


class ExternalServiceError(AppError):
    status_code = 502
    code = "external_service_error"
