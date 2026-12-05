"""Connector intent. A connector commit is a proposal or a denial.

Live mail, calendar, n8n, MCP and agent-runner calls are not made here.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

from lar_policy import repo_root

INTENTS = frozenset(
    {
        "internal_reversible_delete_proposed",
        "default_topic_allow_else_proposal",
        "registered_webhook_only",
        "internal_reversible",
        "forwarded",
        "deny_unregistered",
        "draft_never_send",
        "propose_never_book",
        "owner_initiated_edit_is_proposal",
        "drafts_only_untrusted_reads",
    }
)

AGENT_TOOLS = frozenset({"agent.claude_code.run", "agent.cursor.run"})
DRAFT_ROOT_DEFAULT = "/shared/lar-drafts"

_CATALOG: dict[str, Any] | None = None


class ConnectorError(RuntimeError):
    pass


class ConnectorDeferred(Exception):
    """The live provider call is not this slice."""

    failure = "TOOL_UNAVAILABLE"


class ConnectorDenied(Exception):
    failure = "POLICY_DENIED"


def catalog_path() -> Path:
    env = os.environ.get("LAR_CATALOG_PATH")
    if env:
        return Path(env)
    for candidate in (Path("/app/catalog.v1.yaml"), Path("/app/lar/catalog.v1.yaml")):
        if candidate.is_file():
            return candidate
    return repo_root() / "docs/connectors/catalog.v1.yaml"


def runners_path() -> Path:
    mounted = Path("/app/lar/runners.yaml")
    if mounted.is_file():
        return mounted
    return repo_root() / "personal-assistant/lar/runners.yaml"


def load_catalog(*, force: bool = False) -> dict[str, Any]:
    global _CATALOG
    if _CATALOG is not None and not force:
        return _CATALOG
    path = catalog_path()
    if not path.is_file():
        raise ConnectorError(f"connector catalog missing: {path}")
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConnectorError(f"connector catalog invalid: {exc}") from exc
    if not isinstance(doc, dict) or str(doc.get("version")) != "1":
        raise ConnectorError("connector catalog version must be 1")
    connectors = doc.get("connectors")
    if not isinstance(connectors, list) or not connectors:
        raise ConnectorError("connector catalog has no connectors")
    _CATALOG = doc
    return doc


def validate_catalog(manifests: dict[str, dict[str, Any]]) -> None:
    """Refuse startup when the catalog and the manifests disagree."""
    doc = load_catalog(force=True)
    listed: dict[str, dict[str, Any]] = {}
    absent: set[str] = set()
    for connector in doc["connectors"]:
        if not isinstance(connector, dict):
            raise ConnectorError("connector entry is not an object")
        intent = connector.get("intent")
        if intent not in INTENTS:
            raise ConnectorError(f"connector {connector.get('id')} has no known intent")
        tools = connector.get("tools")
        if not isinstance(tools, list):
            raise ConnectorError(f"connector {connector.get('id')} tools must be a list")
        if intent == "deny_unregistered" and tools:
            raise ConnectorError("unregistered connector must list no tools")
        for name in tools:
            if name in listed:
                raise ConnectorError(f"tool {name} is listed twice")
            listed[name] = connector
        for name in connector.get("workflows") or []:
            if not isinstance(name, dict) or not name.get("tool") or not name.get("id"):
                raise ConnectorError("workflow entry needs id and tool")
            tool = str(name["tool"])
            if tool in listed:
                raise ConnectorError(f"tool {tool} is listed twice")
            listed[tool] = connector
            _require_source(name)
        for name in connector.get("absent") or []:
            absent.add(str(name))
    missing = [name for name in listed if name not in manifests]
    extra = [name for name in manifests if name not in listed]
    if missing or extra:
        raise ConnectorError(f"catalog/registry mismatch missing={missing} extra={extra}")
    for name in absent:
        if name in manifests:
            raise ConnectorError(f"{name} is registered but the catalog forbids it")
    for name, connector in listed.items():
        _check_manifest(name, connector, manifests[name])


def _require_source(workflow: dict[str, Any]) -> None:
    source = str(workflow.get("source") or "")
    if not source:
        raise ConnectorError(f"workflow {workflow.get('id')} has no source")
    root = repo_root()
    if not (root / "n8n-workflows").is_dir():
        return
    if not (root / source).is_file():
        raise ConnectorError(f"workflow source missing: {source}")


def _check_manifest(name: str, connector: dict[str, Any], manifest: dict[str, Any]) -> None:
    intent = connector["intent"]
    side = manifest.get("side_effect") or {}
    kind = side.get("class")
    if intent == "draft_never_send" and kind != "draft":
        raise ConnectorError(f"{name} would commit under draft_never_send")
    if intent == "propose_never_book" and kind != "propose":
        raise ConnectorError(f"{name} would book under propose_never_book")
    if intent == "owner_initiated_edit_is_proposal" and kind != "commit":
        raise ConnectorError(f"{name} is not a commit tool")
    if name == "mcp.filesystem_write" and kind != "draft":
        raise ConnectorError("filesystem writes outside a draft are not registered")
    if name in {"mcp.fetch", "mcp.playwright"}:
        if kind != "read" or not (manifest.get("data") or {}).get("reads_untrusted_content"):
            raise ConnectorError(f"{name} must be an untrusted read")
    workflows = {str(item["tool"]): item for item in connector.get("workflows") or [] if isinstance(item, dict)}
    if name in workflows:
        if kind != "commit" or not side.get("external") or not workflows[name].get("external"):
            raise ConnectorError(f"{name} must stay an external commit")
    if name == "n8n_run_webhook" and (kind != "commit" or not side.get("external")):
        raise ConnectorError("n8n_run_webhook must stay an external commit")


def _connector_for(tool: str) -> dict[str, Any] | None:
    doc = load_catalog()
    for connector in doc["connectors"]:
        names = list(connector.get("tools") or [])
        names.extend(str(item.get("tool")) for item in connector.get("workflows") or [] if isinstance(item, dict))
        if tool in names:
            return connector
    return None


def _intent(tool: str) -> str:
    connector = _connector_for(tool)
    return str((connector or {}).get("intent") or "")


def draft_root() -> str:
    for connector in load_catalog().get("connectors") or []:
        if connector.get("id") == "mcp" and connector.get("write_root"):
            return str(connector["write_root"]).rstrip("/")
    return DRAFT_ROOT_DEFAULT


def under_draft_root(path: str) -> bool:
    if not path.startswith("/") or "\x00" in path:
        return False
    parts: list[str] = []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return False
        parts.append(part)
    normalized = "/" + "/".join(parts)
    root = draft_root()
    return normalized == root or normalized.startswith(root + "/")


def workspaces() -> set[str]:
    path = runners_path()
    if not path.is_file():
        return set()
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    found: set[str] = set()
    for item in doc.get("workspaces") or []:
        if not isinstance(item, dict):
            continue
        if item.get("id"):
            found.add(str(item["id"]))
        if item.get("path"):
            found.add(str(item["path"]))
    return found


def workflow_ids() -> set[str]:
    found: set[str] = set()
    for connector in load_catalog().get("connectors") or []:
        for item in connector.get("workflows") or []:
            if isinstance(item, dict):
                found.add(str(item.get("id") or ""))
                found.add(str(item.get("tool") or ""))
    found.discard("")
    return found


def _allowlist() -> set[str]:
    raw = os.getenv("N8N_ALLOWED_WORKFLOW_IDS", "")
    return {item.strip() for item in raw.split(",") if item.strip()}


def adjust(
    manifest: dict[str, Any],
    arguments: dict[str, Any],
    kind: str,
    external: bool,
    reversible: bool,
) -> tuple[str, bool, bool]:
    tool = str(manifest.get("gateway_name") or "")
    if tool == "mcp.filesystem_write":
        if under_draft_root(str(arguments.get("path") or "")):
            return "draft", False, True
        return "commit", True, False
    if tool in AGENT_TOOLS:
        mode = str(arguments.get("mode") or "read_only").strip()
        if mode == "read_only":
            return "read", False, True
        if mode == "edit":
            return "commit", False, True
        return "commit", True, False
    return kind, external, reversible


def blocked(tool: str, arguments: dict[str, Any], manifest: dict[str, Any], actor_kind: str) -> str | None:
    """Return a failure class when the call must not become a proposal or a run."""
    del manifest
    if tool in AGENT_TOOLS or _intent(tool) == "owner_initiated_edit_is_proposal":
        if actor_kind == "scheduler":
            return "POLICY_DENIED"
        workspace = str(arguments.get("workspace") or "").strip()
        if workspace not in workspaces():
            return "POLICY_DENIED"
    if tool == "mcp.filesystem_write" and not under_draft_root(str(arguments.get("path") or "")):
        return "POLICY_DENIED"
    if tool == "n8n_run_webhook":
        workflow_id = str(arguments.get("workflowId") or arguments.get("workflow_id") or "").strip()
        allowed = _allowlist()
        if workflow_id not in workflow_ids() or not allowed or workflow_id not in allowed:
            return "POLICY_DENIED"
    return None


def forces_proposal(manifest: dict[str, Any], kind: str) -> bool:
    tool = str(manifest.get("gateway_name") or "")
    intent = _intent(tool)
    if intent == "propose_never_book":
        return True
    if intent == "owner_initiated_edit_is_proposal" and kind == "commit":
        return True
    if tool.startswith("n8n.workflow.") and kind == "commit":
        return True
    return False


def handles(tool: str) -> bool:
    return tool in {
        "mail.draft_create",
        "calendar.propose_slot",
        "mcp.filesystem_write",
        "mcp.fetch",
        "mcp.playwright",
        *AGENT_TOOLS,
    } or tool.startswith("n8n.workflow.")


def tentative_ics(arguments: dict[str, Any], call_id: str) -> str:
    summary = str(arguments.get("title") or arguments.get("summary") or "hold").replace("\n", " ")[:80]
    start = str(arguments.get("start") or "").replace("\n", " ")[:40]
    end = str(arguments.get("end") or "").replace("\n", " ")[:40]
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{call_id}",
        f"DTSTART:{start}",
        f"DTEND:{end}",
        "STATUS:TENTATIVE",
        f"SUMMARY:{summary}",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(lines) + "\r\n"


def execute(tool: str, arguments: dict[str, Any], *, ns: str, call_id: str, store: Any) -> dict[str, Any]:
    """Record a draft or a tentative hold. Never send, book, arm, or start a CLI."""
    if tool in AGENT_TOOLS or tool in {"mcp.fetch", "mcp.playwright"}:
        raise ConnectorDeferred()
    if tool == "mail.draft_create":
        body = str(arguments.get("body") or "").encode("utf-8")
        ref = store.put_part(ns, call_id, "draft", body, mime="text/plain")
        return {"status": "drafted", "sent": False, "data_ref": ref}
    if tool == "calendar.propose_slot":
        payload = tentative_ics(arguments, call_id).encode("utf-8")
        ref = store.put_part(ns, call_id, "ics", payload, mime="text/calendar")
        return {"status": "tentative_hold", "booked": False, "data_ref": ref}
    if tool == "mcp.filesystem_write":
        path = str(arguments.get("path") or "")
        if not under_draft_root(path):
            raise ConnectorDenied()
        body = arguments.get("body")
        raw = body.encode("utf-8") if isinstance(body, str) else b""
        ref = store.put_part(ns, call_id, "draft", raw, mime="text/plain")
        return {"status": "drafted", "written": False, "data_ref": ref}
    if tool.startswith("n8n.workflow."):
        return {"status": "not_activated", "activated": False, "armed": False}
    raise ConnectorDenied()
