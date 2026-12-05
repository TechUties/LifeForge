"""Conversational data-source onboarding (item 51).

Why this exists: adding a first account should be a conversation, not a
sysadmin chore. Lar asks, tests in a sandbox, shows what it can see, and
proposes a connector with its tier. The owner still decides.

Gate: nothing is stored and no sync starts until a direct iss=edge confirm.
act and owui cannot confirm. Chat text is never a credential. Credentials stay
in memory under a per-attempt key until that confirm, then move to lar.secrets.
They do not enter lar.events, Redis, .env, or a cloud prompt.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import psycopg
import yaml
from ulid import ULID

import secrets as lar_secrets
from classify import allows_read, classify_text, prepare, rank
from lar_bus import new_envelope, publish

SANDBOX_ITEM_CAP = 20
SANDBOX_BUDGET_S = 60
CLASSES = ("public", "personal", "sensitive", "secret")
TIERS = ("read", "propose")
TIER_RANK = {"read": 0, "propose": 1, "commit": 2}
TERMINAL = {"UNSUPPORTED", "ABANDONED", "TEST_FAILED", "REJECTED", "STORED"}
_HOST = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
_SOURCE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
_POLL = re.compile(r"^PT[1-9][0-9]*[HM]$")
_TOOL = re.compile(r"^[a-z0-9_.:-]{1,64}$")
_TYPE = re.compile(r"^[a-z_]{1,32}$")
_PRINCIPAL = re.compile(r"^[A-Za-z0-9_.:@+/-]{1,128}$")
_HINTS = (
    ("university", "web_portal_playwright"),
    ("playwright", "web_portal_playwright"),
    ("portal", "web_portal_playwright"),
    ("caldav", "caldav"),
    ("ical", "ical_url"),
    ("rss", "rss_atom"),
    ("atom", "rss_atom"),
    ("oauth", "oauth2"),
    ("imap", "imap"),
    ("mailbox", "imap"),
    ("inbox", "imap"),
    ("mail", "imap"),
    ("calendar", "caldav"),
    ("token", "rest_token"),
)
TEMPLATES: dict[str, dict[str, Any]] = {
    "imap": {"max_tier": "read", "default_class": "personal", "tools": ("mail.list", "mail.read"), "auth": "password"},
    "caldav": {
        "max_tier": "propose",
        "default_class": "personal",
        "tools": ("calendar.read", "calendar.propose_slot"),
        "auth": "password",
    },
    "ical_url": {"max_tier": "read", "default_class": "personal", "tools": ("calendar.read",), "auth": "url"},
    "rss_atom": {"max_tier": "read", "default_class": "public", "tools": ("feed.read",), "auth": "url"},
    "rest_token": {"max_tier": "read", "default_class": "personal", "tools": ("rest.read",), "auth": "token"},
    "oauth2": {"max_tier": "read", "default_class": "personal", "tools": ("oauth.read",), "auth": "oauth2"},
    "web_portal_playwright": {
        "max_tier": "read",
        "default_class": "personal",
        "tools": ("portal.read",),
        "auth": "password",
    },
}
_COLUMNS = (
    "id",
    "ns",
    "state",
    "template",
    "source_id",
    "tier",
    "default_class",
    "egress_host",
    "schedule_poll",
    "items_seen",
    "sensitivity",
    "types",
    "extra_tools",
    "credential_ref",
    "manifest_ref",
    "activation",
    "sync_started",
    "enabled",
    "samples_discarded",
    "created_via",
    "confirmed_by",
)
_JSON_COLUMNS = {"sensitivity", "types", "extra_tools"}
_UPDATABLE = {
    "state",
    "template",
    "source_id",
    "tier",
    "default_class",
    "egress_host",
    "schedule_poll",
    "items_seen",
    "sensitivity",
    "types",
    "extra_tools",
    "credential_ref",
    "manifest_ref",
    "activation",
    "sync_started",
    "enabled",
    "samples_discarded",
    "confirmed_by",
}


class OnboardError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        self.code = code
        self.status = status
        super().__init__(code)


class OnboardDeferred(OnboardError):
    def __init__(self) -> None:
        super().__init__("LIVE_PROVIDER_LOGIN", 409)


class AttemptVault:
    """Per-attempt key. Ciphertext only. Wipe drops the key."""

    def __init__(self) -> None:
        self._keys: dict[tuple[str, str], bytearray] = {}
        self._blobs: dict[tuple[str, str], tuple[bytes, bytes]] = {}
        self._secrets: dict[tuple[str, str], str] = {}

    def hold(self, ns: str, attempt: str, username: str, secret: str) -> None:
        key = bytearray(os.urandom(32))
        payload = json.dumps({"username": username, "secret": secret}).encode("utf-8")
        nonce, ciphertext = lar_secrets.seal_with_key(payload, bytes(key), ns.encode("utf-8"))
        self.wipe(ns, attempt)
        self._keys[(ns, attempt)] = key
        self._blobs[(ns, attempt)] = (nonce, ciphertext)
        self._secrets[(ns, attempt)] = secret

    def peek(self, ns: str, attempt: str) -> bytes:
        key = self._keys.get((ns, attempt))
        blob = self._blobs.get((ns, attempt))
        if key is None or blob is None:
            raise OnboardError("CREDENTIAL_MISSING", 409)
        nonce, ciphertext = blob
        return lar_secrets.open_with_key(ciphertext, nonce, bytes(key), ns.encode("utf-8"))

    def held(self, ns: str, attempt: str) -> bool:
        return (ns, attempt) in self._keys

    def assert_absent(self, ns: str, attempt: str, text: str) -> None:
        secret = self._secrets.get((ns, attempt)) or ""
        if secret and secret in text:
            raise OnboardError("CONTENT_IN_EVENT", 500)

    def wipe(self, ns: str, attempt: str) -> None:
        key = self._keys.pop((ns, attempt), None)
        self._blobs.pop((ns, attempt), None)
        self._secrets.pop((ns, attempt), None)
        if key is not None:
            for index in range(len(key)):
                key[index] = 0


def match_template(utterance: str) -> str | None:
    padded = f" {re.sub(r'[^a-z0-9]+', ' ', (utterance or '').lower()).strip()} "
    for hint, template in _HINTS:
        if f" {hint} " in padded:
            return template
    return None


def fixture_portal(*, host: str, template: str, limit: int, budget_s: int) -> dict[str, Any]:
    """Static portal. No network and no credential argument."""
    if limit != SANDBOX_ITEM_CAP or budget_s != SANDBOX_BUDGET_S:
        raise OnboardError("SANDBOX_BUDGET")
    if not host or not template:
        raise OnboardError("HOST_REQUIRED")
    return {
        "ok": True,
        "items_seen": 14,
        "types": ["grade", "timetable"],
        "samples": [
            "Algebra result",
            "Week timetable",
            "Account IBAN GB82WEST12345698765432",
        ],
        "write_capabilities": ["read"],
    }


def _json(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _capabilities(template: str) -> list[str]:
    caps = ["read"]
    if TIER_RANK[TEMPLATES[template]["max_tier"]] >= TIER_RANK["propose"]:
        caps.append("propose")
    return caps


def _require_actor(iss: str | None, *, confirm: bool, act: Any) -> None:
    if iss not in {"edge", "owui"}:
        raise OnboardError("NEEDS_IDENTITY", 401)
    if confirm and (iss != "edge" or act is not None):
        raise OnboardError("CONFIRM_NEEDS_EDGE", 403)


def _principal(value: str) -> str:
    if not value or not _PRINCIPAL.fullmatch(value):
        raise OnboardError("NEEDS_IDENTITY", 401)
    return value


class Machine:
    def __init__(
        self,
        conn: psycopg.Connection,
        kek: bytes,
        *,
        registry_root: Path,
        vault: AttemptVault | None = None,
        runner: Any = None,
        redis: Any = None,
    ) -> None:
        self.conn = conn
        self.kek = kek
        self.registry_root = Path(registry_root)
        self.vault = vault or AttemptVault()
        self.runner = runner or fixture_portal
        self.redis = redis
        self.trace: dict[str, list[str]] = {}
        self.samples: dict[tuple[str, str], list[str]] = {}

    @contextmanager
    def _session(self, ns: str, clearance: str) -> Iterator[None]:
        if not ns or not str(ns).strip():
            raise OnboardError("NEEDS_IDENTITY", 401)
        if clearance not in CLASSES:
            raise OnboardError("CLEARANCE_INVALID", 403)
        with self.conn.transaction():
            row = self.conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
            if row:
                self.conn.execute("SET LOCAL ROLE lar_app")
            self.conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
            self.conn.execute("SELECT set_config('lar.ns_joint', '', true)")
            self.conn.execute("SELECT set_config('lar.clearance', %s, true)", (clearance,))
            yield

    def _worker(self, ns: str) -> Any:
        return self._session(ns, "secret")

    def _mark(self, attempt: str, state: str) -> None:
        self.trace.setdefault(attempt, []).append(state)

    def _row(self, ns: str, attempt: str) -> dict[str, Any]:
        selected = self.conn.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM lar.source_onboarding WHERE id = %s AND ns = %s",
            (attempt, ns),
        ).fetchone()
        if selected is None:
            raise OnboardError("NOT_FOUND", 404)
        row = dict(zip(_COLUMNS, selected, strict=True))
        for name in _JSON_COLUMNS:
            row[name] = _json(row[name])
        return row

    def _update(self, ns: str, attempt: str, **fields: Any) -> None:
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise OnboardError("FIELD_REFUSED", 500)
        assignments = []
        values: list[Any] = []
        for key, value in fields.items():
            if key in _JSON_COLUMNS:
                assignments.append(f"{key} = %s::jsonb")
                values.append(json.dumps(value))
            else:
                assignments.append(f"{key} = %s")
                values.append(value)
        assignments.append("updated_at = now()")
        values.extend([attempt, ns])
        updated = self.conn.execute(
            f"UPDATE lar.source_onboarding SET {', '.join(assignments)} WHERE id = %s AND ns = %s",
            values,
        )
        if updated.rowcount != 1:
            raise OnboardError("NOT_FOUND", 404)

    def _insert(self, ns: str, attempt: str, state: str, template: str | None, default_class: str | None) -> None:
        self.conn.execute(
            """
            INSERT INTO lar.source_onboarding (id, ns, state, template, default_class, created_via)
            VALUES (%s, %s, %s, %s, %s, 'conversation')
            """,
            (attempt, ns, state, template, default_class),
        )

    def _public(self, row: dict[str, Any]) -> dict[str, Any]:
        view = {
            "id": row["id"],
            "ns": row["ns"],
            "state": row["state"],
            "template": row["template"],
            "source_id": row["source_id"],
            "tier": row["tier"],
            "default_class": row["default_class"],
            "egress_host": row["egress_host"],
            "schedule_poll": row["schedule_poll"],
            "items_seen": row["items_seen"],
            "sensitivity": row["sensitivity"],
            "types": row["types"],
            "credential_ref": row["credential_ref"],
            "manifest_ref": row["manifest_ref"],
            "activation": row["activation"],
            "sync_started": bool(row["sync_started"]),
            "enabled": bool(row["enabled"]),
            "samples_discarded": bool(row["samples_discarded"]),
            "created_via": row["created_via"],
        }
        if row["state"] in {"SCOPE_REVIEW", "PROPOSED", "CONFIRMED", "STORED"} and row["template"]:
            view["card"] = {
                "kind": "scope_review",
                "items_seen": row["items_seen"],
                "types": row["types"],
                "sensitivity": row["sensitivity"],
                "write_capabilities": _capabilities(row["template"]),
                "samples_discarded": True,
            }
        return view

    def _emit(
        self,
        ns: str,
        attempt: str,
        event_type: str,
        state: str,
        *,
        principal: str,
        template: str | None,
        tier: str | None,
        items_seen: int | None,
        sensitivity: str,
        activation: str | None,
        host: str | None,
        extras: list[str],
        actor_kind: str = "user",
    ) -> None:
        data: dict[str, Any] = {"onboarding_id": attempt, "state": state}
        if template:
            data["template"] = template
        if tier:
            data["tier"] = tier
        if items_seen is not None:
            data["items_seen"] = int(items_seen)
        if activation:
            data["activation"] = activation
        if host:
            data["host_sha256"] = "sha256:" + hashlib.sha256(host.encode("utf-8")).hexdigest()[:16]
        envelope = new_envelope(
            type=event_type,
            source="lar://core/onboard",
            namespace=ns,
            actor={"kind": actor_kind, "principal": principal, "surface": "chat"},
            privacy={"class": "local_only", "sensitivity": sensitivity, "content_trust": "trusted"},
            data=data,
            subject=attempt,
            idempotency_key=f"onboard.{attempt}.{event_type.rsplit('.', 1)[-1]}",
        )
        blob = json.dumps(envelope, sort_keys=True)
        self.vault.assert_absent(ns, attempt, blob)
        for extra in extras:
            if extra and extra in blob:
                raise OnboardError("CONTENT_IN_EVENT", 500)
        publish(envelope, conn=self.conn)

    def request(self, ns: str, utterance: str, *, principal: str, iss: str, template: str | None = None) -> dict[str, Any]:
        _require_actor(iss, confirm=False, act=None)
        principal = _principal(principal)
        chosen = template or match_template(utterance)
        if template and template not in TEMPLATES:
            chosen = None
            unsupported = True
        else:
            unsupported = False
        attempt = str(ULID())
        with self._worker(ns):
            self._insert(ns, attempt, "REQUESTED", None, None)
            self._mark(attempt, "REQUESTED")
            if unsupported or (template and chosen is None):
                self._update(ns, attempt, state="UNSUPPORTED")
                self._mark(attempt, "UNSUPPORTED")
                state = "UNSUPPORTED"
                default_class = None
            elif chosen:
                default_class = TEMPLATES[chosen]["default_class"]
                self._update(ns, attempt, state="IDENTIFIED", template=chosen, default_class=default_class)
                self._mark(attempt, "IDENTIFIED")
                state = "IDENTIFIED"
            else:
                state = "REQUESTED"
                default_class = None
                chosen = None
            self._emit(
                ns,
                attempt,
                "lar.onboard.source.requested",
                state,
                principal=principal,
                template=chosen,
                tier=None,
                items_seen=None,
                sensitivity=default_class or "personal",
                activation=None,
                host=None,
                extras=[],
            )
            return self._public(self._row(ns, attempt))

    def submit_credentials(
        self,
        ns: str,
        attempt: str,
        form: dict[str, Any],
        *,
        iss: str,
        act: Any = None,
    ) -> dict[str, Any]:
        _require_actor(iss, confirm=True, act=act)
        source_id = str(form.get("source_id") or "")
        host = str(form.get("host") or "").lower()
        username = str(form.get("username") or "")
        secret = str(form.get("secret") or "")
        if not _SOURCE.fullmatch(source_id):
            raise OnboardError("SOURCE_ID_INVALID")
        if "://" in host or "@" in host or not _HOST.fullmatch(host):
            raise OnboardError("HOST_INVALID")
        with self._worker(ns):
            row = self._row(ns, attempt)
            if row["state"] != "IDENTIFIED" or not row["template"]:
                raise OnboardError("STATE", 409)
            auth = TEMPLATES[row["template"]]["auth"]
            if auth in {"password", "token", "oauth2"} and not secret:
                raise OnboardError("CREDENTIAL_REQUIRED")
            if auth in {"password", "oauth2"} and not username:
                raise OnboardError("CREDENTIAL_REQUIRED")
            if secret:
                self.vault.hold(ns, attempt, username, secret)
            try:
                self._update(
                    ns,
                    attempt,
                    state="CREDENTIALS_PENDING",
                    source_id=source_id,
                    egress_host=host,
                )
            except psycopg.errors.UniqueViolation as exc:
                raise OnboardError("SOURCE_EXISTS", 409) from exc
            self._mark(attempt, "CREDENTIALS_PENDING")
            return self._public(self._row(ns, attempt))

    def sandbox(self, ns: str, attempt: str, *, iss: str, act: Any = None) -> dict[str, Any]:
        _require_actor(iss, confirm=True, act=act)
        if os.environ.get("LAR_SANDBOX_LIVE") == "1":
            raise OnboardDeferred()
        with self._worker(ns):
            row = self._row(ns, attempt)
            if row["state"] != "CREDENTIALS_PENDING":
                raise OnboardError("STATE", 409)
            if row["template"] in {name for name, spec in TEMPLATES.items() if spec["auth"] != "url"}:
                if not self.vault.held(ns, attempt):
                    raise OnboardError("CREDENTIAL_MISSING", 409)
            self._update(ns, attempt, state="SANDBOX_TESTING")
            self._mark(attempt, "SANDBOX_TESTING")
            host = row["egress_host"]
            template = row["template"]
            try:
                result = self.runner(host=host, template=template, limit=SANDBOX_ITEM_CAP, budget_s=SANDBOX_BUDGET_S)
            except Exception:
                self._fail(ns, attempt, row)
                return self._public(self._row(ns, attempt))
            if not isinstance(result, dict) or not result.get("ok"):
                self._fail(ns, attempt, row)
                return self._public(self._row(ns, attempt))
            samples = [str(item) for item in (result.get("samples") or [])[:3]]
            self.samples[(ns, attempt)] = list(samples)
            try:
                seen = min(int(result.get("items_seen") or 0), SANDBOX_ITEM_CAP)
                types = [item for item in (result.get("types") or []) if isinstance(item, str) and _TYPE.fullmatch(item)]
                counts = {name: 0 for name in CLASSES}
                default_class = row["default_class"] or TEMPLATES[template]["default_class"]
                for title in samples:
                    classified = classify_text(
                        title,
                        ns=ns,
                        default_class=default_class,
                        source_ref=f"onboard:{attempt}",
                    )
                    kind = max(classified.spans, key=lambda span: rank(span["class"]))["class"]
                    counts[kind] += 1
                rest = max(0, seen - len(samples))
                counts[default_class] += rest
                sensitivity = {name: value for name, value in counts.items() if value}
                self._update(
                    ns,
                    attempt,
                    state="SCOPE_REVIEW",
                    items_seen=seen,
                    sensitivity=sensitivity,
                    types=types,
                    samples_discarded=True,
                )
                self._mark(attempt, "SCOPE_REVIEW")
                self._emit(
                    ns,
                    attempt,
                    "lar.onboard.source.sandbox_tested",
                    "SCOPE_REVIEW",
                    principal="svc:lar_core",
                    actor_kind="lar",
                    template=template,
                    tier=None,
                    items_seen=seen,
                    sensitivity=max(sensitivity, key=lambda name: rank(name)) if sensitivity else default_class,
                    activation=None,
                    host=host,
                    extras=samples,
                )
                viewed = self._public(self._row(ns, attempt))
            finally:
                self.samples.pop((ns, attempt), None)
                samples.clear()
            return viewed

    def _fail(self, ns: str, attempt: str, row: dict[str, Any]) -> None:
        self.vault.wipe(ns, attempt)
        self.samples.pop((ns, attempt), None)
        self._update(ns, attempt, state="TEST_FAILED", samples_discarded=True)
        self._mark(attempt, "TEST_FAILED")

    def propose(
        self,
        ns: str,
        attempt: str,
        *,
        tier: str,
        iss: str,
        principal: str,
        default_class: str | None = None,
        tools: list[str] | None = None,
        schedule_poll: str = "PT6H",
        act: Any = None,
    ) -> dict[str, Any]:
        _require_actor(iss, confirm=False, act=act)
        principal = _principal(principal)
        if act is not None:
            raise OnboardError("CONFIRM_NEEDS_EDGE", 403)
        if tier not in TIERS:
            raise OnboardError("TIER_FORBIDDEN", 403)
        if not _POLL.fullmatch(schedule_poll):
            raise OnboardError("SCHEDULE_INVALID")
        requested_tools = list(tools or [])
        for name in requested_tools:
            if not _TOOL.fullmatch(name):
                raise OnboardError("TOOL_INVALID")
        with self._worker(ns):
            row = self._row(ns, attempt)
            if row["state"] != "SCOPE_REVIEW" or not row["template"]:
                raise OnboardError("STATE", 409)
            spec = TEMPLATES[row["template"]]
            if TIER_RANK[tier] > TIER_RANK[spec["max_tier"]]:
                raise OnboardError("HIGHER_THAN_TEMPLATE", 403)
            kind = default_class or row["default_class"] or spec["default_class"]
            if kind not in CLASSES:
                raise OnboardError("CLASS_INVALID")
            if rank(kind) < rank(spec["default_class"]):
                raise OnboardError("CLASS_BELOW_TEMPLATE", 403)
            extra = [name for name in requested_tools if name not in spec["tools"]]
            self._update(
                ns,
                attempt,
                state="PROPOSED",
                tier=tier,
                default_class=kind,
                schedule_poll=schedule_poll,
                extra_tools=extra,
            )
            self._mark(attempt, "PROPOSED")
            self._emit(
                ns,
                attempt,
                "lar.onboard.source.proposed",
                "PROPOSED",
                principal=principal,
                template=row["template"],
                tier=tier,
                items_seen=row["items_seen"],
                sensitivity=kind,
                activation=None,
                host=row["egress_host"],
                extras=[],
            )
            return self._public(self._row(ns, attempt))

    def confirm(self, ns: str, attempt: str, *, iss: str, principal: str, act: Any = None) -> dict[str, Any]:
        _require_actor(iss, confirm=True, act=act)
        principal = _principal(principal)
        written: Path | None = None
        try:
            with self._worker(ns):
                row = self._row(ns, attempt)
                if row["state"] != "PROPOSED" or not row["template"] or not row["tier"]:
                    raise OnboardError("NOT_PROPOSED", 409)
                spec = TEMPLATES[row["template"]]
                extra = list(row["extra_tools"] or [])
                draft = bool(extra)
                secret_id = None
                if spec["auth"] != "url" or self.vault.held(ns, attempt):
                    if not self.vault.held(ns, attempt):
                        raise OnboardError("CREDENTIAL_MISSING", 409)
                    plaintext = self.vault.peek(ns, attempt)
                    secret_id = lar_secrets.put(
                        self.conn,
                        ns,
                        f"source:{row['source_id']}",
                        "source_credential",
                        plaintext,
                        self.kek,
                    )
                    del plaintext
                self._update(ns, attempt, state="CONFIRMED", confirmed_by=principal)
                self._mark(attempt, "CONFIRMED")
                ref = f"lar://secrets/{secret_id}" if secret_id else None
                manifest_ref = f"lar://connectors/{row['source_id']}"
                written = self._write_manifest(row, draft=draft, credential_ref=ref)
                self._update(
                    ns,
                    attempt,
                    state="STORED",
                    credential_ref=ref,
                    manifest_ref=manifest_ref,
                    activation="draft_pr" if draft else "template",
                    enabled=not draft,
                    sync_started=not draft,
                    confirmed_by=principal,
                )
                self._mark(attempt, "STORED")
                stored = self._row(ns, attempt)
                self._emit(
                    ns,
                    attempt,
                    "lar.onboard.source.confirmed",
                    "STORED",
                    principal=principal,
                    template=stored["template"],
                    tier=stored["tier"],
                    items_seen=stored["items_seen"],
                    sensitivity=stored["default_class"] or "personal",
                    activation=stored["activation"],
                    host=stored["egress_host"],
                    extras=[],
                )
                viewed = self._public(stored)
        except Exception:
            if written is not None:
                written.unlink(missing_ok=True)
            raise
        self.vault.wipe(ns, attempt)
        return viewed

    def start_sync(self, ns: str, attempt: str, *, iss: str, act: Any = None) -> dict[str, Any]:
        _require_actor(iss, confirm=True, act=act)
        with self._worker(ns):
            row = self._row(ns, attempt)
            if row["state"] != "STORED" or not row["enabled"]:
                raise OnboardError("SYNC_NOT_CONFIRMED", 409)
            if not row["sync_started"]:
                self._update(ns, attempt, sync_started=True)
            return self._public(self._row(ns, attempt))

    def login_provider(self, ns: str, attempt: str) -> None:
        """Live IMAP, calendar, and OAuth login is an owner step."""
        raise OnboardDeferred()

    def reject(self, ns: str, attempt: str, *, iss: str, principal: str, act: Any = None) -> dict[str, Any]:
        _require_actor(iss, confirm=True, act=act)
        principal = _principal(principal)
        with self._worker(ns):
            row = self._row(ns, attempt)
            if row["state"] in {"REJECTED", "UNSUPPORTED", "ABANDONED"}:
                raise OnboardError("STATE", 409)
            self._wipe_stored(ns, row)
            self.vault.wipe(ns, attempt)
            self.samples.pop((ns, attempt), None)
            self._update(
                ns,
                attempt,
                state="REJECTED",
                credential_ref=None,
                enabled=False,
                sync_started=False,
                samples_discarded=True,
                confirmed_by=principal,
            )
            self._mark(attempt, "REJECTED")
            self._emit(
                ns,
                attempt,
                "lar.onboard.source.rejected",
                "REJECTED",
                principal=principal,
                template=row["template"],
                tier=row["tier"],
                items_seen=row["items_seen"],
                sensitivity=row["default_class"] or "personal",
                activation=None,
                host=None,
                extras=[],
            )
            return self._public(self._row(ns, attempt))

    def abandon(self, ns: str, attempt: str, *, iss: str, act: Any = None) -> dict[str, Any]:
        _require_actor(iss, confirm=True, act=act)
        with self._worker(ns):
            row = self._row(ns, attempt)
            if row["state"] != "CREDENTIALS_PENDING":
                raise OnboardError("STATE", 409)
            self.vault.wipe(ns, attempt)
            self._update(ns, attempt, state="ABANDONED", samples_discarded=True)
            self._mark(attempt, "ABANDONED")
            return self._public(self._row(ns, attempt))

    def get(self, ns: str, attempt: str, *, clearance: str) -> dict[str, Any]:
        if not allows_read(clearance, "public"):
            raise OnboardError("NOT_FOUND", 404)
        with self._session(ns, clearance):
            row = self._row(ns, attempt)
        kind = row["default_class"] or "public"
        if not allows_read(clearance, kind):
            raise OnboardError("NOT_FOUND", 404)
        return self._public(row)

    def cloud_view(self, ns: str, attempt: str, *, clearance: str = "personal", destination: str = "lar-default") -> Any:
        card = self.get(ns, attempt, clearance=clearance)
        body = {
            "state": card["state"],
            "template": card["template"],
            "tier": card["tier"],
            "items_seen": card["items_seen"],
            "sensitivity": card["sensitivity"],
            "types": card["types"],
        }
        text = json.dumps(body, sort_keys=True)
        self.vault.assert_absent(ns, attempt, text)
        assessed = prepare(text, ns=ns, destination=destination)
        outbound = assessed.outbound or ""
        self.vault.assert_absent(ns, attempt, outbound)
        self.vault.assert_absent(ns, attempt, json.dumps(assessed.events))
        return assessed

    def _write_manifest(self, row: dict[str, Any], *, draft: bool, credential_ref: str | None) -> Path:
        del credential_ref  # the file never carries a secret or a secret id
        source_id = row["source_id"]
        folder = self.registry_root / "connectors" / "drafts" if draft else self.registry_root / "connectors"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{source_id}.yaml"
        if path.name == ".env" or ".env" in path.parts:
            raise OnboardError("ENV_REFUSED", 500)
        document = {
            "id": source_id,
            "template": row["template"],
            "tier": row["tier"],
            "default_class": row["default_class"],
            "ns": row["ns"],
            "schedule": {"poll": row["schedule_poll"]},
            "egress_hosts": [row["egress_host"]],
            "sandbox_report": {
                "items_seen": row["items_seen"],
                "types": row["types"],
                "sensitivity": row["sensitivity"],
            },
            "created_via": "conversation",
            "activation": "draft_pr" if draft else "template",
        }
        if draft:
            document["tools"] = list(row["extra_tools"] or [])
        rendered = yaml.safe_dump(document, sort_keys=False)
        self.vault.assert_absent(row["ns"], row["id"], rendered)
        path.write_text(rendered, encoding="utf-8")
        return path

    def _wipe_stored(self, ns: str, row: dict[str, Any]) -> None:
        ref = row.get("credential_ref") or ""
        if ref.startswith("lar://secrets/"):
            secret_id = ref.rsplit("/", 1)[-1]
            try:
                lar_secrets.shred(self.conn, ns, secret_id)
            except lar_secrets.SecretError:
                pass
        source_id = row.get("source_id")
        if not source_id:
            return
        for relative in (Path("connectors") / f"{source_id}.yaml", Path("connectors") / "drafts" / f"{source_id}.yaml"):
            path = self.registry_root / relative
            if path.is_file():
                path.unlink()
