"""Self-hosted delivery links and the encrypted outbox fallback.

Tokens are 32 random bytes. Only their sha256 is kept. Events carry the link id
and no file content. A vendor outside CH/EU/EEA, or one without a DPA, is denied.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import yaml
from ulid import ULID

from lar_bus import new_envelope, validate_envelope

DEFAULT_TTL = 72 * 3600
MAX_TTL = 30 * 24 * 3600
AUDIENCES = {"owner", "tailnet_user", "external"}
ALLOWED_JURISDICTIONS = {"CH", "EU", "EEA", "EU/EEA"}
FALLBACK_SENTENCE = "forward via your encrypted channel (Signal, Threema, Proton)"
WORDS = (
    "amber", "birch", "cedar", "drift", "ember", "flint", "grove", "harbor",
    "ivory", "juniper", "kelp", "lark", "maple", "north", "otter", "pebble",
    "quartz", "river", "spruce", "thistle", "umber", "violet", "willow", "yarrow",
    "anchor", "brook", "cloud", "dune", "falcon", "glade", "hearth", "inlet",
    "jasper", "kindle", "lantern", "meadow", "needle", "orchid", "pine", "quill",
    "ridge", "shore", "timber", "upland", "valley", "wheat", "yarn", "zephyr",
)


def event_namespace(ns: str | None) -> str:
    if not ns or ns == "unknown":
        return "shared"
    return ns


def vendor_decision(vendor: dict[str, Any] | None) -> str:
    """self_hosted when no vendor is named. deny outside CH/EU/EEA or without a DPA."""
    if vendor is None:
        return "self_hosted"
    jurisdiction = str(vendor.get("jurisdiction") or "")
    if jurisdiction not in ALLOWED_JURISDICTIONS or vendor.get("dpa") is not True:
        return "deny"
    return "allow"


def load_vendors(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    if doc is None:
        return []
    if not isinstance(doc, list):
        raise ValueError("vendors.yaml must be a list")
    return doc


def find_vendor(vendors: list[dict[str, Any]], vendor_id: str) -> dict[str, Any] | None:
    for item in vendors:
        if isinstance(item, dict) and item.get("id") == vendor_id:
            return item
    return None


def issue_token() -> tuple[str, str]:
    raw = secrets.token_bytes(32)
    token = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    digest = hashlib.sha256(raw).hexdigest()
    return token, digest


def hash_token(token: str) -> str | None:
    pad = "=" * (-len(token) % 4)
    try:
        raw = base64.urlsafe_b64decode(token + pad)
    except Exception:
        return None
    if len(raw) != 32:
        return None
    return hashlib.sha256(raw).hexdigest()


def six_words(choose: Callable[[tuple[str, ...]], str] | None = None) -> str:
    pick = choose or secrets.choice
    return " ".join(pick(WORDS) for _ in range(6))


def age_argv(*, recipient: str | None, passphrase: str | None) -> list[str]:
    if recipient:
        return ["age", "-r", recipient]
    if not passphrase:
        raise ValueError("passphrase required")
    return ["age", "-p"]


def default_vendors_path() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "personal-assistant/lar/vendors.yaml"
        if candidate.is_file():
            return candidate
    return Path("/app/personal-assistant/lar/vendors.yaml")


@dataclass
class Link:
    link_id: str
    ns: str
    bucket: str
    object_key: str
    sha256: str
    nbytes: int
    content_type: str
    audience: str
    recipient_ref: str | None
    token_hash: str
    created_at: datetime
    expires_at: datetime
    max_views: int
    views: int
    one_time_view: bool
    require_identity: str
    revoked_at: datetime | None = None
    jurisdiction: str = "CH"


@dataclass
class OpenResult:
    status: int
    detail: str = ""
    body: bytes = b""
    content_type: str = "application/octet-stream"


@dataclass
class ObjectStore:
    objects: dict[tuple[str, str], bytes] = field(default_factory=dict)
    buckets: set[str] = field(default_factory=set)

    def put(self, bucket: str, key: str, data: bytes) -> None:
        if bucket == "lar-docs":
            raise RuntimeError("lar-docs is not created by delivery")
        self.buckets.add(bucket)
        self.objects[(bucket, key)] = data

    def get(self, bucket: str, key: str) -> bytes | None:
        return self.objects.get((bucket, key))


class DeliveryService:
    def __init__(
        self,
        *,
        store: ObjectStore | None = None,
        now: Callable[[], datetime] | None = None,
        vendors: list[dict[str, Any]] | None = None,
        edges: dict[str, str] | None = None,
        encrypt: Callable[..., bytes] | None = None,
        choose: Callable[[tuple[str, ...]], str] | None = None,
    ) -> None:
        self.store = store or ObjectStore()
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.vendors = vendors if vendors is not None else load_vendors(default_vendors_path())
        self.edges = edges or {}
        self.encrypt = encrypt or _age_encrypt
        self.choose = choose
        self.links: dict[str, Link] = {}
        self.events: list[dict[str, Any]] = []
        self.cards: list[dict[str, Any]] = []

    def create_link(self, body: dict[str, Any], *, ns: str, principal: str = "owner") -> dict[str, Any]:
        audience = body.get("audience") or "owner"
        if audience not in AUDIENCES:
            raise ValueError("INPUT_INVALID")
        vendor_id = body.get("vendor_id")
        vendor = find_vendor(self.vendors, vendor_id) if vendor_id else None
        if vendor_id and vendor_decision(vendor) != "allow":
            raise PermissionError("POLICY_DENIED")
        obj = body.get("object") or {}
        bucket = str(obj.get("bucket") or "")
        key = str(obj.get("key") or "")
        if not bucket or not key or ".." in key:
            raise ValueError("INPUT_INVALID")
        payload = self.store.get(bucket, key)
        if payload is None:
            raise ValueError("INPUT_INVALID")
        digest = hashlib.sha256(payload).hexdigest()
        if obj.get("sha256") and obj["sha256"] != digest:
            raise ValueError("INPUT_INVALID")
        ttl = int(body.get("expires_in", DEFAULT_TTL))
        if ttl <= 0 or ttl > MAX_TTL:
            raise ValueError("INPUT_INVALID")
        one_time = bool(body.get("one_time_view"))
        require_identity = body.get("require_identity") or "none"
        if require_identity not in {"tailnet", "none"}:
            raise ValueError("INPUT_INVALID")
        max_views = 1 if one_time else int(body.get("max_views") or 0)
        token, token_hash = issue_token()
        created = self.now()
        link = Link(
            link_id=str(ULID()),
            ns=event_namespace(ns),
            bucket=bucket,
            object_key=key,
            sha256=digest,
            nbytes=len(payload),
            content_type=str(obj.get("content_type") or "application/octet-stream"),
            audience=audience,
            recipient_ref=body.get("recipient_ref"),
            token_hash=token_hash,
            created_at=created,
            expires_at=created + timedelta(seconds=ttl),
            max_views=max_views,
            views=0,
            one_time_view=one_time,
            require_identity=require_identity,
            jurisdiction=str((vendor or {}).get("jurisdiction") or "CH"),
        )
        self.links[link.link_id] = link
        self._emit("lar.delivery.link.created", link.link_id, link.ns)
        decision = "allow_as_proposal" if audience == "external" else "allow"
        return {
            "link_id": link.link_id,
            "url": f"/d/{link.link_id}?t={token}",
            "token": token,
            "expires_at": link.expires_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "decision": decision,
            "principal": principal,
        }

    def open(self, link_id: str, token: str | None, identity: dict[str, Any] | None) -> OpenResult:
        link = self.links.get(link_id)
        if link is None:
            return OpenResult(404, "NOT_FOUND")
        presented = hash_token(token or "")
        if presented is None or not hmac.compare_digest(presented, link.token_hash):
            return OpenResult(403, "TOKEN")
        moment = self.now()
        expires = link.expires_at if link.expires_at.tzinfo else link.expires_at.replace(tzinfo=timezone.utc)
        if moment >= expires:
            self._emit("lar.delivery.link.expired", link.link_id, link.ns)
            return OpenResult(410, "EXPIRED")
        if link.max_views and link.views >= link.max_views:
            self._emit("lar.delivery.link.expired", link.link_id, link.ns)
            return OpenResult(410, "EXPIRED")
        if link.revoked_at is not None:
            return OpenResult(410, "REVOKED")
        if link.require_identity == "tailnet":
            if not identity or not identity.get("ok") or identity.get("iss") != "edge":
                return OpenResult(401, "NEEDS_IDENTITY")
        payload = self.store.get(link.bucket, link.object_key)
        if payload is None or hashlib.sha256(payload).hexdigest() != link.sha256:
            return OpenResult(404, "NOT_FOUND")
        link.views += 1
        self._emit("lar.delivery.link.viewed", link.link_id, link.ns)
        return OpenResult(200, body=payload, content_type=link.content_type)

    def revoke(self, link_id: str) -> dict[str, Any]:
        link = self.links.get(link_id)
        if link is None:
            raise LookupError("NOT_FOUND")
        if link.revoked_at is None:
            link.revoked_at = self.now()
            self._emit("lar.delivery.link.revoked", link.link_id, link.ns)
        return {"link_id": link.link_id, "revoked": True}

    def prepare_fallback(self, body: dict[str, Any], *, ns: str) -> dict[str, Any]:
        obj = body.get("object") or {}
        bucket = str(obj.get("bucket") or "")
        key = str(obj.get("key") or "")
        payload = self.store.get(bucket, key) if bucket and key else None
        if payload is None:
            raise ValueError("INPUT_INVALID")
        recipient_ref = body.get("recipient_ref")
        recipient = self.edges.get(recipient_ref) if recipient_ref else None
        if recipient and str(recipient).startswith("age1"):
            blob = self.encrypt(payload, recipient=recipient, passphrase=None)
            passphrase = None
        else:
            passphrase = six_words(self.choose)
            blob = self.encrypt(payload, recipient=None, passphrase=passphrase)
        out_id = str(ULID())
        out_key = f"lar/outbox/{out_id}.age"
        self.store.put("kb-private", out_key, blob)
        card = {"state": "needs_you", "sentence": FALLBACK_SENTENCE}
        if passphrase:
            card["passphrase"] = passphrase
        self.cards.append(card)
        self._emit("lar.delivery.fallback.prepared", out_id, event_namespace(ns))
        return {"bucket": "kb-private", "key": out_key, "card": card}

    def _emit(self, event_type: str, subject: str, ns: str) -> None:
        event = new_envelope(
            type=event_type,
            source="lar://core/delivery",
            namespace=event_namespace(ns),
            actor={"kind": "system", "principal": "svc:lar_core"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
            data={},
            subject=subject,
        )
        validate_envelope(event)
        self.events.append(event)


def _age_encrypt(data: bytes, *, recipient: str | None, passphrase: str | None) -> bytes:
    import subprocess

    argv = age_argv(recipient=recipient, passphrase=passphrase)
    if "-R" in argv or "-r" in argv and recipient is None:
        raise RuntimeError("age recipient flag refused")
    proc = subprocess.run(argv, input=data, capture_output=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError("age encrypt failed")
    return proc.stdout


def stored_without_token(link: Link) -> str:
    return json.dumps({key: value for key, value in link.__dict__.items() if key != "token_hash"}, default=str)
