"""Forward memory tools to lar_core. Absent lar_core is TOOL_UNAVAILABLE."""
from __future__ import annotations

import os
from typing import Any

import httpx

PATHS = {
    "memory.search": "/lar/v1/memory/search",
    "memory.write_proposal": "/lar/v1/memory/propose",
    "memory.correct": "/lar/v1/memory/commit",
}


class MemoryUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__("TOOL_UNAVAILABLE")


def core_url() -> str:
    return os.environ.get("LAR_CORE_URL", "http://172.20.0.40:8000").rstrip("/")


async def forward(
    tool: str,
    arguments: dict[str, Any],
    *,
    token: str,
    ns: str,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    path = PATHS.get(tool)
    if path is None:
        raise MemoryUnavailable()
    if not token or not ns:
        raise PermissionError("NEEDS_IDENTITY")
    owns = client is None
    http = client or httpx.AsyncClient(timeout=5.0)
    try:
        response = await http.post(
            core_url() + path,
            headers={"X-Lar-Identity": token, "X-Lar-NS": ns, "Content-Type": "application/json"},
            json=arguments,
        )
    except httpx.HTTPError as exc:
        raise MemoryUnavailable() from exc
    finally:
        if owns:
            await http.aclose()
    if response.status_code == 401:
        raise PermissionError("NEEDS_IDENTITY")
    if response.status_code >= 400:
        raise MemoryUnavailable()
    try:
        body = response.json()
    except Exception as exc:
        raise MemoryUnavailable() from exc
    if not isinstance(body, dict):
        raise MemoryUnavailable()
    return body
