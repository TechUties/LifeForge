"""Personal OS MCP backends: Vikunja tasks + ntfy notifications.

Structured logging only (no passwords, tokens, or Authorization values).
"""
from __future__ import annotations

import base64
import contextvars
import json
import logging
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import HTTPException

logger = logging.getLogger("mcp-gateway.personal-os")
# The gate is the authority. Model-supplied confirm stays in the schemas and is
# still required when the gate has not authorized the call.
gate_authorized: contextvars.ContextVar[bool] = contextvars.ContextVar("lar_gate_authorized", default=False)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def slog(
    level: str,
    msg: str,
    *,
    request_id: str | None = None,
    tool: str | None = None,
    outcome: str | None = None,
    latency_ms: int | None = None,
    **extra: Any,
) -> None:
    """Emit one structured JSON log line (secrets never accepted as kwargs)."""
    banned = {"password", "token", "authorization", "secret", "control_token", "api_key"}
    safe_extra = {k: v for k, v in extra.items() if k.lower() not in banned}
    record = {
        "ts": _now_iso(),
        "level": level.upper(),
        "service": "mcp-gateway",
        "msg": msg,
    }
    if request_id:
        record["request_id"] = request_id
    if tool:
        record["tool"] = tool
    if outcome:
        record["outcome"] = outcome
    if latency_ms is not None:
        record["latency_ms"] = latency_ms
    record.update(safe_extra)
    line = json.dumps(record, ensure_ascii=True, default=str)
    lvl = getattr(logging, level.upper(), logging.INFO)
    logger.log(lvl, line)


class VikunjaClient:
    def __init__(self) -> None:
        self.base_url = _env("VIKUNJA_INTERNAL_URL", "http://vikunja:3456").rstrip("/")
        self.username = _env("VIKUNJA_USERNAME")
        self.password = _env("VIKUNJA_PASSWORD")
        self.static_token = _env("VIKUNJA_TOKEN")
        self.default_project_id = _env("VIKUNJA_DEFAULT_PROJECT_ID")
        self._jwt: str | None = None
        self._jwt_exp_mono: float = 0.0

    def configured(self) -> bool:
        return bool(self.static_token or (self.username and self.password))

    async def _login(self) -> str:
        if self.static_token:
            return self.static_token
        if not self.username or not self.password:
            raise HTTPException(
                status_code=503,
                detail="Vikunja credentials not configured (set VIKUNJA_TOKEN or VIKUNJA_USERNAME/PASSWORD)",
            )
        now = time.monotonic()
        if self._jwt and now < self._jwt_exp_mono:
            return self._jwt
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                f"{self.base_url}/api/v1/login",
                json={"username": self.username, "password": self.password},
            )
        if resp.status_code >= 400:
            slog("ERROR", "vikunja_login_failed", status=resp.status_code)
            raise HTTPException(status_code=502, detail=f"Vikunja login failed: HTTP {resp.status_code}")
        data = resp.json() if resp.content else {}
        token = str(data.get("token") or "").strip()
        if not token:
            raise HTTPException(status_code=502, detail="Vikunja login returned no token")
        self._jwt = token
        self._jwt_exp_mono = now + 50 * 60  # refresh before typical 1h expiry
        return token

    async def _headers(self) -> dict[str, str]:
        token = await self._login()
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "X-Request-ID": str(uuid.uuid4()),
        }

    async def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> Any:
        started = time.perf_counter()
        headers = await self._headers()
        if request_id:
            headers["X-Request-ID"] = request_id
        url = f"{self.base_url}{path}"
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.request(method, url, headers=headers, json=json_body, params=params)
        latency_ms = int((time.perf_counter() - started) * 1000)
        if resp.status_code >= 400:
            slog(
                "ERROR",
                "vikunja_http_error",
                request_id=request_id,
                outcome="error",
                latency_ms=latency_ms,
                status=resp.status_code,
                path=path,
            )
            raise HTTPException(
                status_code=502,
                detail=f"Vikunja API error: HTTP {resp.status_code}",
            )
        slog(
            "INFO",
            "vikunja_http_ok",
            request_id=request_id,
            outcome="ok",
            latency_ms=latency_ms,
            status=resp.status_code,
            path=path,
        )
        if resp.status_code == 204 or not resp.content:
            return {}
        return resp.json()

    async def health(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(f"{self.base_url}/api/v1/info")
            return resp.status_code < 500
        except Exception:
            return False

    async def resolve_project_id(self, project_id: str | None, request_id: str | None = None) -> int:
        if project_id:
            return int(project_id)
        if self.default_project_id:
            return int(self.default_project_id)
        projects = await self.request("GET", "/api/v1/projects", request_id=request_id)
        if not isinstance(projects, list) or not projects:
            raise HTTPException(status_code=502, detail="No Vikunja projects found; create one in the UI first")
        # Prefer inbox-style first project
        first = projects[0]
        pid = first.get("id")
        if pid is None:
            raise HTTPException(status_code=502, detail="Vikunja project missing id")
        return int(pid)


class NtfyClient:
    def __init__(self) -> None:
        self.base_url = _env("NTFY_INTERNAL_URL", "http://ntfy:80").rstrip("/")
        self.default_topic = _env("NTFY_DEFAULT_TOPIC", "tu-personal") or "tu-personal"
        self.token = _env("NTFY_TOKEN")
        self.username = _env("NTFY_USER", "tu")
        self.password = _env("NTFY_PASSWORD")

    def configured(self) -> bool:
        return bool(self.base_url)

    def _auth_headers(self) -> dict[str, str]:
        if self.token:
            return {"Authorization": f"Bearer {self.token}"}
        if self.username and self.password:
            raw = f"{self.username}:{self.password}".encode("utf-8")
            return {"Authorization": f"Basic {base64.b64encode(raw).decode('ascii')}"}
        return {}

    async def health(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(f"{self.base_url}/v1/health")
            return resp.status_code < 500
        except Exception:
            return False

    async def publish(
        self,
        *,
        message: str,
        topic: str | None = None,
        title: str | None = None,
        priority: int | None = None,
        tags: list[str] | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        topic_name = (topic or self.default_topic).strip().strip("/")
        if not topic_name or ".." in topic_name or "/" in topic_name:
            raise HTTPException(status_code=400, detail="Invalid ntfy topic")
        if not message or not str(message).strip():
            raise HTTPException(status_code=400, detail="message is required")
        headers: dict[str, str] = {"X-Request-ID": request_id or str(uuid.uuid4())}
        headers.update(self._auth_headers())
        if title:
            headers["Title"] = str(title)[:120]
        if priority is not None:
            headers["Priority"] = str(int(priority))
        if tags:
            headers["Tags"] = ",".join(str(t) for t in tags[:8])
        started = time.perf_counter()
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                f"{self.base_url}/{topic_name}",
                content=str(message).encode("utf-8"),
                headers=headers,
            )
        latency_ms = int((time.perf_counter() - started) * 1000)
        if resp.status_code >= 400:
            slog(
                "ERROR",
                "ntfy_publish_failed",
                request_id=request_id,
                outcome="error",
                latency_ms=latency_ms,
                status=resp.status_code,
                topic=topic_name,
            )
            raise HTTPException(status_code=502, detail=f"ntfy publish failed: HTTP {resp.status_code}")
        slog(
            "INFO",
            "ntfy_publish_ok",
            request_id=request_id,
            outcome="ok",
            latency_ms=latency_ms,
            topic=topic_name,
            msg_len=len(str(message)),
        )
        try:
            body = resp.json()
        except Exception:
            body = {"id": None}
        return {
            "topic": topic_name,
            "id": body.get("id") if isinstance(body, dict) else None,
            "published": True,
        }


vikunja_client = VikunjaClient()
ntfy_client = NtfyClient()


def tasks_tool_schemas() -> list[dict[str, Any]]:
    return [
        {
            "name": "tasks_list",
            "description": "List Vikunja tasks. Optionally filter to due/overdue (dueOnly=true) or incomplete only.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "dueOnly": {"type": "boolean", "default": False, "description": "If true, only tasks with a due date on or before now."},
                    "includeDone": {"type": "boolean", "default": False},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
                    "projectId": {"type": "string", "description": "Optional Vikunja project id."},
                },
            },
        },
        {
            "name": "tasks_create",
            "description": "Create a Vikunja task. Requires confirm=true.",
            "inputSchema": {
                "type": "object",
                "required": ["title", "confirm"],
                "properties": {
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "dueDate": {"type": "string", "description": "ISO-8601 due date/time."},
                    "projectId": {"type": "string"},
                    "confirm": {"type": "boolean"},
                },
            },
        },
        {
            "name": "tasks_complete",
            "description": "Mark a Vikunja task done. Requires confirm=true.",
            "inputSchema": {
                "type": "object",
                "required": ["id", "confirm"],
                "properties": {
                    "id": {"type": "integer"},
                    "confirm": {"type": "boolean"},
                },
            },
        },
        {
            "name": "tasks_due",
            "description": "Shortcut for tasks due today or overdue (incomplete).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
                },
            },
        },
        {
            "name": "tasks_delete",
            "description": "Permanently delete a Vikunja task. Sensitive write — requires confirm=true and supervisor when enabled.",
            "inputSchema": {
                "type": "object",
                "required": ["id", "confirm"],
                "properties": {
                    "id": {"type": "integer"},
                    "confirm": {"type": "boolean"},
                },
            },
        },
    ]


def notify_tool_schemas() -> list[dict[str, Any]]:
    return [
        {
            "name": "notify_publish",
            "description": (
                "Publish a push notification via ntfy. Default topic is NTFY_DEFAULT_TOPIC (tu-personal). "
                "Publishing to a non-default topic is a sensitive write (confirm=true + supervisor)."
            ),
            "inputSchema": {
                "type": "object",
                "required": ["message"],
                "properties": {
                    "message": {"type": "string"},
                    "topic": {"type": "string", "description": "Optional topic override (sensitive when not default)."},
                    "title": {"type": "string"},
                    "priority": {"type": "integer", "minimum": 1, "maximum": 5},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "confirm": {"type": "boolean", "description": "Required when topic differs from default."},
                },
            },
        },
        {
            "name": "notify_status",
            "description": "Check ntfy reachability and report default topic (no secrets).",
            "inputSchema": {"type": "object", "properties": {}},
        },
    ]


def _summarize_task(t: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": t.get("id"),
        "title": t.get("title"),
        "done": bool(t.get("done")),
        "dueDate": t.get("due_date") or t.get("dueDate"),
        "projectId": t.get("project_id") or t.get("projectId"),
        "priority": t.get("priority"),
    }


async def invoke_tasks_tool(tool: str, arguments: dict[str, Any], request_id: str) -> dict[str, Any]:
    if not vikunja_client.configured():
        raise HTTPException(
            status_code=503,
            detail="Vikunja not configured — set VIKUNJA_USERNAME/PASSWORD after registering at tasks.tu.lan",
        )

    if tool == "tasks_list" or tool == "tasks_due":
        due_only = tool == "tasks_due" or bool(arguments.get("dueOnly"))
        include_done = bool(arguments.get("includeDone", False)) if tool != "tasks_due" else False
        limit = int(arguments.get("limit") or 25)
        params: dict[str, Any] = {"per_page": min(max(limit, 1), 100)}
        # Vikunja filter syntax varies by version; fetch and filter client-side for MVP reliability.
        raw = await vikunja_client.request("GET", "/api/v1/tasks/all", params=params, request_id=request_id)
        tasks = raw if isinstance(raw, list) else []
        now = datetime.now(timezone.utc)
        out: list[dict[str, Any]] = []
        for t in tasks:
            if not isinstance(t, dict):
                continue
            if not include_done and t.get("done"):
                continue
            due = t.get("due_date") or t.get("dueDate")
            if due_only:
                if not due:
                    continue
                try:
                    due_dt = datetime.fromisoformat(str(due).replace("Z", "+00:00"))
                    if due_dt.tzinfo is None:
                        due_dt = due_dt.replace(tzinfo=timezone.utc)
                    if due_dt > now:
                        continue
                except Exception:
                    continue
            out.append(_summarize_task(t))
            if len(out) >= limit:
                break
        return {"result": {"tasks": out, "count": len(out), "dueOnly": due_only}}

    if tool == "tasks_create":
        if not gate_authorized.get() and arguments.get("confirm") is not True:
            raise HTTPException(status_code=400, detail="confirm=true is required")
        title = str(arguments.get("title") or "").strip()
        if not title:
            raise HTTPException(status_code=400, detail="title is required")
        project_id = await vikunja_client.resolve_project_id(
            str(arguments["projectId"]) if arguments.get("projectId") else None,
            request_id=request_id,
        )
        body: dict[str, Any] = {"title": title}
        if arguments.get("description"):
            body["description"] = str(arguments["description"])
        if arguments.get("dueDate"):
            body["due_date"] = str(arguments["dueDate"])
        # Vikunja: PUT /api/v1/projects/{id}/tasks creates a task
        created = await vikunja_client.request(
            "PUT",
            f"/api/v1/projects/{project_id}/tasks",
            json_body=body,
            request_id=request_id,
        )
        return {
            "result": _summarize_task(created if isinstance(created, dict) else {}),
            "verified": bool(isinstance(created, dict) and created.get("id")),
            "verificationReason": "TASK_CREATED",
        }

    if tool == "tasks_complete":
        if not gate_authorized.get() and arguments.get("confirm") is not True:
            raise HTTPException(status_code=400, detail="confirm=true is required")
        task_id = int(arguments.get("id"))
        existing = await vikunja_client.request("GET", f"/api/v1/tasks/{task_id}", request_id=request_id)
        if not isinstance(existing, dict):
            raise HTTPException(status_code=502, detail="Unexpected Vikunja task payload")
        existing["done"] = True
        updated = await vikunja_client.request(
            "POST",
            f"/api/v1/tasks/{task_id}",
            json_body=existing,
            request_id=request_id,
        )
        return {
            "result": _summarize_task(updated if isinstance(updated, dict) else {"id": task_id, "done": True}),
            "verified": True,
            "verificationReason": "TASK_COMPLETED",
        }

    if tool == "tasks_delete":
        if not gate_authorized.get() and arguments.get("confirm") is not True:
            raise HTTPException(status_code=400, detail="confirm=true is required")
        task_id = int(arguments.get("id"))
        await vikunja_client.request("DELETE", f"/api/v1/tasks/{task_id}", request_id=request_id)
        return {
            "result": {"id": task_id, "deleted": True},
            "verified": True,
            "verificationReason": "TASK_DELETED",
        }

    raise HTTPException(status_code=400, detail=f"Unsupported tasks tool: {tool}")


async def invoke_notify_tool(tool: str, arguments: dict[str, Any], request_id: str) -> dict[str, Any]:
    if tool == "notify_status":
        ok = await ntfy_client.health()
        return {
            "result": {
                "ok": ok,
                "defaultTopic": ntfy_client.default_topic,
                "authConfigured": bool(ntfy_client.token or (ntfy_client.username and ntfy_client.password)),
            }
        }

    if tool == "notify_publish":
        topic = str(arguments.get("topic") or "").strip() or ntfy_client.default_topic
        is_arbitrary = topic != ntfy_client.default_topic
        if is_arbitrary and not gate_authorized.get() and arguments.get("confirm") is not True:
            raise HTTPException(
                status_code=400,
                detail="confirm=true is required when publishing to a non-default topic",
            )
        published = await ntfy_client.publish(
            message=str(arguments.get("message") or ""),
            topic=topic,
            title=str(arguments["title"]) if arguments.get("title") else None,
            priority=int(arguments["priority"]) if arguments.get("priority") is not None else None,
            tags=list(arguments["tags"]) if isinstance(arguments.get("tags"), list) else None,
            request_id=request_id,
        )
        return {
            "result": published,
            "verified": bool(published.get("published")),
            "verificationReason": "NOTIFY_PUBLISHED",
        }

    raise HTTPException(status_code=400, detail=f"Unsupported notify tool: {tool}")
