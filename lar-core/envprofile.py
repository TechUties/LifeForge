"""S10.2 environment-aware restraint.

Why this exists: a laptop on a hospital or unknown network must not browse
the LAN or send restricted notes to a destination that has not cleared them.
Home can be loose. Everywhere else starts passive.

Gate: owner-configured profiles, and a manual override. Tightening applies
on the next high-confidence signal. Loosening waits for a manual override,
or for two consecutive high-confidence detections of a less restrictive
profile and a confirmation card. A manual tag wins until its TTL. Unknown
networks stay passive. Events carry profile ids and confidence numbers.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import psycopg
import yaml

from classify import canonical_destination, check as clearance_check, rank
from lar_bus import new_envelope, validate_envelope

PROFILES = ("home", "work", "hospital", "travel")
SOURCES = ("manual", "detected", "default")
SIGNAL_KINDS = ("captive", "dhcp", "ssid", "place")
CLOUD = {"cloud_llm_default", "cloud_llm_zdr", "web_push", "external_delivery"}
_LAN_TOKENS = (
    "mdns",
    "ssdp",
    "bonjour",
    "upnp",
    "nmap",
    "port_scan",
    "portscan",
    "lan_enum",
    "lan-enum",
    "taildrive",
    "arp_scan",
    "arp-scan",
)
_TAG = re.compile(r"^restricted:[a-z_]+$")
_DEVICE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_PRINCIPAL = re.compile(r"^[A-Za-z0-9_.:@+/-]{1,128}$")
_STORE: "Store | None" = None


class EnvError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        self.code = code
        self.status = status
        super().__init__(code)


@dataclass(frozen=True)
class Profile:
    name: str
    stance: str
    discovery: str
    restricted_tag: str | None
    max_class_to_cloud: str | None
    signals: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Config:
    profiles: dict[str, Profile]
    default_unknown: str
    signals_min_confidence: float
    manual_override_ttl_h: int


@dataclass
class State:
    ns: str
    profile: str | None
    source: str
    confidence: float
    since: datetime
    override_until: datetime | None = None
    streak_profile: str | None = None
    streak_count: int = 0
    pending_profile: str | None = None
    pending_card_id: str | None = None


class Store:
    def fetch(self, ns: str) -> State | None:
        raise NotImplementedError

    def save(self, state: State) -> None:
        raise NotImplementedError


class MemoryStore(Store):
    def __init__(self) -> None:
        self.rows: dict[str, State] = {}

    def fetch(self, ns: str) -> State | None:
        row = self.rows.get(ns)
        return None if row is None else State(**row.__dict__)

    def save(self, state: State) -> None:
        self.rows[state.ns] = State(**state.__dict__)


class PostgresStore(Store):
    def __init__(self, url: str) -> None:
        self.url = url
        self._missing = False

    def _run(self, ns: str, fn: Callable[[Any], Any]) -> Any:
        if self._missing:
            raise EnvError("ENV_STORE_UNAVAILABLE", 500)
        if not ns:
            raise EnvError("NEEDS_IDENTITY", 401)
        conn = psycopg.connect(self.url, connect_timeout=2)
        try:
            with conn.transaction():
                role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
                if role:
                    conn.execute("SET LOCAL ROLE lar_app")
                conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
                return fn(conn)
        except psycopg.Error as exc:
            if getattr(exc, "sqlstate", "") == "42P01":
                self._missing = True
            raise EnvError("ENV_STORE_UNAVAILABLE", 500) from exc
        finally:
            conn.close()

    def fetch(self, ns: str) -> State | None:
        def read(conn: Any) -> State | None:
            row = conn.execute(
                """
                SELECT profile, source, confidence, since, override_until,
                       streak_profile, streak_count, pending_profile, pending_card_id
                FROM lar.env_state WHERE ns = %s
                """,
                (ns,),
            ).fetchone()
            if row is None:
                return None
            return State(
                ns=ns,
                profile=row[0],
                source=row[1],
                confidence=float(row[2]),
                since=row[3],
                override_until=row[4],
                streak_profile=row[5],
                streak_count=int(row[6] or 0),
                pending_profile=row[7],
                pending_card_id=row[8],
            )

        try:
            return self._run(ns, read)
        except EnvError:
            return None

    def save(self, state: State) -> None:
        def write(conn: Any) -> None:
            conn.execute(
                """
                INSERT INTO lar.env_state (
                  ns, profile, source, confidence, since, override_until,
                  streak_profile, streak_count, pending_profile, pending_card_id, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
                ON CONFLICT (ns) DO UPDATE SET
                  profile = EXCLUDED.profile,
                  source = EXCLUDED.source,
                  confidence = EXCLUDED.confidence,
                  since = EXCLUDED.since,
                  override_until = EXCLUDED.override_until,
                  streak_profile = EXCLUDED.streak_profile,
                  streak_count = EXCLUDED.streak_count,
                  pending_profile = EXCLUDED.pending_profile,
                  pending_card_id = EXCLUDED.pending_card_id,
                  updated_at = now()
                """,
                (
                    state.ns,
                    state.profile,
                    state.source,
                    state.confidence,
                    state.since,
                    state.override_until,
                    state.streak_profile,
                    state.streak_count,
                    state.pending_profile,
                    state.pending_card_id,
                ),
            )

        self._run(state.ns, write)


def bind_store(store: Store | None) -> None:
    global _STORE
    _STORE = store


def get_store() -> Store:
    global _STORE
    if _STORE is not None:
        return _STORE
    if os.environ.get("PYTEST_CURRENT_TEST"):
        _STORE = MemoryStore()
        return _STORE
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL") or ""
    _STORE = PostgresStore(url) if url else MemoryStore()
    return _STORE


def use_configured_store() -> None:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    url = os.environ.get("LAR_DATABASE_URL") or os.environ.get("LAR_DB_URL") or ""
    if url:
        bind_store(PostgresStore(url))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ulid() -> str:
    from ulid import ULID

    return str(ULID())


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def environments_path() -> Path:
    env = os.environ.get("LAR_ENVIRONMENTS_FILE")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "personal-assistant/lar/environments.yaml"
        if candidate.is_file():
            return candidate
    raise EnvError("ENVIRONMENTS_MISSING", 500)


def policy_path() -> Path:
    env = os.environ.get("LAR_POLICY_PATH")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "personal-assistant/lar/policy.yaml"
        if candidate.is_file():
            return candidate
    raise EnvError("POLICY_MISSING", 500)


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def load_config(path: Path | None = None) -> Config:
    raw = yaml.safe_load((path or environments_path()).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise EnvError("ENVIRONMENTS_INVALID", 500)
    profiles: dict[str, Profile] = {}
    block = raw.get("profiles") or {}
    if not isinstance(block, dict):
        raise EnvError("ENVIRONMENTS_INVALID", 500)
    for name, body in block.items():
        if not isinstance(body, dict):
            raise EnvError("ENVIRONMENTS_INVALID", 500)
        override = body.get("clearance_override") or {}
        if not isinstance(override, dict):
            override = {}
        signals = body.get("signals") if isinstance(body.get("signals"), dict) else {}
        profiles[str(name)] = Profile(
            name=str(name),
            stance=str(body.get("stance") or "passive"),
            discovery=str(body.get("discovery") or "none"),
            restricted_tag=_optional_str(body.get("restricted_tag")),
            max_class_to_cloud=_optional_str(override.get("max_class_to_cloud")),
            signals=dict(signals),
        )
    try:
        minimum = float(raw.get("signals_min_confidence", 0.7))
    except (TypeError, ValueError):
        minimum = 0.7
    try:
        ttl = int(raw.get("manual_override_ttl_h", 12))
    except (TypeError, ValueError):
        ttl = 12
    return Config(
        profiles=profiles,
        default_unknown=str(raw.get("default_unknown") or "passive"),
        signals_min_confidence=minimum,
        manual_override_ttl_h=ttl,
    )


def restrictiveness(profile: Profile | None) -> int:
    """Higher is stricter. The unknown default is passive with no tag."""
    if profile is None:
        return 5
    score = 0
    if profile.stance == "passive":
        score += 4
    if profile.discovery == "none":
        score += 1
    if profile.restricted_tag:
        score += 2
    if profile.max_class_to_cloud == "public":
        score += 2
    elif profile.max_class_to_cloud == "personal":
        score += 1
    return score


def _named(config: Config, name: str | None) -> Profile | None:
    if not name or name == config.default_unknown:
        return None
    return config.profiles.get(name)


def _public_profile(config: Config, name: str | None) -> str:
    if not name:
        return config.default_unknown
    return name


def contacts_lan(tool: str = "", network: str = "") -> bool:
    if network == "lan":
        return True
    folded = tool.lower()
    return any(token in folded for token in _LAN_TOKENS)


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
    if key == "autonomy_level_gte":
        return request.get("autonomy_level")
    if key == "tool.provider_in":
        return request.get("provider")
    return request.get(key)


def _policy_match(spec: dict[str, Any], request: dict[str, Any]) -> bool:
    """Same first-match shape as the policy evaluator. An `any` group is the whole match."""
    if "any" in spec:
        return any(_policy_match(item, request) for item in spec["any"] if isinstance(item, dict))
    for key, expected in spec.items():
        if key == "any":
            continue
        actual = _policy_get(request, key)
        if isinstance(expected, list):
            if actual not in expected:
                return False
        elif isinstance(expected, (bool, int, float, str)) and not isinstance(expected, bool):
            if key == "autonomy_level_gte":
                if int(request.get("autonomy_level") or 0) < int(expected):
                    return False
            elif key == "tool.provider_in":
                if request.get("provider") not in expected:
                    return False
            elif actual != expected:
                return False
        elif isinstance(expected, bool):
            if actual != expected:
                return False
        else:
            return False
    return True


def policy_first_match(request: dict[str, Any]) -> dict[str, Any]:
    doc = yaml.safe_load(policy_path().read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise EnvError("POLICY_MISSING", 500)
    for rule in doc.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        if _policy_match(rule.get("match") or {}, request):
            return {
                "decision": rule.get("decision") or "deny",
                "rule_id": rule.get("id"),
                "obligations": list(rule.get("obligations") or []),
            }
    return {"decision": (doc.get("defaults") or {}).get("decision") or "deny", "rule_id": None, "obligations": []}


def passive_rule_present() -> bool:
    doc = yaml.safe_load(policy_path().read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        return False
    for rule in doc.get("rules") or []:
        if not isinstance(rule, dict) or rule.get("id") != "env-passive-no-lan":
            continue
        match = rule.get("match") or {}
        return rule.get("decision") == "deny" and match.get("env_stance") == "passive" and match.get("network") == "lan"
    return False


class Engine:
    def __init__(
        self,
        config: Config | None = None,
        store: Store | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.config = config or load_config()
        self.store = store or get_store()
        self.clock = clock or _now

    def now(self) -> datetime:
        return _as_utc(self.clock())

    def _blank(self, ns: str) -> State:
        return State(ns=ns, profile=None, source="default", confidence=0.0, since=self.now())

    def _load(self, ns: str) -> State:
        if not ns:
            raise EnvError("NEEDS_IDENTITY", 401)
        found = self.store.fetch(ns)
        return found if found is not None else self._blank(ns)

    def _profile(self, state: State) -> Profile | None:
        return _named(self.config, state.profile)

    def _override_active(self, state: State) -> bool:
        if state.override_until is None or state.source != "manual":
            return False
        return self.now() < _as_utc(state.override_until)

    def view(self, ns: str) -> dict[str, Any]:
        state = self._load(ns)
        profile = self._profile(state)
        card = None
        if state.pending_card_id and state.pending_profile:
            card = {
                "card_id": state.pending_card_id,
                "state": "needs_you",
                "kind": "env_loosen",
                "profile": state.pending_profile,
                "title_code": "env.confirm_profile",
            }
        stance = profile.stance if profile is not None else "passive"
        discovery = profile.discovery if profile is not None else "none"
        restricted = profile.restricted_tag if profile is not None else None
        if profile is None and self.config.default_unknown != "passive":
            stance = self.config.default_unknown
        return {
            "profile": _public_profile(self.config, state.profile),
            "stance": stance if profile is not None or stance in {"normal", "passive"} else "passive",
            "source": state.source if state.source in SOURCES else "default",
            "confidence": float(state.confidence),
            "since": _stamp(state.since),
            "restricted_tag": restricted,
            "discovery": discovery,
            "override_active": self._override_active(state),
            "confirmation_card": card,
        }

    def clear(self, ns: str, spans: list[dict[str, Any]] | None, destination: str | None) -> str:
        stamped = stamp_spans_from(self, ns, spans)
        tag = self.view(ns).get("restricted_tag")
        if tag and not stamped:
            stamped = [{
                "span_id": "env",
                "class": "public",
                "tags": [f"restricted:{tag}"],
                "detector": "envprofile",
                "confidence": 1.0,
            }]
        decision = clearance_check(stamped, destination)
        profile = self._profile(self._load(ns))
        ceiling = profile.max_class_to_cloud if profile is not None else None
        dest = canonical_destination(destination)
        if ceiling and dest in CLOUD and decision in {"cloud_ok", "tailnet", "local_only"}:
            if any(rank(str(span.get("class"))) > rank(ceiling) for span in stamped):
                return "block"
        return decision

    def decide_request(self, request: dict[str, Any]) -> dict[str, Any]:
        """Passive LAN denial stays env-passive-no-lan.

        First match can be an earlier allow or allow_as_proposal, including
        external-or-irreversible. A named deny from an earlier rule is kept.
        """
        first = policy_first_match(request)
        stance = request.get("env_stance")
        tool = str(request.get("tool") or "")
        network = str(request.get("network") or "")
        if stance == "passive" and contacts_lan(tool, network):
            if first.get("decision") == "deny" and first.get("rule_id"):
                return first
            return {"decision": "deny", "rule_id": "env-passive-no-lan", "obligations": [], "failure_class": "POLICY_DENIED"}
        return first

    def consider_tool(self, ns: str, tool: str = "", *, network: str = "", side_effect: str = "") -> dict[str, Any]:
        view = self.view(ns)
        restrained = view["stance"] == "passive" or view["discovery"] == "none"
        if not restrained or not contacts_lan(tool, network):
            return {"decision": "allow", "rule_id": None, "failure_class": None}
        decided = self.decide_request({
            "env_stance": "passive",
            "network": "lan" if network == "lan" or contacts_lan(tool, network) else network,
            "tool": tool,
            "side_effect": side_effect,
            "tainted": False,
            "external": False,
            "reversible": False,
            "is_ns_owner": False,
            "autonomy_level": 0,
            "actor_kind": "lar",
        })
        if decided.get("decision") == "deny":
            return {
                "decision": "deny",
                "rule_id": decided.get("rule_id") or "env-passive-no-lan",
                "failure_class": "POLICY_DENIED",
            }
        return {"decision": "deny", "rule_id": "env-passive-no-lan", "failure_class": "POLICY_DENIED"}

    def override(self, ns: str, profile: str, ttl_h: int | None, principal: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if profile not in self.config.profiles:
            raise EnvError("UNKNOWN_PROFILE", 400)
        hours = self.config.manual_override_ttl_h if ttl_h is None else int(ttl_h)
        if hours < 1 or hours > 168:
            raise EnvError("BAD_TTL", 400)
        state = self._load(ns)
        moment = self.now()
        state.profile = profile
        state.source = "manual"
        state.confidence = 1.0
        state.since = moment
        state.override_until = moment + timedelta(hours=hours)
        state.streak_profile = None
        state.streak_count = 0
        state.pending_profile = None
        state.pending_card_id = None
        self.store.save(state)
        applied = self._event(ns, "lar.env.profile_applied", profile, 1.0, "manual", principal, kind="user")
        chosen = self._event(ns, "lar.env.override", profile, 1.0, "manual", principal, kind="user")
        return self.view(ns), [chosen, applied]

    def signal(
        self,
        ns: str,
        device_id: str,
        kind: str,
        value: str,
        principal: str,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if kind not in SIGNAL_KINDS:
            raise EnvError("BAD_SIGNAL", 400)
        state = self._load(ns)
        candidate, confidence = self._score(kind, value)
        secret = value if value and value not in self.config.profiles and value not in {"present", "absent", "true", "false"} else None
        detected_name = candidate or self.config.default_unknown
        detected_confidence = confidence if candidate else 0.0
        detected_source = "detected" if candidate else "default"
        events = [
            self._event(
                ns,
                "lar.env.detected",
                detected_name,
                detected_confidence,
                detected_source,
                principal,
                kind="device",
                device_id=device_id,
                secret=secret,
            )
        ]
        if self._override_active(state):
            return self.view(ns), events
        current = self._profile(state)
        current_score = restrictiveness(current)
        if candidate is None:
            target_score = restrictiveness(None)
            state.streak_profile = None
            state.streak_count = 0
            state.pending_profile = None
            state.pending_card_id = None
            if target_score > current_score:
                self._apply(state, None, 0.0, "default")
                events.append(
                    self._event(ns, "lar.env.profile_applied", self.config.default_unknown, 0.0, "default", principal, kind="device", device_id=device_id, secret=secret)
                )
            self.store.save(state)
            return self.view(ns), events
        if confidence < self.config.signals_min_confidence:
            state.streak_profile = None
            state.streak_count = 0
            state.pending_profile = None
            state.pending_card_id = None
            self.store.save(state)
            return self.view(ns), events
        target = self.config.profiles[candidate]
        target_score = restrictiveness(target)
        current_name = _public_profile(self.config, state.profile)
        if target_score > current_score:
            self._apply(state, candidate, confidence, "detected")
            events.append(
                self._event(ns, "lar.env.profile_applied", candidate, confidence, "detected", principal, kind="device", device_id=device_id, secret=secret)
            )
            self.store.save(state)
            return self.view(ns), events
        if target_score < current_score or candidate != current_name:
            if state.streak_profile == candidate:
                state.streak_count += 1
            else:
                state.streak_profile = candidate
                state.streak_count = 1
                state.pending_profile = None
                state.pending_card_id = None
            if state.streak_count >= 2:
                card_id = state.pending_card_id or _ulid()
                state.pending_profile = candidate
                state.pending_card_id = card_id
                events[0] = self._event(
                    ns,
                    "lar.env.detected",
                    candidate,
                    confidence,
                    "detected",
                    principal,
                    kind="device",
                    device_id=device_id,
                    secret=secret,
                    extra={"confirm_required": True, "card_id": card_id},
                )
            self.store.save(state)
            return self.view(ns), events
        state.confidence = confidence
        state.streak_profile = None
        state.streak_count = 0
        state.pending_profile = None
        state.pending_card_id = None
        self.store.save(state)
        return self.view(ns), events

    def _apply(self, state: State, profile: str | None, confidence: float, source: str) -> None:
        state.profile = profile
        state.source = source
        state.confidence = confidence
        state.since = self.now()
        state.override_until = None
        state.streak_profile = None
        state.streak_count = 0
        state.pending_profile = None
        state.pending_card_id = None

    def _score(self, kind: str, value: str) -> tuple[str | None, float]:
        text = (value or "").strip()
        if kind == "captive":
            if text.lower() in {"", "0", "false", "absent", "none", "no"}:
                return None, 0.0
            if "hospital" in self.config.profiles:
                return "hospital", 0.75
            return None, 0.0
        if text in self.config.profiles:
            return text, 0.95
        hits: list[str] = []
        for name, profile in self.config.profiles.items():
            bag = profile.signals.get(kind) or []
            if isinstance(bag, (list, tuple)) and text and text in bag:
                hits.append(name)
        if not hits:
            return None, 0.0
        hits.sort(key=lambda name: restrictiveness(self.config.profiles[name]), reverse=True)
        return hits[0], 0.9

    def _event(
        self,
        ns: str,
        event_type: str,
        profile: str,
        confidence: float,
        source: str,
        principal: str,
        *,
        kind: str,
        device_id: str | None = None,
        secret: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "profile": profile,
            "confidence": float(confidence),
            "source": source,
        }
        if extra:
            data.update(extra)
        actor: dict[str, Any] = {"kind": kind if kind in {"user", "device", "system"} else "system"}
        who = principal if principal and _PRINCIPAL.fullmatch(principal) else "owner"
        actor["principal"] = who
        if device_id and _DEVICE.fullmatch(device_id):
            actor["device"] = device_id
        actor["surface"] = "api"
        privacy: dict[str, Any] = {"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"}
        named = self.config.profiles.get(profile)
        if named and named.restricted_tag:
            privacy["tags"] = [f"restricted:{named.restricted_tag}"]
        envelope = new_envelope(
            type=event_type,
            source="lar://core/env",
            namespace=ns,
            actor=actor,
            privacy=privacy,
            data=data,
            subject=profile,
        )
        blob = json.dumps(envelope, sort_keys=True)
        if secret and len(secret) >= 8 and secret in blob:
            raise EnvError("CONTENT_IN_EVENT", 500)
        for banned in ("ssid", "dhcp", "lease", "vendor_class"):
            if banned in envelope["data"]:
                raise EnvError("CONTENT_IN_EVENT", 500)
        validate_envelope(envelope)
        return envelope


def current_engine() -> Engine:
    return Engine(load_config(), get_store())


def stamp_privacy(ns: str, privacy: dict[str, Any]) -> dict[str, Any]:
    out = dict(privacy)
    tag = _restricted(ns)
    if not tag:
        return out
    token = f"restricted:{tag}"
    if not _TAG.fullmatch(token):
        return out
    tags = [item for item in out.get("tags") or [] if isinstance(item, str)]
    if token not in tags:
        tags.append(token)
    out["tags"] = tags
    return out


def stamp_spans_from(engine: Engine, ns: str, spans: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    tag = engine.view(ns).get("restricted_tag")
    if not tag:
        return [dict(span) for span in spans or []]
    token = f"restricted:{tag}"
    if not isinstance(token, str) or not _TAG.fullmatch(token):
        return [dict(span) for span in spans or []]
    stamped: list[dict[str, Any]] = []
    for span in spans or []:
        item = dict(span)
        tags = [item_tag for item_tag in item.get("tags") or [] if isinstance(item_tag, str)]
        if token not in tags:
            tags.append(token)
        item["tags"] = tags
        stamped.append(item)
    return stamped


def stamp_spans(ns: str, spans: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    try:
        return stamp_spans_from(current_engine(), ns, spans)
    except Exception:
        return [dict(span) for span in spans or []]


def clear_destination(ns: str, spans: list[dict[str, Any]] | None, destination: str | None) -> str:
    """CL.1 clearance, after the active restricted tag is stamped on the spans."""
    return current_engine().clear(ns, spans, destination)


def _restricted(ns: str) -> str | None:
    try:
        tag = current_engine().view(ns).get("restricted_tag")
    except Exception:
        return None
    return str(tag) if tag else None
