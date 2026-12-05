import asyncio
import hashlib
import json
import logging
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException
from langgraph.graph import END, StateGraph
from pydantic import BaseModel, Field
from typing_extensions import TypedDict


class _JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "service": "langgraph-supervisor",
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True, default=str)


_log_handler = logging.StreamHandler()
_log_handler.setFormatter(_JsonLogFormatter())
logging.root.handlers.clear()
logging.root.addHandler(_log_handler)
logging.root.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
logger = logging.getLogger("langgraph-supervisor")

app = FastAPI(title="LangGraph Supervisor", version="1.0.0")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class ExecutePayload(BaseModel):
    tenantId: str
    actorId: str
    conversationId: str
    intentHash: str
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    requestId: str | None = None


class SupervisorState(TypedDict, total=False):
    payload: ExecutePayload
    idempotencyKey: str
    gatewayResult: dict[str, Any]
    envelope: dict[str, Any]
    verified: bool
    claimed: bool
    status: str
    result: dict[str, Any]
    auditRecord: dict[str, Any]


class JsonStore:
    def __init__(self, path_env: str, default_path: str) -> None:
        self.path = Path(os.getenv(path_env, default_path))
        self.lock = asyncio.Lock()

    def _load(self) -> list[dict[str, Any]]:
        data: list[dict[str, Any]] = []
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    data = loaded
            except Exception:
                logger.exception("Failed reading %s", self.path)
        return data

    def _save(self, data: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.path)

    async def append(self, item: dict[str, Any], max_items: int = 20000) -> None:
        async with self.lock:
            data = self._load()
            data.append(item)
            if len(data) > max_items:
                data = data[-max_items:]
            self._save(data)

    async def lookup(self, key: str, value: str) -> dict[str, Any] | None:
        async with self.lock:
            for item in reversed(self._load()):
                if str(item.get(key, "")) == value:
                    return item
        return None


store = JsonStore("LANGGRAPH_AUDIT_PATH", "/var/lib/langgraph-supervisor/audit.json")
checkpoint_store = JsonStore("LANGGRAPH_CHECKPOINT_PATH", "/var/lib/langgraph-supervisor/checkpoints.json")
dedupe_store = JsonStore("LANGGRAPH_DEDUPE_PATH", "/var/lib/langgraph-supervisor/dedupe.json")


MCP_GATEWAY_URL = os.getenv("MCP_GATEWAY_URL", "http://mcp_gateway:9002").rstrip("/")
MCP_GATEWAY_TOKEN = os.getenv("MCP_GATEWAY_TOKEN", "").strip()
STRICT_VERIFY = _env_bool("LANGGRAPH_STRICT_VERIFY", True)
WRITE_TOOLS = {
    "n8n_create_workflow",
    "n8n_update_workflow",
    "n8n_activate_workflow",
    "n8n_deactivate_workflow",
    "n8n_create_and_activate_workflow",
    "n8n_run_webhook",
    # Personal OS sensitive writes (tasks_delete; notify_publish to non-default topics)
    "tasks_delete",
    "notify_publish",
}


def _idempotency_key(payload: ExecutePayload) -> str:
    stable = {
        "tenantId": payload.tenantId,
        "conversationId": payload.conversationId,
        "intentHash": payload.intentHash,
        "tool": payload.tool,
        "arguments": payload.arguments,
    }
    raw = json.dumps(stable, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


async def _gateway_invoke(payload: ExecutePayload) -> dict[str, Any]:
    if not MCP_GATEWAY_TOKEN:
        raise HTTPException(status_code=500, detail="MCP_GATEWAY_TOKEN missing for langgraph-supervisor")
    invoke_payload = {
        "tool": payload.tool,
        "arguments": payload.arguments,
        "tenantId": payload.tenantId,
        "actorId": payload.actorId,
        "conversationId": payload.conversationId,
        "intentHash": payload.intentHash,
        "requestId": payload.requestId or str(uuid.uuid4()),
    }
    headers = {
        "Authorization": f"Bearer {MCP_GATEWAY_TOKEN}",
        "Content-Type": "application/json",
        "X-LangGraph-Supervised": "1",
    }
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(f"{MCP_GATEWAY_URL}/invoke", headers=headers, json=invoke_payload)
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=f"Gateway invoke failed: {resp.text[:500]}")
    return resp.json()


def node_request_validation(state: SupervisorState) -> SupervisorState:
    payload = state["payload"]
    for field in ("tenantId", "actorId", "conversationId", "intentHash", "tool"):
        if not getattr(payload, field, "").strip():
            raise HTTPException(status_code=400, detail=f"{field} is required")
    state["idempotencyKey"] = _idempotency_key(payload)
    return state


async def node_tool_invocation(state: SupervisorState) -> SupervisorState:
    payload: ExecutePayload = state["payload"]
    state["gatewayResult"] = await _gateway_invoke(payload)
    return state


def _extract_envelope(gateway_result: dict[str, Any]) -> dict[str, Any]:
    content = gateway_result.get("content", [])
    if not content:
        return {}
    first = content[0] if isinstance(content[0], dict) else {}
    text = str(first.get("text", "{}"))
    try:
        return json.loads(text)
    except Exception:
        return {"raw": text}


def node_execution_verification(state: SupervisorState) -> SupervisorState:
    payload: ExecutePayload = state["payload"]
    envelope = _extract_envelope(state.get("gatewayResult", {}))
    state["envelope"] = envelope
    if payload.tool in WRITE_TOOLS:
        verified = bool((envelope.get("verificationEvidence") or {}).get("verified", False))
        state["verified"] = verified
        if STRICT_VERIFY and not verified:
            state["claimed"] = False
            state["status"] = "unverified"
            _lar_s6_signal(state)
            return state
    state["verified"] = True
    _lar_s6_signal(state)
    return state


def node_result_normalization(state: SupervisorState) -> SupervisorState:
    payload: ExecutePayload = state["payload"]
    envelope = state.get("envelope", {})
    state["result"] = {
        "schemaVersion": "v1",
        "requestId": envelope.get("requestId", payload.requestId or str(uuid.uuid4())),
        "tenantId": payload.tenantId,
        "actorId": payload.actorId,
        "conversationId": payload.conversationId,
        "intentHash": payload.intentHash,
        "tool": payload.tool,
        "claimed": bool(envelope.get("claimed", state.get("verified", False))),
        "status": envelope.get("status", "ok"),
        "verifiedAt": envelope.get("verifiedAt", _now_iso()),
        "verificationEvidence": envelope.get("verificationEvidence", {}),
        "result": envelope.get("result", {}),
        "idempotencyKey": state.get("idempotencyKey", ""),
    }
    return state


def node_proof_emission(state: SupervisorState) -> SupervisorState:
    result = state.get("result", {})
    result["supervisorTimestamp"] = _now_iso()
    state["auditRecord"] = result
    return state


workflow = StateGraph(SupervisorState)
workflow.add_node("requestValidation", node_request_validation)
workflow.add_node("toolInvocation", node_tool_invocation)
workflow.add_node("executionVerification", node_execution_verification)
workflow.add_node("resultNormalization", node_result_normalization)
workflow.add_node("proofEmission", node_proof_emission)
workflow.set_entry_point("requestValidation")
workflow.add_edge("requestValidation", "toolInvocation")
workflow.add_edge("toolInvocation", "executionVerification")
workflow.add_edge("executionVerification", "resultNormalization")
workflow.add_edge("resultNormalization", "proofEmission")
workflow.add_edge("proofEmission", END)
graph = workflow.compile()


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "strict_verify": STRICT_VERIFY,
        "gateway_url": MCP_GATEWAY_URL,
        "write_tools": sorted(WRITE_TOOLS),
    }


@app.post("/execute")
async def execute(payload: ExecutePayload, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    if not MCP_GATEWAY_TOKEN:
        raise HTTPException(status_code=500, detail="Missing MCP_GATEWAY_TOKEN")
    # Empty LANGGRAPH_SUPERVISOR_TOKEN must not disable auth; fall back to MCP_GATEWAY_TOKEN (documented behavior).
    _lg = (os.getenv("LANGGRAPH_SUPERVISOR_TOKEN") or "").strip()
    expected = _lg if _lg else MCP_GATEWAY_TOKEN.strip()
    if not expected:
        raise HTTPException(status_code=500, detail="Missing supervisor auth token")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token = authorization.split(" ", 1)[1].strip()
    if token != expected:
        raise HTTPException(status_code=401, detail="Invalid token")
    idempotency_key = _idempotency_key(payload)
    if payload.tool in WRITE_TOOLS:
        prior = await dedupe_store.lookup("idempotencyKey", idempotency_key)
        if prior:
            replay = dict(prior)
            replay["deduped"] = True
            return replay

    run_id = str(uuid.uuid4())
    await checkpoint_store.append(
        {
            "runId": run_id,
            "requestId": payload.requestId or "",
            "tenantId": payload.tenantId,
            "conversationId": payload.conversationId,
            "tool": payload.tool,
            "idempotencyKey": idempotency_key,
            "stage": "received",
            "timestamp": _now_iso(),
        }
    )

    state: SupervisorState = {"payload": payload}
    out = await graph.ainvoke(state)
    result = out.get("result", {})
    result["runId"] = run_id
    result["idempotencyKey"] = result.get("idempotencyKey") or idempotency_key
    await store.append(result)
    await checkpoint_store.append(
        {
            "runId": run_id,
            "requestId": result.get("requestId", payload.requestId or ""),
            "tenantId": payload.tenantId,
            "conversationId": payload.conversationId,
            "tool": payload.tool,
            "idempotencyKey": idempotency_key,
            "stage": "completed",
            "status": result.get("status", "ok"),
            "claimed": bool(result.get("claimed", False)),
            "timestamp": _now_iso(),
        }
    )
    if payload.tool in WRITE_TOOLS:
        await dedupe_store.append(result)
    return result

# >>> lar:S2
import contextvars
import hmac
import time

_lar_s2_inbound: contextvars.ContextVar[str] = contextvars.ContextVar("lar_s2_inbound", default="")


@app.middleware("http")
async def _lar_s2_capture_identity(request, call_next):  # noqa: ANN001
    token = _lar_s2_inbound.set(request.headers.get("x-lar-identity", ""))
    try:
        return await call_next(request)
    finally:
        _lar_s2_inbound.reset(token)


def _lar_s2_key_bytes() -> bytes:
    path = Path(os.getenv("LAR_SUPERVISOR_KEY_FILE", "/run/secrets/lar_supervisor_key"))
    if path.is_file():
        return path.read_bytes().strip()
    return (os.getenv("LAR_SUPERVISOR_KEY") or "").encode("utf-8")


def _lar_s2_digest(arguments: dict[str, Any]) -> str:
    raw = json.dumps(arguments, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _lar_s2_callback_headers(payload: ExecutePayload, inbound: str) -> dict[str, str]:
    """Verify the gateway token and send svc:langgraph_supervisor plus the HMAC marker."""
    digest = _lar_s2_digest(payload.arguments)
    request_id = payload.requestId or ""
    secret = _lar_s2_key_bytes()
    if not secret:
        raise HTTPException(status_code=403, detail="POLICY_DENIED")
    marker = hmac.new(secret, f"{request_id}|{payload.tool}|{digest}".encode("utf-8"), hashlib.sha256).hexdigest()
    headers = {
        "Authorization": f"Bearer {MCP_GATEWAY_TOKEN}",
        "Content-Type": "application/json",
        "X-Lar-Internal-Sig": marker,
    }
    if not inbound:
        raise HTTPException(status_code=403, detail="POLICY_DENIED")
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
    from cryptography.hazmat.primitives.serialization import load_pem_private_key, load_pem_public_key

    import base64

    def _b64d(text: str) -> bytes:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))

    def _b64e(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    parts = inbound.split(".")
    if len(parts) != 3 or parts[0] != "v1":
        raise HTTPException(status_code=403, detail="POLICY_DENIED")
    raw = _b64d(parts[1])
    body = json.loads(raw.decode("utf-8"))
    if body.get("iss") != "svc:mcp_gateway" or body.get("aud") != "langgraph_supervisor":
        raise HTTPException(status_code=403, detail="POLICY_DENIED")
    pub_path = Path(os.getenv("LAR_IDENTITY_PUB_DIR", "/run/secrets/lar_identity_pub")) / "svc:mcp_gateway.pub"
    if not pub_path.is_file():
        pub_path = Path(os.getenv("LAR_MCP_GATEWAY_PUB_FILE", "/run/secrets/lar_identity_mcp_gateway.pub"))
    if not pub_path.is_file():
        raise HTTPException(status_code=403, detail="POLICY_DENIED")
    public = load_pem_public_key(pub_path.read_bytes())
    if not isinstance(public, Ed25519PublicKey):
        raise HTTPException(status_code=403, detail="POLICY_DENIED")
    try:
        public.verify(_b64d(parts[2]), raw)
    except Exception as exc:
        raise HTTPException(status_code=403, detail="POLICY_DENIED") from exc
    key_path = Path(os.getenv("LAR_IDENTITY_LANGGRAPH_KEY_FILE", "/run/secrets/lar_identity_langgraph_supervisor"))
    if not key_path.is_file():
        raise HTTPException(status_code=403, detail="POLICY_DENIED")
    private = load_pem_private_key(key_path.read_bytes(), password=None)
    if not isinstance(private, Ed25519PrivateKey):
        raise HTTPException(status_code=403, detail="POLICY_DENIED")
    now = int(time.time())
    outbound = {
        "sub": "svc:langgraph_supervisor",
        "ns": body.get("ns"),
        "joint": [],
        "iss": "svc:langgraph_supervisor",
        "aud": "mcp_gateway",
        "iat": now,
        "exp": now + 30,
        "jti": _b64e(os.urandom(16)),
    }
    if "act" in body:
        outbound["act"] = body["act"]
    signed = json.dumps(outbound, separators=(",", ":"), sort_keys=True).encode("utf-8")
    headers["X-Lar-Identity"] = "v1." + _b64e(signed) + "." + _b64e(private.sign(signed))
    headers["X-Lar-NS"] = str(body.get("ns") or "")
    return headers


async def _gateway_invoke(payload: ExecutePayload) -> dict[str, Any]:
    if not MCP_GATEWAY_TOKEN:
        raise HTTPException(status_code=500, detail="MCP_GATEWAY_TOKEN missing for langgraph-supervisor")
    invoke_payload = {
        "tool": payload.tool,
        "arguments": payload.arguments,
        "tenantId": payload.tenantId,
        "actorId": payload.actorId,
        "conversationId": payload.conversationId,
        "intentHash": payload.intentHash,
        "requestId": payload.requestId or str(uuid.uuid4()),
    }
    headers = _lar_s2_callback_headers(payload, _lar_s2_inbound.get())
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(f"{MCP_GATEWAY_URL}/invoke", headers=headers, json=invoke_payload)
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=f"Gateway invoke failed: {resp.text[:500]}")
    return resp.json()
# <<< lar:S2

# S6.1 confidence signal. The graph edges are unchanged. A missing namespace
# skips the bus (no default namespace). Basis is tool_verified 1 or 0.
_lar_s6_signalled: list[dict[str, Any]] = []


def _lar_s6_namespace() -> str | None:
    try:
        token = _lar_s2_inbound.get()
    except Exception:
        return None
    parts = str(token or "").split(".")
    if len(parts) != 3 or parts[0] != "v1" or not parts[1]:
        return None
    import base64

    pad = "=" * (-len(parts[1]) % 4)
    try:
        body = json.loads(base64.urlsafe_b64decode(parts[1] + pad))
    except Exception:
        return None
    ns = body.get("ns") if isinstance(body, dict) else None
    if isinstance(ns, str) and ns:
        return ns
    return None


def _lar_s6_trust(verified: bool) -> dict[str, Any]:
    value = 1.0 if verified else 0.0
    band = "high" if value >= 0.85 else "abstain"
    return {
        "value": value,
        "band": band,
        "show": "hidden" if band == "high" else "sentence",
        "basis": [{"kind": "tool_verified", "value": value, "weight": 1.0}],
        "weakest_link": "tool_verified",
        "calibration_model": "identity",
        "abstain": band == "abstain",
    }


def _lar_s6_signal(state: SupervisorState) -> None:
    """Publish lar.trust.confidence.signalled. Failures stay off the graph result."""
    try:
        trust = _lar_s6_trust(bool(state.get("verified")))
        _lar_s6_signalled.append(trust)
        ns = _lar_s6_namespace()
        if not ns:
            return
        import lar_bus

        envelope = lar_bus.new_envelope(
            type="lar.trust.confidence.signalled",
            source="lar://supervisor/verification",
            namespace=ns,
            actor={"kind": "system", "principal": "svc:langgraph_supervisor"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "untrusted", "tags": []},
            data={},
        )
        envelope["trust"] = trust
        lar_bus.validate_envelope(envelope)
        _lar_s6_signalled.append(envelope)
        if lar_bus.database_url():
            lar_bus.publish(envelope)
    except Exception:
        logger.exception("confidence signal skipped")

