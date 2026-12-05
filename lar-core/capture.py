"""Fleeting-thought capture (item 62).

Why this exists: a thought noted in passing is easy to lose, and just as easy
to file or send before the owner has looked at it.

Gate: a capture never leaves the box and never becomes an active memory row,
a sent message, or a draft on its own. Remembering or sending becomes a
proposal. Promotion is the explicit owner action. Erase shreds the per-record
key, so the object and the transcript cannot be decrypted.

The lar-capture bucket is created only by the owner step L-S8.4. Until that
bucket exists, capture stays disabled and raises one needs_you card.
Live voice recording is deferred.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import psycopg
from nacl.bindings import crypto_aead_xchacha20poly1305_ietf_KEYBYTES, crypto_aead_xchacha20poly1305_ietf_NPUBBYTES
from ulid import ULID

import secrets as lar_secrets
from classify import RANK, allows_read, canonical_destination, classify_text, rank
from lar_bus import new_envelope, publish
from memory import MemoryIndex, Store as MemoryStore, cosine, hash_embed
from projector import _insert_body, _read_body, _upsert_card
from redact import Vault, get_vault
from stages import get as get_stage

KINDS = ("text", "voice", "photo")
ACTIONS = ("memory", "task", "draft")
DEST_CEILING = {"lar-local": "secret", "tailnet_surface": "sensitive"}
CLOUD_DESTINATIONS = {"cloud_llm_default", "cloud_llm_zdr", "web_push", "external_delivery"}
EVENT_KEYS = {
    "lar.capture.stored": frozenset({"capture_id", "kind", "status", "data_ref"}),
    "lar.capture.surfaced": frozenset({"capture_id", "kind", "status", "data_ref"}),
    "lar.capture.promoted": frozenset({"capture_id", "kind", "status", "data_ref", "action", "proposal_id"}),
    "lar.capture.deleted": frozenset({"capture_id", "kind", "status", "data_ref"}),
}
EXTENSIONS = {"text": "txt", "voice": "webm", "photo": "jpg"}
DISABLED_SENTENCE = "Capture stays disabled until human step L-S8.4 creates the lar-capture bucket."
DISABLED_CODE = "l-s8.4"
HUMAN_STEP = "L-S8.4"
_REMEMBER = re.compile(r"\b(?:remember|memorize|memorise)\b|\bcommit\s+to\s+memory\b", re.I)
_SEND = re.compile(r"\b(?:send|email)\b", re.I)
_PLACE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_COLUMNS = (
    "id",
    "ns",
    "kind",
    "object_ref",
    "created_at",
    "place_id",
    "class",
    "transcript",
    "status",
    "promoted_to",
    "key_id",
)


class CaptureError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class ObjectStore:
    """Ciphertext stand-in for MinIO lar-capture. The bucket is not created here."""

    def __init__(self, ready: bool = False) -> None:
        self.ready = ready
        self.objects: dict[str, bytes] = {}

    def bucket_ready(self) -> bool:
        return self.ready

    def put(self, ref: str, payload: bytes) -> None:
        if not self.ready:
            raise CaptureError("bucket_missing", 409)
        self.objects[ref] = payload

    def get(self, ref: str) -> bytes:
        try:
            return self.objects[ref]
        except KeyError as exc:
            raise CaptureError("object_missing", 404) from exc

    def delete(self, ref: str) -> None:
        self.objects.pop(ref, None)


def bucket_from_env() -> ObjectStore:
    return ObjectStore(ready=os.environ.get("LAR_CAPTURE_BUCKET") == "1")


def reader_clearance(requested: str | None, destination: str | None) -> tuple[str, str]:
    dest = canonical_destination(destination)
    ceiling = DEST_CEILING.get(dest, "personal")
    asked = requested or ceiling
    if asked not in RANK:
        raise CaptureError("bad_clearance", 400)
    if rank(asked) > rank(ceiling):
        asked = ceiling
    return asked, dest


def strip_prefix(text: str) -> str:
    body = text or ""
    if body.startswith("!c "):
        return body[3:].strip()
    if body.startswith("!c"):
        return body[2:].strip()
    return body.strip()


def data_ref(capture_id: str) -> str:
    return f"lar://captures/{capture_id}"


def _now_default() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _pack(nonce: bytes, ciphertext: bytes) -> str:
    return base64.b64encode(nonce + ciphertext).decode("ascii")


def _unpack(packed: str) -> tuple[bytes, bytes]:
    raw = base64.b64decode(packed.encode("ascii"))
    size = crypto_aead_xchacha20poly1305_ietf_NPUBBYTES
    return raw[:size], raw[size:]


def _aad(ns: str, capture_id: str, part: str) -> bytes:
    return f"{ns}:{capture_id}:{part}".encode("utf-8")


def _assume(conn: psycopg.Connection, ns: str, clearance: str | None = None) -> None:
    if not ns:
        raise CaptureError("namespace_required", 401)
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute("SELECT set_config('lar.ns_joint', '', true)")
    if clearance is not None:
        conn.execute("SELECT set_config('lar.clearance', %s, true)", (clearance,))


def _record_class(spans: list[dict[str, Any]]) -> str:
    winner = "personal"
    for span in spans:
        kind = str(span.get("class") or "")
        if kind in RANK and rank(kind) > rank(winner):
            winner = kind
    return winner


def _title(text: str) -> str:
    return " ".join(text.split()[:8])


def _env_spans(ns: str, spans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    try:
        from envprofile import stamp_spans

        return stamp_spans(ns, spans)
    except Exception:
        return spans


def _env_privacy(ns: str, privacy: dict[str, Any]) -> dict[str, Any]:
    try:
        from envprofile import stamp_privacy

        return stamp_privacy(ns, privacy)
    except Exception:
        return privacy


def render_capture(
    text: str,
    record_class: str,
    destination: str,
    capture_id: str,
    ns: str,
    *,
    vault: Vault | None = None,
) -> dict[str, Any]:
    """Run the clearance stage. Cloud routes receive a placeholder, never the thought."""
    if record_class not in RANK:
        raise CaptureError("bad_class", 400)
    dest = canonical_destination(destination)
    classified = classify_text(text, ns=ns, default_class=record_class or "personal")
    decision = get_stage("clearance")(_env_spans(ns, classified.spans), dest)
    secret = record_class == "secret" or any(span.get("class") == "secret" for span in classified.spans)
    if decision == "block" or (secret and dest != "lar-local"):
        return {"text": "", "decision": "block", "placeholders": [], "destination": dest}
    if dest in CLOUD_DESTINATIONS or dest not in {"lar-local", "tailnet_surface"}:
        store = vault or get_vault()
        token = store.placeholder(capture_id, "CAPTURE", text)
        return {"text": token, "decision": "redact", "placeholders": [token], "destination": dest}
    return {"text": text, "decision": decision, "placeholders": [], "destination": dest}


class CaptureStore:
    def __init__(
        self,
        conn: psycopg.Connection,
        objects: ObjectStore,
        kek: bytes,
        *,
        index: MemoryIndex | None = None,
        clock: Callable[[], datetime] | None = None,
        embed_fn: Callable[[str], list[float]] | None = None,
        related_threshold: float = 0.8,
        vault: Vault | None = None,
    ) -> None:
        self.conn = conn
        self.objects = objects
        self.kek = kek
        self.index = index or MemoryIndex()
        self.clock = clock or _now_default
        self.embed_fn = embed_fn or hash_embed
        self.related_threshold = related_threshold
        self.vault = vault or get_vault()

    def now(self) -> datetime:
        return _as_utc(self.clock())

    def intake(
        self,
        ns: str,
        kind: str,
        text: str,
        *,
        raw: bytes | None = None,
        transcript: str | None = None,
        transcript_enabled: bool = False,
        place_id: str | None = None,
        place_granted: bool = False,
        live: bool = False,
        principal: str = "svc:lar_core",
    ) -> dict[str, Any]:
        if live:
            return {"stored": False, "deferred": "live_voice", "enabled": self.objects.bucket_ready()}
        if not self.objects.bucket_ready():
            return self.disabled_card(ns)
        if kind not in KINDS:
            raise CaptureError("bad_kind", 400)
        body = strip_prefix(text)
        transcript_text = transcript.strip() if transcript_enabled and transcript and transcript.strip() else None
        if kind == "text" and not body:
            raise CaptureError("text_required", 400)
        if kind != "text" and not raw:
            raise CaptureError("object_required", 400)
        held = body if kind == "text" else (transcript_text or "")
        if held:
            classified = classify_text(held, ns=ns, default_class="personal")
            record_class = _record_class(classified.spans)
            get_stage("clearance")(_env_spans(ns, classified.spans), "lar-local")
        else:
            record_class = "personal"
        privacy = _env_privacy(
            ns,
            {
                "class": "local_only",
                "sensitivity": record_class if record_class in RANK else "personal",
                "content_trust": "trusted",
            },
        )
        payload = raw if kind != "text" else body.encode("utf-8")
        capture_id = str(ULID())
        key_id = str(ULID())
        moment = self.now()
        ext = EXTENSIONS[kind]
        object_ref = f"s3://lar-capture/{ns}/{moment:%Y/%m}/{capture_id}.{ext}"
        dek = os.urandom(crypto_aead_xchacha20poly1305_ietf_KEYBYTES)
        object_ct = _pack(*lar_secrets.seal_with_key(payload, dek, _aad(ns, capture_id, "object")))
        transcript_ct = None
        if transcript_text:
            transcript_ct = _pack(*lar_secrets.seal_with_key(transcript_text.encode("utf-8"), dek, _aad(ns, capture_id, "transcript")))
        kept_place = place_id if place_granted and place_id and _PLACE.fullmatch(place_id) else None
        ref = data_ref(capture_id)
        secrets = [item for item in (body, transcript_text, held) if item]
        with self.conn.transaction():
            _assume(self.conn, ns, "secret")
            lar_secrets.put_shred_key(self.conn, ns, key_id, dek, self.kek)
            self.objects.put(object_ref, object_ct.encode("ascii"))
            self.conn.execute(
                """
                INSERT INTO lar.captures (
                  id, ns, kind, object_ref, created_at, place_id, class, transcript, status, key_id
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'raw', %s)
                """,
                (capture_id, ns, kind, object_ref, moment, kept_place, record_class, transcript_ct, key_id),
            )
            proposals = []
            for tool in _effect_tools(held):
                proposals.append(self._proposal(ns, capture_id, tool, principal, moment))
            self._emit(
                "lar.capture.stored",
                ns,
                {"capture_id": capture_id, "kind": kind, "status": "raw", "data_ref": ref},
                record_class,
                secrets,
            )
        return {
            "stored": True,
            "enabled": True,
            "id": capture_id,
            "ns": ns,
            "kind": kind,
            "status": "raw",
            "class": record_class,
            "data_ref": ref,
            "object_ref": object_ref,
            "key_id": key_id,
            "proposals": proposals,
            "gate": "confirm" if proposals else None,
            "deferred": None,
            "privacy": privacy,
        }

    def read(self, ns: str, capture_id: str, clearance: str, destination: str | None) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns, clearance)
            row = self._by_id(capture_id)
        if row is None:
            raise CaptureError("not_found", 404)
        if not allows_read(clearance, row["class"]):
            raise CaptureError("CLEARANCE_DENIED", 403)
        text = self._plain_text(row)
        rendered = render_capture(text, row["class"], destination, row["id"], ns, vault=self.vault)
        if text and rendered["text"] and text in rendered["text"] and rendered["destination"] not in {"lar-local", "tailnet_surface"}:
            raise CaptureError("capture_left_box", 500)
        return {
            "id": row["id"],
            "ns": row["ns"],
            "kind": row["kind"],
            "status": row["status"],
            "class": row["class"],
            "data_ref": data_ref(row["id"]),
            "text": rendered["text"],
            "decision": rendered["decision"],
            "placeholders": rendered["placeholders"],
            "created_at": _as_utc(row["created_at"]).isoformat(),
        }

    def search(self, ns: str, query: str, clearance: str, destination: str | None) -> dict[str, Any]:
        needle = (query or "").strip()
        month = needle if re.fullmatch(r"\d{4}-\d{2}", needle) else None
        hits = []
        with self.conn.transaction():
            _assume(self.conn, ns, clearance)
            rows = self._rows()
            for row in rows:
                if not allows_read(clearance, row["class"]):
                    continue
                created = _as_utc(row["created_at"])
                text = self._plain_text(row)
                if month:
                    if created.strftime("%Y-%m") != month:
                        continue
                elif needle and needle.casefold() not in text.casefold():
                    continue
                rendered = render_capture(text, row["class"], destination, row["id"], ns, vault=self.vault)
                self._emit(
                    "lar.capture.surfaced",
                    ns,
                    {"capture_id": row["id"], "kind": row["kind"], "status": row["status"], "data_ref": data_ref(row["id"])},
                    row["class"],
                    [text],
                )
                hits.append(
                    {
                        "id": row["id"],
                        "kind": row["kind"],
                        "status": row["status"],
                        "class": row["class"],
                        "data_ref": data_ref(row["id"]),
                        "text": rendered["text"],
                        "decision": rendered["decision"],
                        "created_at": created.isoformat(),
                    }
                )
        return {"hits": hits}

    def related(self, ns: str, task: str, clearance: str, destination: str | None) -> dict[str, Any]:
        """On-the-fly similarity. The vectors are discarded with this call."""
        task_vector = self.embed_fn(task or "")
        chosen: list[tuple[float, dict[str, Any], str]] = []
        with self.conn.transaction():
            _assume(self.conn, ns, clearance)
            rows = [row for row in self._rows() if row["status"] != "deleted"]
            opened: list[tuple[dict[str, Any], str, list[float]]] = []
            for row in rows:
                if not allows_read(clearance, row["class"]):
                    continue
                text = self._plain_text(row)
                if not text:
                    continue
                opened.append((row, text, self.embed_fn(text)))
            for row, text, vector in opened:
                score = cosine(task_vector, vector)
                if score >= self.related_threshold:
                    chosen.append((score, row, text))
            chosen.sort(key=lambda item: item[0], reverse=True)
            titles: list[str] = []
            ids: list[str] = []
            dest = canonical_destination(destination)
            for _score, row, text in chosen:
                rendered = render_capture(text, row["class"], destination, row["id"], ns, vault=self.vault)
                if rendered["decision"] == "block":
                    continue
                shown = _title(text) if dest in {"lar-local", "tailnet_surface"} else rendered["text"]
                titles.append(shown)
                ids.append(row["id"])
                self._emit(
                    "lar.capture.surfaced",
                    ns,
                    {"capture_id": row["id"], "kind": row["kind"], "status": row["status"], "data_ref": data_ref(row["id"])},
                    row["class"],
                    [text, task],
                )
        count = len(ids)
        if count == 0:
            chip = None
        elif count == 1:
            chip = "you noted 1 thing"
        else:
            chip = f"you noted {count} things"
        return {"chip": chip, "titles": titles, "capture_ids": ids}

    def drafts(self, ns: str, clearance: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns, clearance)
            rows = self.conn.execute(
                """
                SELECT id FROM lar.captures
                WHERE status = 'promoted' AND promoted_to = 'draft'
                ORDER BY created_at
                """
            ).fetchall()
        return {"capture_ids": [row[0] for row in rows]}

    def promote(
        self,
        ns: str,
        capture_id: str,
        action: str,
        *,
        clearance: str,
        principal: str,
    ) -> dict[str, Any]:
        if action not in ACTIONS:
            raise CaptureError("bad_action", 400)
        tool = {"memory": "memory.commit", "task": "task.propose", "draft": "draft.use"}[action]
        with self.conn.transaction():
            _assume(self.conn, ns, clearance)
            row = self._lock(capture_id)
            if row is None:
                raise CaptureError("not_found", 404)
            if row["status"] != "raw":
                raise CaptureError("not_raw", 409)
            if not allows_read(clearance, row["class"]):
                raise CaptureError("CLEARANCE_DENIED", 403)
            text = self._plain_text(row)
            moment = self.now()
            proposal = self._proposal(ns, capture_id, tool, principal, moment)
            memory_status = None
            lineage_id = None
            if action == "memory":
                memory_status, lineage_id = self._propose_memory(ns, text, row["class"])
                if memory_status == "active":
                    raise CaptureError("active_memory_forbidden", 500)
            self.conn.execute(
                """
                UPDATE lar.captures
                SET status = 'promoted', promoted_to = %s
                WHERE id = %s AND ns = %s
                """,
                (action, capture_id, ns),
            )
            self._emit(
                "lar.capture.promoted",
                ns,
                {
                    "capture_id": capture_id,
                    "kind": row["kind"],
                    "status": "promoted",
                    "data_ref": data_ref(capture_id),
                    "action": action,
                    "proposal_id": proposal["id"],
                },
                row["class"],
                [text],
            )
        return {
            "id": capture_id,
            "status": "promoted",
            "promoted_to": action,
            "proposal": proposal,
            "memory_status": memory_status,
            "lineage_id": lineage_id,
            "gate": "confirm",
            "data_ref": data_ref(capture_id),
        }

    def erase(self, ns: str, capture_id: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns, "secret")
            row = self._lock(capture_id)
            if row is None:
                raise CaptureError("not_found", 404)
            self.conn.execute(
                """
                INSERT INTO lar.shred_tombstones (key_id, record_ref)
                VALUES (%s, %s)
                ON CONFLICT DO NOTHING
                """,
                (row["key_id"], capture_id),
            )
            lar_secrets.shred_key(self.conn, ns, row["key_id"])
            self.objects.delete(row["object_ref"])
            self.conn.execute("DELETE FROM lar.captures WHERE id = %s AND ns = %s", (capture_id, ns))
            self._emit(
                "lar.capture.deleted",
                ns,
                {
                    "capture_id": capture_id,
                    "kind": row["kind"],
                    "status": "deleted",
                    "data_ref": data_ref(capture_id),
                },
                row["class"],
                [],
            )
        return {"erased": True, "id": capture_id, "key_id": row["key_id"]}

    def decrypt_saved(self, ns: str, key_id: str, capture_id: str, packed: str, part: str) -> bytes:
        try:
            dek = lar_secrets.load_shred_key(self.conn, ns, key_id, self.kek)
        except lar_secrets.SecretError as exc:
            raise CaptureError("shredded", 409) from exc
        nonce, ciphertext = _unpack(packed if isinstance(packed, str) else packed.decode("ascii"))
        try:
            return lar_secrets.open_with_key(ciphertext, nonce, dek, _aad(ns, capture_id, part))
        except Exception as exc:
            raise CaptureError("shredded", 409) from exc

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
                moment = self.now()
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
                        "updated_at": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    },
                )
                envelope = new_envelope(
                    type="lar.ui.card.needs_you",
                    source="lar://lar_core/capture",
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

    def _propose_memory(self, ns: str, text: str, record_class: str) -> tuple[str, str]:
        ready = self.conn.execute("SELECT to_regclass('lar.memory_records')").fetchone()
        if not ready or ready[0] is None:
            return "proposed", ""
        privacy = "local_only" if record_class == "secret" else "tailnet" if record_class == "sensitive" else "local_only"
        store = MemoryStore(self.conn, self.index, self.kek, clock=self.clock, embed_fn=self.embed_fn)
        view = store.propose(
            ns,
            {
                "statement": text,
                "kind": "fact",
                "authority": "inferred",
                "content_trust": "untrusted",
                "privacy_class": privacy,
                "sensitivity": record_class if record_class in RANK else "personal",
                "source": {"type": "owner"},
            },
        )
        return str(view["status"]), str(view["lineage_id"])

    def _proposal(self, ns: str, capture_id: str, tool: str, principal: str, moment: datetime) -> dict[str, Any]:
        ready = self.conn.execute("SELECT to_regclass('lar.proposals')").fetchone()
        if not ready or ready[0] is None:
            raise CaptureError("proposals_unavailable", 503)
        proposal_id = str(ULID())
        arguments = {"capture_id": capture_id, "data_ref": data_ref(capture_id), "action": tool}
        encoded = json.dumps(arguments, separators=(",", ":"), sort_keys=True)
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        external = tool == "message.send"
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
                data_ref(capture_id),
                principal,
                external,
                not external,
                moment + timedelta(days=7),
            ),
        )
        return {"id": proposal_id, "tool": tool, "status": "pending", "data_ref": data_ref(capture_id)}

    def _plain_text(self, row: dict[str, Any]) -> str:
        if row["kind"] == "text":
            packed = self.objects.get(row["object_ref"]).decode("ascii")
            return self.decrypt_saved(row["ns"], row["key_id"], row["id"], packed, "object").decode("utf-8")
        if row.get("transcript"):
            opened = self.decrypt_saved(row["ns"], row["key_id"], row["id"], row["transcript"], "transcript")
            return opened.decode("utf-8")
        return ""

    def _emit(
        self,
        event_type: str,
        ns: str,
        data: dict[str, Any],
        record_class: str,
        secrets: list[str],
    ) -> None:
        if set(data) != set(EVENT_KEYS[event_type]):
            raise CaptureError("event_data_not_content_free", 500)
        envelope = new_envelope(
            type=event_type,
            source="lar://lar_core/capture",
            namespace=ns,
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
            privacy=_env_privacy(
                ns,
                {
                    "class": "local_only",
                    "sensitivity": record_class if record_class in RANK else "personal",
                    "content_trust": "trusted",
                },
            ),
            data=data,
            subject=str(data["capture_id"]),
            data_ref=str(data["data_ref"]),
            idempotency_key=f"{data['capture_id']}.{event_type.rsplit('.', 1)[-1]}",
        )
        blob = json.dumps(envelope, sort_keys=True)
        for secret in secrets:
            if secret and len(secret) >= 8 and secret in blob:
                raise CaptureError("event_has_content", 500)
        publish(envelope, conn=self.conn)

    def _rows(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM lar.captures ORDER BY created_at, id"
        ).fetchall()
        return [self._mapping(row) for row in rows]

    def _by_id(self, capture_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM lar.captures WHERE id = %s",
            (capture_id,),
        ).fetchone()
        if row is None:
            return None
        return self._mapping(row)

    def _lock(self, capture_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM lar.captures WHERE id = %s FOR UPDATE",
            (capture_id,),
        ).fetchone()
        if row is None:
            return None
        return self._mapping(row)

    def _mapping(self, row: tuple[Any, ...]) -> dict[str, Any]:
        return dict(zip(_COLUMNS, row, strict=True))


def _effect_tools(text: str) -> list[str]:
    tools = []
    if _REMEMBER.search(text or ""):
        tools.append("memory.commit")
    if _SEND.search(text or ""):
        tools.append("message.send")
    return tools


def read_disabled_body(conn: psycopg.Connection, ns: str, body_id: str, kek: bytes) -> bytes | None:
    return _read_body(conn, ns, body_id, kek)
