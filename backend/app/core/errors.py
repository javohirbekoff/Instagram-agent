"""Application error hierarchy. Every error has a stable machine code and an HTTP status."""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    code = "INTERNAL_ERROR"
    status_code = 500
    retryable = False

    def __init__(self, message: str = "", *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message or self.code)
        self.message = message or self.code
        self.details = details or {}


class ValidationFailed(AppError):
    code, status_code = "VALIDATION_FAILED", 400


class NotAuthenticated(AppError):
    code, status_code = "NOT_AUTHENTICATED", 401


class AccessDenied(AppError):
    code, status_code = "ACCESS_DENIED", 403


class CsrfFailed(AppError):
    code, status_code = "CSRF_FAILED", 403


class NotFound(AppError):
    code, status_code = "NOT_FOUND", 404


class Conflict(AppError):
    code, status_code = "CONFLICT", 409


class RateLimited(AppError):
    code, status_code, retryable = "RATE_LIMITED", 429, True


class ExternalServiceError(AppError):
    code, status_code, retryable = "EXTERNAL_SERVICE_ERROR", 502, True


class GoogleOAuthError(ExternalServiceError):
    code = "GOOGLE_OAUTH_FAILED"
    retryable = False


class DependencyUnavailable(AppError):
    code, status_code, retryable = "DEPENDENCY_UNAVAILABLE", 503, True


class ProviderNotConnected(AppError):
    code, status_code = "PROVIDER_NOT_CONNECTED", 503
