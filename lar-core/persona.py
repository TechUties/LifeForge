"""Character, voice, and per-relationship personas (items 12, 13, 17, 18, 19).

Lessons are taken from the owner's edit and stay proposed until an edge
token confirms them. Identity links, the voice profile, and relationship
edges commit only in that same confirmed transaction. Inferred rows stay
proposed. A change to an edge or a lesson writes version n+1.

Outward greetings and sign-offs come from a confirmed edge or from a
confirmed voice profile built out of messages the owner sent. Nothing else
is filled in. character.yaml is read and never written.
Voice and character text stay out of lar.events.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import psycopg
import yaml
from ulid import ULID

from classify import RANK as CLASS_RANK
from lar_bus import new_envelope, publish
from llm import call as llm_call
from memory import PRIVACY_RANK, Store, privacy_allows

TRAITS = ("directness", "warmth", "formality", "humor", "verbosity", "hedging")
SURFACE = ("greeting", "signoff", "address", "language")
RELATIONS = (
    "colleague",
    "manager",
    "report",
    "client",
    "vendor",
    "friend",
    "family",
    "official",
    "other",
)
PURPOSE_DELTA = {
    "apologize": {"warmth": 0.15, "directness": -0.1},
    "negotiate": {"directness": 0.1},
}
REGISTER_KEYS = set(TRAITS) | set(SURFACE) | {"emoji_rate", "taboo_topics", "typical_reply_hours"}
LANGUAGES = {"de", "en"}
CLEARANCE_MAX = {"local_only": "secret", "tailnet": "sensitive", "cloud_ok": "personal"}
CONSISTENT = 3
OPT_IN_REF = "voice:opt-in"
PROFILE_REF = "voice:profile"
_ID = re.compile(r"^[A-Za-z0-9_.:@+/-]{1,128}$")
_EDIT = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
_TOKEN = re.compile(r"[A-Za-z0-9']{2,}")
_WORD = re.compile(r"[A-Za-zÄÖÜäöüéèà]{4,}")
_GERMAN = re.compile(r"\b(Sie|Ihnen|Herr|Frau|Guten|Grüsse|Grüße|und|nicht)\b")
_FORMAL = re.compile(r"\b(Sie|Ihnen|Herr|Frau|Guten Tag)\b")
_ENGLISH = re.compile(r"\b(the|and|is|you|hello|thanks)\b", re.I)

LESSON_TOOL = "persona.lesson_promote"
LINK_TOOL = "persona.identity_link"
OPT_IN_TOOL = "persona.voice_opt_in"
VOICE_TOOL = "persona.voice_commit"
EDGE_TOOL = "persona.edge_commit"


class PersonaError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def character_file() -> Path:
    env = os.environ.get("LAR_CHARACTER_FILE")
    if env:
        return Path(env)
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "personal-assistant/lar/character.yaml"
        if candidate.is_file():
            return candidate
    return Path("personal-assistant/lar/character.yaml")


def load_character(path: Path | None = None) -> dict[str, Any]:
    file = path or character_file()
    raw = yaml.safe_load(file.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("base"), dict):
        raise PersonaError("bad_character", 500)
    traits = raw["base"].get("traits") or {}
    if not isinstance(traits, dict) or any(key not in traits for key in TRAITS):
        raise PersonaError("bad_character", 500)
    parsed = {key: clamp01(traits[key]) for key in TRAITS}
    calibration = raw.get("calibration_override") or {}
    if not isinstance(calibration, dict):
        raise PersonaError("bad_character", 500)
    override = {key: clamp01(calibration[key]) for key in TRAITS if key in calibration}
    invariants = [str(item) for item in (raw["base"].get("invariants") or [])]
    return {
        "name": str(raw["base"].get("name") or "Lar"),
        "traits": parsed,
        "invariants": invariants,
        "calibration": override,
        "path": str(file),
    }


def write_character(*_args: Any, **_kwargs: Any) -> None:
    """character.yaml is owner-edited. Lar does not write it."""
    raise PersonaError("character_owner_edited", 403)


def compose_register(
    base: dict[str, float],
    calibration: dict[str, float],
    edge_register: dict[str, Any] | None,
    evidence_count: int,
    purpose: str,
) -> tuple[dict[str, float], float]:
    """base ⊕ calibration + w_edge·(edge − base) + purpose delta, clamped."""
    w_edge = 0.0
    if edge_register is not None:
        w_edge = min(1.0, max(0, evidence_count) / 10)
    merged = dict(base)
    for key, value in calibration.items():
        if key in TRAITS:
            merged[key] = clamp01(value)
    delta = PURPOSE_DELTA.get(purpose, {})
    out: dict[str, float] = {}
    for key in TRAITS:
        base_value = float(base[key])
        value = float(merged[key])
        if edge_register is not None and key in edge_register:
            value = value + w_edge * (float(edge_register[key]) - base_value)
        if key in delta:
            value = value + float(delta[key])
        out[key] = clamp01(value)
    return out, w_edge


def readable(record_privacy: str, sensitivity: str, route_privacy: str) -> bool:
    """A lower clearance cannot read a higher class, and local_only stays local."""
    if route_privacy not in CLEARANCE_MAX or sensitivity not in CLASS_RANK:
        return False
    if record_privacy not in PRIVACY_RANK:
        return False
    if not privacy_allows(record_privacy, route_privacy):
        return False
    return CLASS_RANK[sensitivity] <= CLASS_RANK[CLEARANCE_MAX[route_privacy]]


def lesson_grounded(statement: str, diff_ops: list[dict[str, Any]]) -> bool:
    """A lesson has to quote the owner's edit. Ungrounded wording is refused."""
    folded = " ".join(statement.casefold().split())
    if not folded:
        return False
    tokens: set[str] = set()
    for op in diff_ops:
        if not isinstance(op, dict):
            continue
        for side in ("from", "to"):
            text = str(op.get(side) or "")
            if text.strip():
                tokens.add(" ".join(text.casefold().split()))
            tokens.update(token.casefold() for token in _TOKEN.findall(text))
    return any(token and token in folded for token in tokens)


def surface_from(
    register: dict[str, float],
    w_edge: float,
    edge: dict[str, Any] | None,
    voice: dict[str, Any] | None,
) -> dict[str, str]:
    """Surface strings are copied from a confirmed edge or voice bucket. Never filled in."""
    found: dict[str, str] = {}
    if edge is not None and w_edge >= 0.5:
        for key in SURFACE:
            value = edge.get(key)
            if isinstance(value, str) and value.strip():
                found[key] = value.strip()
        return found
    if not voice:
        return found
    bucket = "formal" if register.get("formality", 0) >= 0.5 else "casual"
    greetings = (voice.get("greetings") or {}).get(bucket) or []
    signoffs = (voice.get("signoffs") or {}).get(bucket) or []
    if greetings and isinstance(greetings[0], str) and greetings[0].strip():
        found["greeting"] = greetings[0].strip()
    if signoffs and isinstance(signoffs[0], str) and signoffs[0].strip():
        found["signoff"] = signoffs[0].strip()
    mix = voice.get("language_mix") or {}
    if isinstance(mix, dict) and mix:
        language = max(mix, key=lambda name: float(mix[name]))
        if language in LANGUAGES and float(mix[language]) > 0:
            found["language"] = language
    return found


def extract_voice(messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Build a profile from outbound text only. Phrases that were not sent are omitted."""
    sent = []
    for message in messages:
        if not isinstance(message, dict):
            raise PersonaError("bad_voice")
        if message.get("direction") != "out":
            continue
        text = str(message.get("text") or "")
        if text.strip():
            sent.append(text)
    if not sent:
        raise PersonaError("voice_needs_sent")
    greetings: dict[str, list[str]] = {"formal": [], "casual": []}
    signoffs: dict[str, list[str]] = {"formal": [], "casual": []}
    lengths: list[int] = []
    de = 0
    en = 0
    emoji = 0
    chars = 0
    words: list[str] = []
    for text in sent:
        chars += len(text)
        emoji += sum(1 for ch in text if ord(ch) > 0x2600)
        if _GERMAN.search(text):
            de += 1
        if _ENGLISH.search(text):
            en += 1
        formal = _FORMAL.search(text) is not None
        bucket = "formal" if formal else "casual"
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if len(lines) >= 2:
            first, last = lines[0], lines[-1]
            if len(first) <= 80 and first in text and first not in greetings[bucket]:
                greetings[bucket].append(first)
            if last != first and len(last) <= 80 and last in text and last not in signoffs[bucket]:
                signoffs[bucket].append(last)
        for sentence in re.split(r"[.!?]+", text):
            count = len(sentence.split())
            if count:
                lengths.append(count)
        words.extend(match.group(0).casefold() for match in _WORD.finditer(text))
    lengths.sort()
    p50 = lengths[len(lengths) // 2] if lengths else 0
    mix: dict[str, float] = {}
    total = de + en
    if total:
        if de:
            mix["de"] = de / total
        if en:
            mix["en"] = en / total
    prefer = sorted({word for word in words if word in " ".join(sent).casefold()})
    return {
        "language_mix": mix,
        "sentence_len_p50": p50,
        "greetings": {key: value for key, value in greetings.items() if value},
        "signoffs": {key: value for key, value in signoffs.items() if value},
        "lexicon_prefer": prefer[:12],
        "lexicon_avoid": [],
        "emoji_rate": (emoji / chars) if chars else 0.0,
        "built_from_messages": len(sent),
    }


def thread_for(ns: str, principal_id: str) -> str:
    digest = hashlib.sha256(f"{ns}\n{principal_id}".encode("utf-8")).hexdigest()[:32]
    return f"thread:{digest}"


def _assume(conn: psycopg.Connection, ns: str) -> None:
    if not ns:
        raise PersonaError("namespace_required", 401)
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute("SELECT set_config('lar.ns_joint', '', true)")


def _confirm_flags(conn: psycopg.Connection) -> None:
    conn.execute("SELECT set_config('lar.identity_confirm', 'confirmed', true)")
    conn.execute("SELECT set_config('lar.edge_confirm', 'confirmed', true)")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _lesson_hash(statement: str, recipient: str) -> str:
    norm = " ".join(statement.casefold().split())
    return hashlib.sha256(f"{norm}|{recipient}".encode("utf-8")).hexdigest()[:32]


class Persona:
    def __init__(
        self,
        conn: psycopg.Connection,
        memory: Store,
        *,
        clock: Callable[[], datetime] | None = None,
        llm: Callable[..., dict[str, Any]] | None = None,
        character_path: Path | None = None,
    ) -> None:
        self.conn = conn
        self.memory = memory
        self.clock = clock or _now
        self.llm = llm or llm_call
        self.character_path = character_path

    def now(self) -> datetime:
        return _as_utc(self.clock())

    def learn_edit(self, ns: str, edit: dict[str, Any]) -> dict[str, Any]:
        diff_ops = self._validated_edit(edit)
        self._require_local(ns, diff_ops, str(edit.get("recipient") or ""))
        supplied = edit.get("lessons")
        if supplied is None:
            lessons = [self._derived_lesson(diff_ops)]
        else:
            if not isinstance(supplied, list) or not supplied:
                raise PersonaError("bad_lesson")
            lessons = []
            for item in supplied:
                if not isinstance(item, dict):
                    raise PersonaError("bad_lesson")
                statement = str(item.get("statement") or "").strip()
                kind = str(item.get("kind") or "voice")
                if kind not in {"voice", "preference"}:
                    raise PersonaError("bad_lesson")
                if not lesson_grounded(statement, diff_ops):
                    raise PersonaError("persona_invented", 422)
                confidence = float(item.get("confidence") if item.get("confidence") is not None else 0.6)
                lessons.append({"kind": kind, "statement": statement, "confidence": confidence})
        recipient = str(edit.get("recipient") or "")
        stored = None
        for lesson in lessons:
            stored = self._store_lesson(ns, lesson, recipient, str(edit["edit_id"]), str(edit.get("purpose") or "update"))
        if stored is None:
            raise PersonaError("bad_lesson")
        return stored

    def link_identity(self, ns: str, fields: dict[str, Any]) -> dict[str, Any]:
        link = _link_payload(fields)
        proposal_id = self._proposal(ns, LINK_TOOL, link)
        return {
            "proposal": True,
            "gate": "confirm",
            "proposal_id": proposal_id,
            "principal_id": link["principal_id"],
            "status": "proposed",
            "committed": False,
        }

    def opt_in_voice(self, ns: str) -> dict[str, Any]:
        proposal_id = self._proposal(ns, OPT_IN_TOOL, {"voice_opt_in": True})
        return {"proposal": True, "gate": "confirm", "proposal_id": proposal_id, "status": "proposed", "committed": False}

    def ingest_sent(self, ns: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
        if not self._opted_in(ns):
            raise PersonaError("voice_opt_in_required", 403)
        profile = extract_voice(messages)
        corpus = "\n".join(str(item.get("text") or "") for item in messages if isinstance(item, dict))
        for word in profile["lexicon_prefer"]:
            if word not in corpus.casefold():
                raise PersonaError("persona_invented", 422)
        for bucket in ("formal", "casual"):
            for phrase in (profile["greetings"].get(bucket) or []) + (profile["signoffs"].get(bucket) or []):
                if phrase not in corpus:
                    raise PersonaError("persona_invented", 422)
        existing = self.memory.list_records(ns, kind="voice", subject_ref=PROFILE_REF)
        lineage = existing[-1]["lineage_id"] if existing else None
        view = self.memory.propose(
            ns,
            {
                "lineage_id": lineage,
                "statement": "Voice profile from sent messages",
                "kind": "voice",
                "authority": "inferred",
                "privacy_class": "local_only",
                "sensitivity": "personal",
                "subject_refs": [PROFILE_REF],
                "structured": profile,
                "source": {"type": "sent_mail"},
                "confidence": 0.6,
                "content_trust": "trusted",
            },
        )
        proposal_id = self._proposal(
            ns,
            VOICE_TOOL,
            {"lineage_id": view["lineage_id"], "record_id": view["id"]},
        )
        return {
            "proposal": True,
            "gate": "confirm",
            "proposal_id": proposal_id,
            "lineage_id": view["lineage_id"],
            "version": view["version"],
            "status": view["status"],
            "committed": False,
            "built_from_messages": profile["built_from_messages"],
        }

    def propose_edge(self, ns: str, fields: dict[str, Any]) -> dict[str, Any]:
        cleaned = _clean_edge(fields)
        authority = str(fields.get("authority") or "inferred")
        if authority not in {"owner_stated", "owner_confirmed", "inferred"}:
            raise PersonaError("bad_authority")
        if authority != "owner_stated":
            corpus = str(fields.get("sent_text") or "")
            for key in ("greeting", "signoff", "address"):
                value = cleaned["register"].get(key)
                if isinstance(value, str) and value not in corpus:
                    raise PersonaError("persona_invented", 422)
        with self.conn.transaction():
            _assume(self.conn, ns)
            lineage = str(fields.get("lineage_id") or "") or None
            rows = self._lock_edge(lineage) if lineage else []
            if lineage and not rows:
                raise PersonaError("not_found", 404)
            version = 1 if not rows else int(rows[-1]["version"]) + 1
            lineage_id = lineage or str(ULID())
            edge_id = str(ULID())
            supersedes = rows[-1]["id"] if rows else None
            self.conn.execute(
                """
                INSERT INTO lar.relationship_edges (
                  id, ns, version, lineage_id, from_principal, to_principal, relation,
                  strength, register, evidence, evidence_count, status, valid_from, supersedes
                ) VALUES (
                  %s, %s, %s, %s, %s, %s, %s,
                  %s, %s::jsonb, %s::jsonb, %s, 'proposed', %s, %s
                )
                """,
                (
                    edge_id,
                    ns,
                    version,
                    lineage_id,
                    cleaned["from_principal"],
                    cleaned["to_principal"],
                    cleaned["relation"],
                    cleaned["strength"],
                    json.dumps(cleaned["register"], sort_keys=True),
                    json.dumps(cleaned["evidence"]),
                    cleaned["evidence_count"],
                    self.now(),
                    supersedes,
                ),
            )
        proposal_id = self._proposal(ns, EDGE_TOOL, {"lineage_id": lineage_id, "edge_id": edge_id})
        return {
            "proposal": True,
            "gate": "confirm",
            "proposal_id": proposal_id,
            "lineage_id": lineage_id,
            "edge_id": edge_id,
            "version": version,
            "status": "proposed",
            "committed": False,
        }

    def confirm(self, ns: str, proposal_id: str, *, accept: bool) -> dict[str, Any]:
        if not _ID.fullmatch(proposal_id):
            raise PersonaError("bad_proposal")
        with self.conn.transaction():
            _assume(self.conn, ns)
            _confirm_flags(self.conn)
            row = self.conn.execute(
                """
                SELECT id, tool, arguments, status
                FROM lar.proposals
                WHERE id = %s AND ns = %s
                FOR UPDATE
                """,
                (proposal_id, ns),
            ).fetchone()
            if row is None:
                raise PersonaError("not_found", 404)
            tool, arguments, status = row[1], _obj(row[2]), row[3]
            if status != "pending":
                raise PersonaError("proposal_closed", 409)
            if not accept:
                self._reject(ns, tool, arguments)
                self._settle(proposal_id, "rejected")
                return {"proposal": False, "gate": "confirm", "status": "rejected", "committed": False, "proposal_id": proposal_id}
            result = self._apply(ns, tool, arguments)
            self._settle(proposal_id, "confirmed")
        result["proposal_id"] = proposal_id
        result["committed"] = True
        result["proposal"] = False
        return result

    def revert_lesson(self, ns: str, lineage_id: str) -> dict[str, Any]:
        if not _ID.fullmatch(lineage_id):
            raise PersonaError("bad_lineage")
        view = self.memory.retract(ns, lineage_id)
        view["committed"] = False
        view["gate"] = "confirm"
        return view

    def compose(self, ns: str, recipient: str, purpose: str, route_privacy: str = "local_only") -> dict[str, Any]:
        if route_privacy not in CLEARANCE_MAX:
            raise PersonaError("bad_privacy")
        if recipient and not _ID.fullmatch(recipient):
            raise PersonaError("bad_recipient")
        character = load_character(self.character_path)
        calibration = dict(character["calibration"])
        for row in self.memory.list_records(ns, kind="preference", status="active"):
            extra = (row.get("structured") or {}).get("calibration")
            if isinstance(extra, dict):
                for key, value in extra.items():
                    if key in TRAITS:
                        calibration[key] = clamp01(value)
        edge_row = self._active_edge(ns, recipient) if recipient else None
        edge_register = edge_row["register"] if edge_row else None
        evidence = int(edge_row["evidence_count"]) if edge_row else 0
        register, w_edge = compose_register(
            character["traits"],
            calibration,
            edge_register,
            evidence,
            purpose,
        )
        local = readable("local_only", "personal", route_privacy)
        voice = self._active_voice(ns) if local else None
        surfaces = surface_from(register, w_edge, edge_register if local else None, voice if local else None)
        body: dict[str, Any] = {
            "register": register,
            "w_edge": w_edge,
            "purpose": purpose if purpose in PURPOSE_DELTA or not purpose else purpose,
            "proposal": False,
            "committed": False,
        }
        if local:
            body["name"] = character["name"]
            body["invariants"] = list(character["invariants"])
            body.update(surfaces)
        return body

    def relationship(self, ns: str, to_principal: str, route_privacy: str = "local_only") -> dict[str, Any]:
        if not _ID.fullmatch(to_principal):
            raise PersonaError("bad_recipient")
        if route_privacy not in CLEARANCE_MAX:
            raise PersonaError("bad_privacy")
        with self.conn.transaction():
            _assume(self.conn, ns)
            rows = self.conn.execute(
                """
                SELECT id, lineage_id, version, relation, strength, register, evidence_count, status
                FROM lar.relationship_edges
                WHERE ns = %s AND to_principal = %s AND status IN ('proposed', 'active')
                ORDER BY version
                """,
                (ns, to_principal),
            ).fetchall()
        if not rows:
            raise PersonaError("not_found", 404)
        latest = rows[-1]
        show = readable("local_only", "personal", route_privacy)
        view = {
            "edge_id": latest[0],
            "lineage_id": latest[1],
            "version": int(latest[2]),
            "relation": latest[3],
            "strength": float(latest[4]),
            "evidence_count": int(latest[6]),
            "status": latest[7],
            "proposal": latest[7] == "proposed",
            "gate": "confirm" if latest[7] == "proposed" else None,
        }
        if show:
            view["register"] = _obj(latest[5])
        return view

    def voice(self, ns: str, route_privacy: str = "local_only") -> dict[str, Any]:
        if route_privacy not in CLEARANCE_MAX:
            raise PersonaError("bad_privacy")
        if not readable("local_only", "personal", route_privacy):
            raise PersonaError("voice_withheld", 403)
        profile = self._active_voice(ns)
        if profile is None:
            raise PersonaError("not_found", 404)
        return {"status": "active", "privacy_class": "local_only", "profile": profile, "proposal": False}

    def resolve(self, ns: str, kind: str, value: str) -> dict[str, Any]:
        column = {
            "tailnet_login": "tailnet_login",
            "pocket_id_sub": "pocket_id_sub",
            "owui_user_id": "owui_user_id",
            "ntfy_topic": "ntfy_topic",
            "email": "emails",
            "phone": "phones",
        }.get(kind)
        if column is None or not value or len(value) > 200:
            raise PersonaError("bad_identity")
        with self.conn.transaction():
            _assume(self.conn, ns)
            if column in {"emails", "phones"}:
                row = self.conn.execute(
                    f"SELECT principal_id FROM lar.identities WHERE %s = ANY({column})",
                    (value,),
                ).fetchone()
            else:
                if not _ID.fullmatch(value):
                    raise PersonaError("bad_identity")
                row = self.conn.execute(
                    f"SELECT principal_id FROM lar.identities WHERE {column} = %s",
                    (value,),
                ).fetchone()
        if row is None:
            return {"principal_id": None, "thread_id": None, "proposal": False}
        principal = str(row[0])
        return {"principal_id": principal, "thread_id": thread_for(ns, principal), "proposal": False}

    def _validated_edit(self, edit: dict[str, Any]) -> list[dict[str, Any]]:
        edit_id = str(edit.get("edit_id") or "")
        if not _EDIT.fullmatch(edit_id):
            raise PersonaError("bad_edit")
        artifact = edit.get("artifact") or {}
        if not isinstance(artifact, dict) or artifact.get("kind") not in {"draft", "proposal", "card"}:
            raise PersonaError("bad_edit")
        diff_ops = edit.get("diff_ops")
        if not isinstance(diff_ops, list) or not diff_ops:
            raise PersonaError("bad_edit")
        for op in diff_ops:
            if not isinstance(op, dict) or op.get("op") != "replace":
                raise PersonaError("bad_edit")
        return diff_ops

    def _derived_lesson(self, diff_ops: list[dict[str, Any]]) -> dict[str, Any]:
        first = diff_ops[0]
        statement = f"Use \"{first.get('to')}\" instead of \"{first.get('from')}\""
        if not lesson_grounded(statement, diff_ops):
            raise PersonaError("persona_invented", 422)
        return {"kind": "voice", "statement": statement, "confidence": 0.6}

    def _require_local(self, ns: str, diff_ops: list[dict[str, Any]], recipient: str) -> None:
        result = self.llm(
            ns,
            "s4.lesson",
            "lar-local",
            [{"role": "user", "content": json.dumps({"diff_ops": diff_ops, "recipient": recipient}, ensure_ascii=True)}],
            [{"class": "personal"}],
        )
        if result.get("route") != "lar-local" or result.get("clearance_decision") not in {None, "local_only"}:
            raise PersonaError("lesson_route_forbidden", 403)
        text = result.get("text")
        if isinstance(text, str) and text.strip() and not lesson_grounded(text, diff_ops):
            raise PersonaError("persona_invented", 422)

    def _store_lesson(
        self,
        ns: str,
        lesson: dict[str, Any],
        recipient: str,
        edit_id: str,
        purpose: str,
    ) -> dict[str, Any]:
        digest = _lesson_hash(lesson["statement"], recipient)
        ref = f"lesson:{digest}"
        prior = self.memory.list_records(ns, subject_ref=ref)
        if any(edit_id in (row.get("subject_refs") or []) or f"edit:{edit_id}" in (row.get("subject_refs") or []) for row in prior):
            raise PersonaError("duplicate_edit", 409)
        lineage = prior[-1]["lineage_id"] if prior else None
        refs = [ref, f"edit:{edit_id}"]
        if recipient in {"owner"} or recipient.startswith("person:"):
            refs.append(recipient)
        view = self.memory.propose(
            ns,
            {
                "lineage_id": lineage,
                "statement": lesson["statement"],
                "kind": lesson["kind"],
                "authority": "inferred",
                "privacy_class": "local_only",
                "sensitivity": "personal",
                "subject_refs": refs,
                "structured": {"purpose": purpose},
                "source": {"type": "edit"},
                "confidence": lesson["confidence"],
                "content_trust": "trusted",
            },
        )
        count = len(prior) + 1
        proposal_id = None
        if count >= CONSISTENT:
            proposal_id = self._pending(ns, LESSON_TOOL, view["lineage_id"])
            if proposal_id is None:
                proposal_id = self._proposal(
                    ns,
                    LESSON_TOOL,
                    {"lineage_id": view["lineage_id"], "record_id": view["id"]},
                )
        self._emit_empty(ns, "lar.memory.edit.learned", view["id"])
        return {
            "proposal": True,
            "gate": "confirm",
            "status": view["status"],
            "lineage_id": view["lineage_id"],
            "version": view["version"],
            "record_id": view["id"],
            "consistent": count,
            "promotion_proposal_id": proposal_id,
            "committed": False,
            "statement": view["statement"],
        }

    def _opted_in(self, ns: str) -> bool:
        rows = self.memory.list_records(ns, kind="preference", status="active", subject_ref=OPT_IN_REF)
        return any((row.get("structured") or {}).get("voice_opt_in") is True for row in rows)

    def _active_voice(self, ns: str) -> dict[str, Any] | None:
        rows = self.memory.list_records(ns, kind="voice", status="active", subject_ref=PROFILE_REF)
        if not rows:
            return None
        structured = rows[-1].get("structured") or {}
        return structured if isinstance(structured, dict) else None

    def _active_edge(self, ns: str, to_principal: str) -> dict[str, Any] | None:
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self.conn.execute(
                """
                SELECT lineage_id, version, register, evidence_count, status
                FROM lar.relationship_edges
                WHERE ns = %s AND to_principal = %s AND status = 'active'
                ORDER BY evidence_count DESC, version DESC
                LIMIT 1
                """,
                (ns, to_principal),
            ).fetchone()
        if row is None:
            return None
        return {
            "lineage_id": row[0],
            "version": int(row[1]),
            "register": _obj(row[2]),
            "evidence_count": int(row[3]),
            "status": row[4],
        }

    def _apply(self, ns: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if tool == LINK_TOOL:
            return self._apply_link(ns, arguments)
        if tool == OPT_IN_TOOL:
            view = self.memory.commit(
                ns,
                {
                    "statement": "Voice profile is opted in",
                    "kind": "preference",
                    "authority": "owner_confirmed",
                    "privacy_class": "local_only",
                    "sensitivity": "personal",
                    "subject_refs": [OPT_IN_REF],
                    "structured": {"voice_opt_in": True},
                    "source": {"type": "owner"},
                    "content_trust": "trusted",
                },
            )
            return {"status": view["status"], "version": view["version"], "lineage_id": view["lineage_id"], "gate": "confirm"}
        if tool in {LESSON_TOOL, VOICE_TOOL}:
            return self._apply_memory(ns, arguments)
        if tool == EDGE_TOOL:
            return self._apply_edge(ns, arguments)
        raise PersonaError("bad_proposal")

    def _apply_memory(self, ns: str, arguments: dict[str, Any]) -> dict[str, Any]:
        lineage = str(arguments.get("lineage_id") or "")
        record_id = str(arguments.get("record_id") or "")
        rows = self.memory.history(ns, lineage)
        chosen = next((row for row in rows if row["id"] == record_id), None)
        if chosen is None:
            raise PersonaError("not_found", 404)
        if chosen["status"] == "active":
            return {"status": "active", "version": chosen["version"], "lineage_id": lineage, "gate": "confirm"}
        view = self.memory.supersede(
            ns,
            lineage,
            chosen["statement"],
            "corrected",
            "owner_confirmed",
            kind=chosen["kind"],
            fields={
                "privacy_class": "local_only",
                "sensitivity": chosen["sensitivity"],
                "subject_refs": chosen["subject_refs"],
                "structured": chosen["structured"],
                "source": {"type": "owner"},
                "confidence": chosen["confidence"],
            },
        )
        return {
            "status": view["status"],
            "version": view["version"],
            "lineage_id": view["lineage_id"],
            "gate": "confirm",
            "proposal": view["status"] == "proposed",
        }

    def _apply_link(self, ns: str, arguments: dict[str, Any]) -> dict[str, Any]:
        principal = str(arguments["principal_id"])
        self._move_conflicts(ns, principal, arguments)
        existing = self.conn.execute(
            "SELECT 1 FROM lar.identities WHERE ns = %s AND principal_id = %s FOR UPDATE",
            (ns, principal),
        ).fetchone()
        if existing is None:
            self.conn.execute(
                """
                INSERT INTO lar.identities (
                  principal_id, ns, tailnet_login, pocket_id_sub, owui_user_id, ntfy_topic,
                  emails, phones, devices
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                """,
                (
                    principal,
                    ns,
                    arguments.get("tailnet_login"),
                    arguments.get("pocket_id_sub"),
                    arguments.get("owui_user_id"),
                    arguments.get("ntfy_topic"),
                    arguments.get("emails") or [],
                    arguments.get("phones") or [],
                    json.dumps(arguments.get("devices") or {}),
                ),
            )
        else:
            assignments = []
            params: list[Any] = []
            for key in ("tailnet_login", "pocket_id_sub", "owui_user_id", "ntfy_topic"):
                if key in arguments:
                    assignments.append(f"{key} = %s")
                    params.append(arguments[key])
            if "emails" in arguments:
                assignments.append("emails = (SELECT ARRAY(SELECT DISTINCT unnest(emails || %s::text[])))")
                params.append(arguments["emails"])
            if "phones" in arguments:
                assignments.append("phones = (SELECT ARRAY(SELECT DISTINCT unnest(phones || %s::text[])))")
                params.append(arguments["phones"])
            if "devices" in arguments:
                assignments.append("devices = %s::jsonb")
                params.append(json.dumps(arguments["devices"]))
            if assignments:
                params.extend([ns, principal])
                self.conn.execute(
                    f"UPDATE lar.identities SET {', '.join(assignments)} WHERE ns = %s AND principal_id = %s",
                    params,
                )
        linked = [key for key in ("tailnet_login", "pocket_id_sub", "owui_user_id", "ntfy_topic", "emails", "phones", "devices") if key in arguments]
        view = self.memory.commit(
            ns,
            {
                "statement": "Identity link confirmed",
                "kind": "preference",
                "authority": "owner_confirmed",
                "privacy_class": "local_only",
                "sensitivity": "personal",
                "subject_refs": [principal],
                "structured": {"linked_fields": linked},
                "source": {"type": "owner"},
                "content_trust": "trusted",
            },
        )
        return {
            "status": "active",
            "principal_id": principal,
            "thread_id": thread_for(ns, principal),
            "version": view["version"],
            "lineage_id": view["lineage_id"],
            "gate": "confirm",
        }

    def _move_conflicts(self, ns: str, principal: str, arguments: dict[str, Any]) -> None:
        for key in ("tailnet_login", "pocket_id_sub", "owui_user_id", "ntfy_topic"):
            value = arguments.get(key)
            if not value:
                continue
            self.conn.execute(
                f"UPDATE lar.identities SET {key} = NULL WHERE ns = %s AND {key} = %s AND principal_id <> %s",
                (ns, value, principal),
            )
        for column, key in (("emails", "emails"), ("phones", "phones")):
            values = arguments.get(key) or []
            if not values:
                continue
            others = self.conn.execute(
                f"""
                SELECT principal_id, {column}
                FROM lar.identities
                WHERE ns = %s AND principal_id <> %s AND {column} && %s
                FOR UPDATE
                """,
                (ns, principal, values),
            ).fetchall()
            for other_id, current in others:
                kept = [item for item in (current or []) if item not in values]
                self.conn.execute(
                    f"UPDATE lar.identities SET {column} = %s WHERE ns = %s AND principal_id = %s",
                    (kept, ns, other_id),
                )

    def _apply_edge(self, ns: str, arguments: dict[str, Any]) -> dict[str, Any]:
        edge_id = str(arguments.get("edge_id") or "")
        lineage = str(arguments.get("lineage_id") or "")
        rows = self._lock_edge(lineage)
        chosen = next((row for row in rows if row["id"] == edge_id), None)
        if chosen is None:
            raise PersonaError("not_found", 404)
        if chosen["status"] == "active":
            return {"status": "active", "version": chosen["version"], "lineage_id": lineage, "gate": "confirm"}
        if chosen["status"] != "proposed":
            raise PersonaError("proposal_closed", 409)
        new_id = str(ULID())
        new_version = int(rows[-1]["version"]) + 1
        moment = self.now()
        for row in rows:
            if row["status"] == "active" or row["id"] == chosen["id"]:
                self.conn.execute(
                    """
                    UPDATE lar.relationship_edges
                    SET status = 'superseded', valid_to = %s, superseded_by = %s
                    WHERE id = %s
                    """,
                    (moment, new_id, row["id"]),
                )
        self.conn.execute(
            """
            INSERT INTO lar.relationship_edges (
              id, ns, version, lineage_id, from_principal, to_principal, relation,
              strength, register, evidence, evidence_count, status, valid_from, supersedes
            ) VALUES (
              %s, %s, %s, %s, %s, %s, %s,
              %s, %s::jsonb, %s::jsonb, %s, 'active', %s, %s
            )
            """,
            (
                new_id,
                ns,
                new_version,
                lineage,
                chosen["from_principal"],
                chosen["to_principal"],
                chosen["relation"],
                chosen["strength"],
                json.dumps(chosen["register"], sort_keys=True),
                json.dumps(chosen["evidence"]),
                chosen["evidence_count"],
                moment,
                chosen["id"],
            ),
        )
        self._emit_empty(ns, "lar.memory.edge.updated", new_id)
        return {
            "status": "active",
            "version": new_version,
            "lineage_id": lineage,
            "edge_id": new_id,
            "gate": "confirm",
            "proposal": False,
        }

    def _reject(self, ns: str, tool: str, arguments: dict[str, Any]) -> None:
        if tool != EDGE_TOOL:
            return
        lineage = str(arguments.get("lineage_id") or "")
        edge_id = str(arguments.get("edge_id") or "")
        if not lineage:
            return
        rows = self._lock_edge(lineage)
        moment = self.now()
        for row in rows:
            if row["id"] == edge_id and row["status"] == "proposed":
                self.conn.execute(
                    """
                    UPDATE lar.relationship_edges
                    SET status = 'retracted', valid_to = %s
                    WHERE id = %s
                    """,
                    (moment, row["id"]),
                )

    def _lock_edge(self, lineage_id: str | None) -> list[dict[str, Any]]:
        if not lineage_id:
            return []
        rows = self.conn.execute(
            """
            SELECT id, version, status, register, evidence, evidence_count, strength,
                   relation, from_principal, to_principal, lineage_id
            FROM lar.relationship_edges
            WHERE lineage_id = %s
            ORDER BY version
            FOR UPDATE
            """,
            (lineage_id,),
        ).fetchall()
        found = []
        for row in rows:
            found.append(
                {
                    "id": row[0],
                    "version": int(row[1]),
                    "status": row[2],
                    "register": _obj(row[3]),
                    "evidence": _obj(row[4]),
                    "evidence_count": int(row[5]),
                    "strength": float(row[6]),
                    "relation": row[7],
                    "from_principal": row[8],
                    "to_principal": row[9],
                    "lineage_id": row[10],
                }
            )
        return found

    def _proposal(self, ns: str, tool: str, arguments: dict[str, Any]) -> str:
        proposal_id = str(ULID())
        payload = json.dumps(arguments, sort_keys=True, separators=(",", ":"), default=str)
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        expires = self.now() + timedelta(days=7)
        with self.conn.transaction():
            _assume(self.conn, ns)
            self.conn.execute(
                """
                INSERT INTO lar.proposals (
                  id, ns, tool, arguments, arguments_hash, preview, principal,
                  side_effect, external, reversible, status, expires_at
                ) VALUES (
                  %s, %s, %s, %s::jsonb, %s, %s, 'owner',
                  'draft', false, true, 'pending', %s
                )
                """,
                (proposal_id, ns, tool, payload, digest, tool, expires),
            )
        return proposal_id

    def _pending(self, ns: str, tool: str, lineage_id: str) -> str | None:
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self.conn.execute(
                """
                SELECT id FROM lar.proposals
                WHERE ns = %s AND tool = %s AND status = 'pending'
                  AND arguments->>'lineage_id' = %s
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (ns, tool, lineage_id),
            ).fetchone()
        return str(row[0]) if row else None

    def _settle(self, proposal_id: str, status: str) -> None:
        self.conn.execute(
            """
            UPDATE lar.proposals
            SET status = %s, resolved_at = %s, resolved_by = 'owner'
            WHERE id = %s
            """,
            (status, self.now(), proposal_id),
        )

    def _emit_empty(self, ns: str, event_type: str, subject: str) -> None:
        envelope = new_envelope(
            type=event_type,
            source="lar://lar_core/persona",
            namespace=ns,
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
            data={},
            subject=subject,
            idempotency_key=f"{subject}.{event_type.rsplit('.', 1)[-1]}"[:128],
        )
        if envelope["data"] != {}:
            raise PersonaError("event_has_content", 500)
        publish(envelope, conn=self.conn)


def _obj(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _link_payload(fields: dict[str, Any]) -> dict[str, Any]:
    principal = str(fields.get("principal_id") or "")
    if not _ID.fullmatch(principal):
        raise PersonaError("bad_identity")
    payload: dict[str, Any] = {"principal_id": principal}
    for key in ("tailnet_login", "pocket_id_sub", "owui_user_id", "ntfy_topic"):
        if fields.get(key):
            value = str(fields[key])
            if not _ID.fullmatch(value):
                raise PersonaError("bad_identity")
            payload[key] = value
    for key in ("emails", "phones"):
        if fields.get(key):
            values = fields[key]
            if not isinstance(values, list) or not values:
                raise PersonaError("bad_identity")
            clean = []
            for item in values:
                text = str(item).strip()
                if not text or len(text) > 200 or "\n" in text:
                    raise PersonaError("bad_identity")
                clean.append(text)
            payload[key] = clean
    devices = fields.get("devices")
    if devices:
        ids = devices.get("ids") if isinstance(devices, dict) else devices
        if not isinstance(ids, list) or not ids:
            raise PersonaError("bad_identity")
        clean_ids = []
        for item in ids:
            if not _ID.fullmatch(str(item)):
                raise PersonaError("bad_identity")
            clean_ids.append(str(item))
        payload["devices"] = {"ids": clean_ids}
    if len(payload) == 1:
        raise PersonaError("link_required")
    return payload


def _clean_edge(fields: dict[str, Any]) -> dict[str, Any]:
    relation = str(fields.get("relation") or "")
    if relation not in RELATIONS:
        raise PersonaError("bad_relation")
    to_principal = str(fields.get("to_principal") or "")
    from_principal = str(fields.get("from_principal") or "owner")
    if not _ID.fullmatch(to_principal) or not _ID.fullmatch(from_principal):
        raise PersonaError("bad_recipient")
    try:
        strength = float(fields.get("strength"))
    except (TypeError, ValueError):
        raise PersonaError("bad_strength") from None
    if not 0 <= strength <= 1:
        raise PersonaError("bad_strength")
    register_in = fields.get("register") or {}
    if not isinstance(register_in, dict):
        raise PersonaError("bad_register")
    if set(register_in) - REGISTER_KEYS:
        raise PersonaError("bad_register")
    register: dict[str, Any] = {}
    for key in TRAITS:
        if key in register_in:
            register[key] = clamp01(register_in[key])
    for key in ("greeting", "signoff", "address"):
        if key in register_in and register_in[key]:
            text = str(register_in[key]).strip()
            if len(text) > 120:
                raise PersonaError("bad_register")
            register[key] = text
    if "language" in register_in:
        language = str(register_in["language"])
        if language not in LANGUAGES:
            raise PersonaError("bad_register")
        register["language"] = language
    if "emoji_rate" in register_in:
        register["emoji_rate"] = clamp01(register_in["emoji_rate"])
    if "typical_reply_hours" in register_in:
        hours = float(register_in["typical_reply_hours"])
        if hours < 0 or hours > 168:
            raise PersonaError("bad_register")
        register["typical_reply_hours"] = hours
    if "taboo_topics" in register_in:
        topics = register_in["taboo_topics"]
        if not isinstance(topics, list) or any(not isinstance(item, str) or len(item) > 40 for item in topics):
            raise PersonaError("bad_register")
        register["taboo_topics"] = topics
    evidence_in = fields.get("evidence") or []
    if not isinstance(evidence_in, list):
        raise PersonaError("bad_evidence")
    evidence = []
    for item in evidence_in:
        if not isinstance(item, dict):
            raise PersonaError("bad_evidence")
        ref = str(item.get("msg_ref") or "")
        direction = item.get("direction")
        stamp = str(item.get("ts") or "")
        if not _ID.fullmatch(ref) or direction not in {"in", "out"} or not re.fullmatch(r"[0-9T:Z.+-]{10,40}", stamp):
            raise PersonaError("bad_evidence")
        evidence.append({"msg_ref": ref, "ts": stamp, "direction": direction})
    return {
        "relation": relation,
        "to_principal": to_principal,
        "from_principal": from_principal,
        "strength": strength,
        "register": register,
        "evidence": evidence,
        "evidence_count": len(evidence),
    }
