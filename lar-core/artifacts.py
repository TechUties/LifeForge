"""Physical document lifecycle (item 54).

Why this exists: a lease, a prescription, or a warranty is easy to miss when
the date arrives, and just as easy to remind or book before the owner has
checked the paper.

Gate: the artifact and its dates stay proposed until a direct iss=edge
confirm. act never confirms. A renewal reminder, a calendar hold, and the
scheduler trigger are proposals. The trigger does not gain act until
POST /lar/v1/triggers/{id}/confirm with iss=edge.

The lar-docs bucket is created only by human step L-S8.4. This module never
creates it and never adds it to WATCH_BUCKETS. Until the bucket exists, the
feature stays disabled and raises one needs_you card. Objects are ciphertext.
Decryption and Tika extraction happen in memory. Extracted text is stored
encrypted and is not written to the bus. Physical location stays in the
encrypted record or on the card, not in lar.events.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import psycopg
from nacl.bindings import crypto_aead_xchacha20poly1305_ietf_KEYBYTES, crypto_aead_xchacha20poly1305_ietf_NPUBBYTES
from ulid import ULID

import secrets as lar_secrets
from classify import RANK, classify_text, rank
from lar_bus import new_envelope, publish
from llm import call as llm_call
from projector import _insert_body, _proposal_actions, _upsert_card

KINDS = (
    "lease",
    "prescription",
    "warranty",
    "insurance_policy",
    "id_document",
    "contract",
    "certificate",
    "other",
)
EVENT_KINDS = ("renews", "expires", "lapses", "notice_deadline", "refill_due", "review")
STATUSES = ("proposed", "active", "retired")
LEAD_DAYS = {"lease": 90, "prescription": 7, "warranty": 30}
DEFAULT_LEAD = 30
LIFECYCLE_KIND = {
    "lease": "renews",
    "prescription": "refill_due",
    "warranty": "expires",
    "insurance_policy": "renews",
    "id_document": "expires",
    "contract": "review",
    "certificate": "expires",
    "other": "review",
}
DATE_KEYS = ("issued", "expires", "renewal_notice_by", "lapse")
EVENT_KEYS = {
    "lar.artifact.captured": frozenset({"artifact_id", "kind", "status", "data_ref"}),
    "lar.artifact.confirmed": frozenset({"artifact_id", "kind", "status", "data_ref", "proposal_id"}),
    "lar.artifact.reminder_due": frozenset({"artifact_id", "kind", "status", "data_ref"}),
    "lar.artifact.retired": frozenset({"artifact_id", "kind", "status", "data_ref"}),
}
DISABLED_SENTENCE = "Documents stay disabled until human step L-S8.4 creates the lar-docs bucket."
DISABLED_CODE = "l-s8.4"
HUMAN_STEP = "L-S8.4"
_DATE = re.compile(
    r"(?i)\b(issued|expires|expiry|expiration|renewal_notice_by|lapse)\b\s*[:\-]?\s*(\d{4}-\d{2}-\d{2})"
)
_DATE_ALIAS = {
    "issued": "issued",
    "expires": "expires",
    "expiry": "expires",
    "expiration": "expires",
    "renewal_notice_by": "renewal_notice_by",
    "lapse": "lapse",
}
_KIND_PATTERNS = (
    ("insurance_policy", re.compile(r"\binsurance\b", re.I)),
    ("prescription", re.compile(r"\bprescription\b", re.I)),
    ("warranty", re.compile(r"\bwarranty\b", re.I)),
    ("id_document", re.compile(r"\bpassport\b|\bidentity card\b", re.I)),
    ("lease", re.compile(r"\blease\b", re.I)),
    ("contract", re.compile(r"\bcontract\b", re.I)),
    ("certificate", re.compile(r"\bcertificate\b", re.I)),
)
_COLUMNS = (
    "id",
    "ns",
    "kind",
    "title",
    "physical_location",
    "scan_ref",
    "class",
    "dates",
    "status",
    "confirmed_at",
    "created_at",
    "key_id",
    "extracted",
)


class ArtifactError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class ObjectStore:
    """Ciphertext stand-in for MinIO lar-docs. The bucket is not created here."""

    def __init__(self, ready: bool = False) -> None:
        self.ready = ready
        self.objects: dict[str, bytes] = {}

    def bucket_ready(self) -> bool:
        return self.ready

    def put(self, ref: str, payload: bytes) -> None:
        if not self.ready:
            raise ArtifactError("bucket_missing", 409)
        self.objects[ref] = payload

    def get(self, ref: str) -> bytes:
        try:
            return self.objects[ref]
        except KeyError as exc:
            raise ArtifactError("object_missing", 404) from exc

    def delete(self, ref: str) -> None:
        self.objects.pop(ref, None)


class MemoryTika:
    """In-memory extractor. Tests record the decrypted bytes and do not open a socket."""

    def __init__(self) -> None:
        self.calls: list[bytes] = []

    def extract(self, payload: bytes) -> str:
        self.calls.append(bytes(payload))
        return payload.decode("utf-8", errors="replace")


class HttpTika:
    """Sends decrypted bytes to Tika in memory. Nothing is written to disk or the bus."""

    def __init__(self, url: str | None = None) -> None:
        self.url = url or os.environ.get("LAR_TIKA_URL", "http://tika:9998/tika")

    def extract(self, payload: bytes) -> str:
        request = urllib.request.Request(
            self.url,
            data=payload,
            method="PUT",
            headers={"Accept": "text/plain"},
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.read().decode("utf-8", errors="replace")
        except urllib.error.URLError as exc:
            raise ArtifactError("tika_failed", 502) from exc


def bucket_from_env() -> ObjectStore:
    return ObjectStore(ready=os.environ.get("LAR_DOCS_BUCKET") == "1")


def object_aad(ns: str) -> bytes:
    return f"{ns}:lar-docs:object".encode("utf-8")


def data_ref(artifact_id: str) -> str:
    return f"lar://artifacts/{artifact_id}"


def lead_days(kind: str) -> int:
    return LEAD_DAYS.get(kind, DEFAULT_LEAD)


def extract_kind(text: str) -> str:
    for name, pattern in _KIND_PATTERNS:
        if pattern.search(text or ""):
            return name
    return "other"


def extract_dates(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for match in _DATE.finditer(text or ""):
        found[_DATE_ALIAS[match.group(1).lower()]] = match.group(2)
    return found


def _now_default() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse_day(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)


def _stamp(value: datetime) -> str:
    return _as_utc(value).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pack(nonce: bytes, ciphertext: bytes) -> str:
    return base64.b64encode(nonce + ciphertext).decode("ascii")


def _unpack(packed: str) -> tuple[bytes, bytes]:
    raw = base64.b64decode(packed.encode("ascii"))
    size = crypto_aead_xchacha20poly1305_ietf_NPUBBYTES
    return raw[:size], raw[size:]


def _aad(ns: str, artifact_id: str, part: str) -> bytes:
    return f"{ns}:{artifact_id}:{part}".encode("utf-8")


def _assume(conn: psycopg.Connection, ns: str, clearance: str | None = None) -> None:
    if not ns:
        raise ArtifactError("namespace_required", 401)
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute("SELECT set_config('lar.ns_joint', '', true)")
    if clearance is not None:
        conn.execute("SELECT set_config('lar.clearance', %s, true)", (clearance,))


def _record_class(spans: list[dict[str, Any]]) -> str:
    winner = "sensitive"
    for span in spans:
        kind = str(span.get("class") or "")
        if kind in RANK and rank(kind) > rank(winner):
            winner = kind
    return winner


def _title_from(text: str, kind: str) -> str:
    for line in (text or "").splitlines():
        cleaned = " ".join(line.split())
        if cleaned:
            return cleaned[:80]
    return kind


def _dates_proposed(kind: str, extracted: dict[str, str], supplied: dict[str, Any] | None) -> dict[str, Any]:
    merged: dict[str, Any] = dict(extracted)
    for key, value in (supplied or {}).items():
        if key in DATE_KEYS and isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            merged[key] = value
    if merged.get("expires") and not merged.get("renewal_notice_by"):
        notice = _parse_day(str(merged["expires"])) - timedelta(days=lead_days(kind))
        merged["renewal_notice_by"] = notice.date().isoformat()
    merged["state"] = "proposed"
    return merged


def _json_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        loaded = json.loads(value)
        return loaded if isinstance(loaded, dict) else {}
    if isinstance(value, dict):
        return value
    return {}


class ArtifactStore:
    def __init__(
        self,
        conn: psycopg.Connection,
        objects: ObjectStore,
        kek: bytes,
        *,
        tika: Any | None = None,
        clock: Callable[[], datetime] | None = None,
        scheduler: Any | None = None,
    ) -> None:
        self.conn = conn
        self.objects = objects
        self.kek = kek
        self.tika = tika if tika is not None else HttpTika()
        self.clock = clock or _now_default
        self.scheduler = scheduler

    def now(self) -> datetime:
        return _as_utc(self.clock())

    def ingest(
        self,
        ns: str,
        *,
        kind: str | None = None,
        title: str | None = None,
        physical_location: str | None = None,
        ciphertext: bytes | None = None,
        nonce: bytes | None = None,
        key: bytes | None = None,
        dates: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self.objects.bucket_ready():
            return self.disabled_card(ns)
        if ciphertext is None or nonce is None or key is None:
            raise ArtifactError("object_required", 400)
        if len(key) != crypto_aead_xchacha20poly1305_ietf_KEYBYTES:
            raise ArtifactError("bad_key", 400)
        if len(nonce) != crypto_aead_xchacha20poly1305_ietf_NPUBBYTES:
            raise ArtifactError("bad_nonce", 400)
        try:
            plain = lar_secrets.open_with_key(ciphertext, nonce, key, object_aad(ns))
        except Exception as exc:
            raise ArtifactError("bad_ciphertext", 400) from exc
        text = self.tika.extract(plain)
        chosen = kind if kind in KINDS else extract_kind(text)
        if chosen not in KINDS:
            raise ArtifactError("bad_kind", 400)
        kept_title = (title or "").strip() or _title_from(text, chosen)
        location = (physical_location or "").strip() or None
        classified = classify_text(text, ns=ns, default_class="sensitive")
        record_class = _record_class(classified.spans)
        llm_call(ns, "artifact.extract", "lar-local", [], classified.spans)
        proposed = _dates_proposed(chosen, extract_dates(text), dates)
        artifact_id = str(ULID())
        key_id = str(ULID())
        moment = self.now()
        ref = data_ref(artifact_id)
        scan_ref = f"s3://lar-docs/{ns}/inbox/{artifact_id}"
        stored_object = nonce + ciphertext
        title_ct = _pack(*lar_secrets.seal_with_key(kept_title.encode("utf-8"), key, _aad(ns, artifact_id, "title")))
        location_ct = None
        if location:
            location_ct = _pack(*lar_secrets.seal_with_key(location.encode("utf-8"), key, _aad(ns, artifact_id, "location")))
        extracted_ct = _pack(*lar_secrets.seal_with_key(text.encode("utf-8"), key, _aad(ns, artifact_id, "extracted")))
        secrets = [kept_title, location or "", text, plain.decode("utf-8", errors="replace")]
        uploaded = False
        try:
            with self.conn.transaction():
                _assume(self.conn, ns, "secret")
                lar_secrets.put_shred_key(self.conn, ns, key_id, key, self.kek)
                self.conn.execute(
                    """
                    INSERT INTO lar.artifacts (
                      id, ns, kind, title, physical_location, scan_ref, class, dates,
                      status, created_at, key_id, extracted
                    ) VALUES (
                      %s, %s, %s, %s, %s, %s, %s, %s::jsonb,
                      'proposed', %s, %s, %s
                    )
                    """,
                    (
                        artifact_id,
                        ns,
                        chosen,
                        title_ct,
                        location_ct,
                        scan_ref,
                        record_class,
                        json.dumps(proposed, separators=(",", ":"), sort_keys=True),
                        moment,
                        key_id,
                        extracted_ct,
                    ),
                )
                self._emit(
                    "lar.artifact.captured",
                    ns,
                    {"artifact_id": artifact_id, "kind": chosen, "status": "proposed", "data_ref": ref},
                    record_class,
                    secrets,
                    "untrusted",
                )
                self.objects.put(scan_ref, stored_object)
                uploaded = True
        except Exception:
            if uploaded:
                self.objects.delete(scan_ref)
            raise
        return {
            "stored": True,
            "enabled": True,
            "id": artifact_id,
            "ns": ns,
            "kind": chosen,
            "status": "proposed",
            "class": record_class,
            "dates": proposed,
            "data_ref": ref,
            "scan_ref": scan_ref,
            "key_id": key_id,
            "title": kept_title,
            "physical_location": location,
            "gate": "confirm",
        }

    def get(self, ns: str, artifact_id: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns, "secret")
            row = self._by_id(artifact_id)
        if row is None:
            raise ArtifactError("NS_MISMATCH", 401)
        return self._public(row)

    def confirm(
        self,
        ns: str,
        artifact_id: str,
        *,
        iss: str,
        principal: str,
        act: Any = None,
    ) -> dict[str, Any]:
        if iss != "edge" or act is not None:
            raise ArtifactError("CONFIRM_NEEDS_EDGE", 403)
        with self.conn.transaction():
            _assume(self.conn, ns, "secret")
            owner = self.conn.execute(
                "SELECT principals FROM lar.namespaces WHERE ns = %s",
                (ns,),
            ).fetchone()
            if owner is None or principal not in list(owner[0] or []):
                raise ArtifactError("NS_OWNER", 403)
            row = self._lock(artifact_id)
            if row is None:
                raise ArtifactError("NS_MISMATCH", 401)
            if row["status"] == "active":
                return self._confirmed_view(row)
            if row["status"] != "proposed":
                raise ArtifactError("not_proposed", 409)
            opened = self._opened(row)
            dates = _json_dict(row["dates"])
            dates["state"] = "active"
            moment = self.now()
            self.conn.execute(
                """
                UPDATE lar.artifacts
                   SET status = 'active',
                       confirmed_at = %s,
                       dates = %s::jsonb
                 WHERE id = %s AND ns = %s
                """,
                (
                    moment,
                    json.dumps(dates, separators=(",", ":"), sort_keys=True),
                    artifact_id,
                    ns,
                ),
            )
            view = self._bind_reminder(row, opened, dates, principal, moment)
        return view

    def disabled_card(self, ns: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns, "secret")
            found = self.conn.execute(
                """
                SELECT card_id FROM lar.cards
                WHERE card->>'title_code' = %s
                ORDER BY updated_at
                LIMIT 1
                """,
                (DISABLED_CODE,),
            ).fetchone()
            if found:
                card_id = found[0]
            else:
                card_id = str(ULID())
                body_id = str(ULID())
                _insert_body(self.conn, ns, body_id, card_id, DISABLED_SENTENCE.encode("utf-8"), self.kek)
                _upsert_card(
                    self.conn,
                    {
                        "card_id": card_id,
                        "ns": ns,
                        "run_id": None,
                        "kind": "notice",
                        "state": "needs_you",
                        "title_code": DISABLED_CODE,
                        "body_ref": f"lar://card_bodies/{body_id}",
                        "actions": ["confirm"],
                        "motion": "attention_once",
                        "content_trust": "trusted",
                        "updated_seq": 1,
                        "updated_at": _stamp(self.now()),
                    },
                )
                envelope = new_envelope(
                    type="lar.ui.card.needs_you",
                    source="lar://lar_core/artifacts",
                    namespace=ns,
                    actor={"kind": "system", "principal": "svc:lar_core", "surface": "api"},
                    privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
                    data={"card_id": card_id, "kind": "notice", "state": "needs_you"},
                    subject=card_id,
                    idempotency_key=f"{card_id}.needs_you",
                )
                publish(envelope, conn=self.conn)
        return {
            "stored": False,
            "enabled": False,
            "human_step": HUMAN_STEP,
            "card": {
                "card_id": card_id,
                "state": "needs_you",
                "kind": "notice",
                "title_code": DISABLED_CODE,
                "human_step": HUMAN_STEP,
            },
        }

    def decrypt_saved(self, ns: str, key_id: str, artifact_id: str, packed: str, part: str) -> bytes:
        try:
            dek = lar_secrets.load_shred_key(self.conn, ns, key_id, self.kek)
        except lar_secrets.SecretError as exc:
            raise ArtifactError("shredded", 409) from exc
        nonce, ciphertext = _unpack(packed)
        aad = object_aad(ns) if part == "object" else _aad(ns, artifact_id, part)
        try:
            return lar_secrets.open_with_key(ciphertext, nonce, dek, aad)
        except Exception as exc:
            raise ArtifactError("shredded", 409) from exc

    def _bind_reminder(
        self,
        row: dict[str, Any],
        opened: dict[str, str],
        dates: dict[str, Any],
        principal: str,
        moment: datetime,
    ) -> dict[str, Any]:
        ns = row["ns"]
        artifact_id = row["id"]
        kind = row["kind"]
        ref = data_ref(artifact_id)
        location = opened.get("location") or ""
        lead = lead_days(kind)
        due = _parse_day(str(dates["expires"])) if dates.get("expires") else None
        if due is None and dates.get("renewal_notice_by"):
            due = _parse_day(str(dates["renewal_notice_by"]))
        if due is None:
            due = moment + timedelta(days=lead)
        notice = due - timedelta(days=lead) if dates.get("expires") else due
        event_kind = LIFECYCLE_KIND.get(kind, "review")
        if event_kind not in EVENT_KINDS:
            event_kind = "review"
        reminder_id = str(ULID())
        calendar_id = str(ULID())
        card_id = str(ULID())
        body_id = str(ULID())
        trigger_id = str(ULID())
        event_id = str(ULID())
        sentence = _reminder_sentence(kind, notice.date().isoformat(), location)
        reminder_args = {
            "artifact_id": artifact_id,
            "data_ref": ref,
            "card_id": card_id,
            "event_kind": event_kind,
        }
        calendar_args = {
            "artifact_id": artifact_id,
            "data_ref": ref,
            "start": notice.date().isoformat(),
            "end": notice.date().isoformat(),
            "title_code": "artifact.renewal",
            "booked": False,
        }
        self._proposal(reminder_id, ns, "artifact.renewal", reminder_args, ref, principal, moment, external=False)
        self._proposal(calendar_id, ns, "calendar.propose_slot", calendar_args, ref, principal, moment, external=False)
        spec = {
            "deadline": _stamp(due),
            "lead_time_h": lead * 24,
            "task_kind": "reminder",
            "artifact_id": artifact_id,
            "data_ref": ref,
            "importance": 0.5,
            "privacy_class": "local_only",
        }
        self.conn.execute(
            """
            INSERT INTO lar.artifact_events (
              id, artifact_id, kind, ns, due_at, lead_time_days, calendar_ref, state
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'proposed')
            """,
            (event_id, artifact_id, event_kind, ns, due, lead, calendar_id),
        )
        self.conn.execute(
            """
            INSERT INTO lar.triggers (id, ns, kind, spec, enabled)
            VALUES (%s, %s, 'deadline', %s::jsonb, true)
            """,
            (trigger_id, ns, json.dumps(spec, separators=(",", ":"), sort_keys=True)),
        )
        _insert_body(self.conn, ns, body_id, card_id, sentence.encode("utf-8"), self.kek)
        _upsert_card(
            self.conn,
            {
                "card_id": card_id,
                "ns": ns,
                "run_id": None,
                "kind": "proposal",
                "state": "needs_you",
                "title_code": "artifact.renewal",
                "body_ref": f"lar://card_bodies/{body_id}",
                "fields": {"physical_location": location},
                "actions": _proposal_actions(reminder_id),
                "proposal_id": reminder_id,
                "motion": "attention_once",
                "content_trust": "trusted",
                "updated_seq": 1,
                "updated_at": _stamp(moment),
            },
        )
        card_event = new_envelope(
            type="lar.ui.card.needs_you",
            source="lar://lar_core/artifacts",
            namespace=ns,
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
            privacy={"class": "local_only", "sensitivity": row["class"], "content_trust": "trusted"},
            data={"card_id": card_id, "kind": "proposal", "state": "needs_you"},
            subject=card_id,
            idempotency_key=f"{card_id}.needs_you",
        )
        self._reject_content(card_event, [location, opened.get("extracted") or "", opened.get("title") or "", sentence])
        publish(card_event, conn=self.conn)
        self._emit(
            "lar.artifact.confirmed",
            ns,
            {
                "artifact_id": artifact_id,
                "kind": kind,
                "status": "active",
                "data_ref": ref,
                "proposal_id": reminder_id,
            },
            row["class"],
            [location, opened.get("extracted") or "", opened.get("title") or "", sentence],
            "trusted",
        )
        trigger = {
            "id": trigger_id,
            "ns": ns,
            "kind": "deadline",
            "spec": spec,
            "enabled": True,
            "confirmed_by": None,
        }
        if self.scheduler is not None:
            self.scheduler.add_trigger(trigger)
        fresh = self._by_id(artifact_id)
        if fresh is None:
            raise ArtifactError("NS_MISMATCH", 401)
        fresh["dates"] = dates
        return self._view(fresh, reminder_id, calendar_id, trigger_id, card_id, location)

    def _confirmed_view(self, row: dict[str, Any]) -> dict[str, Any]:
        opened = self._opened(row)
        reminder_id, calendar_id, card_id = self._existing_ids(row["id"])
        trigger_id = self._existing_trigger(row["id"])
        return self._view(row, reminder_id, calendar_id, trigger_id, card_id, opened.get("location") or "")

    def _existing_ids(self, artifact_id: str) -> tuple[str, str, str]:
        rows = self.conn.execute(
            """
            SELECT id, tool, arguments
            FROM lar.proposals
            WHERE arguments->>'artifact_id' = %s
            ORDER BY created_at
            """,
            (artifact_id,),
        ).fetchall()
        reminder_id = ""
        calendar_id = ""
        card_id = ""
        for proposal_id, tool, arguments in rows:
            payload = _json_dict(arguments)
            if tool == "artifact.renewal":
                reminder_id = proposal_id
                card_id = str(payload.get("card_id") or "")
            elif tool == "calendar.propose_slot":
                calendar_id = proposal_id
        return reminder_id, calendar_id, card_id

    def _existing_trigger(self, artifact_id: str) -> str:
        row = self.conn.execute(
            """
            SELECT id FROM lar.triggers
            WHERE spec->>'artifact_id' = %s
            ORDER BY created_at
            LIMIT 1
            """,
            (artifact_id,),
        ).fetchone()
        return "" if row is None else str(row[0])

    def _view(
        self,
        row: dict[str, Any],
        reminder_id: str,
        calendar_id: str,
        trigger_id: str,
        card_id: str,
        location: str,
    ) -> dict[str, Any]:
        public = self._public(row)
        public.update(
            {
                "reminder": {"id": reminder_id, "status": "pending", "tool": "artifact.renewal"},
                "calendar": {
                    "id": calendar_id,
                    "tool": "calendar.propose_slot",
                    "status": "pending",
                    "booked": False,
                },
                "trigger": {"id": trigger_id, "confirmed_by": None},
                "card": {
                    "card_id": card_id,
                    "state": "needs_you",
                    "kind": "proposal",
                    "fields": {"physical_location": location},
                },
            }
        )
        if trigger_id:
            confirmed = self.conn.execute(
                "SELECT confirmed_by FROM lar.triggers WHERE id = %s",
                (trigger_id,),
            ).fetchone()
            public["trigger"]["confirmed_by"] = None if confirmed is None else confirmed[0]
        return public

    def _proposal(
        self,
        proposal_id: str,
        ns: str,
        tool: str,
        arguments: dict[str, Any],
        preview: str,
        principal: str,
        moment: datetime,
        *,
        external: bool,
    ) -> None:
        encoded = json.dumps(arguments, separators=(",", ":"), sort_keys=True)
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        self.conn.execute(
            """
            INSERT INTO lar.proposals (
              id, ns, tool, arguments, arguments_hash, preview, principal,
              side_effect, external, reversible, status, expires_at
            ) VALUES (
              %s, %s, %s, %s::jsonb, %s, %s, %s,
              'proposal', %s, %s, 'pending', %s
            )
            """,
            (
                proposal_id,
                ns,
                tool,
                encoded,
                digest,
                preview,
                principal,
                external,
                not external,
                moment + timedelta(days=180),
            ),
        )

    def _opened(self, row: dict[str, Any]) -> dict[str, str]:
        title = self.decrypt_saved(row["ns"], row["key_id"], row["id"], row["title"], "title").decode("utf-8")
        location = ""
        if row.get("physical_location"):
            location = self.decrypt_saved(
                row["ns"], row["key_id"], row["id"], row["physical_location"], "location"
            ).decode("utf-8")
        extracted = ""
        if row.get("extracted"):
            extracted = self.decrypt_saved(
                row["ns"], row["key_id"], row["id"], row["extracted"], "extracted"
            ).decode("utf-8")
        return {"title": title, "location": location, "extracted": extracted}

    def _public(self, row: dict[str, Any]) -> dict[str, Any]:
        opened = self._opened(row)
        dates = _json_dict(row["dates"])
        confirmed = row.get("confirmed_at")
        return {
            "id": row["id"],
            "ns": row["ns"],
            "kind": row["kind"],
            "status": row["status"],
            "class": row["class"],
            "dates": dates,
            "data_ref": data_ref(row["id"]),
            "scan_ref": row["scan_ref"],
            "key_id": row["key_id"],
            "title": opened["title"],
            "physical_location": opened["location"] or None,
            "confirmed_at": _stamp(confirmed) if isinstance(confirmed, datetime) else None,
            "gate": None if row["status"] == "active" else "confirm",
        }

    def _emit(
        self,
        event_type: str,
        ns: str,
        data: dict[str, Any],
        record_class: str,
        secrets: list[str],
        trust: str,
    ) -> None:
        if set(data) != set(EVENT_KEYS[event_type]):
            raise ArtifactError("event_data_not_content_free", 500)
        sensitivity = record_class if record_class in RANK else "sensitive"
        envelope = new_envelope(
            type=event_type,
            source="lar://lar_core/artifacts",
            namespace=ns,
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
            privacy={"class": "local_only", "sensitivity": sensitivity, "content_trust": trust},
            data=data,
            subject=str(data["artifact_id"]),
            data_ref=str(data["data_ref"]),
            idempotency_key=f"{data['artifact_id']}.{event_type.rsplit('.', 1)[-1]}",
        )
        self._reject_content(envelope, secrets)
        publish(envelope, conn=self.conn)

    def _reject_content(self, envelope: dict[str, Any], secrets: list[str]) -> None:
        blob = json.dumps(envelope, sort_keys=True)
        for secret in secrets:
            if secret and len(secret) >= 8 and secret in blob:
                raise ArtifactError("event_has_content", 500)

    def _by_id(self, artifact_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM lar.artifacts WHERE id = %s",
            (artifact_id,),
        ).fetchone()
        if row is None:
            return None
        return self._mapping(row)

    def _lock(self, artifact_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM lar.artifacts WHERE id = %s FOR UPDATE",
            (artifact_id,),
        ).fetchone()
        if row is None:
            return None
        return self._mapping(row)

    def _mapping(self, row: tuple[Any, ...]) -> dict[str, Any]:
        mapped = dict(zip(_COLUMNS, row, strict=True))
        mapped["dates"] = _json_dict(mapped["dates"])
        return mapped


def _reminder_sentence(kind: str, notice: str, location: str) -> str:
    if kind == "lease":
        base = f"Lease renewal notice due {notice}."
        if location:
            return f"{base} The lease is in the {location}."
        return base
    if kind == "prescription":
        base = f"Prescription refill due {notice}."
    elif kind == "warranty":
        base = f"Warranty expires {notice}."
    else:
        base = f"Document review due {notice}."
    if location:
        return f"{base} The paper is in the {location}."
    return base
