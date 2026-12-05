"""Audience of a commit. Unknown is shared."""
from __future__ import annotations

import os
from typing import Any, Callable

_AUDIENCES = frozenset({"private", "one_to_one", "shared", "public"})


def audience_of(
    tool: str,
    args: dict[str, Any] | None,
    *,
    manifest: dict[str, Any] | None = None,
    members_of: Callable[[dict[str, Any]], int | None] | None = None,
) -> str:
    """Return private, one_to_one, shared, or public. Fail closed to shared."""
    arguments = args or {}
    doc = manifest or {}
    gateway = str(doc.get("gateway_name") or tool or "")
    fn = str((doc.get("communication") or {}).get("audience_fn") or "")
    if gateway == "n8n_run_webhook" or fn in {"", "unknown", "n8n.webhook"}:
        return "shared"
    if fn == "vikunja.project_members":
        count = _members(arguments, members_of)
        if count is None:
            return "shared"
        return "shared" if count > 1 else "private"
    if fn == "ntfy.topic":
        topic = str(arguments.get("topic") or "").strip()
        default = (os.getenv("NTFY_DEFAULT_TOPIC") or "tu-personal").strip() or "tu-personal"
        if topic and topic != default:
            return "shared"
        return "private"
    if fn == "internal.private":
        return "private"
    if fn == "internal.one_to_one":
        return "one_to_one"
    guessed = str(arguments.get("audience") or "")
    if guessed in _AUDIENCES and fn == "given":
        return guessed
    return "shared"


def _members(arguments: dict[str, Any], members_of: Callable[[dict[str, Any]], int | None] | None) -> int | None:
    if "member_count" in arguments:
        try:
            return int(arguments["member_count"])
        except (TypeError, ValueError):
            return None
    if members_of is None:
        return None
    try:
        count = members_of(arguments)
    except Exception:
        return None
    if count is None:
        return None
    try:
        return int(count)
    except (TypeError, ValueError):
        return None
