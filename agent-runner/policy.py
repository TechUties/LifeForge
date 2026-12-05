"""Item 27 gate: owner-initiated runs, workspace allowlist, edit is a proposal.

Commit-class (`mode=edit`) never starts a CLI. An unconfirmed scheduler call
has no `act`; its edit call becomes a proposal. `LAR_GATE_MODE=shadow` does
not bypass this. Secret files are excluded even when the caller names them.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from events import proposal_created, run_finished, run_started, spend_recorded
from ids import new_id

RUNNERS = {"claude_code": "claude_code", "cursor_agent": "cursor"}
FORBIDDEN_FLAGS = ("--dangerously-skip-permissions", "--force", "--yolo")
SECRET_BODY_KEYS = {
    "cursor_api_key",
    "api_key",
    "token",
    "password",
    "authorization",
    "secret",
}
IDEM_RE_OK = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.:-")


@dataclass
class Clearance:
    ok: bool
    code: str
    readable: list[str] = field(default_factory=list)
    sensitive: list[str] = field(default_factory=list)
    secrets: list[str] = field(default_factory=list)
    outside: list[str] = field(default_factory=list)
    workspace_id: str = ""
    cwd: str = ""
    ephemeral: bool = False


@dataclass
class RunRecord:
    run_id: str
    ns: str
    sub: str
    status: str
    executed: bool
    response: dict[str, Any]
    arguments_hash: str
    bus: list[dict[str, Any]] = field(default_factory=list)
    sse: list[dict[str, Any]] = field(default_factory=list)
    argv: list[str] | None = None
    readable: list[str] = field(default_factory=list)


def load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError("yaml root")
    return data


def arguments_hash(body: dict[str, Any]) -> str:
    material = {
        "runner": body.get("runner"),
        "workspace": body.get("workspace"),
        "mode": body.get("mode"),
        "prompt": body.get("prompt"),
        "include_sensitive": sorted(body.get("include_sensitive") or []),
        "origin": body.get("origin") if isinstance(body.get("origin"), dict) else None,
    }
    raw = json.dumps(material, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def origin_kind(body: dict[str, Any], payload: dict[str, Any]) -> str:
    origin = body.get("origin")
    if isinstance(origin, dict) and origin.get("kind") in {"turn", "scheduler", "delegation"}:
        return str(origin["kind"])
    act = payload.get("act")
    if isinstance(act, dict):
        scope = str(act.get("scope") or "")
        if scope.startswith("schedule:"):
            return "scheduler"
        if scope.startswith("delegation:"):
            return "delegation"
    return "turn"


def origin_ref(body: dict[str, Any]) -> str | None:
    origin = body.get("origin")
    if isinstance(origin, dict) and isinstance(origin.get("ref"), str):
        return origin["ref"]
    return None


def owner_initiated(payload: dict[str, Any], kind: str) -> bool:
    """Subscription CLIs are owner-initiated turns. Scheduler and delegation are not."""
    if kind != "turn":
        return False
    iss = payload.get("iss")
    sub = payload.get("sub")
    act = payload.get("act")
    if iss == "edge" and isinstance(sub, str) and sub and not sub.startswith("svc:") and act is None:
        return True
    if iss in {"svc:lar_core", "svc:mcp_gateway"} and isinstance(act, dict):
        scope = str(act.get("scope") or "")
        acted = act.get("sub")
        if scope.startswith("turn:") and isinstance(acted, str) and acted and not acted.startswith("svc:"):
            return True
    return False


def _glob(rel: str, pattern: str) -> bool:
    rel = rel.replace("\\", "/")
    if rel.startswith("./"):
        rel = rel[2:]
    if pattern.endswith("/**"):
        prefix = pattern[:-3].rstrip("/")
        return rel == prefix or rel.startswith(prefix + "/")
    if pattern.endswith("/"):
        name = pattern.rstrip("/")
        return rel == name or rel.startswith(name + "/") or f"/{name}/" in f"/{rel}/"
    base = rel.rsplit("/", 1)[-1]
    return fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(base, pattern)


def _classified(rel: str, secret_globs: list[str], sensitive_globs: list[str]) -> str:
    for pattern in secret_globs:
        if _glob(rel, pattern):
            return "secret"
    for pattern in sensitive_globs:
        if _glob(rel, pattern):
            return "sensitive"
    return "readable"


def resolve_workspace(doc: dict[str, Any], requested: str) -> dict[str, Any] | None:
    workspaces = doc.get("workspaces") or []
    if not isinstance(workspaces, list):
        return None
    for item in workspaces:
        if not isinstance(item, dict):
            continue
        if requested == item.get("id") or requested == item.get("path"):
            return item
    if requested.startswith("/"):
        try:
            real = Path(requested).resolve()
        except OSError:
            return None
        for item in workspaces:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                continue
            base = Path(item["path"]).resolve()
            try:
                real.relative_to(base)
            except ValueError:
                continue
            child = dict(item)
            child["path"] = str(real)
            return child
    return None


def clear_workspace(doc: dict[str, Any], workspace: dict[str, Any], include_sensitive: list[str]) -> Clearance:
    raw_path = workspace.get("path")
    if not isinstance(raw_path, str) or not raw_path.startswith("/"):
        return Clearance(False, "WORKSPACE_DENIED")
    base = Path(raw_path).resolve()
    allow_root = base
    for item in doc.get("workspaces") or []:
        if isinstance(item, dict) and item.get("id") == workspace.get("id") and isinstance(item.get("path"), str):
            allow_root = Path(item["path"]).resolve()
            break
    try:
        base.relative_to(allow_root)
    except ValueError:
        return Clearance(False, "WORKSPACE_DENIED")
    if not base.is_dir():
        return Clearance(False, "WORKSPACE_UNAVAILABLE")
    secret_globs = [str(p) for p in (doc.get("larignore") or [])]
    sensitive_globs = [str(p) for p in (doc.get("sensitive_globs") or [])]
    include = set(include_sensitive)
    readable: list[str] = []
    sensitive: list[str] = []
    secrets: list[str] = []
    outside: list[str] = []
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        rel_dir = Path(dirpath).resolve()
        try:
            rel_dir.relative_to(allow_root)
        except ValueError:
            dirnames.clear()
            outside.append(str(rel_dir))
            continue
        kept: list[str] = []
        for name in dirnames:
            rel = str((rel_dir / name).relative_to(allow_root)).replace("\\", "/")
            kind = _classified(rel, secret_globs, sensitive_globs)
            if kind == "secret":
                secrets.append(rel)
                continue
            kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            path = rel_dir / name
            rel = str(path.relative_to(allow_root)).replace("\\", "/")
            try:
                real = path.resolve()
                real.relative_to(allow_root)
            except (OSError, ValueError):
                outside.append(rel)
                continue
            if path.is_symlink():
                outside.append(rel)
                continue
            kind = _classified(rel, secret_globs, sensitive_globs)
            if kind == "secret":
                secrets.append(rel)
                continue
            if kind == "sensitive":
                sensitive.append(rel)
                if rel in include:
                    readable.append(rel)
                continue
            readable.append(rel)
    return Clearance(
        True,
        "OK",
        readable=sorted(readable),
        sensitive=sorted(sensitive),
        secrets=sorted(secrets),
        outside=sorted(outside),
        workspace_id=str(workspace.get("id") or ""),
        cwd=str(base),
        ephemeral=bool(workspace.get("ephemeral")),
    )


def build_argv(
    runner_cfg: dict[str, Any],
    prompt: str,
    mode: str,
    *,
    ephemeral: bool,
    confirmed: bool,
) -> list[str]:
    """Build the vendor argv. Edit without confirmation raises.

    Dangerous flags are added only for a confirmed edit in an ephemeral
    workspace. The HTTP path never calls this with confirmed=True.
    """
    if mode == "edit" and not confirmed:
        raise PermissionError("COMMIT_UNCONFIRMED")
    argv = [str(part) for part in (runner_cfg.get("argv") or [])]
    if not argv or argv[0] in {"git", "sudo", "sh", "bash"}:
        raise PermissionError("COMMIT_ARGV")
    argv += [str(part) for part in (runner_cfg.get("stream_flags") or [])]
    if mode == "read_only":
        argv += [str(part) for part in (runner_cfg.get("read_only_flags") or [])]
    elif mode == "edit" and confirmed and ephemeral:
        argv += [str(part) for part in (runner_cfg.get("ephemeral_only_flags") or [])]
    else:
        # Confirmed edit on a persistent workspace still omits skip/force flags.
        pass
    control = list(argv)
    argv.append(prompt)
    dangerous_ok = confirmed and ephemeral and mode == "edit"
    if not dangerous_ok:
        for flag in FORBIDDEN_FLAGS:
            if flag in control:
                raise PermissionError("FORBIDDEN_FLAG")
    if any(part in {"git", "sudo", "commit", "push"} for part in control):
        raise PermissionError("COMMIT_ARGV")
    return argv


def _sse(run_id: str, seq: int, kind: str, data_ref: str) -> dict[str, Any]:
    return {"type": kind, "seq": seq, "run_id": run_id, "payload": {"data_ref": data_ref}}


def _bad(status: int, code: str) -> dict[str, Any]:
    return {"http": status, "body": {"ok": False, "code": code, "executed": False}}


def open_run(
    *,
    payload: dict[str, Any],
    body: dict[str, Any],
    runners_doc: dict[str, Any],
    providers_doc: dict[str, Any],
    store: dict[tuple[str, str, str], RunRecord],
    runs: dict[str, RunRecord],
    executor: Any,
) -> dict[str, Any]:
    if any(key.lower() in SECRET_BODY_KEYS for key in body):
        return _bad(400, "SECRET_IN_BODY")
    runner = body.get("runner")
    mode = body.get("mode")
    workspace_name = body.get("workspace")
    prompt = body.get("prompt")
    idem = body.get("idempotency_key")
    if runner not in RUNNERS or mode not in {"read_only", "edit"}:
        return _bad(400, "BAD_REQUEST")
    if not isinstance(workspace_name, str) or not workspace_name or len(workspace_name) > 256:
        return _bad(400, "BAD_REQUEST")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 200_000:
        return _bad(400, "BAD_REQUEST")
    if not isinstance(idem, str) or not idem or len(idem) > 128 or any(ch not in IDEM_RE_OK for ch in idem):
        return _bad(400, "BAD_REQUEST")
    include = body.get("include_sensitive") or []
    if not isinstance(include, list) or any(not isinstance(item, str) for item in include):
        return _bad(400, "BAD_REQUEST")
    # A caller-supplied confirmation is not a gate. Drop it.
    ns = str(payload.get("ns") or "")
    sub = str(payload.get("sub") or "")
    if not ns or not sub:
        return _bad(401, "NS_MISMATCH")
    digest = arguments_hash(body)
    idem_key = (ns, sub, idem)
    prior = store.get(idem_key)
    if prior is not None:
        if prior.arguments_hash != digest:
            return _bad(409, "IDEMPOTENCY_CONFLICT")
        return {"http": 202, "body": prior.response, "run": prior}
    claimed_principal = body.get("principal")
    if claimed_principal is not None and claimed_principal != sub:
        return _bad(403, "PRINCIPAL_MISMATCH")
    claimed_ns = body.get("namespace")
    if claimed_ns is not None and claimed_ns != ns:
        return _bad(403, "NS_MISMATCH")
    workspace = resolve_workspace(runners_doc, workspace_name)
    if workspace is None:
        return _bad(403, "WORKSPACE_DENIED")
    clearance = clear_workspace(runners_doc, workspace, include)
    if not clearance.ok:
        return _bad(403, clearance.code)
    try:
        runner_cfg = _runner_cfg(runners_doc, runner)
    except PermissionError:
        return _bad(403, "UNKNOWN_RUNNER")
    kind = origin_kind(body, payload)
    owner = owner_initiated(payload, kind)
    provider_id = RUNNERS[runner]
    allowed = _provider_triggers(providers_doc, provider_id)
    if "owner" not in allowed:
        owner = False
    # These CLIs stay owner-initiated even if a file says otherwise.
    if kind != "turn":
        owner = False
    run_id = new_id()
    principal = sub
    if mode == "edit" or not owner:
        if mode == "read_only" and not owner:
            return _bad(403, "NOT_OWNER")
        proposal_id = new_id()
        event = proposal_created(ns, run_id, proposal_id, principal)
        response = {
            "ok": True,
            "run_id": run_id,
            "proposal_id": proposal_id,
            "status": "proposal",
            "proposal_status": "pending",
            "events": f"/v1/runs/{run_id}/events",
            "executed": False,
            "gate": "item27",
            "arguments_hash": digest,
            "sensitive": clearance.sensitive,
            "secrets": clearance.secrets,
            "outside_excluded": len(clearance.outside),
            "readable_count": len(clearance.readable),
        }
        record = RunRecord(
            run_id=run_id,
            ns=ns,
            sub=sub,
            status="proposal",
            executed=False,
            response=response,
            arguments_hash=digest,
            bus=[event],
            sse=[_sse(run_id, 1, "error", f"lar://call_parts/{proposal_id}")],
            readable=clearance.readable,
        )
        runs[run_id] = record
        store[idem_key] = record
        return {"http": 202, "body": response, "run": record}
    try:
        argv = build_argv(
            runner_cfg,
            prompt,
            "read_only",
            ephemeral=clearance.ephemeral,
            confirmed=False,
        )
    except PermissionError as exc:
        return _bad(403, str(exc) or "COMMIT_ARGV")
    excluded_present = bool(clearance.secrets or clearance.outside or _unincluded(clearance))
    spawned = False
    if executor is not None and not excluded_present:
        result = executor(
            argv=argv,
            readable=list(clearance.readable),
            cwd=clearance.cwd,
            excluded_present=False,
        )
        spawned = bool(isinstance(result, dict) and result.get("spawned"))
    bus = [run_started(ns, run_id, kind, origin_ref(body), principal)]
    status = "started" if spawned else "deferred"
    if spawned:
        bus.append(run_finished(ns, run_id, "ok", principal))
        bus.append(spend_recorded(ns, run_id, principal))
    response = {
        "ok": True,
        "run_id": run_id,
        "status": status,
        "events": f"/v1/runs/{run_id}/events",
        "executed": spawned,
        "gate": "item27",
        "arguments_hash": digest,
        "sensitive": clearance.sensitive,
        "secrets": clearance.secrets,
        "outside_excluded": len(clearance.outside),
        "readable_count": len(clearance.readable),
    }
    record = RunRecord(
        run_id=run_id,
        ns=ns,
        sub=sub,
        status=status,
        executed=spawned,
        response=response,
        arguments_hash=digest,
        bus=bus,
        sse=[_sse(run_id, 1, "done" if spawned else "error", f"lar://call_parts/{run_id}")],
        argv=argv,
        readable=list(clearance.readable),
    )
    runs[run_id] = record
    store[idem_key] = record
    return {"http": 202, "body": response, "run": record}


def _unincluded(clearance: Clearance) -> bool:
    # Sensitive paths that were not explicitly included remain on disk.
    included = set(clearance.readable)
    return any(path not in included for path in clearance.sensitive)


def _runner_cfg(doc: dict[str, Any], runner: str) -> dict[str, Any]:
    runners = doc.get("runners") or {}
    cfg = runners.get(runner) if isinstance(runners, dict) else None
    if not isinstance(cfg, dict):
        raise PermissionError("UNKNOWN_RUNNER")
    return cfg


def _provider_triggers(doc: dict[str, Any], provider_id: str) -> set[str]:
    found: set[str] = set()
    for item in doc.get("providers") or []:
        if isinstance(item, dict) and item.get("id") == provider_id:
            triggers = item.get("allowed_triggers") or []
            if isinstance(triggers, list):
                found.update(str(t) for t in triggers)
    return found


def default_executor(**_kwargs: Any) -> dict[str, Any]:
    """Live vendor CLIs are deferred. This never spawns a process."""
    return {"spawned": False, "reason": "live_deferred"}
