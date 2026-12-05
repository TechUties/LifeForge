"""LiteLLM pre-call hook for Lar routing (S1.1).

The hook calls POST /lar/v1/route/check with an iss=svc:litellm identity and
fails closed to lar-local. BUS.1 owns the endpoint. This module does not log
message or response text.

The frozen lar.agent.run.finished data schema allows only ``status``. The
decision id is the event subject. The response digest is carried in
idempotency_key as ``<decision_id>.sha256.<hex>`` so the event stays valid
without a contract change.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Callable

try:
    from litellm.integrations.custom_logger import CustomLogger
except ImportError:  # unit tests and hosts without the proxy package

    class CustomLogger:  # type: ignore[no-redef]
        pass

ISSUER = "svc:litellm"
AUDIENCE = "lar_core"
FAIL_CLOSED_MODEL = "lar-local"
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_OWUI_RE = __import__("re").compile(r"^[A-Za-z0-9_.:@+/-]{1,128}$")
_MODEL_RE = __import__("re").compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_LABEL_RE = __import__("re").compile(r"^\[[A-Z][A-Z0-9_]*\]$")
_ULID_RE = __import__("re").compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_CANARY_RE = __import__("re").compile(r"^[A-Z2-7]{1,64}$")
Transport = Callable[..., tuple[int, bytes]]


class LarBusy(Exception):
    """Raised when the local slot does not arrive before the lease timeout."""

    status_code = 429
    detail = "Lar is busy"


def raise_busy() -> None:
    try:
        from fastapi import HTTPException
    except ImportError:
        raise LarBusy("Lar is busy") from None
    raise HTTPException(status_code=429, detail="Lar is busy")


def b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def ulid() -> str:
    ts = int(time.time() * 1000) & ((1 << 48) - 1)
    value = (ts << 80) | int.from_bytes(os.urandom(10), "big")
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 31])
        value >>= 5
    return "".join(reversed(chars))


def canonical(payload: dict) -> bytes:
    return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")


def load_private_key(raw: bytes):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    text = raw.strip()
    if text.startswith(b"-----"):
        key = load_pem_private_key(text, password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("identity key is not Ed25519")
        return key
    try:
        ascii_text = text.decode("ascii").strip()
    except Exception:
        ascii_text = ""
    if len(ascii_text) == 64 and all(c in "0123456789abcdefABCDEF" for c in ascii_text):
        return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(ascii_text))
    try:
        blob = base64.b64decode(text + b"=" * (-len(text) % 4))
    except Exception:
        blob = b""
    if len(blob) != 32:
        raise ValueError("identity key must be a 32-byte Ed25519 seed or PEM")
    return Ed25519PrivateKey.from_private_bytes(blob)


def read_identity_material() -> tuple[Any, str] | None:
    """Return (private key, namespace) or None when either is missing.

    There is no default namespace. A missing key or namespace fails closed.
    """
    ns = os.environ.get("LAR_LITELLM_NS", "").strip()
    if not ns:
        return None
    raw = os.environ.get("LAR_IDENTITY_LITELLM_KEY", "").strip()
    if not raw:
        path = os.environ.get("LAR_IDENTITY_LITELLM_KEY_FILE", "/run/secrets/lar_identity_litellm_key")
        try:
            with open(path, "rb") as handle:
                file_raw = handle.read()
        except OSError:
            file_raw = b""
        if not file_raw.strip():
            return None
        raw_bytes = file_raw
    else:
        raw_bytes = raw.encode("utf-8")
    try:
        return load_private_key(raw_bytes), ns
    except Exception:
        return None


def sign_token(private_key, namespace: str) -> tuple[str, str]:
    now = int(time.time())
    payload = {
        "sub": ISSUER,
        "ns": namespace,
        "joint": [],
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + 60,
        "jti": ulid(),
    }
    body = canonical(payload)
    token = "v1." + b64url_encode(body) + "." + b64url_encode(private_key.sign(body))
    return token, namespace


def key_alias(user_api_key_dict: Any, data: dict) -> str:
    alias = ""
    if isinstance(user_api_key_dict, dict):
        alias = str(user_api_key_dict.get("key_alias") or user_api_key_dict.get("key_name") or "")
    elif user_api_key_dict is not None:
        alias = str(
            getattr(user_api_key_dict, "key_alias", None)
            or getattr(user_api_key_dict, "key_name", None)
            or ""
        )
    if alias:
        return alias
    meta = data.get("metadata") if isinstance(data, dict) else None
    if isinstance(meta, dict):
        for key in ("key_alias", "user_api_key_alias"):
            val = meta.get(key)
            if isinstance(val, str) and val:
                return val
    return ""


def in_scope(alias: str) -> bool:
    """owui virtual key or a lar-* service key. n8n, helper and the master key are not."""
    return alias == "owui" or alias.startswith("lar-")


def owui_user(data: dict, alias: str) -> str:
    headers: dict[str, str] = {}
    proxy = data.get("proxy_server_request") if isinstance(data, dict) else None
    if isinstance(proxy, dict) and isinstance(proxy.get("headers"), dict):
        headers = {str(k).lower(): v for k, v in proxy["headers"].items()}
    for key in ("x-openwebui-user-id", "x-user-id", "x-openwebui-user-email"):
        val = headers.get(key)
        if isinstance(val, str) and _OWUI_RE.fullmatch(val):
            return val
    if _OWUI_RE.fullmatch(alias):
        return alias
    return "owui"


def messages_digest(messages: Any) -> str:
    raw = json.dumps(messages if isinstance(messages, list) else [], separators=(",", ":"), sort_keys=True, default=str)
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def response_digest(response_obj: Any) -> str:
    if isinstance(response_obj, bytes):
        raw = response_obj
    elif isinstance(response_obj, str):
        raw = response_obj.encode("utf-8")
    else:
        raw = json.dumps(response_obj, separators=(",", ":"), sort_keys=True, default=str).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def urllib_transport(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        payload = exc.read() if exc.fp is not None else b""
        return int(exc.code), payload


def _meta(data: dict) -> dict:
    meta = data.get("metadata")
    if not isinstance(meta, dict):
        meta = {}
        data["metadata"] = meta
    return meta


def _safe_model(value: Any, fallback: str) -> str:
    if isinstance(value, str) and _MODEL_RE.fullmatch(value):
        return value
    return fallback


def _parse_route(body: bytes) -> dict | None:
    try:
        parsed = json.loads(body.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    model = parsed.get("model")
    if not isinstance(model, str) or not _MODEL_RE.fullmatch(model):
        return None
    redactions = parsed.get("redactions")
    if not isinstance(redactions, list) or not all(isinstance(item, str) and _LABEL_RE.fullmatch(item) for item in redactions):
        return None
    decision_id = parsed.get("decision_id")
    if not isinstance(decision_id, str) or not _ULID_RE.fullmatch(decision_id):
        return None
    canary = parsed.get("canary_token", None)
    if canary is not None and (not isinstance(canary, str) or not _CANARY_RE.fullmatch(canary)):
        return None
    slot = parsed.get("local_slot", None)
    if slot is not None and (not isinstance(slot, str) or not _MODEL_RE.fullmatch(slot)):
        return None
    return {
        "model": model,
        "redactions": redactions,
        "decision_id": decision_id,
        "canary_token": canary,
        "local_slot": slot,
        "synthetic": False,
    }


def fail_closed(reason: str) -> dict:
    return {
        "model": FAIL_CLOSED_MODEL,
        "redactions": [],
        "decision_id": ulid(),
        "canary_token": None,
        "local_slot": None,
        "synthetic": True,
        "reason": reason,
    }


def apply_result(data: dict, result: dict) -> None:
    data["model"] = result["model"]
    if result["model"] == FAIL_CLOSED_MODEL:
        data["fallbacks"] = []
    meta = _meta(data)
    meta["lar_decision_id"] = result["decision_id"]
    meta["lar_redactions"] = list(result["redactions"])
    meta["lar_model"] = result["model"]
    if result.get("canary_token"):
        meta["lar_canary"] = result["canary_token"]
        messages = data.get("messages")
        if isinstance(messages, list):
            messages.insert(0, {"role": "system", "content": result["canary_token"]})
            data["messages"] = messages


def _core_url() -> str:
    return os.environ.get("LAR_CORE_URL", "http://172.20.0.40:8000").rstrip("/")


def _route_url() -> str:
    return os.environ.get("LAR_ROUTE_CHECK_URL", _core_url() + "/lar/v1/route/check")


def _bus_url() -> str:
    return os.environ.get("LAR_BUS_EVENTS_URL", _core_url() + "/bus/v1/events")


def _slot_timeout() -> float:
    try:
        return float(os.environ.get("LAR_LOCAL_SLOT_TIMEOUT_S", "30"))
    except ValueError:
        return 30.0


def _route_timeout() -> float:
    try:
        return float(os.environ.get("LAR_ROUTE_CHECK_TIMEOUT_S", "3"))
    except ValueError:
        return 3.0


class LarHook(CustomLogger):
    def __init__(self, transport: Transport | None = None):
        self.transport = transport or urllib_transport

    async def _call(self, method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float) -> tuple[int, bytes]:
        return await asyncio.to_thread(self.transport, method, url, headers, body, timeout)

    def _identity(self) -> tuple[str, str] | None:
        material = read_identity_material()
        if material is None:
            return None
        key, ns = material
        token, namespace = sign_token(key, ns)
        return token, namespace

    async def route_check(self, data: dict, alias: str) -> dict:
        identity = self._identity()
        if identity is None:
            return fail_closed("no-identity")
        token, namespace = identity
        _meta(data)["lar_ns"] = namespace
        model = _safe_model(data.get("model"), FAIL_CLOSED_MODEL)
        payload = {
            "owui_user": owui_user(data, alias),
            "model": model,
            "messages_digest": messages_digest(data.get("messages")),
            "spans": [],
        }
        headers = {
            "Authorization": "Bearer " + token,
            "X-Lar-Identity": token,
            "X-Lar-NS": namespace,
            "Content-Type": "application/json",
        }
        try:
            status, body = await self._call(
                "POST",
                _route_url(),
                headers,
                json.dumps(payload, separators=(",", ":")).encode("utf-8"),
                _route_timeout(),
            )
        except Exception:
            return fail_closed("unreachable")
        if status != 200:
            return fail_closed("http-" + str(status))
        parsed = _parse_route(body)
        if parsed is None:
            return fail_closed("bad-response")
        return parsed

    async def wait_for_local_slot(self, slot: str | None, *, synthetic: bool) -> None:
        if synthetic or slot in (None, "", "granted", "ready"):
            return
        identity = self._identity()
        if identity is None:
            raise_busy()
        token, namespace = identity
        headers = {
            "X-Lar-Identity": token,
            "X-Lar-NS": namespace,
            "Accept": "application/json",
        }
        deadline = time.monotonic() + _slot_timeout()
        url = _core_url() + "/lar/v1/local_slot/" + slot
        while True:
            try:
                status, body = await self._call("GET", url, headers, None, min(2.0, _route_timeout()))
            except Exception:
                status, body = 0, b""
            if status == 200:
                try:
                    parsed = json.loads(body.decode("utf-8"))
                except Exception:
                    parsed = {}
                state = parsed.get("state") if isinstance(parsed, dict) else None
                if state in ("granted", "ready"):
                    return
            if time.monotonic() >= deadline:
                raise_busy()
            await asyncio.sleep(0.05)

    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):  # noqa: ARG002
        if not isinstance(data, dict):
            return data
        alias = key_alias(user_api_key_dict, data)
        if not in_scope(alias):
            return data
        result = await self.route_check(data, alias)
        try:
            from provider_auth import gate_route
        except ImportError:
            gate_route = None
        if gate_route is not None:
            result = gate_route(result, alias, os.environ, user_api_key_dict, data)
        try:
            from hardware_profile import HardwareRefusal, hardware_refusal
        except ImportError:
            HardwareRefusal = None
            hardware_refusal = None
        if hardware_refusal is not None:
            reason = hardware_refusal(str(result.get("model") or ""))
            if reason and HardwareRefusal is not None:
                raise HardwareRefusal(reason)
        apply_result(data, result)
        if result["model"] == "lar-deep" and not os.environ.get("OPENAI_API_KEY", "").strip():
            data["fallbacks"] = []
        if result["model"] == FAIL_CLOSED_MODEL and not result.get("synthetic"):
            await self.wait_for_local_slot(result.get("local_slot"), synthetic=False)
        return data

    def _event(self, kwargs: dict, response_obj: Any, status: str) -> dict | None:
        meta = {}
        if isinstance(kwargs, dict):
            params = kwargs.get("litellm_params")
            if isinstance(params, dict) and isinstance(params.get("metadata"), dict):
                meta.update(params["metadata"])
            if isinstance(kwargs.get("metadata"), dict):
                meta.update(kwargs["metadata"])
        decision_id = meta.get("lar_decision_id")
        namespace = meta.get("lar_ns")
        if not isinstance(decision_id, str) or not _ULID_RE.fullmatch(decision_id):
            return None
        if not isinstance(namespace, str) or not namespace:
            return None
        digest = response_digest(response_obj)
        model = meta.get("lar_model")
        privacy = "local_only" if model == FAIL_CLOSED_MODEL else "cloud_ok"
        return {
            "specversion": "lar.1",
            "id": ulid(),
            "type": "lar.agent.run.finished",
            "source": "litellm://lar-hooks",
            "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "namespace": namespace,
            "subject": decision_id,
            "actor": {"kind": "system", "principal": ISSUER},
            "privacy": {"class": privacy, "sensitivity": "public", "content_trust": "untrusted"},
            "data_schema": "lar://schemas/events/lar.agent.run.finished/1",
            "idempotency_key": decision_id + ".sha256." + digest.split(":", 1)[1],
            "data": {"status": status},
        }

    async def _post_event(self, event: dict) -> None:
        identity = self._identity()
        if identity is None:
            return
        token, namespace = identity
        if event.get("namespace") != namespace:
            return
        headers = {
            "X-Lar-Identity": token,
            "X-Lar-NS": namespace,
            "Content-Type": "application/json",
        }
        try:
            await self._call(
                "POST",
                _bus_url(),
                headers,
                json.dumps(event, separators=(",", ":")).encode("utf-8"),
                _route_timeout(),
            )
        except Exception:
            return

    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):  # noqa: ARG002
        event = self._event(kwargs, response_obj, "ok")
        if event is not None:
            await self._post_event(event)

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):  # noqa: ARG002
        event = self._event(kwargs, response_obj, "error")
        if event is not None:
            await self._post_event(event)


lar_handler = LarHook()
proxy_handler_instance = lar_handler
