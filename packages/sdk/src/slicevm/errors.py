"""The one error type every client method raises."""

from __future__ import annotations

from typing import Literal, get_args

ApiErrorCode = Literal[
    "bad_request",
    "unauthorized",
    "forbidden",
    "payload_too_large",
    "rate_limited",
    "quota_exceeded",
    "overloaded",
    "not_found",
    "internal",
    # Account secrets (management API) and runs of functions bound to them.
    "conflict",
    "in_use",
    "limit",
    "no_plan",
    "stale_key",
    "unknown_secret",
    "secret_missing",
    "secrets_unavailable",
    "secrets_unconfigured",
]
"""Codes the API sends in ``{"error": {"code", "message"}}``."""

ClientErrorCode = Literal["timeout", "network_error", "local_runtime_error", "unsupported"]
"""Codes the client produces itself, never sent by the API:

- ``timeout``: the request exceeded ``timeout_ms``
- ``network_error``: the request failed before an HTTP response arrived
- ``local_runtime_error``: the local ``slice mcp`` process failed or exited
- ``unsupported``: the operation or option is not available in the current mode
"""

SliceErrorCode = Literal[ApiErrorCode, ClientErrorCode]

_API_CODES: frozenset[str] = frozenset(get_args(ApiErrorCode))


def is_api_error_code(value: object) -> bool:
    return isinstance(value, str) and value in _API_CODES


def code_for_status(status: int) -> ApiErrorCode:
    """Fallback when the body is not an API error (for example a proxy error page)."""
    return {
        400: "bad_request",
        401: "unauthorized",
        403: "forbidden",
        404: "not_found",
        409: "conflict",
        413: "payload_too_large",
        429: "rate_limited",
        503: "overloaded",
    }.get(status, "internal")  # type: ignore[return-value]


class SliceApiError(Exception):
    """Raised by every client method.

    Attributes:
        code: the API error code, or a client code (see :data:`ClientErrorCode`).
        message: human-readable text.
        status: HTTP status, or 0 when no HTTP response was received.
        request_id: ``X-Slice-Request-Id`` when the server sent one.
    """

    def __init__(self, code: str, message: str, status: int = 0, request_id: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.request_id = request_id

    def __repr__(self) -> str:
        return (
            f"SliceApiError(code={self.code!r}, message={self.message!r}, "
            f"status={self.status}, request_id={self.request_id!r})"
        )
