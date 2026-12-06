"""Cold-start bootstrapping (item 72).

Why this exists: a new Lar that guesses a person is wrong in ways that are
hard to see. A short interview writes proposed records, and nothing from
that interview is used outward until the owner confirms one review card.

Item 26 owns the wizard. Item 51 owns source intake. This module calls
those and does not reimplement them. Interview answers stay on the memory
row. lar.bootstrap.* events carry ids, version numbers, and status enums.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg
import yaml
from ulid import ULID

import secrets as lar_secrets
from lar_bus import new_envelope, publish
from memory import TOMBSTONE, MemoryIndex, Store
from onboard_source import TEMPLATES, AttemptVault, Machine, fixture_portal
from persona import RELATIONS, Persona
from projector import _insert_body, _read_body, _upsert_card
from rhythm import CELLS

SECTIONS = ("you", "rhythm", "people", "priorities", "sources")
EVENT_TYPES = frozenset({
    "lar.bootstrap.hooked",
    "lar.bootstrap.section",
    "lar.bootstrap.review",
    "lar.bootstrap.confirmed",
    "lar.bootstrap.rolled_back",
})
SECTION_STATUS = frozenset({"proposed", "skipped"})
RUN_STATUS = frozenset({"proposed", "confirmed", "retracted"})
_TIME = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
_ZONE = re.compile(r"^[A-Za-z0-9_+/-]{1,64}$")
_LANG = re.compile(r"^[a-z]{2}$")
_NS = re.compile(r"^[a-z][a-z0-9_:-]{0,63}$")
STATEMENT = "bootstrap"
RULE_ID = "bootstrap-unconfirmed-no-outward"


class BootstrapError(Exception):
    def __init__(self, code: str, status: int = 400, detail: Any = None) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.detail = code if detail is None else detail


def lineage_for(ns: str) -> str:
    if not _NS.fullmatch(ns or ""):
        raise BootstrapError("namespace_required", 401)
    return f"bootstrap:{ns}"


def _ulid() -> str:
    return str(ULID())


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _repo_root() -> Path:
    env = os.environ.get("LAR_REPO_ROOT")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        if (parent / "personal-assistant/lar/policy.yaml").is_file():
            return parent
    return Path("/app")


def _policy_path() -> Path:
    env = os.environ.get("LAR_POLICY_PATH")
    if env:
        return Path(env)
    mounted = Path("/app/lar/policy.yaml")
    if mounted.is_file():
        return mounted
    return _repo_root() / "personal-assistant/lar/policy.yaml"


def _registry_root() -> Path:
    root = _repo_root() / "personal-assistant/lar/registry"
    if root.is_dir():
        return root
    raise BootstrapError("registry_unavailable", 503)


def _assume(conn: psycopg.Connection, ns: str) -> None:
    if not ns:
        raise BootstrapError("namespace_required", 401)
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute("SELECT set_config('lar.ns_joint', '', true)")


def _json(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        raise BootstrapError("bad_section")
    text = value.strip()
    if len(text) > limit:
        raise BootstrapError("bad_section")
    return text


def _clock_minutes(value: str) -> int:
    if not _TIME.fullmatch(value):
        raise BootstrapError("bad_time")
    hour, minute = value.split(":", 1)
    return int(hour) * 60 + int(minute)


def _asleep(hour: int, wake_h: int, sleep_h: int) -> bool:
    if sleep_h == wake_h:
        return False
    if sleep_h < wake_h:
        return sleep_h <= hour < wake_h
    return hour >= sleep_h or hour < wake_h


def rhythm_prior(wake: str, sleep: str, focus_start: str, focus_end: str) -> list[float]:
    """Focus hours score 0.8, other waking hours 0.4, sleep 0.05. Same every day."""
    _clock_minutes(wake)
    _clock_minutes(sleep)
    _clock_minutes(focus_start)
    _clock_minutes(focus_end)
    wake_h = int(wake[:2])
    sleep_h = int(sleep[:2])
    focus_a = int(focus_start[:2])
    focus_b = int(focus_end[:2])
    if focus_b <= focus_a:
        raise BootstrapError("bad_time")
    cells: list[float] = []
    for _dow in range(7):
        for hour in range(24):
            if _asleep(hour, wake_h, sleep_h):
                cells.append(0.05)
            elif focus_a <= hour < focus_b:
                cells.append(0.8)
            else:
                cells.append(0.4)
    if len(cells) != CELLS:
        raise BootstrapError("bad_prior", 500)
    return cells


def _slug(name: str) -> str:
    raw = re.sub(r"[^A-Za-z0-9]+", "-", name.strip()).strip("-").lower()
    if not raw:
        raise BootstrapError("bad_person")
    return "person:" + raw[:64]


def _relation(value: str) -> str:
    key = value.strip().lower()
    if key in RELATIONS:
        return key
    return "other"


def _section_input(body: dict[str, Any], name: str) -> tuple[bool, dict[str, Any]]:
    if name not in body or body[name] is None:
        return True, {}
    value = body[name]
    if not isinstance(value, dict):
        raise BootstrapError("bad_section")
    if value.get("skip") is True:
        return True, {}
    return False, value


def _clean_you(raw: dict[str, Any]) -> dict[str, Any]:
    forms = raw.get("name_forms") or []
    languages = raw.get("languages") or []
    if not isinstance(forms, list) or not isinstance(languages, list):
        raise BootstrapError("bad_section")
    if len(forms) > 6 or len(languages) > 8:
        raise BootstrapError("bad_section")
    cleaned_forms = [_text(item, 80) for item in forms]
    cleaned_langs = []
    for item in languages:
        if not isinstance(item, str) or not _LANG.fullmatch(item):
            raise BootstrapError("bad_language")
        cleaned_langs.append(item)
    work = _text(raw.get("work") or "", 200)
    zone = _text(raw.get("timezone") or "", 64)
    if zone and not _ZONE.fullmatch(zone):
        raise BootstrapError("bad_timezone")
    return {
        "name_forms": cleaned_forms,
        "languages": cleaned_langs,
        "work": work,
        "timezone": zone,
    }


def _clean_rhythm(raw: dict[str, Any]) -> dict[str, Any]:
    wake = _text(str(raw.get("wake") or ""), 5)
    sleep = _text(str(raw.get("sleep") or ""), 5)
    focus_start = _text(str(raw.get("focus_start") or ""), 5)
    focus_end = _text(str(raw.get("focus_end") or ""), 5)
    for value in (wake, sleep, focus_start, focus_end):
        if not _TIME.fullmatch(value):
            raise BootstrapError("bad_time")
    return {
        "wake": wake,
        "sleep": sleep,
        "focus_start": focus_start,
        "focus_end": focus_end,
        "quiet_start": sleep,
        "quiet_end": wake,
    }


def _clean_people(raw: dict[str, Any]) -> list[dict[str, str]]:
    rows = raw.get("people") or []
    if not isinstance(rows, list) or len(rows) > 10:
        raise BootstrapError("bad_section")
    cleaned = []
    for item in rows:
        if not isinstance(item, dict):
            raise BootstrapError("bad_person")
        name = _text(item.get("name") or "", 80)
        if not name:
            raise BootstrapError("bad_person")
        relation = _relation(_text(item.get("relation") or "other", 32))
        address = _text(item.get("address") or "", 80)
        cleaned.append({"name": name, "relation": relation, "address": address})
    return cleaned


def _clean_priorities(raw: dict[str, Any]) -> dict[str, str]:
    matters = _text(raw.get("matters") or "", 400)
    never = _text(raw.get("never") or "", 400)
    draft = f"Lar must never: {never}" if never else ""
    return {"matters": matters, "never": never, "values_draft": draft}


def _clean_sources(raw: dict[str, Any]) -> list[dict[str, str]]:
    rows = raw.get("accounts") or []
    if not isinstance(rows, list) or len(rows) > 10:
        raise BootstrapError("bad_section")
    cleaned = []
    for item in rows:
        if not isinstance(item, dict):
            raise BootstrapError("bad_source")
        template = str(item.get("template") or "")
        if template not in TEMPLATES:
            raise BootstrapError("bad_template")
        label = _text(item.get("label") or template, 80)
        cleaned.append({"template": template, "label": label})
    return cleaned


def _answer_secrets(value: Any) -> list[str]:
    """Human strings that must not ride on an event. Short codes stay out of this list."""
    found: list[str] = []
    if isinstance(value, str):
        if len(value) >= 4 and value not in TEMPLATES and value not in SECTIONS:
            found.append(value)
    elif isinstance(value, dict):
        for item in value.values():
            found.extend(_answer_secrets(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_answer_secrets(item))
    return found


def _content_free(data: dict[str, Any], secrets: list[str]) -> dict[str, Any]:
    allowed_types = (str, int, float, bool)
    clean: dict[str, Any] = {}
    for key, value in data.items():
        if not isinstance(value, allowed_types) or isinstance(value, bool):
            if isinstance(value, bool) or isinstance(value, int):
                clean[key] = value
                continue
            raise BootstrapError("event_not_content_free", 500)
        if isinstance(value, str) and (" " in value or len(value) > 80):
            raise BootstrapError("event_not_content_free", 500)
        clean[key] = value
    blob = json.dumps(clean, sort_keys=True)
    for secret in secrets:
        if secret and secret in blob:
            raise BootstrapError("event_not_content_free", 500)
    return clean


def _emit(
    conn: psycopg.Connection,
    ns: str,
    event_type: str,
    data: dict[str, Any],
    *,
    subject: str,
    idempotency_key: str,
    secrets: list[str],
) -> None:
    if event_type not in EVENT_TYPES:
        raise BootstrapError("bad_event", 500)
    envelope = new_envelope(
        type=event_type,
        source="lar://lar_core/bootstrap",
        namespace=ns,
        actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data=_content_free(data, secrets),
        subject=subject,
        idempotency_key=idempotency_key,
    )
    blob = json.dumps(envelope, sort_keys=True)
    for secret in secrets:
        if secret and secret in blob:
            raise BootstrapError("event_not_content_free", 500)
    publish(envelope, conn=conn)


def _load_policy() -> dict[str, Any]:
    doc = yaml.safe_load(_policy_path().read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise BootstrapError("policy_unavailable", 503)
    return doc


def _policy_get(request: dict[str, Any], key: str) -> Any:
    if key == "side_effect":
        return request.get("side_effect")
    if key == "run.tainted":
        return bool(request.get("tainted"))
    if key == "external":
        return bool(request.get("external"))
    if key == "reversible":
        return bool(request.get("reversible"))
    if key == "principal.is_ns_owner":
        return bool(request.get("is_ns_owner"))
    if key == "actor.kind":
        return request.get("actor_kind")
    if key in {"speaks_as", "communication.speaks_as"}:
        return request.get("speaks_as")
    if key == "audience":
        return request.get("audience")
    if key == "lane":
        return request.get("lane")
    if key == "delegation":
        return request.get("delegation")
    return request.get(key)


def _policy_match(spec: dict[str, Any], request: dict[str, Any]) -> bool:
    if "any" in spec:
        return any(_policy_match(item, request) for item in spec["any"])
    for key, expected in spec.items():
        if key == "any":
            continue
        actual = _policy_get(request, key)
        if isinstance(expected, list):
            if actual not in expected:
                return False
        elif isinstance(expected, (bool, int, float, str)):
            if key == "autonomy_level_gte":
                if int(request.get("autonomy_level") or 0) < int(expected):
                    return False
            elif key == "tool.provider_in":
                if request.get("provider") not in expected:
                    return False
            elif actual != expected:
                return False
        else:
            return False
    return True


def _evaluate_file(request: dict[str, Any]) -> dict[str, Any]:
    """Same first-match rules as the gateway. A missing field does not match."""
    doc = _load_policy()
    matched = None
    for rule in doc.get("rules") or []:
        if _policy_match(rule.get("match") or {}, request):
            matched = rule
            break
    if matched is None:
        return {
            "decision": (doc.get("defaults") or {}).get("decision") or "deny",
            "rule_id": None,
            "failure_class": "POLICY_DENIED",
            "obligations": [],
        }
    decision = matched["decision"]
    failure = matched.get("failure_class") if decision == "deny" else None
    if decision == "deny" and not failure:
        failure = "POLICY_DENIED"
    return {
        "decision": decision,
        "rule_id": matched["id"],
        "failure_class": failure,
        "obligations": list(matched.get("obligations") or []),
    }


def evaluate_policy(request: dict[str, Any]) -> dict[str, Any]:
    gateway = _repo_root() / "mcp-gateway"
    if gateway.is_dir():
        inserted = str(gateway)
        if inserted not in sys.path:
            sys.path.insert(0, inserted)
        from lar_policy import evaluate

        return evaluate(request)
    return _evaluate_file(request)


class BootstrapStore:
    def __init__(self, conn: psycopg.Connection, kek: bytes) -> None:
        self.conn = conn
        self.kek = kek
        self.memory = Store(conn, MemoryIndex(), kek)
        self.persona = Persona(conn, self.memory)
        self.sources = Machine(
            conn,
            kek,
            registry_root=_registry_root(),
            vault=AttemptVault(),
            runner=fixture_portal,
        )

    def wizard(self, ns: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns)
            _emit(
                self.conn,
                ns,
                "lar.bootstrap.hooked",
                {"status": "ready"},
                subject="wizard",
                idempotency_key="bootstrap.wizard",
                secrets=[],
            )
        return {
            "hook": "wizard",
            "status": "ready",
            "sections": list(SECTIONS),
            "outward_use": False,
        }

    def interview(self, ns: str, body: dict[str, Any], *, iss: str, principal: str) -> dict[str, Any]:
        if iss not in {"edge", "owui"}:
            raise BootstrapError("NEEDS_IDENTITY", 401)
        if not isinstance(body, dict):
            raise BootstrapError("bad_section")
        unknown = set(body) - set(SECTIONS)
        if unknown:
            raise BootstrapError("bad_section")
        parsed = self._parse(body)
        secrets = _answer_secrets(parsed["answers"])
        with self.conn.transaction():
            _assume(self.conn, ns)
            version = self._next_version(ns)
            previous = self._bootstrap_row(ns, version - 1) if version > 1 else None
            created: list[dict[str, Any]] = []
            counts: dict[str, int] = {}
            for name in SECTIONS:
                if parsed["skipped"][name]:
                    counts[name] = 0
                    continue
                rows = self._write_section(ns, name, parsed["answers"][name], iss=iss, principal=principal)
                created.extend(rows)
                counts[name] = len(rows)
            if parsed["answers"].get("rhythm") and not parsed["skipped"]["rhythm"]:
                prior = rhythm_prior(
                    parsed["answers"]["rhythm"]["wake"],
                    parsed["answers"]["rhythm"]["sleep"],
                    parsed["answers"]["rhythm"]["focus_start"],
                    parsed["answers"]["rhythm"]["focus_end"],
                )
                self._write_prior(ns, prior)
                created.append({"kind": "rhythm_prior", "id": f"rhythm-prior-v{version}", "lineage_id": None})
                counts["rhythm"] = counts.get("rhythm", 0) + 1
            structured = {
                "version": version,
                "sections": {
                    name: ({"skipped": True} if parsed["skipped"][name] else parsed["answers"][name])
                    for name in SECTIONS
                },
                "created": [item["id"] for item in created],
            }
            memory_id = self._seal_memory(ns, version, structured, previous)
            run_id = _ulid()
            card_id, body_id = self._write_card(ns, version, structured)
            self.conn.execute(
                """
                INSERT INTO lar.bootstrap_runs (
                  id, ns, version, memory_id, status, outward_use, card_id
                ) VALUES (%s, %s, %s, %s, 'proposed', false, %s)
                """,
                (run_id, ns, version, memory_id, card_id),
            )
            for item in created:
                self.conn.execute(
                    """
                    INSERT INTO lar.bootstrap_derived (
                      id, ns, run_id, version, record_kind, record_id, lineage_id, status, outward_use
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'proposed', false)
                    """,
                    (
                        _ulid(),
                        ns,
                        run_id,
                        version,
                        item["kind"],
                        item["id"],
                        item.get("lineage_id"),
                    ),
                )
            for name in SECTIONS:
                status = "skipped" if parsed["skipped"][name] else "proposed"
                _emit(
                    self.conn,
                    ns,
                    "lar.bootstrap.section",
                    {
                        "version": version,
                        "section": name,
                        "status": status,
                        "record_count": counts.get(name, 0),
                    },
                    subject=f"v{version}.{name}",
                    idempotency_key=f"bootstrap.v{version}.{name}.{status}",
                    secrets=secrets,
                )
            _emit(
                self.conn,
                ns,
                "lar.bootstrap.review",
                {"version": version, "status": "proposed", "card_id": card_id},
                subject=card_id,
                idempotency_key=f"bootstrap.v{version}.review",
                secrets=secrets,
            )
        return {
            "version": version,
            "lineage_id": lineage_for(ns),
            "memory_id": memory_id,
            "status": "proposed",
            "outward_use": False,
            "card_id": card_id,
            "body_id": body_id,
            "skipped": [name for name in SECTIONS if parsed["skipped"][name]],
            "created": created,
        }

    def current(self, ns: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns)
            run = self._latest(ns)
            if run is None:
                return {"status": "absent", "outward_use": False, "version": 0, "sections": {}}
            opened = self.memory._load_public(ns, run["memory_id"])
        structured = opened.get("structured") or {}
        return {
            "version": run["version"],
            "lineage_id": lineage_for(ns),
            "memory_id": run["memory_id"],
            "status": run["status"],
            "outward_use": bool(run["outward_use"]),
            "card_id": run["card_id"],
            "memory_status": opened["status"],
            "sections": structured.get("sections") or {},
            "statement": opened["statement"],
        }

    def review(self, ns: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns)
            run = self._latest(ns)
            if run is None or not run["card_id"]:
                raise BootstrapError("not_found", 404)
            body_id = self._body_id(ns, run["card_id"])
            raw = _read_body(self.conn, ns, body_id, self.kek) if body_id else None
        if raw is None:
            raise BootstrapError("not_found", 404)
        page = json.loads(raw.decode("utf-8"))
        return {
            "version": run["version"],
            "status": run["status"],
            "outward_use": bool(run["outward_use"]),
            "card_id": run["card_id"],
            "page": page,
        }

    def confirm(self, ns: str, *, iss: str, act: Any) -> dict[str, Any]:
        if iss != "edge" or act is not None:
            raise BootstrapError("CONFIRM_NEEDS_EDGE", 403)
        with self.conn.transaction():
            _assume(self.conn, ns)
            run = self._latest(ns)
            if run is None:
                raise BootstrapError("not_found", 404)
            if run["status"] == "confirmed":
                raise BootstrapError("already_confirmed", 409)
            if run["status"] != "proposed":
                raise BootstrapError("not_proposed", 409)
            self.conn.execute(
                """
                UPDATE lar.bootstrap_runs
                SET status = 'confirmed', outward_use = true, confirmed_at = now()
                WHERE id = %s AND ns = %s AND status = 'proposed'
                """,
                (run["id"], ns),
            )
            self.conn.execute(
                """
                UPDATE lar.bootstrap_derived
                SET outward_use = true
                WHERE ns = %s AND version = %s AND status = 'proposed'
                """,
                (ns, run["version"]),
            )
            _emit(
                self.conn,
                ns,
                "lar.bootstrap.confirmed",
                {"version": run["version"], "status": "confirmed"},
                subject=f"v{run['version']}",
                idempotency_key=f"bootstrap.v{run['version']}.confirmed",
                secrets=[],
            )
        return {
            "version": run["version"],
            "status": "confirmed",
            "outward_use": True,
            "card_id": run["card_id"],
        }

    def rollback(self, ns: str, version: int, *, iss: str, act: Any) -> dict[str, Any]:
        if iss != "edge" or act is not None:
            raise BootstrapError("CONFIRM_NEEDS_EDGE", 403)
        if not isinstance(version, int) or version < 1:
            raise BootstrapError("bad_version")
        with self.conn.transaction():
            _assume(self.conn, ns)
            target = self._run_version(ns, version)
            if target is None:
                raise BootstrapError("not_found", 404)
            later = self.conn.execute(
                """
                SELECT id, version, memory_id
                FROM lar.bootstrap_runs
                WHERE ns = %s AND version > %s AND status <> 'retracted'
                ORDER BY version
                """,
                (ns, version),
            ).fetchall()
            retracted = 0
            for run_id, run_version, memory_id in later:
                rows = self.conn.execute(
                    """
                    SELECT record_kind, record_id, lineage_id
                    FROM lar.bootstrap_derived
                    WHERE ns = %s AND version = %s AND status = 'proposed'
                    """,
                    (ns, run_version),
                ).fetchall()
                for kind, record_id, lineage_id in rows:
                    self._retract_derived(ns, kind, record_id, lineage_id)
                    retracted += 1
                self.conn.execute(
                    """
                    UPDATE lar.bootstrap_derived
                    SET status = 'retracted', outward_use = false
                    WHERE ns = %s AND version = %s AND status = 'proposed'
                    """,
                    (ns, run_version),
                )
                self._tombstone_memory(ns, memory_id)
                self.conn.execute(
                    """
                    UPDATE lar.bootstrap_runs
                    SET status = 'retracted', outward_use = false
                    WHERE id = %s AND ns = %s
                    """,
                    (run_id, ns),
                )
            self._restore_prior(ns, target["memory_id"])
            _emit(
                self.conn,
                ns,
                "lar.bootstrap.rolled_back",
                {"version": version, "status": "retracted", "retracted_count": retracted},
                subject=f"v{version}",
                idempotency_key=f"bootstrap.rollback.v{version}.{retracted}",
                secrets=[],
            )
        return {"version": version, "status": "retracted", "retracted_count": retracted, "outward_use": False}

    def draft(self, ns: str, *, outward_use: bool | None, side_effect: str) -> dict[str, Any]:
        if side_effect not in {"read", "draft", "propose", "commit"}:
            raise BootstrapError("bad_side_effect")
        with self.conn.transaction():
            _assume(self.conn, ns)
            run = self._latest(ns)
            confirmed = bool(run and run["status"] == "confirmed" and run["outward_use"])
            suggestion = self._suggestion(ns) if run is not None else None
        request: dict[str, Any] = {"side_effect": side_effect}
        if run is not None:
            request["bootstrap_record"] = "confirmed" if confirmed else "unconfirmed"
        if outward_use is not None:
            request["outward_use"] = bool(outward_use)
        decided = evaluate_policy(request)
        body = {
            "decision": decided["decision"],
            "rule_id": decided.get("rule_id"),
            "failure_class": decided.get("failure_class"),
            "outward_use": bool(outward_use) if outward_use is not None else False,
            "audience": "shared" if outward_use else "owner",
            "blocked": decided["decision"] == "deny",
            "sent": False,
        }
        if decided["decision"] != "deny" and not outward_use:
            body["suggestion"] = suggestion
        return body

    def _parse(self, body: dict[str, Any]) -> dict[str, Any]:
        skipped: dict[str, bool] = {}
        answers: dict[str, Any] = {}
        for name in SECTIONS:
            skip, raw = _section_input(body, name)
            skipped[name] = skip
            if skip:
                answers[name] = {"skipped": True}
                continue
            if name == "you":
                answers[name] = _clean_you(raw)
            elif name == "rhythm":
                answers[name] = _clean_rhythm(raw)
            elif name == "people":
                answers[name] = {"people": _clean_people(raw)}
            elif name == "priorities":
                answers[name] = _clean_priorities(raw)
            else:
                answers[name] = {"accounts": _clean_sources(raw)}
        return {"skipped": skipped, "answers": answers}

    def _write_section(
        self,
        ns: str,
        name: str,
        answers: dict[str, Any],
        *,
        iss: str,
        principal: str,
    ) -> list[dict[str, Any]]:
        if name == "you":
            return self._write_you(ns, answers)
        if name == "rhythm":
            return self._write_rhythm(ns, answers)
        if name == "people":
            return self._write_people(ns, answers)
        if name == "priorities":
            return self._write_priorities(ns, answers)
        return self._write_sources(ns, answers, iss=iss, principal=principal)

    def _propose(self, ns: str, *, kind: str, statement: str, structured: dict[str, Any]) -> dict[str, Any]:
        view = self.memory.propose(
            ns,
            {
                "kind": kind,
                "statement": statement,
                "authority": "owner_stated",
                "structured": structured,
                "source": {"type": "owner"},
                "privacy_class": "local_only",
                "sensitivity": "personal",
                "scope": "owner",
            },
        )
        return {"kind": "memory", "id": view["id"], "lineage_id": view["lineage_id"]}

    def _write_you(self, ns: str, answers: dict[str, Any]) -> list[dict[str, Any]]:
        created = [
            self._propose(ns, kind="fact", statement="bootstrap.identity", structured={
                "name_forms": answers["name_forms"],
                "work": answers["work"],
                "timezone": answers["timezone"],
            }),
            self._propose(ns, kind="preference", statement="bootstrap.languages", structured={
                "languages": answers["languages"],
            }),
            self._propose(ns, kind="voice", statement="bootstrap.persona", structured={
                "languages": answers["languages"],
                "timezone": answers["timezone"],
                "seed": True,
            }),
        ]
        return created

    def _write_rhythm(self, ns: str, answers: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            self._propose(
                ns,
                kind="preference",
                statement="bootstrap.quiet",
                structured={
                    "quiet_start": answers["quiet_start"],
                    "quiet_end": answers["quiet_end"],
                    "wake": answers["wake"],
                    "sleep": answers["sleep"],
                    "focus_start": answers["focus_start"],
                    "focus_end": answers["focus_end"],
                },
            )
        ]

    def _write_people(self, ns: str, answers: dict[str, Any]) -> list[dict[str, Any]]:
        created = []
        for person in answers["people"]:
            slug = _slug(person["name"])
            created.append(
                self._propose(
                    ns,
                    kind="person",
                    statement="bootstrap.person",
                    structured=person,
                )
            )
            register: dict[str, Any] = {}
            if person["address"]:
                register["address"] = person["address"]
            edge = self.persona.propose_edge(
                ns,
                {
                    "relation": person["relation"],
                    "to_principal": slug,
                    "from_principal": "owner",
                    "strength": 0.5,
                    "authority": "owner_stated",
                    "register": register,
                    "evidence": [],
                },
            )
            created.append({"kind": "edge", "id": edge["edge_id"], "lineage_id": edge["lineage_id"]})
        return created

    def _write_priorities(self, ns: str, answers: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            self._propose(
                ns,
                kind="standing_decision",
                statement="bootstrap.priority",
                structured={
                    "matters": answers["matters"],
                    "never": answers["never"],
                    "values_draft": answers["values_draft"],
                },
            )
        ]

    def _write_sources(
        self,
        ns: str,
        answers: dict[str, Any],
        *,
        iss: str,
        principal: str,
    ) -> list[dict[str, Any]]:
        created = []
        for account in answers["accounts"]:
            # One account at a time, through item 51. The label stays on the memory row.
            result = self.sources.request(
                ns,
                account["template"],
                principal=principal,
                iss=iss,
                template=account["template"],
            )
            created.append({"kind": "source", "id": result["id"], "lineage_id": None})
        if answers["accounts"]:
            created.append(
                self._propose(
                    ns,
                    kind="fact",
                    statement="bootstrap.sources",
                    structured={"accounts": answers["accounts"]},
                )
            )
        return created

    def _write_prior(self, ns: str, prior: list[float]) -> None:
        row = self.conn.execute("SELECT settings FROM lar.namespaces WHERE ns = %s", (ns,)).fetchone()
        if row is None:
            raise BootstrapError("namespace_required", 401)
        settings = _json(row[0]) if row[0] is not None else {}
        if not isinstance(settings, dict):
            settings = {}
        settings["rhythm_prior"] = prior
        self.conn.execute(
            "UPDATE lar.namespaces SET settings = %s::jsonb WHERE ns = %s",
            (json.dumps(settings), ns),
        )

    def _restore_prior(self, ns: str, memory_id: str) -> None:
        opened = self.memory._load_public(ns, memory_id)
        sections = (opened.get("structured") or {}).get("sections") or {}
        rhythm = sections.get("rhythm") or {}
        row = self.conn.execute("SELECT settings FROM lar.namespaces WHERE ns = %s", (ns,)).fetchone()
        settings = _json(row[0]) if row and row[0] is not None else {}
        if not isinstance(settings, dict):
            settings = {}
        if rhythm.get("skipped") or "wake" not in rhythm:
            settings.pop("rhythm_prior", None)
        else:
            settings["rhythm_prior"] = rhythm_prior(
                rhythm["wake"],
                rhythm["sleep"],
                rhythm["focus_start"],
                rhythm["focus_end"],
            )
        self.conn.execute(
            "UPDATE lar.namespaces SET settings = %s::jsonb WHERE ns = %s",
            (json.dumps(settings), ns),
        )

    def _seal_memory(
        self,
        ns: str,
        version: int,
        structured: dict[str, Any],
        previous: dict[str, Any] | None,
    ) -> str:
        record_id = _ulid()
        key_id = _ulid()
        moment = _now()
        statement_ct, structured_ct, dek = self.memory._seal_new(ns, record_id, STATEMENT, structured, None)
        lar_secrets.put_shred_key(self.conn, ns, key_id, dek, self.kek)
        if previous is not None:
            self.conn.execute(
                """
                UPDATE lar.memory_records
                SET status = 'superseded',
                    valid_to = %s,
                    superseded_by = %s,
                    supersession_reason = 'changed_in_world'
                WHERE id = %s AND ns = %s AND status = 'proposed'
                """,
                (moment, record_id, previous["id"], ns),
            )
        self.conn.execute(
            """
            INSERT INTO lar.memory_records (
              id, ns, lineage_id, version, kind, subject_refs, statement, structured,
              scope, privacy_class, sensitivity, source, authority, confidence,
              evidence_count, status, valid_from, supersedes, supersession_reason, key_id
            ) VALUES (
              %s, %s, %s, %s, 'bootstrap', '{}', %s, %s::jsonb,
              'owner', 'local_only', 'personal', %s::jsonb, 'owner_stated', 0.8,
              1, 'proposed', %s, %s, %s, %s
            )
            """,
            (
                record_id,
                ns,
                lineage_for(ns),
                version,
                statement_ct,
                json.dumps(structured_ct),
                json.dumps({"type": "owner"}),
                moment,
                previous["id"] if previous else None,
                "changed_in_world" if previous else None,
                key_id,
            ),
        )
        # The memory event schema requires a ULID lineage. bootstrap:<ns> stays
        # on the row. lar.bootstrap.* carries the version instead.
        return record_id

    def _write_card(self, ns: str, version: int, structured: dict[str, Any]) -> tuple[str, str]:
        card_id = _ulid()
        body_id = _ulid()
        page = {
            "title": "here is what I think I know",
            "version": version,
            "sections": structured["sections"],
        }
        _insert_body(self.conn, ns, body_id, card_id, json.dumps(page).encode("utf-8"), self.kek)
        _upsert_card(
            self.conn,
            {
                "card_id": card_id,
                "ns": ns,
                "run_id": None,
                "kind": "notice",
                "state": "needs_you",
                "title_code": "bootstrap.review",
                "body_ref": f"lar://card_bodies/{body_id}",
                "content_trust": "trusted",
                "motion": "attention_once",
                "updated_seq": 1,
                "updated_at": _stamp(_now()),
            },
        )
        return card_id, body_id

    def _body_id(self, ns: str, card_id: str) -> str | None:
        row = self.conn.execute(
            "SELECT card->>'body_ref' FROM lar.cards WHERE card_id = %s AND ns = %s",
            (card_id, ns),
        ).fetchone()
        if row is None or not row[0]:
            return None
        ref = str(row[0])
        prefix = "lar://card_bodies/"
        if not ref.startswith(prefix):
            return None
        return ref[len(prefix):]

    def _suggestion(self, ns: str) -> str:
        run = self._latest(ns)
        if run is None:
            return "nothing proposed yet"
        opened = self.memory._load_public(ns, run["memory_id"])
        rhythm = ((opened.get("structured") or {}).get("sections") or {}).get("rhythm") or {}
        if rhythm.get("skipped") or "quiet_start" not in rhythm:
            return "no quiet hours yet"
        return f"quiet hours {rhythm['quiet_start']}-{rhythm['quiet_end']}"

    def _next_version(self, ns: str) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(MAX(version), 0) FROM lar.bootstrap_runs WHERE ns = %s",
            (ns,),
        ).fetchone()
        return int(row[0]) + 1

    def _bootstrap_row(self, ns: str, version: int) -> dict[str, Any] | None:
        if version < 1:
            return None
        row = self.conn.execute(
            """
            SELECT id, lineage_id, version, authority, privacy_class, sensitivity, status
            FROM lar.memory_records
            WHERE ns = %s AND lineage_id = %s AND version = %s
            """,
            (ns, lineage_for(ns), version),
        ).fetchone()
        if row is None:
            return None
        return {
            "id": row[0],
            "lineage_id": row[1],
            "version": int(row[2]),
            "authority": row[3],
            "privacy_class": row[4],
            "sensitivity": row[5],
            "status": row[6],
        }

    def _latest(self, ns: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT id, version, memory_id, status, outward_use, card_id
            FROM lar.bootstrap_runs
            WHERE ns = %s AND status <> 'retracted'
            ORDER BY version DESC
            LIMIT 1
            """,
            (ns,),
        ).fetchone()
        if row is None:
            return None
        return {
            "id": row[0],
            "version": int(row[1]),
            "memory_id": row[2],
            "status": row[3],
            "outward_use": bool(row[4]),
            "card_id": row[5],
        }

    def _run_version(self, ns: str, version: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT id, version, memory_id, status, outward_use, card_id
            FROM lar.bootstrap_runs
            WHERE ns = %s AND version = %s
            """,
            (ns, version),
        ).fetchone()
        if row is None:
            return None
        return {
            "id": row[0],
            "version": int(row[1]),
            "memory_id": row[2],
            "status": row[3],
            "outward_use": bool(row[4]),
            "card_id": row[5],
        }

    def _retract_derived(self, ns: str, kind: str, record_id: str, lineage_id: str | None) -> None:
        if kind == "memory" and lineage_id:
            self.memory.retract(ns, lineage_id)
            return
        if kind == "edge":
            self.conn.execute("SELECT set_config('lar.edge_confirm', 'confirmed', true)")
            self.conn.execute(
                """
                UPDATE lar.relationship_edges
                SET status = 'retracted', valid_to = COALESCE(valid_to, now())
                WHERE id = %s AND ns = %s AND status = 'proposed'
                """,
                (record_id, ns),
            )
            return
        if kind == "source":
            self.conn.execute("SELECT set_config('lar.clearance', 'secret', true)")
            self.conn.execute(
                """
                UPDATE lar.source_onboarding
                SET state = 'ABANDONED', samples_discarded = true, updated_at = now()
                WHERE id = %s AND ns = %s
                  AND state IN (
                    'REQUESTED', 'IDENTIFIED', 'CREDENTIALS_PENDING', 'SANDBOX_TESTING',
                    'SCOPE_REVIEW', 'PROPOSED', 'CONFIRMED'
                  )
                """,
                (record_id, ns),
            )
            return

    def _tombstone_memory(self, ns: str, memory_id: str) -> None:
        row = self.conn.execute(
            """
            SELECT id, key_id, status
            FROM lar.memory_records
            WHERE id = %s AND ns = %s
            """,
            (memory_id, ns),
        ).fetchone()
        if row is None or row[2] == "retracted":
            return
        statement_ct, structured_ct = self.memory._seal_existing(ns, row[0], row[1], TOMBSTONE, {})
        self.conn.execute(
            """
            UPDATE lar.memory_records
            SET statement = %s,
                structured = %s::jsonb,
                status = 'retracted',
                valid_to = COALESCE(valid_to, now()),
                embedding_id = NULL
            WHERE id = %s AND ns = %s
            """,
            (statement_ct, json.dumps(structured_ct), memory_id, ns),
        )
