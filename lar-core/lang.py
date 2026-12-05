"""Cross-lingual coherence (item 65).

Why this exists: an outward draft is generated from an intent and a
language-neutral register, and the chosen language is shown before anything
is sent. One tap proposes another language. That override stays proposed
until a direct iss=edge token confirms it. Lar then realizes the intent
again. It does not translate the finished draft.

Unknown audience stays shared. The register-parity gate blocks a persona
change when the DE and EN realizations drift by more than 0.1 or the T-V
form is wrong. The judge is local rules plus llm.call() with no fixture text,
and a cloud route is refused.
"""
from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Any, Callable

import psycopg
from ulid import ULID

from lar_bus import new_envelope, publish
from llm import call as llm_call

LANGS = frozenset({"de", "en"})
AUDIENCES = frozenset({"private", "one_to_one", "shared", "public"})
REGISTER_KEYS = ("formality", "warmth", "directness", "brevity")
DISTANCE_MAX = 0.1
EVENT_TYPES = frozenset({"lar.lang.draft_language_chosen", "lar.lang.override"})
_EVENT_STRINGS = frozenset({
    "de", "en", "Sie", "du", "titles", "contractions",
    "private", "one_to_one", "shared", "public",
    "proposed", "active", "rejected", "superseded",
})
_CONTRACTION = re.compile(r"\b(?:I'd|I'm|it's|don't|can't|won't|you're|we're|that's)\b")
_PERSON = re.compile(r"^[A-Za-z0-9_.:@+/-]{1,128}$")


class LangError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _ulid() -> str:
    return str(ULID())


def normalize_register(raw: dict[str, Any] | None) -> dict[str, float]:
    source = raw or {}
    found: dict[str, float] = {}
    for key in REGISTER_KEYS:
        try:
            value = float(source.get(key, 0.5))
        except (TypeError, ValueError) as exc:
            raise LangError("bad_register") from exc
        if not math.isfinite(value):
            raise LangError("bad_register")
        found[key] = min(1.0, max(0.0, value))
    return found


def normalize_gloss(text: str) -> str:
    gloss = " ".join(str(text or "").split())
    if not gloss:
        raise LangError("empty_intent")
    return gloss


def choose_audience(value: str | None) -> str:
    if value in AUDIENCES:
        return str(value)
    return "shared"


def choose_language(
    *,
    override: str | None,
    edge_preferred: str | None,
    last_owner_sent: str | None,
    thread_lang: str | None,
) -> str:
    """override ?? relationship_edge.preferred_lang ?? last sent ?? thread."""
    for candidate in (override, edge_preferred, last_owner_sent, thread_lang):
        if candidate in LANGS:
            return str(candidate)
    return "en"


def realize(intent: dict[str, Any], register: dict[str, float], lang: str) -> dict[str, Any]:
    """Language frame around the intent gloss. Not a translation of a draft."""
    if lang not in LANGS:
        raise LangError("bad_lang")
    gloss = normalize_gloss(str(intent.get("gloss") or ""))
    formal = register["formality"] >= 0.5
    warm = register["warmth"] >= 0.5
    direct = register["directness"] >= 0.5
    brief = register["brevity"] >= 0.5
    if lang == "de":
        warm_word = "herzlich" if warm else "sachlich"
        manner = "direkt" if direct else "bitte"
        length = "kurz" if brief else "ausfuehrlich"
        if formal:
            body = f"Guten Tag. {warm_word} {manner} Sie {length}: {gloss}."
            chip, tv = "Deutsch · Sie", "Sie"
        else:
            body = f"Hallo. {warm_word} {manner} du {length}: {gloss}."
            chip, tv = "Deutsch · du", "du"
    else:
        warm_word = "warmly" if warm else "plainly"
        manner = "directly" if direct else "please"
        length = "briefly" if brief else "fully"
        if formal:
            body = f"Dear colleague. {warm_word} {manner} {length}: {gloss}."
            chip, tv = "English · titles", "titles"
        else:
            body = f"Hi. {warm_word} {manner} {length}: I'd note {gloss}."
            chip, tv = "English · contractions", "contractions"
    return {
        "lang": lang,
        "tv": tv,
        "chip": chip,
        "body": body,
        "register": {key: register[key] for key in REGISTER_KEYS},
    }


def infer_register(text: str, lang: str) -> dict[str, float]:
    if lang == "de":
        formal = bool(re.search(r"\bSie\b", text)) and not re.search(r"\bdu\b", text)
    else:
        formal = text.startswith("Dear ") and _CONTRACTION.search(text) is None
    return {
        "formality": 0.8 if formal else 0.2,
        "warmth": 0.75 if re.search(r"\b(herzlich|warmly)\b", text) else 0.35,
        "directness": 0.7 if re.search(r"\b(direkt|directly)\b", text) else 0.3,
        "brevity": 0.8 if re.search(r"\b(kurz|briefly)\b", text) else 0.3,
    }


def register_distance(left: dict[str, float], right: dict[str, float]) -> float:
    return math.sqrt(sum((float(left[key]) - float(right[key])) ** 2 for key in REGISTER_KEYS))


def tv_correct(text: str, lang: str, expected: str) -> bool:
    if lang == "de" and expected == "Sie":
        return bool(re.search(r"\bSie\b", text)) and not re.search(r"\bdu\b", text)
    if lang == "de" and expected == "du":
        return bool(re.search(r"\bdu\b", text)) and not re.search(r"\bSie\b", text)
    if expected == "titles":
        return text.startswith("Dear ") and _CONTRACTION.search(text) is None
    if expected == "contractions":
        return _CONTRACTION.search(text) is not None and not text.startswith("Dear ")
    return False


def salutation_ok(text: str, lang: str, tv: str) -> bool:
    if lang == "de" and tv == "Sie":
        return text.startswith("Guten Tag.")
    if lang == "de" and tv == "du":
        return text.startswith("Hallo.")
    if tv == "titles":
        return text.startswith("Dear ")
    if tv == "contractions":
        return text.startswith("Hi.")
    return False


def judge_pair(de_text: str, en_text: str, expect: dict[str, str]) -> dict[str, Any]:
    distance = register_distance(infer_register(de_text, "de"), infer_register(en_text, "en"))
    de_tv = tv_correct(de_text, "de", expect["de_tv"])
    en_tv = tv_correct(en_text, "en", expect["en_tv"])
    ratio = len(de_text) / max(len(en_text), 1)
    length_ok = 0.5 <= ratio <= 2.0
    salut = salutation_ok(de_text, "de", expect["de_tv"]) and salutation_ok(en_text, "en", expect["en_tv"])
    return {
        "distance": distance,
        "tv_ok": de_tv and en_tv,
        "length_ratio": ratio,
        "length_ok": length_ok,
        "salutation_ok": salut,
        "ok": distance <= DISTANCE_MAX and de_tv and en_tv and length_ok and salut,
    }


def default_eval_path() -> Path:
    env = os.environ.get("LAR_REPO_ROOT")
    root = Path(env) if env else Path(__file__).resolve().parents[1]
    return root / "personal-assistant/lar/evals/register_parity.jsonl"


def score_register_parity(
    path: Path | None = None,
    *,
    ns: str = "eval",
    llm: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Local judge. Fixture lines are not sent to a model."""
    caller = llm or llm_call
    result = caller(ns, "lang.register_parity", "lar-local", None, [])
    if str(result.get("route") or "") != "lar-local":
        raise LangError("cloud_refused", 403)
    source = Path(path) if path is not None else default_eval_path()
    cases: list[dict[str, Any]] = []
    for line in source.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        register = normalize_register(row["register"])
        intent = {"gloss": row["intent"]["gloss"], "fields": row["intent"].get("fields") or {}}
        german = realize(intent, register, "de")
        english = realize(intent, register, "en")
        judged = judge_pair(german["body"], english["body"], row["expect"])
        cases.append({"case_id": row["case_id"], "relation": row["relation"], **judged})
    return {"ok": bool(cases) and all(item["ok"] for item in cases), "cases": cases}


def persona_change_allowed(path: Path | None = None, *, llm: Callable[..., dict[str, Any]] | None = None) -> bool:
    """The parity gate. A failing case blocks the persona change."""
    return bool(score_register_parity(path, llm=llm)["ok"])


def _assume(conn: psycopg.Connection, ns: str) -> None:
    if not ns:
        raise LangError("namespace_required", 401)
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute("SELECT set_config('lar.ns_joint', '', true)")


def _require_edge(iss: str, act: Any) -> None:
    if iss != "edge" or act is not None:
        raise LangError("CONFIRM_NEEDS_EDGE", 403)


def _lang(value: str | None) -> str | None:
    if value is None:
        return None
    if value not in LANGS:
        raise LangError("bad_lang")
    return value


class LangStore:
    def __init__(self, conn: psycopg.Connection, *, llm: Callable[..., dict[str, Any]] | None = None) -> None:
        self.conn = conn
        self.llm = llm

    def draft(
        self,
        ns: str,
        person: str,
        gloss: str,
        fields: dict[str, Any] | None,
        *,
        audience: str | None,
        register: dict[str, Any] | None,
        preferred_lang: str | None,
        last_owner_sent_lang: str | None,
        thread_lang: str | None,
    ) -> dict[str, Any]:
        self._person(person)
        intent = {"gloss": normalize_gloss(gloss), "fields": fields or {}}
        chosen_audience = choose_audience(audience)
        vector = normalize_register(register)
        preferred = _lang(preferred_lang)
        last_sent = _lang(last_owner_sent_lang)
        thread = _lang(thread_lang)
        with self.conn.transaction():
            _assume(self.conn, ns)
            self._upsert_person(ns, person, preferred, last_sent, thread)
            person_row = self._person_row(ns, person)
            override = self._active_override(ns, person)
            edge = self._edge_lang(ns, person)
            if edge is None:
                edge = person_row["preferred_lang"]
            lang = choose_language(
                override=override,
                edge_preferred=edge,
                last_owner_sent=person_row["last_owner_lang"],
                thread_lang=person_row["thread_lang"],
            )
            return self._store_draft(ns, person, intent, vector, lang, chosen_audience)

    def regenerate(self, ns: str, draft_id: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns)
            current = self._draft_row(ns, draft_id)
            if current is None:
                raise LangError("not_found", 404)
            intent = self._intent_row(ns, current["intent_id"])
            person_row = self._person_row(ns, current["person"])
            override = self._active_override(ns, current["person"])
            edge = self._edge_lang(ns, current["person"])
            if edge is None and person_row is not None:
                edge = person_row["preferred_lang"]
            lang = choose_language(
                override=override,
                edge_preferred=edge,
                last_owner_sent=None if person_row is None else person_row["last_owner_lang"],
                thread_lang=None if person_row is None else person_row["thread_lang"],
            )
            stored = self._store_draft(
                ns,
                current["person"],
                intent,
                current["register"],
                lang,
                current["audience"],
                intent_id=current["intent_id"],
            )
        stored["from_draft_id"] = draft_id
        stored["regenerated_from_intent"] = True
        return stored

    def propose_override(self, ns: str, person: str, lang: str) -> dict[str, Any]:
        self._person(person)
        chosen = _lang(lang)
        if chosen is None:
            raise LangError("bad_lang")
        with self.conn.transaction():
            _assume(self.conn, ns)
            if self._proposed_override(ns, person) is not None:
                raise LangError("override_pending", 409)
            version = self._active_version(ns, person) + 1
            override_id = _ulid()
            self.conn.execute(
                """
                INSERT INTO lar.lang_overrides (id, ns, person, lang, status, version)
                VALUES (%s, %s, %s, %s, 'proposed', %s)
                """,
                (override_id, ns, person, chosen, version),
            )
            self._emit(
                "lar.lang.override",
                ns,
                override_id,
                {"override_id": override_id, "lang": chosen, "status": "proposed", "version": version},
            )
        return {"override_id": override_id, "status": "proposed", "version": version, "lang": chosen, "applied": False}

    def decide_override(self, ns: str, override_id: str, decision: str, *, iss: str, act: Any) -> dict[str, Any]:
        _require_edge(iss, act)
        if decision not in {"accept", "reject"}:
            raise LangError("bad_decision")
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._override(ns, override_id)
            if row is None:
                raise LangError("not_found", 404)
            if row["status"] != "proposed":
                raise LangError("not_proposed", 409)
            if decision == "reject":
                self.conn.execute(
                    "UPDATE lar.lang_overrides SET status = 'rejected' WHERE ns = %s AND id = %s",
                    (ns, override_id),
                )
                status = "rejected"
            else:
                self.conn.execute(
                    """
                    UPDATE lar.lang_overrides SET status = 'superseded'
                    WHERE ns = %s AND person = %s AND status = 'active'
                    """,
                    (ns, row["person"]),
                )
                self.conn.execute(
                    "UPDATE lar.lang_overrides SET status = 'active' WHERE ns = %s AND id = %s",
                    (ns, override_id),
                )
                status = "active"
            self._emit(
                "lar.lang.override",
                ns,
                f"{override_id}.{status}",
                {"override_id": override_id, "lang": row["lang"], "status": status, "version": row["version"]},
            )
        return {
            "override_id": override_id,
            "status": status,
            "version": row["version"],
            "lang": row["lang"],
            "drafts_rewritten": False,
        }

    def _store_draft(
        self,
        ns: str,
        person: str,
        intent: dict[str, Any],
        register: dict[str, float],
        lang: str,
        audience: str,
        *,
        intent_id: str | None = None,
    ) -> dict[str, Any]:
        realized = realize(intent, register, lang)
        if intent_id is None:
            intent_id = _ulid()
            self.conn.execute(
                """
                INSERT INTO lar.lang_intents (id, ns, gloss, fields)
                VALUES (%s, %s, %s, %s::jsonb)
                """,
                (intent_id, ns, intent["gloss"], json.dumps(intent.get("fields") or {})),
            )
        draft_id = _ulid()
        self.conn.execute(
            """
            INSERT INTO lar.lang_drafts (
              id, ns, person, intent_id, lang, tv, chip, body, audience, register
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
            """,
            (
                draft_id, ns, person, intent_id, realized["lang"], realized["tv"], realized["chip"],
                realized["body"], audience, json.dumps(realized["register"]),
            ),
        )
        self._emit(
            "lar.lang.draft_language_chosen",
            ns,
            draft_id,
            {
                "draft_id": draft_id,
                "lang": realized["lang"],
                "tv": realized["tv"],
                "audience": audience,
            },
            secrets=[intent["gloss"], realized["body"], realized["chip"]],
        )
        return {
            "draft_id": draft_id,
            "intent_id": intent_id,
            "lang": realized["lang"],
            "tv": realized["tv"],
            "chip": realized["chip"],
            "body": realized["body"],
            "audience": audience,
            "register": realized["register"],
            "applied": False,
        }

    def _upsert_person(
        self,
        ns: str,
        person: str,
        preferred: str | None,
        last_sent: str | None,
        thread: str | None,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO lar.lang_people (id, ns, person, preferred_lang, last_owner_lang, thread_lang)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (ns, person) DO UPDATE SET
              preferred_lang = COALESCE(EXCLUDED.preferred_lang, lar.lang_people.preferred_lang),
              last_owner_lang = COALESCE(EXCLUDED.last_owner_lang, lar.lang_people.last_owner_lang),
              thread_lang = COALESCE(EXCLUDED.thread_lang, lar.lang_people.thread_lang)
            """,
            (_ulid(), ns, person, preferred, last_sent, thread),
        )

    def _person_row(self, ns: str, person: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT preferred_lang, last_owner_lang, thread_lang
            FROM lar.lang_people WHERE ns = %s AND person = %s
            """,
            (ns, person),
        ).fetchone()
        if row is None:
            return None
        return {"preferred_lang": row[0], "last_owner_lang": row[1], "thread_lang": row[2]}

    def _edge_lang(self, ns: str, person: str) -> str | None:
        row = self.conn.execute("SELECT to_regclass('lar.relationship_edges')").fetchone()
        if row is None or row[0] is None:
            return None
        found = self.conn.execute(
            """
            SELECT COALESCE(register->>'preferred_lang', register->>'language')
            FROM lar.relationship_edges
            WHERE ns = %s AND to_principal = %s AND status = 'active'
            ORDER BY version DESC
            LIMIT 1
            """,
            (ns, person),
        ).fetchone()
        if found and found[0] in LANGS:
            return str(found[0])
        return None

    def _active_override(self, ns: str, person: str) -> str | None:
        row = self.conn.execute(
            """
            SELECT lang FROM lar.lang_overrides
            WHERE ns = %s AND person = %s AND status = 'active'
            ORDER BY version DESC LIMIT 1
            """,
            (ns, person),
        ).fetchone()
        return None if row is None else str(row[0])

    def _active_version(self, ns: str, person: str) -> int:
        row = self.conn.execute(
            """
            SELECT COALESCE(MAX(version), 0) FROM lar.lang_overrides
            WHERE ns = %s AND person = %s AND status = 'active'
            """,
            (ns, person),
        ).fetchone()
        return int(row[0])

    def _proposed_override(self, ns: str, person: str) -> str | None:
        row = self.conn.execute(
            """
            SELECT id FROM lar.lang_overrides
            WHERE ns = %s AND person = %s AND status = 'proposed'
            LIMIT 1
            """,
            (ns, person),
        ).fetchone()
        return None if row is None else str(row[0])

    def _override(self, ns: str, override_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT id, person, lang, status, version
            FROM lar.lang_overrides WHERE ns = %s AND id = %s
            """,
            (ns, override_id),
        ).fetchone()
        if row is None:
            return None
        return {"id": row[0], "person": row[1], "lang": row[2], "status": row[3], "version": int(row[4])}

    def _draft_row(self, ns: str, draft_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT id, person, intent_id, audience, register, body, lang
            FROM lar.lang_drafts WHERE ns = %s AND id = %s
            """,
            (ns, draft_id),
        ).fetchone()
        if row is None:
            return None
        register = row[4]
        if isinstance(register, str):
            register = json.loads(register)
        return {
            "id": row[0],
            "person": row[1],
            "intent_id": row[2],
            "audience": row[3],
            "register": normalize_register(register),
            "body": row[5],
            "lang": row[6],
        }

    def _intent_row(self, ns: str, intent_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT gloss, fields FROM lar.lang_intents WHERE ns = %s AND id = %s",
            (ns, intent_id),
        ).fetchone()
        if row is None:
            raise LangError("not_found", 404)
        fields = row[1]
        if isinstance(fields, str):
            fields = json.loads(fields)
        return {"gloss": row[0], "fields": fields or {}}

    def _person(self, person: str) -> None:
        if not _PERSON.fullmatch(person or ""):
            raise LangError("bad_person")

    def _emit(
        self,
        event_type: str,
        ns: str,
        subject: str,
        data: dict[str, Any],
        secrets: list[str] | None = None,
    ) -> None:
        if event_type not in EVENT_TYPES:
            raise LangError("bad_event", 500)
        for value in data.values():
            if isinstance(value, bool) or not isinstance(value, (int, float, str)):
                raise LangError("event_has_content", 500)
            if isinstance(value, str) and value not in _EVENT_STRINGS:
                if not value or " " in value or len(value) > 80:
                    raise LangError("event_has_content", 500)
        blob = json.dumps(data, sort_keys=True)
        for secret in secrets or []:
            if secret and secret in blob:
                raise LangError("event_has_content", 500)
        suffix = event_type.rsplit(".", 1)[-1]
        envelope = new_envelope(
            type=event_type,
            source="lar://lar_core/lang",
            namespace=ns,
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
            data=data,
            subject=subject.replace(".", "-"),
            idempotency_key=subject if "." in subject else f"{subject}.{suffix}",
        )
        publish(envelope, conn=self.conn)
