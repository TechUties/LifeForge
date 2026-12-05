"""Gateway error codes to the frozen failure-class enum.

Human gate (items 23 and 24): a mapped class is an audit label. It does not
raise a tool's authority. Kill-switch denials are not retryable. Event codes
are label tokens; person and model text is not copied into the failure block.
"""
from __future__ import annotations

import contextvars
import re
from typing import Any

FAILURE_CLASSES = (
    "POLICY_DENIED",
    "NEEDS_CONFIRMATION",
    "TOOL_UNAVAILABLE",
    "TIMEOUT",
    "RATE_LIMITED",
    "BUDGET_EXHAUSTED",
    "PROVIDER_ERROR",
    "VERIFICATION_FAILED",
    "PRIVACY_BLOCKED",
    "INPUT_INVALID",
    "PROMPT_INJECTION_SUSPECTED",
    "PRIVILEGE_FORBIDDEN",
    "NETWORK_UNPROTECTED",
    "MIGRATION_BLOCKED",
    "STORAGE_PRESSURE",
    "AUTHORSHIP_BOUNDARY",
    "CONTEXT_INSUFFICIENT",
    "UNKNOWN",
)

_CLASS = set(FAILURE_CLASSES)
_LABEL = re.compile(r"^[a-z0-9_.:-]{1,64}$")
_timeout_seen: contextvars.ContextVar[bool] = contextvars.ContextVar("lar_s6_timeout", default=False)

_TOKENS = (
    ("EXECUTION_KILL_SWITCH_ACTIVE", "POLICY_DENIED", False, "execution_kill_switch_active"),
    ("TENANT_RATE_LIMIT_EXCEEDED", "RATE_LIMITED", None, "tenant_rate_limit_exceeded"),
    ("TENANT_DAILY_WRITE_LIMIT_EXCEEDED", "RATE_LIMITED", None, "tenant_daily_write_limit_exceeded"),
    ("CIRCUIT_OPEN", "TOOL_UNAVAILABLE", None, "circuit_open"),
    ("APPROVAL_REQUIRED", "NEEDS_CONFIRMATION", None, "approval_required"),
    ("APPROVAL_INVALID", "NEEDS_CONFIRMATION", None, "approval_invalid"),
    ("WORKFLOW_NOT_ALLOWLISTED", "POLICY_DENIED", None, "workflow_not_allowlisted"),
    ("BUCKET_NOT_ALLOWED", "POLICY_DENIED", None, "bucket_not_allowed"),
)


def _blob(code: Any) -> str:
    if isinstance(code, BaseException):
        return type(code).__name__
    if isinstance(code, dict):
        return " ".join(str(key) + " " + str(value) for key, value in code.items())
    return str(code or "")


def _safe(token: str) -> str:
    lowered = token.strip().lower()
    if _LABEL.fullmatch(lowered):
        return lowered
    return "unknown"


def map_gateway_failure(code: Any, failure: str, retryable: bool) -> tuple[str, bool, str]:
    """Return (failure_class, retryable, event code).

    Listed gateway errors win. Anything else becomes UNKNOWN, except a caller
    that already passed a frozen class other than the generic PROVIDER_ERROR
    bucket. Timeout exceptions and timeout names become TIMEOUT.
    """
    text = _blob(code).upper()
    if isinstance(code, BaseException) and "TIMEOUT" in type(code).__name__.upper():
        return "TIMEOUT", True, "httpx_timeout"
    if "TIMEOUT" in text or "TIMED_OUT" in text or "TIMED OUT" in text:
        return "TIMEOUT", True, "httpx_timeout"
    for needle, mapped, forced, token in _TOKENS:
        if needle in text:
            return mapped, retryable if forced is None else forced, token
    for name in FAILURE_CLASSES:
        if name in text and name != "PROVIDER_ERROR":
            return name, retryable, name.lower()
    if failure in _CLASS and failure != "PROVIDER_ERROR":
        return failure, retryable, _safe(_blob(code))
    return "UNKNOWN", retryable, "unknown"


def install(gate_module: Any, httpx_module: Any) -> None:
    """Point tool-call failures at the mapping. Safe to call once."""
    current = gate_module.Gate.finish_err
    if getattr(current, "_lar_s6", False):
        return
    original = current

    def finish_err(self: Any, code: str, failure: str, *, retryable: bool) -> None:
        timed_out = _timeout_seen.get()
        _timeout_seen.set(False)
        if timed_out and str(code) == "runtime":
            code, failure, retryable = "httpx_timeout", "TIMEOUT", True
        failure_class, retry, safe = map_gateway_failure(code, failure, retryable)
        return original(self, safe, failure_class, retryable=retry)

    finish_err._lar_s6 = True  # type: ignore[attr-defined]
    gate_module.Gate.finish_err = finish_err

    request = getattr(getattr(httpx_module, "AsyncClient", None), "request", None)
    if request is None or getattr(request, "_lar_s6", False):
        return
    timeout_type = getattr(httpx_module, "TimeoutException", None)
    if timeout_type is None:
        return

    async def wrapped(self: Any, method: str, url: str, **kwargs: Any) -> Any:
        try:
            return await request(self, method, url, **kwargs)
        except timeout_type:
            _timeout_seen.set(True)
            raise

    wrapped._lar_s6 = True  # type: ignore[attr-defined]
    httpx_module.AsyncClient.request = wrapped
