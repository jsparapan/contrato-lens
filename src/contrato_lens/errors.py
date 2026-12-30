"""One structured error shape for the model provider and for public data sources."""

from __future__ import annotations

from enum import StrEnum
from typing import Any


class ErrorCategory(StrEnum):
    TRANSIENT = "transient"
    VALIDATION = "validation"
    BUSINESS = "business"
    PERMISSION = "permission"


class AppError(Exception):
    def __init__(self, category: ErrorCategory, code: str, message: str, *, is_retryable: bool):
        super().__init__(message)
        self.category = category
        self.code = code
        self.message = message
        self.is_retryable = is_retryable

    def to_dict(self) -> dict[str, Any]:
        return {
            "error_category": self.category.value,
            "code": self.code,
            "is_retryable": self.is_retryable,
            "message": self.message,
        }


class LLMError(AppError):
    pass


class SourceError(AppError):
    """A public source failed or refused. It never means "no results"."""
