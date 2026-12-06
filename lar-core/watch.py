"""External trigger monitoring (item 71).

Why this exists: a public page can move a deadline, and a single changed
page is not a reason to act. Lar may only propose a watchlist entry. The
owner sets status to active with a direct iss=edge token, and act never
confirms. A source change is a claim. It becomes a trigger only when at
least one independent source agrees: a different domain, or a second
official channel. Otherwise the owner gets a low-priority needs_you card
and no task. A trigger is a draft-then-confirm Vikunja proposal. It is
never an executed task.

Fetched pages are class public and content_trust untrusted. The entry
itself is personal. Obligation text, source URLs, extracted deadline
prose, and impact sentences stay on the card body or in these tables.
lar.watch.* events carry ids, counts, hashes, and timestamps.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from urllib.parse import urlparse

import psycopg
from ulid import ULID

from lar_bus import new_envelope, publish
from projector import _insert_body, _proposal_actions, _read_body, _upsert_card

CATEGORIES = frozenset({"tax", "regulatory", "insurance", "visa_permit", "school_calendar", "other"})
KINDS = frozenset({"official", "secondary"})
TOOLS = frozenset({"mcp_fetch", "mcp_playwright"})
EVENT_TYPES = frozenset({
    "lar.watch.entry_proposed",
    "lar.watch.entry_confirmed",
    "lar.watch.checked",
    "lar.watch.triggered",
})
PROPOSAL_TOOL = "vikunja.tasks_create"
EGRESS = "lar_egress"
EGRESS_PROXY = "http://lar_egress:3128"
TIER = "read"
_ID = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_SCHED = re.compile(r"^P(?:(\d+)W)?(?:(\d+)D)?(?:T(\d+)H)?$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_INTERNAL_HOSTS = frozenset({"172.20.0.32", "172.20.0.34", "mcp_fetch", "mcp_playwright"})
_ENDPOINTS = {
    "mcp_fetch": "http://172.20.0.32:3002/mcp",
    "mcp_playwright": "http://172.20.0.34:3000/mcp",
}
_TIER_FILES = {
    "mcp_fetch": "personal-assistant/lar/registry/tools/mcp/fetch.yaml",
    "mcp_playwright": "personal-assistant/lar/registry/tools/mcp/playwright.yaml",
}
_PROSE_KEYS = frozenset({
    "obligation",
    "impact",
    "impact_hint",
    "url",
    "source_url",
    "deadline",
    "extracted",
    "body",
    "content",
    "text",
    "title",
    "message",
    "summary",
})


class WatchError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _ulid() -> str:
    return str(ULID())


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _json(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _repo_root() -> str:
    env = os.environ.get("LAR_REPO_ROOT")
    if env:
        return env
    here = os.path.dirname(os.path.abspath(__file__))
    parent = os.path.dirname(here)
    if os.path.isdir(os.path.join(parent, "personal-assistant")):
        return parent
    return parent


def parse_schedule(text: str) -> timedelta:
    match = _SCHED.fullmatch(text or "")
    if match is None or not any(match.groups()):
        raise WatchError("bad_schedule")
    weeks = int(match.group(1) or 0)
    days = int(match.group(2) or 0)
    hours = int(match.group(3) or 0)
    span = timedelta(weeks=weeks, days=days, hours=hours)
    if span.total_seconds() <= 0:
        raise WatchError("bad_schedule")
    return span


def host_of(url: str) -> str:
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https" or not host or " " in url:
        raise WatchError("bad_url")
    return host


def registrable_domain(host: str) -> str:
    parts = [part for part in host.lower().rstrip(".").split(".") if part]
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return host.lower()


def tool_for(source: dict[str, Any]) -> str:
    if source.get("js") is True or source.get("renderer") == "playwright":
        return "mcp_playwright"
    return "mcp_fetch"


def tool_tier(tool: str) -> str:
    """Read the registry side_effect class. A watch check stays at tier read."""
    import yaml

    relative = _TIER_FILES.get(tool)
    if relative is None:
        return ""
    path = os.path.join(_repo_root(), relative)
    try:
        with open(path, encoding="utf-8") as handle:
            doc = yaml.safe_load(handle) or {}
    except OSError:
        return ""
    side = doc.get("side_effect") or {}
    return str(side.get("class") or "")


def normalize_sources(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not raw:
        raise WatchError("bad_source")
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise WatchError("bad_source")
        url = str(item.get("url") or "")
        kind = str(item.get("kind") or "")
        if kind not in KINDS:
            raise WatchError("bad_source")
        host = host_of(url)
        if url in seen:
            raise WatchError("bad_source")
        seen.add(url)
        source: dict[str, Any] = {"url": url, "kind": kind, "host": host}
        selector = item.get("selector")
        if selector is not None:
            if not isinstance(selector, str) or not selector or len(selector) > 200:
                raise WatchError("bad_source")
            source["selector"] = selector
        if item.get("js") is True or item.get("renderer") == "playwright":
            source["js"] = True
        source["tool"] = tool_for(source)
        found.append(source)
    return found


def allowlist_of(sources: list[dict[str, Any]]) -> list[str]:
    hosts: list[str] = []
    for source in sources:
        host = str(source.get("host") or host_of(str(source.get("url") or "")))
        if host not in hosts:
            hosts.append(host)
    return hosts


def independent(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """A different domain, or a second official channel."""
    if left.get("url") == right.get("url"):
        return False
    left_host = str(left.get("host") or "")
    right_host = str(right.get("host") or "")
    if registrable_domain(left_host) != registrable_domain(right_host):
        return True
    return left.get("kind") == "official" and right.get("kind") == "official"


def agreeing_independent(sources: list[dict[str, Any]]) -> bool:
    if len(sources) < 2:
        return False
    for index, left in enumerate(sources):
        for right in sources[index + 1 :]:
            if independent(left, right):
                return True
    return False


def plan_source(source: dict[str, Any], allowlist: list[str]) -> dict[str, Any]:
    """A real check names mcp_fetch or mcp_playwright, tier read, and lar_egress.

    The host allowlist is the entry's own hosts. This function does not dial.
    """
    tool = tool_for(source)
    host = str(source.get("host") or host_of(str(source["url"])))
    tier = tool_tier(tool)
    return {
        "tool": tool,
        "tier": tier if tier else "",
        "egress": EGRESS,
        "proxy": os.environ.get("HTTPS_PROXY") or EGRESS_PROXY,
        "url": source["url"],
        "host": host,
        "allowlist": list(allowlist),
        "kind": source.get("kind"),
    }


def production_decide(tool: str, url: str, host: str, allowlist: list[str]) -> dict[str, Any]:
    """Fail closed. A host outside the entry, a non-read tool, or a missing
    tunnel is deny or hold. Neither opens a route, so nothing is dialed.
    """
    if tool not in TOOLS or tool_tier(tool) != TIER:
        return {"decision": "deny", "open_route": False, "rule_id": "tier", "egress": EGRESS}
    if host not in allowlist:
        return {"decision": "deny", "open_route": False, "rule_id": "entry-allowlist", "egress": EGRESS}
    parsed = urlparse(url)
    if parsed.scheme != "https" or (parsed.hostname or "").lower().rstrip(".") != host:
        return {"decision": "deny", "open_route": False, "rule_id": "no-cleartext", "egress": EGRESS}
    if os.environ.get("LAR_EGRESS_PATH", "").strip() != "vpn_tunnel":
        return {"decision": "hold", "open_route": False, "rule_id": "path", "egress": EGRESS}
    return {"decision": "allow", "open_route": True, "rule_id": "entry-allowlist", "egress": EGRESS}


def _may_dial(decision: dict[str, Any], plan: dict[str, Any]) -> bool:
    name = str(decision.get("decision") or "")
    if name in {"deny", "hold"} or name not in {"allow", "warn"}:
        return False
    if decision.get("open_route") is not True:
        return False
    if plan.get("tier") != TIER or plan.get("tool") not in TOOLS:
        return False
    if plan.get("host") not in set(plan.get("allowlist") or []):
        return False
    return True


def _mcp_endpoint(tool: str) -> str | None:
    if tool == "mcp_fetch":
        url = os.environ.get("LAR_MCP_FETCH_URL") or _ENDPOINTS["mcp_fetch"]
    elif tool == "mcp_playwright":
        url = os.environ.get("LAR_MCP_PLAYWRIGHT_URL") or _ENDPOINTS["mcp_playwright"]
    else:
        return None
    host = (urlparse(url).hostname or "").lower()
    if host not in _INTERNAL_HOSTS:
        return None
    return url


def live_mcp_transport(plan: dict[str, Any]) -> dict[str, Any]:
    """Dial the MCP read tool only after an open lar_egress decision.

    lar_core does not join lar_egress_net and does not open the public host.
    mcp_fetch and mcp_playwright are the only dial targets, and only when
    the entry allowlist and the egress decision both allow the destination.
    """
    closed = {"dialed": False, "body": "", "extracted": {}}
    if not _may_dial(
        {"decision": plan.get("decision"), "open_route": plan.get("open_route")},
        plan,
    ):
        return closed
    endpoint = _mcp_endpoint(str(plan.get("tool") or ""))
    if endpoint is None:
        return closed
    payload = {
        "tool": plan["tool"],
        "tier": TIER,
        "egress": EGRESS,
        "proxy": plan.get("proxy") or EGRESS_PROXY,
        "url": plan["url"],
        "allow_hosts": list(plan.get("allowlist") or []),
    }
    import urllib.request

    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"content-type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        raw = response.read()
    text = raw.decode("utf-8", errors="replace")
    extracted: dict[str, Any] = {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict):
        inner = parsed.get("extracted")
        if isinstance(inner, dict):
            extracted = dict(inner)
        elif isinstance(parsed.get("deadline"), str):
            extracted = {"deadline": parsed["deadline"]}
        body = parsed.get("body")
        if isinstance(body, str):
            text = body
    if "deadline" not in extracted:
        found = re.search(r"\d{4}-\d{2}-\d{2}", text)
        if found:
            extracted["deadline"] = found.group(0)
    return {"dialed": True, "body": text, "extracted": extracted}


def _deadline(extracted: dict[str, Any] | None) -> str:
    if not extracted:
        return ""
    value = extracted.get("deadline")
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not _DATE.fullmatch(text):
        return ""
    return text


def _days_between(old: str, new: str) -> int | None:
    if not old or not new:
        return None
    try:
        start = datetime.strptime(old, "%Y-%m-%d").date()
        end = datetime.strptime(new, "%Y-%m-%d").date()
    except ValueError:
        return None
    return (end - start).days


def impact_sentence(old: str, new: str, hint: str) -> str:
    """Prose for the card body. It is not an event field."""
    delta = _days_between(old, new)
    if delta is not None and delta < 0:
        moved = f"deadline moved earlier by {-delta} days; "
    elif delta is not None and delta > 0:
        moved = f"deadline moved later by {delta} days; "
    else:
        moved = ""
    return f"{moved}{hint}".strip()


def _content_free(data: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for key, value in data.items():
        if key in _PROSE_KEYS or not isinstance(key, str):
            continue
        if isinstance(value, str) and ((" " in value) or value.startswith("http://") or value.startswith("https://")):
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            clean[key] = value
    return clean


def _assume(conn: psycopg.Connection, ns: str) -> None:
    if not ns:
        raise WatchError("namespace_required", 401)
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute("SELECT set_config('lar.ns_joint', '', true)")


def _emit(
    conn: psycopg.Connection,
    event_type: str,
    ns: str,
    data: dict[str, Any],
    *,
    subject: str,
    idempotency_key: str,
    actor_kind: str,
    trust: str,
    ui: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if event_type not in EVENT_TYPES and event_type != "lar.ui.card.needs_you":
        raise WatchError("bad_event", 500)
    envelope = new_envelope(
        type=event_type,
        source="lar://lar_core/watch",
        namespace=ns,
        actor={"kind": actor_kind, "principal": "svc:lar_core", "surface": "scheduler" if actor_kind == "scheduler" else "api"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": trust},
        data=_content_free(data),
        subject=subject,
        idempotency_key=idempotency_key,
        ui=ui,
    )
    blob = json.dumps(envelope, sort_keys=True)
    for needle in ("http://", "https://"):
        if needle in blob:
            raise WatchError("event_not_content_free", 500)
    publish(envelope, conn=conn)
    return envelope


class WatchStore:
    def __init__(
        self,
        conn: psycopg.Connection,
        *,
        kek: bytes,
        transport: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        decide: Callable[..., dict[str, Any]] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.conn = conn
        self.kek = kek
        self.transport = transport or live_mcp_transport
        self.decide = decide or production_decide
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def now(self) -> datetime:
        moment = self.clock()
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc)

    def propose(
        self,
        ns: str,
        fields: dict[str, Any],
        *,
        iss: str,
        principal: str,
    ) -> dict[str, Any]:
        category = str(fields.get("category") or "")
        if category not in CATEGORIES:
            raise WatchError("bad_category")
        obligation = str(fields.get("obligation") or "").strip()
        hint = str(fields.get("impact_hint") or "").strip()
        if not obligation or not hint:
            raise WatchError("bad_source")
        sources = normalize_sources(list(fields.get("sources") or []))
        schedule = str(fields.get("schedule") or "")
        parse_schedule(schedule)
        entry_id = str(fields.get("id") or _ulid())
        if not _ID.fullmatch(entry_id):
            raise WatchError("bad_id")
        proposed_by = "owner" if iss == "edge" else "lar"
        moment = self.now()
        card_id = _ulid()
        body_id = _ulid()
        hosts = allowlist_of(sources)
        with self.conn.transaction():
            _assume(self.conn, ns)
            self.conn.execute(
                """
                INSERT INTO lar.watchlist (
                  id, ns, category, obligation, sources, schedule, impact_hint,
                  status, proposed_by, class, allow_hosts, created_at
                ) VALUES (
                  %s, %s, %s, %s, %s::jsonb, %s, %s,
                  'proposed', %s, 'personal', %s::jsonb, %s
                )
                """,
                (
                    entry_id,
                    ns,
                    category,
                    obligation,
                    json.dumps(sources, separators=(",", ":"), sort_keys=True),
                    schedule,
                    hint,
                    proposed_by,
                    json.dumps(hosts),
                    moment,
                ),
            )
            _insert_body(
                self.conn,
                ns,
                body_id,
                card_id,
                json.dumps(
                    {"obligation": obligation, "impact_hint": hint, "sources": [item["url"] for item in sources]},
                    sort_keys=True,
                ).encode("utf-8"),
                self.kek,
            )
            _upsert_card(
                self.conn,
                {
                    "card_id": card_id,
                    "ns": ns,
                    "run_id": None,
                    "kind": "notice",
                    "state": "needs_you",
                    "title_code": "watch.entry_proposed",
                    "body_ref": f"lar://card_bodies/{body_id}",
                    "actions": [],
                    "motion": "attention_once",
                    "content_trust": "trusted",
                    "updated_seq": 1,
                    "updated_at": _stamp(moment),
                },
            )
            _emit(
                self.conn,
                "lar.ui.card.needs_you",
                ns,
                {"card_id": card_id, "kind": "notice", "state": "needs_you"},
                subject=card_id,
                idempotency_key=f"{card_id}.needs_you",
                actor_kind="lar",
                trust="trusted",
                ui={"card_id": card_id, "render": "log_only", "priority": "normal"},
            )
            _emit(
                self.conn,
                "lar.watch.entry_proposed",
                ns,
                {"entry_id": entry_id, "status": "proposed", "proposed_by": proposed_by},
                subject=entry_id,
                idempotency_key=f"watch.proposed.{entry_id}",
                actor_kind="lar",
                trust="trusted",
            )
        return {
            "id": entry_id,
            "ns": ns,
            "status": "proposed",
            "class": "personal",
            "proposed_by": proposed_by,
            "principal": principal,
            "card_id": card_id,
            "monitored": False,
        }

    def activate(self, ns: str, entry_id: str, *, iss: str, act: Any) -> dict[str, Any]:
        if iss != "edge" or act is not None:
            raise WatchError("CONFIRM_NEEDS_EDGE", 403)
        moment = self.now()
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._locked(entry_id)
            if row is None:
                raise WatchError("not_found", 404)
            if row["status"] != "active":
                self.conn.execute(
                    """
                    UPDATE lar.watchlist
                       SET status = 'active', confirmed_at = %s
                     WHERE id = %s AND ns = %s
                    """,
                    (moment, entry_id, ns),
                )
                _emit(
                    self.conn,
                    "lar.watch.entry_confirmed",
                    ns,
                    {"entry_id": entry_id, "status": "active", "confirmed_at": _stamp(moment)},
                    subject=entry_id,
                    idempotency_key=f"watch.confirmed.{entry_id}",
                    actor_kind="user",
                    trust="trusted",
                )
        view = self.get(ns, entry_id)
        view["monitored"] = True
        return view

    def pause(self, ns: str, entry_id: str, *, iss: str, act: Any) -> dict[str, Any]:
        if iss != "edge" or act is not None:
            raise WatchError("CONFIRM_NEEDS_EDGE", 403)
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._locked(entry_id)
            if row is None:
                raise WatchError("not_found", 404)
            self.conn.execute(
                "UPDATE lar.watchlist SET status = 'paused' WHERE id = %s AND ns = %s",
                (entry_id, ns),
            )
        view = self.get(ns, entry_id)
        view["monitored"] = False
        return view

    def get(self, ns: str, entry_id: str) -> dict[str, Any]:
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._by_id(entry_id)
        if row is None:
            raise WatchError("not_found", 404)
        return self._public(row)

    def check(self, ns: str, entry_id: str, *, force: bool = True) -> dict[str, Any]:
        moment = self.now()
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._locked(entry_id)
            if row is None:
                raise WatchError("not_found", 404)
            if row["status"] != "active":
                return {
                    "entry_id": entry_id,
                    "status": row["status"],
                    "class": "personal",
                    "monitored": False,
                    "dialed": False,
                    "checks": [],
                    "claim": None,
                    "proposal": None,
                    "task_created": False,
                }
            if not force and not self._due(row, moment):
                return {
                    "entry_id": entry_id,
                    "status": "active",
                    "class": "personal",
                    "monitored": True,
                    "dialed": False,
                    "checks": [],
                    "claim": None,
                    "proposal": None,
                    "task_created": False,
                    "skipped": "schedule",
                }
            outcome = self._check_locked(row, moment)
        return outcome

    def run_due(self, moment: datetime | None = None) -> list[dict[str, Any]]:
        """Scheduler entry. Lists active rows, then checks each under its ns."""
        now = moment or self.now()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        with self.conn.transaction():
            self.conn.execute("RESET ROLE")
            rows = self.conn.execute(
                """
                SELECT id, ns, schedule, last_checked_at, status
                FROM lar.watchlist
                WHERE status = 'active'
                """
            ).fetchall()
        due: list[tuple[str, str]] = []
        for entry_id, ns, schedule, last, status in rows:
            if status != "active":
                continue
            try:
                span = parse_schedule(str(schedule))
            except WatchError:
                continue
            if last is None or last <= now - span:
                due.append((str(ns), str(entry_id)))
        found = []
        for ns, entry_id in due:
            found.append(self.check(ns, entry_id, force=True))
        return found

    def _due(self, row: dict[str, Any], moment: datetime) -> bool:
        last = row.get("last_checked_at")
        if last is None:
            return True
        return last <= moment - parse_schedule(str(row["schedule"]))

    def _check_locked(self, row: dict[str, Any], moment: datetime) -> dict[str, Any]:
        ns = row["ns"]
        entry_id = row["id"]
        sources = list(_json(row["sources"]) or [])
        allowlist = [str(item) for item in (_json(row["allow_hosts"]) or allowlist_of(sources))]
        observations: list[dict[str, Any]] = []
        dialed_any = False
        for source in sources:
            seen = self._observe(row, source, allowlist, moment)
            observations.append(seen)
            dialed_any = dialed_any or bool(seen["dialed"])
        self.conn.execute(
            "UPDATE lar.watchlist SET last_checked_at = %s WHERE id = %s AND ns = %s",
            (moment, entry_id, ns),
        )
        _emit(
            self.conn,
            "lar.watch.checked",
            ns,
            {
                "entry_id": entry_id,
                "sources_checked": len(observations),
                "sources_changed": sum(1 for item in observations if item["deadline_changed"]),
                "sources_dialed": sum(1 for item in observations if item["dialed"]),
                "checked_at": _stamp(moment),
            },
            subject=entry_id,
            idempotency_key=f"watch.checked.{entry_id}.{_ulid()}",
            actor_kind="scheduler",
            trust="untrusted",
        )
        claim = self._claim(row, observations, moment)
        public_checks = [
            {
                "check_id": item["check_id"],
                "class": "public",
                "content_trust": "untrusted",
                "changed": item["changed"],
                "dialed": item["dialed"],
                "decision": item["decision"],
                "tool": item["tool"],
                "tier": TIER,
                "egress": EGRESS,
            }
            for item in observations
        ]
        return {
            "entry_id": entry_id,
            "status": "active",
            "class": "personal",
            "monitored": True,
            "dialed": dialed_any,
            "checks": public_checks,
            "claim": None if claim is None else claim["public"],
            "proposal": None if claim is None else claim["proposal"],
            "task_created": False,
        }

    def _observe(
        self,
        row: dict[str, Any],
        source: dict[str, Any],
        allowlist: list[str],
        moment: datetime,
    ) -> dict[str, Any]:
        plan = plan_source(source, allowlist)
        plan["tier"] = TIER if plan.get("tier") == TIER else plan.get("tier")
        decision = self.decide(plan["tool"], plan["url"], plan["host"], list(plan["allowlist"]))
        decision_name = str(decision.get("decision") or "deny")
        if decision_name not in {"allow", "deny", "hold", "warn"}:
            decision_name = "deny"
        open_route = _may_dial(decision, plan)
        plan["decision"] = decision_name
        plan["open_route"] = open_route
        fetched = {"dialed": False, "body": "", "extracted": {}}
        if open_route:
            fetched = self.transport(plan) or fetched
        dialed = bool(fetched.get("dialed")) and open_route
        if not open_route:
            dialed = False
        body = str(fetched.get("body") or "")
        extracted = dict(fetched.get("extracted") or {})
        if dialed and "deadline" not in extracted:
            found = re.search(r"\d{4}-\d{2}-\d{2}", body)
            if found:
                extracted["deadline"] = found.group(0)
        deadline = _deadline(extracted) if dialed else ""
        if not dialed:
            extracted = {}
            body = ""
        digest = _hash(body if dialed else "")
        previous = self._previous(row["ns"], row["id"], source["url"]) if dialed else None
        prev_deadline = ""
        prev_hash = ""
        prev_at = None
        if previous is not None:
            prev_hash = str(previous["content_hash"])
            prev_deadline = _deadline(_json(previous["extracted"]) or {})
            prev_at = previous["fetched_at"]
        changed = bool(previous is not None and prev_hash != digest)
        deadline_changed = bool(previous is not None and deadline and deadline != prev_deadline)
        check_id = _ulid()
        self.conn.execute(
            """
            INSERT INTO lar.watch_checks (
              id, ns, entry_id, source_url, source_kind, fetched_at, content_hash,
              extracted, changed, content_trust, class, tool, tier, egress,
              decision, dialed, host
            ) VALUES (
              %s, %s, %s, %s, %s, %s, %s,
              %s::jsonb, %s, 'untrusted', 'public', %s, 'read', 'lar_egress',
              %s, %s, %s
            )
            """,
            (
                check_id,
                row["ns"],
                row["id"],
                source["url"],
                source["kind"],
                moment,
                digest,
                json.dumps({"deadline": deadline} if deadline else {}, sort_keys=True),
                changed or deadline_changed,
                plan["tool"] if plan["tool"] in TOOLS else "mcp_fetch",
                decision_name if decision_name in {"allow", "deny", "hold", "warn"} else "deny",
                dialed,
                plan["host"],
            ),
        )
        return {
            "check_id": check_id,
            "url": source["url"],
            "host": plan["host"],
            "kind": source["kind"],
            "tool": plan["tool"],
            "decision": decision_name,
            "dialed": dialed,
            "changed": changed or deadline_changed,
            "deadline_changed": deadline_changed,
            "deadline": deadline,
            "content_hash": digest,
            "previous_hash": prev_hash,
            "previous_deadline": prev_deadline,
            "previous_at": prev_at,
        }

    def _previous(self, ns: str, entry_id: str, url: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT content_hash, extracted, fetched_at
            FROM lar.watch_checks
            WHERE ns = %s AND entry_id = %s AND source_url = %s AND dialed
            ORDER BY fetched_at DESC
            LIMIT 1
            """,
            (ns, entry_id, url),
        ).fetchone()
        if row is None:
            return None
        return {"content_hash": row[0], "extracted": row[1], "fetched_at": row[2]}

    def _claim(
        self,
        row: dict[str, Any],
        observations: list[dict[str, Any]],
        moment: datetime,
    ) -> dict[str, Any] | None:
        changed = [item for item in observations if item["deadline_changed"] and item["deadline"]]
        if not changed:
            return None
        deadline = str(changed[0]["deadline"])
        if any(item["deadline"] != deadline for item in changed):
            deadline = str(changed[0]["deadline"])
        agreeing = [
            item
            for item in observations
            if item["dialed"] and item["deadline"] and item["deadline"] == deadline
        ]
        # Prefer a deadline that the changed sources share when they disagree.
        shared = self._shared_deadline(changed, observations)
        if shared is not None:
            deadline = shared["deadline"]
            agreeing = shared["agreeing"]
        independent_ok = agreeing_independent(agreeing)
        primary = next(item for item in changed if item["deadline"] == deadline)
        old_hash = primary["previous_hash"] or _hash("")
        new_hash = primary["content_hash"]
        existing = self.conn.execute(
            """
            SELECT id, status, card_id, proposal_id, sources_agreeing
            FROM lar.watch_claims
            WHERE ns = %s AND entry_id = %s AND new_hash = %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (row["ns"], row["id"], new_hash),
        ).fetchone()
        if existing is not None and ((independent_ok and existing[1] == "triggered") or (not independent_ok and existing[1] == "needs_you")):
            proposal = None
            if existing[3]:
                proposal = {"id": existing[3], "status": "pending", "tool": PROPOSAL_TOOL, "executed": False}
            return {
                "public": {
                    "claim_id": existing[0],
                    "status": existing[1],
                    "sources_agreeing": int(existing[4]),
                    "card_id": existing[2],
                    "proposal_id": existing[3],
                },
                "proposal": proposal,
            }
        if independent_ok:
            return self._trigger(row, agreeing, primary, deadline, old_hash, new_hash, moment)
        return self._needs_you(row, agreeing, primary, deadline, old_hash, new_hash, moment)

    def _shared_deadline(
        self,
        changed: list[dict[str, Any]],
        observations: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        best: dict[str, Any] | None = None
        for item in changed:
            deadline = item["deadline"]
            agreeing = [
                other
                for other in observations
                if other["dialed"] and other["deadline"] == deadline
            ]
            if agreeing_independent(agreeing) and (best is None or len(agreeing) > len(best["agreeing"])):
                best = {"deadline": deadline, "agreeing": agreeing}
        return best

    def _needs_you(
        self,
        row: dict[str, Any],
        agreeing: list[dict[str, Any]],
        primary: dict[str, Any],
        deadline: str,
        old_hash: str,
        new_hash: str,
        moment: datetime,
    ) -> dict[str, Any]:
        ns = row["ns"]
        claim_id = _ulid()
        card_id = _ulid()
        body_id = _ulid()
        urls = [item["url"] for item in agreeing] or [primary["url"]]
        prose = {
            "obligation": row["obligation"],
            "impact": row["impact_hint"],
            "deadline": deadline,
            "sources": urls,
            "note": "One source changed and no independent source agrees.",
        }
        _insert_body(self.conn, ns, body_id, card_id, json.dumps(prose, sort_keys=True).encode("utf-8"), self.kek)
        _upsert_card(
            self.conn,
            {
                "card_id": card_id,
                "ns": ns,
                "run_id": None,
                "kind": "notice",
                "state": "needs_you",
                "title_code": "watch.verify",
                "body_ref": f"lar://card_bodies/{body_id}",
                "motion": "attention_once",
                "content_trust": "untrusted",
                "updated_seq": 1,
                "updated_at": _stamp(moment),
            },
        )
        self.conn.execute(
            """
            INSERT INTO lar.watch_claims (
              id, ns, entry_id, status, sources_agreeing, sources_checked,
              old_hash, new_hash, old_at, new_at, impact, card_id
            ) VALUES (%s, %s, %s, 'needs_you', %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                claim_id,
                ns,
                row["id"],
                len(agreeing),
                len(agreeing),
                old_hash,
                new_hash,
                primary["previous_at"],
                moment,
                row["impact_hint"],
                card_id,
            ),
        )
        _emit(
            self.conn,
            "lar.ui.card.needs_you",
            ns,
            {"card_id": card_id, "kind": "notice", "state": "needs_you"},
            subject=card_id,
            idempotency_key=f"{card_id}.needs_you",
            actor_kind="scheduler",
            trust="untrusted",
            ui={"card_id": card_id, "render": "log_only", "priority": "low"},
        )
        return {
            "public": {
                "claim_id": claim_id,
                "status": "needs_you",
                "sources_agreeing": len(agreeing),
                "card_id": card_id,
                "proposal_id": None,
            },
            "proposal": None,
        }

    def _trigger(
        self,
        row: dict[str, Any],
        agreeing: list[dict[str, Any]],
        primary: dict[str, Any],
        deadline: str,
        old_hash: str,
        new_hash: str,
        moment: datetime,
    ) -> dict[str, Any]:
        ns = row["ns"]
        claim_id = _ulid()
        card_id = _ulid()
        body_id = _ulid()
        proposal_id = _ulid()
        sentence = impact_sentence(primary["previous_deadline"], deadline, str(row["impact_hint"]))
        urls = [item["url"] for item in agreeing]
        prose = {
            "obligation": row["obligation"],
            "impact": sentence,
            "deadline": deadline,
            "sources": urls,
        }
        _insert_body(self.conn, ns, body_id, card_id, json.dumps(prose, sort_keys=True).encode("utf-8"), self.kek)
        arguments = {
            "entry_id": row["id"],
            "claim_id": claim_id,
            "data_ref": f"lar://watchlist/{row['id']}",
        }
        encoded = json.dumps(arguments, separators=(",", ":"), sort_keys=True)
        self.conn.execute(
            """
            INSERT INTO lar.proposals (
              id, ns, tool, arguments, arguments_hash, preview, principal,
              side_effect, external, reversible, status, expires_at
            ) VALUES (
              %s, %s, %s, %s::jsonb, %s, %s, %s,
              'proposal', true, false, 'pending', %s
            )
            """,
            (
                proposal_id,
                ns,
                PROPOSAL_TOOL,
                encoded,
                _hash(encoded),
                f"lar://watchlist/{row['id']}",
                "svc:lar_core",
                moment + timedelta(days=180),
            ),
        )
        _upsert_card(
            self.conn,
            {
                "card_id": card_id,
                "ns": ns,
                "run_id": None,
                "kind": "proposal",
                "state": "needs_you",
                "title_code": "watch.triggered",
                "body_ref": f"lar://card_bodies/{body_id}",
                "actions": _proposal_actions(proposal_id),
                "proposal_id": proposal_id,
                "motion": "attention_once",
                "content_trust": "untrusted",
                "updated_seq": 1,
                "updated_at": _stamp(moment),
            },
        )
        self.conn.execute(
            """
            INSERT INTO lar.watch_claims (
              id, ns, entry_id, status, sources_agreeing, sources_checked,
              old_hash, new_hash, old_at, new_at, impact, card_id, proposal_id
            ) VALUES (
              %s, %s, %s, 'triggered', %s, %s, %s, %s, %s, %s, %s, %s, %s
            )
            """,
            (
                claim_id,
                ns,
                row["id"],
                len(agreeing),
                len(agreeing),
                old_hash,
                new_hash,
                primary["previous_at"],
                moment,
                sentence,
                card_id,
                proposal_id,
            ),
        )
        _emit(
            self.conn,
            "lar.ui.card.needs_you",
            ns,
            {"card_id": card_id, "kind": "proposal", "state": "needs_you"},
            subject=card_id,
            idempotency_key=f"{card_id}.needs_you",
            actor_kind="scheduler",
            trust="untrusted",
            ui={"card_id": card_id, "render": "progressive", "priority": "normal"},
        )
        _emit(
            self.conn,
            "lar.watch.triggered",
            ns,
            {
                "entry_id": row["id"],
                "claim_id": claim_id,
                "sources_agreeing": len(agreeing),
                "sources_checked": len(agreeing),
                "old": old_hash,
                "new": new_hash,
                "checked_at": _stamp(moment),
                "old_at": _stamp(primary["previous_at"]) if primary["previous_at"] else "",
                "new_at": _stamp(moment),
            },
            subject=claim_id,
            idempotency_key=f"watch.triggered.{claim_id}",
            actor_kind="scheduler",
            trust="untrusted",
        )
        return {
            "public": {
                "claim_id": claim_id,
                "status": "triggered",
                "sources_agreeing": len(agreeing),
                "card_id": card_id,
                "proposal_id": proposal_id,
            },
            "proposal": {
                "id": proposal_id,
                "status": "pending",
                "tool": PROPOSAL_TOOL,
                "executed": False,
            },
        }

    def _locked(self, entry_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT id, ns, category, obligation, sources, schedule, impact_hint,
                   status, proposed_by, confirmed_at, class, allow_hosts, last_checked_at
            FROM lar.watchlist
            WHERE id = %s
            FOR UPDATE
            """,
            (entry_id,),
        ).fetchone()
        return self._row(row)

    def _by_id(self, entry_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT id, ns, category, obligation, sources, schedule, impact_hint,
                   status, proposed_by, confirmed_at, class, allow_hosts, last_checked_at
            FROM lar.watchlist
            WHERE id = %s
            """,
            (entry_id,),
        ).fetchone()
        return self._row(row)

    def _row(self, row: Any) -> dict[str, Any] | None:
        if row is None:
            return None
        confirmed = row[9]
        last = row[12]
        return {
            "id": row[0],
            "ns": row[1],
            "category": row[2],
            "obligation": row[3],
            "sources": _json(row[4]),
            "schedule": row[5],
            "impact_hint": row[6],
            "status": row[7],
            "proposed_by": row[8],
            "confirmed_at": confirmed,
            "class": row[10],
            "allow_hosts": _json(row[11]),
            "last_checked_at": last,
        }

    def _public(self, row: dict[str, Any]) -> dict[str, Any]:
        confirmed = row.get("confirmed_at")
        return {
            "id": row["id"],
            "ns": row["ns"],
            "category": row["category"],
            "status": row["status"],
            "class": row["class"],
            "proposed_by": row["proposed_by"],
            "confirmed_at": None if confirmed is None else _stamp(confirmed),
            "schedule": row["schedule"],
            "monitored": row["status"] == "active",
        }


def run_scheduled(
    moment: datetime | None = None,
    *,
    transport: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    decide: Callable[..., dict[str, Any]] | None = None,
    url: str | None = None,
    kek: bytes | None = None,
) -> list[dict[str, Any]]:
    """Called from the scheduler tick. Opens no route when the decision is closed."""
    target = url or os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL") or ""
    if not target:
        return []
    if kek is None:
        import secrets as lar_secrets

        kek = lar_secrets.load_kek()
    with psycopg.connect(target) as conn:
        store = WatchStore(conn, kek=kek, transport=transport, decide=decide, clock=None if moment is None else (lambda: moment))
        return store.run_due(moment)


def attach_scheduler(
    scheduler: Any,
    *,
    transport: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    decide: Callable[..., dict[str, Any]] | None = None,
) -> None:
    """The scheduler calls this hook from tick. serve() is left unchanged."""

    def _check(moment: datetime) -> None:
        try:
            run_scheduled(moment, transport=transport, decide=decide)
        except Exception as exc:
            errors = getattr(scheduler, "watch_errors", None)
            if not isinstance(errors, list):
                errors = []
                scheduler.watch_errors = errors
            errors.append(type(exc).__name__)

    scheduler.watch_check = _check


def read_card_body(conn: psycopg.Connection, ns: str, body_id: str, kek: bytes) -> bytes | None:
    return _read_body(conn, ns, body_id, kek)
