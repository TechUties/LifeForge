"""S10.1 PWA Web Push.

Why this exists: the owner should reach Lar like an app without handing an
app store or a push relay the content. The PWA is a window. The VM decides
what is worth interrupting.

Gate (item 50): installing the PWA and enabling push are explicit per-device
owner actions. This module never requests Notification permission. A missing
identity is 401. Push bodies carry no sensitive or secret text; a payload is
ids, enums, and a generic line. Subscriptions are listed and revocable.
"""
import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlparse

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict

from classify import check as clearance_check
from lar_bus import new_envelope, validate_envelope

router = APIRouter()

TRIGGER_KINDS = frozenset({"dissent", "deadline_hard", "urgency_review", "proposal_expiring"})
BREAK_KINDS = frozenset({"deadline_hard", "dissent"})
GENERIC_BODY = "Lar needs you"
GENERIC_TITLE = "Lar"
PAYLOAD_LIMIT = 3072
COUNT_KEYS = (
    ("dissent", "dissent"),
    ("deadline", "deadline"),
    ("urgency_review", "urgency_review"),
    ("proposal_expiring", "proposal_expiring"),
)
CONTENT_KEYS = frozenset({
    "content",
    "text",
    "title",
    "body",
    "message",
    "preview",
    "statement",
    "transcript",
    "summary",
    "body_md",
    "endpoint",
    "p256dh",
    "auth",
    "ua",
})
KIND_RE = re.compile(r"^[a-z0-9_]{1,32}$")
LABEL_RE = re.compile(r"^[A-Za-z0-9 _.:/-]{1,64}$")
_SSE: dict[str, int] = {}


class PushError(Exception):
    def __init__(self, code: str, status: int) -> None:
        self.code = code
        self.status = status


class KeysBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    p256dh: str
    auth: str


class SubscribeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    endpoint: str
    keys: KeysBody
    device_label: str = "device"
    ua: str | None = None


class TestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subscription_id: str


def note_sse(ns: str, opened: bool) -> None:
    """S3 calls this while a Live stream is attached. S10 does not open the stream."""
    if not ns:
        raise ValueError("namespace required")
    current = _SSE.get(ns, 0)
    current += 1 if opened else -1
    if current <= 0:
        _SSE.pop(ns, None)
    else:
        _SSE[ns] = current


def sse_open(ns: str) -> bool:
    return _SSE.get(ns, 0) > 0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ulid() -> str:
    from ulid import ULID

    return str(ULID())


def _endpoint_ok(endpoint: str) -> bool:
    parsed = urlparse(endpoint)
    host = parsed.hostname or ""
    if parsed.scheme == "https" and host:
        return True
    return parsed.scheme == "http" and host in {"127.0.0.1", "localhost"}


def _label(value: str) -> str:
    cleaned = " ".join(value.split())
    if not LABEL_RE.fullmatch(cleaned):
        raise PushError("BAD_SUBSCRIPTION", 400)
    return cleaned


def _sensitivity(card: dict[str, Any]) -> str:
    privacy = card.get("privacy") if isinstance(card.get("privacy"), dict) else {}
    kind = card.get("sensitivity") or privacy.get("sensitivity") or "personal"
    if kind not in {"public", "personal", "sensitive", "secret"}:
        return "personal"
    return str(kind)


def _tags(card: dict[str, Any]) -> list[str]:
    privacy = card.get("privacy") if isinstance(card.get("privacy"), dict) else {}
    raw = card.get("tags") if isinstance(card.get("tags"), list) else privacy.get("tags") or []
    return [str(tag) for tag in raw if isinstance(tag, str)]


def _count_line(card: dict[str, Any]) -> str:
    counts = dict(card.get("counts") or {}) if isinstance(card.get("counts"), dict) else {}
    if "deadline" not in counts and isinstance(counts.get("deadline_hard"), int) and not isinstance(counts.get("deadline_hard"), bool):
        counts["deadline"] = counts["deadline_hard"]
    parts: list[str] = []
    for key, label in COUNT_KEYS:
        number = counts.get(key)
        if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
            continue
        parts.append(f"{number} {label}")
    if not parts:
        return GENERIC_BODY
    return "Lar needs you: " + ", ".join(parts)


def classify_payload(card: dict[str, Any]) -> dict[str, Any]:
    """Public and personal cards may carry a count line. Sensitive and secret stay generic."""
    sensitivity = _sensitivity(card)
    decision = clearance_check([{"class": sensitivity, "tags": _tags(card)}], "web_push")
    generic = sensitivity in {"sensitive", "secret"} or decision in {"block", "redact"}
    title = GENERIC_TITLE
    body = GENERIC_BODY if generic else _count_line(card)
    card_id = str(card.get("card_id") or "")
    kind = str(card.get("kind") or "")
    data: dict[str, Any] = {"url": f"/?card={card_id}" if card_id else "/"}
    if card_id:
        data["card_id"] = card_id
    if KIND_RE.fullmatch(kind):
        data["kind"] = kind
    payload = {"title": title, "body": body, "tag": card_id, "data": data}
    leaked = [str(card[key]) for key in CONTENT_KEYS if isinstance(card.get(key), str) and card.get(key)]
    blob = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    if any(secret in blob for secret in leaked):
        payload["title"] = GENERIC_TITLE
        payload["body"] = GENERIC_BODY
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    if len(encoded) > PAYLOAD_LIMIT:
        payload["title"] = GENERIC_TITLE
        payload["body"] = GENERIC_BODY
    return payload


def ttl_for(card: dict[str, Any]) -> int:
    return 3600 if card.get("state") == "needs_you" else 600


def urgency_for(card: dict[str, Any]) -> str:
    return "high" if card.get("kind") in BREAK_KINDS else "normal"


def _triggered(card: dict[str, Any]) -> bool:
    ui = card.get("ui") if isinstance(card.get("ui"), dict) else {}
    if ui.get("priority") == "interrupt":
        return True
    return card.get("kind") in TRIGGER_KINDS


def _non_urgent(card: dict[str, Any]) -> bool:
    """Interrupt cards and break-in kinds stay on the path. The rest can be held."""
    ui = card.get("ui") if isinstance(card.get("ui"), dict) else {}
    if ui.get("priority") == "interrupt":
        return False
    if card.get("kind") in BREAK_KINDS:
        return False
    return True


def _attention_allows(ns: str, card: dict[str, Any], attention: Any) -> bool:
    if attention is None:
        return True
    current = attention.state(ns)
    if current.get("state") in {None, "idle"}:
        return True
    return card.get("kind") in BREAK_KINDS


def egress_session() -> Any:
    """Use the process proxy env (lar_egress). Do not pin a direct route."""
    import requests

    session = requests.Session()
    session.trust_env = True
    return session


def _vapid() -> tuple[str, str]:
    private = os.environ.get("LAR_VAPID_PRIVATE_KEY") or ""
    public = os.environ.get("LAR_VAPID_PUBLIC_KEY") or ""
    subject = os.environ.get("LAR_VAPID_SUBJECT") or "mailto:owner@example.invalid"
    if not private or private == "CHANGE_ME" or not public:
        raise PushError("VAPID_UNAVAILABLE", 503)
    if not subject.startswith("mailto:"):
        raise PushError("VAPID_UNAVAILABLE", 503)
    return private, subject


def _deliver(subscription: dict[str, Any], payload: dict[str, Any], card: dict[str, Any], session: Any) -> dict[str, Any]:
    from pywebpush import WebPushException, webpush

    private, subject = _vapid()
    body = json.dumps(payload, separators=(",", ":"))
    try:
        webpush(
            subscription_info={
                "endpoint": subscription["endpoint"],
                "keys": {"p256dh": subscription["p256dh"], "auth": subscription["auth"]},
            },
            data=body,
            vapid_private_key=private,
            vapid_claims={"sub": subject},
            content_encoding="aes128gcm",
            ttl=ttl_for(card),
            headers={"Urgency": urgency_for(card)},
            requests_session=session,
            timeout=10,
        )
    except WebPushException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in {404, 410}:
            return {"ok": False, "revoked": True, "status": int(status)}
        return {"ok": False, "revoked": False, "status": int(status or 0)}
    return {"ok": True, "revoked": False, "status": 201}


def _revoke_event(ns: str, subscription_id: str, reason: str) -> dict[str, Any]:
    envelope = new_envelope(
        type="lar.ui.pwa.push_revoked",
        source="lar://pwa/push",
        namespace=ns,
        actor={"kind": "user", "principal": "owner", "surface": "dashboard"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={"subscription_id": subscription_id, "status": "revoked", "reason": reason},
        subject=subscription_id,
    )
    validate_envelope(envelope)
    return envelope


def send(
    ns: str,
    card: dict[str, Any],
    *,
    store: Any,
    sse: bool | None = None,
    attention: Any = None,
    ntfy: Callable[[str, dict[str, Any]], None] | None = None,
    session: Any = None,
    publish: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Notifier order: load shed, attention gate, then SSE, then Web Push, then ntfy."""
    if not ns:
        raise ValueError("namespace required")
    if not isinstance(card, dict) or not _triggered(card):
        return {"channel": "skipped", "gate": "not_interrupt"}
    if _non_urgent(card):
        from loadshed import allowed, hold

        if not allowed("non_urgent_notifications"):
            ref = str(card.get("card_id") or "")
            if ref:
                hold(ns, "non_urgent_notifications", ref, attention=attention)
            return {"channel": "queued", "gate": "loadshed"}
    if not _attention_allows(ns, card, attention):
        if attention is not None:
            attention.enqueue(ns, {
                "card_id": str(card.get("card_id") or ""),
                "kind": str(card.get("kind") or ""),
                "state": str(card.get("state") or ""),
            })
        return {"channel": "queued", "gate": "attention"}
    if sse if sse is not None else sse_open(ns):
        return {"channel": "sse", "gate": "open_surface"}
    payload = classify_payload(card)
    subs = store.list_active(ns)
    if subs:
        transport = session or egress_session()
        sent = 0
        revoked: list[str] = []
        for sub in subs:
            result = _deliver(sub, payload, card, transport)
            if result.get("revoked"):
                if store.revoke(ns, sub["id"], reason="gone") and publish is not None:
                    publish(_revoke_event(ns, sub["id"], "gone"))
                revoked.append(sub["id"])
            elif result.get("ok"):
                store.mark_ok(ns, sub["id"])
                sent += 1
        if sent or len(revoked) != len(subs):
            return {"channel": "web_push", "sent": sent, "revoked": revoked, "gate": "owner_subscription"}
    if ntfy is not None:
        ntfy(ns, payload)
        return {"channel": "ntfy", "gate": "owner_subscription"}
    return {"channel": "none", "gate": "owner_subscription"}


class MemoryStore:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def subscribe(self, ns: str, principal: str, body: dict[str, Any]) -> tuple[str, bool]:
        if not ns:
            raise ValueError("namespace required")
        endpoint = str(body["endpoint"])
        now = _now()
        for row in self.rows:
            if row["ns"] == ns and row["endpoint"] == endpoint and row["revoked_at"] is None:
                row["p256dh"] = body["p256dh"]
                row["auth"] = body["auth"]
                row["device_label"] = body["device_label"]
                row["principal_id"] = principal
                return row["id"], False
        row_id = _ulid()
        self.rows.append({
            "id": row_id,
            "ns": ns,
            "principal_id": principal,
            "endpoint": endpoint,
            "p256dh": body["p256dh"],
            "auth": body["auth"],
            "device_label": body["device_label"],
            "created_at": now,
            "last_ok_at": None,
            "revoked_at": None,
        })
        return row_id, True

    def revoke(self, ns: str, subscription_id: str, *, reason: str, principal: str | None = None) -> bool:
        for row in self.rows:
            if row["id"] != subscription_id or row["ns"] != ns:
                continue
            if principal is not None and row["principal_id"] != principal:
                continue
            if row["revoked_at"] is None:
                row["revoked_at"] = _now()
                row["revoke_reason"] = reason
                return True
            return False
        return False

    def list_active(self, ns: str) -> list[dict[str, Any]]:
        return [dict(row) for row in self.rows if row["ns"] == ns and row["revoked_at"] is None]

    def list_public(self, ns: str, principal: str) -> list[dict[str, Any]]:
        found = []
        for row in self.rows:
            if row["ns"] != ns or row["principal_id"] != principal or row["revoked_at"] is not None:
                continue
            found.append({
                "id": row["id"],
                "device_label": row["device_label"],
                "created_at": _stamp(row["created_at"]),
                "last_ok_at": _stamp(row["last_ok_at"]),
            })
        return found

    def mark_ok(self, ns: str, subscription_id: str) -> None:
        for row in self.rows:
            if row["id"] == subscription_id and row["ns"] == ns and row["revoked_at"] is None:
                row["last_ok_at"] = _now()

    def get(self, ns: str, principal: str, subscription_id: str) -> dict[str, Any] | None:
        for row in self.rows:
            if row["id"] == subscription_id and row["ns"] == ns and row["principal_id"] == principal:
                return row
        return None


class PostgresStore:
    def __init__(self, url: str) -> None:
        self.url = url

    def _run(self, ns: str, fn: Callable[[Any], Any]) -> Any:
        if not ns:
            raise ValueError("namespace required")
        conn = psycopg.connect(self.url)
        try:
            with conn.transaction():
                role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
                if role:
                    conn.execute("SET LOCAL ROLE lar_app")
                conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
                return fn(conn)
        finally:
            conn.close()

    def subscribe(self, ns: str, principal: str, body: dict[str, Any]) -> tuple[str, bool]:
        def write(conn: Any) -> tuple[str, bool]:
            existing = conn.execute(
                """
                SELECT id FROM lar.push_subscriptions
                WHERE ns = %s AND endpoint = %s AND revoked_at IS NULL
                """,
                (ns, body["endpoint"]),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE lar.push_subscriptions
                    SET p256dh = %s, auth = %s, device_label = %s, principal_id = %s
                    WHERE id = %s AND ns = %s
                    """,
                    (body["p256dh"], body["auth"], body["device_label"], principal, existing[0], ns),
                )
                return existing[0], False
            row_id = _ulid()
            conn.execute(
                """
                INSERT INTO lar.push_subscriptions
                  (id, ns, principal_id, endpoint, p256dh, auth, device_label)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (row_id, ns, principal, body["endpoint"], body["p256dh"], body["auth"], body["device_label"]),
            )
            return row_id, True

        return self._run(ns, write)

    def revoke(self, ns: str, subscription_id: str, *, reason: str, principal: str | None = None) -> bool:
        def write(conn: Any) -> bool:
            _ = reason
            if principal is None:
                result = conn.execute(
                    """
                    UPDATE lar.push_subscriptions
                    SET revoked_at = now()
                    WHERE id = %s AND ns = %s AND revoked_at IS NULL
                    """,
                    (subscription_id, ns),
                )
            else:
                result = conn.execute(
                    """
                    UPDATE lar.push_subscriptions
                    SET revoked_at = now()
                    WHERE id = %s AND ns = %s AND principal_id = %s AND revoked_at IS NULL
                    """,
                    (subscription_id, ns, principal),
                )
            return bool(result.rowcount)

        return self._run(ns, write)

    def list_active(self, ns: str) -> list[dict[str, Any]]:
        def read(conn: Any) -> list[dict[str, Any]]:
            rows = conn.execute(
                """
                SELECT id, ns, principal_id, endpoint, p256dh, auth, device_label, created_at, last_ok_at, revoked_at
                FROM lar.push_subscriptions
                WHERE ns = %s AND revoked_at IS NULL
                """,
                (ns,),
            ).fetchall()
            found = []
            for row in rows:
                found.append({
                    "id": row[0],
                    "ns": row[1],
                    "principal_id": row[2],
                    "endpoint": row[3],
                    "p256dh": row[4],
                    "auth": row[5],
                    "device_label": row[6],
                    "created_at": row[7],
                    "last_ok_at": row[8],
                    "revoked_at": row[9],
                })
            return found

        return self._run(ns, read)

    def list_public(self, ns: str, principal: str) -> list[dict[str, Any]]:
        def read(conn: Any) -> list[dict[str, Any]]:
            rows = conn.execute(
                """
                SELECT id, device_label, created_at, last_ok_at
                FROM lar.push_subscriptions
                WHERE ns = %s AND principal_id = %s AND revoked_at IS NULL
                ORDER BY created_at
                """,
                (ns, principal),
            ).fetchall()
            return [
                {"id": row[0], "device_label": row[1], "created_at": _stamp(row[2]), "last_ok_at": _stamp(row[3])}
                for row in rows
            ]

        return self._run(ns, read)

    def mark_ok(self, ns: str, subscription_id: str) -> None:
        def write(conn: Any) -> None:
            conn.execute(
                """
                UPDATE lar.push_subscriptions
                SET last_ok_at = now()
                WHERE id = %s AND ns = %s AND revoked_at IS NULL
                """,
                (subscription_id, ns),
            )

        self._run(ns, write)

    def get(self, ns: str, principal: str, subscription_id: str) -> dict[str, Any] | None:
        def read(conn: Any) -> dict[str, Any] | None:
            row = conn.execute(
                """
                SELECT id, ns, principal_id, endpoint, p256dh, auth, device_label, created_at, last_ok_at, revoked_at
                FROM lar.push_subscriptions
                WHERE id = %s AND ns = %s AND principal_id = %s
                """,
                (subscription_id, ns, principal),
            ).fetchone()
            if row is None:
                return None
            return {
                "id": row[0],
                "ns": row[1],
                "principal_id": row[2],
                "endpoint": row[3],
                "p256dh": row[4],
                "auth": row[5],
                "device_label": row[6],
                "created_at": row[7],
                "last_ok_at": row[8],
                "revoked_at": row[9],
            }

        return self._run(ns, read)


def _store(request: Request) -> Any:
    existing = getattr(request.app.state, "push_store", None)
    if existing is not None:
        return existing
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL") or ""
    if not url:
        store = MemoryStore()
        request.app.state.push_store = store
        return store
    return PostgresStore(url)


def _identity(request: Request, token: str | None, ns_header: str | None) -> dict[str, Any]:
    if not token or not ns_header:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    verifier = request.app.state.verifier
    result = verifier.verify(token, ns_header=ns_header, audience="lar_core")
    if not result.get("ok") or not result.get("ns"):
        raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code") or "NEEDS_IDENTITY")
    if result.get("iss") != "edge":
        raise HTTPException(status_code=403, detail="NEEDS_OWNER")
    payload = result.get("payload") or {}
    principal = str(payload.get("sub") or "")
    if not principal:
        raise HTTPException(status_code=401, detail="NEEDS_IDENTITY")
    return {"ns": str(result["ns"]), "principal": principal, "iss": result.get("iss")}


def _checked_subscription(body: SubscribeBody) -> dict[str, Any]:
    if not _endpoint_ok(body.endpoint):
        raise PushError("BAD_SUBSCRIPTION", 400)
    if len(body.endpoint) > 2048 or len(body.keys.p256dh) > 256 or len(body.keys.auth) > 256:
        raise PushError("BAD_SUBSCRIPTION", 400)
    if not body.keys.p256dh or not body.keys.auth:
        raise PushError("BAD_SUBSCRIPTION", 400)
    return {
        "endpoint": body.endpoint,
        "p256dh": body.keys.p256dh,
        "auth": body.keys.auth,
        "device_label": _label(body.device_label),
    }


def _emit(request: Request, ns: str, principal: str, event_type: str, data: dict[str, Any], subject: str | None) -> None:
    if not ns:
        raise ValueError("namespace required")
    leaked = CONTENT_KEYS.intersection(data)
    if leaked:
        raise PushError("CONTENT_IN_EVENT", 500)
    envelope = new_envelope(
        type=event_type,
        source="lar://pwa/push",
        namespace=ns,
        actor={"kind": "user", "principal": principal, "surface": "dashboard"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data=data,
        subject=subject,
    )
    validate_envelope(envelope)
    sender = getattr(request.app.state, "publish", None)
    if sender is not None:
        sender(envelope)
        return
    events = getattr(request.app.state, "pwa_events", None)
    if events is None:
        events = []
        request.app.state.pwa_events = events
    events.append(envelope)


async def _body(request: Request, model: type[SubscribeBody] | type[TestBody]) -> Any:
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_SUBSCRIPTION") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="BAD_SUBSCRIPTION")
    try:
        return model.model_validate(payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="BAD_SUBSCRIPTION") from exc


def _http(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except PushError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc


@router.get("/lar/v1/push/vapid-public-key")
def vapid_public_key(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, str]:
    _identity(request, x_lar_identity, x_lar_ns)
    _private, _subject = _http(_vapid)
    public = os.environ.get("LAR_VAPID_PUBLIC_KEY") or ""
    return {"public_key": public}


@router.post("/lar/v1/push/subscribe")
async def subscribe(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, str]:
    ident = _identity(request, x_lar_identity, x_lar_ns)
    body = await _body(request, SubscribeBody)
    checked = _http(lambda: _checked_subscription(body))
    _ = body.ua
    store = _store(request)
    subscription_id, created = store.subscribe(ident["ns"], ident["principal"], checked)
    if created:
        _emit(
            request,
            ident["ns"],
            ident["principal"],
            "lar.ui.pwa.push_subscribed",
            {"subscription_id": subscription_id, "status": "subscribed"},
            subscription_id,
        )
    return {"subscription_id": subscription_id}


@router.delete("/lar/v1/push/subscribe/{subscription_id}", status_code=204)
def unsubscribe(
    subscription_id: str,
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> Response:
    ident = _identity(request, x_lar_identity, x_lar_ns)
    store = _store(request)
    row = store.get(ident["ns"], ident["principal"], subscription_id)
    if row is None:
        raise HTTPException(status_code=404, detail="NOT_FOUND")
    if row.get("revoked_at") is None:
        store.revoke(ident["ns"], subscription_id, reason="owner", principal=ident["principal"])
        _emit(
            request,
            ident["ns"],
            ident["principal"],
            "lar.ui.pwa.push_revoked",
            {"subscription_id": subscription_id, "status": "revoked", "reason": "owner"},
            subscription_id,
        )
    return Response(status_code=204)


@router.get("/lar/v1/push/subscriptions")
def list_subscriptions(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> list[dict[str, Any]]:
    ident = _identity(request, x_lar_identity, x_lar_ns)
    return _store(request).list_public(ident["ns"], ident["principal"])


@router.post("/lar/v1/push/test", status_code=202)
async def push_test(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> dict[str, Any]:
    ident = _identity(request, x_lar_identity, x_lar_ns)
    body = await _body(request, TestBody)
    store = _store(request)
    row = store.get(ident["ns"], ident["principal"], body.subscription_id)
    if row is None or row.get("revoked_at") is not None:
        raise HTTPException(status_code=404, detail="NOT_FOUND")
    card = {"card_id": _ulid(), "kind": "notice", "state": "needs_you", "sensitivity": "public", "ui": {"priority": "interrupt"}}
    session = getattr(request.app.state, "push_session", None) or egress_session()
    result = _http(lambda: _deliver(row, classify_payload(card), card, session))
    if result.get("revoked"):
        store.revoke(ident["ns"], row["id"], reason="gone", principal=ident["principal"])
        _emit(
            request,
            ident["ns"],
            ident["principal"],
            "lar.ui.pwa.push_revoked",
            {"subscription_id": row["id"], "status": "revoked", "reason": "gone"},
            row["id"],
        )
        return {"subscription_id": row["id"], "status": "revoked"}
    if not result.get("ok"):
        raise HTTPException(status_code=502, detail="PUSH_FAILED")
    store.mark_ok(ident["ns"], row["id"])
    return {"subscription_id": row["id"], "status": "sent"}


@router.post("/lar/v1/push/installed", status_code=204)
def installed(
    request: Request,
    x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
    x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
) -> Response:
    ident = _identity(request, x_lar_identity, x_lar_ns)
    _emit(
        request,
        ident["ns"],
        ident["principal"],
        "lar.ui.pwa.installed",
        {"status": "installed"},
        None,
    )
    return Response(status_code=204)
