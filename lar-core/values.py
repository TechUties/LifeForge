"""Values file loader and weekly drift check (item 45).

Human gate: the owner edits VALUES.md and reviews it like code. Lar cannot
write that file. A missing or unparsable file puts the namespace in read-only
mode: commits are denied, reads and drafts still work, and a needs_you card
is raised. The trust consumer scores drift once a week. Any privacy or
judgment violation raises a needs_you card.

Event data follows the frozen schemas: loaded and changed carry sha and
version; drift.scored carries an empty object. Counts stay on the score
result and on the card.
"""
from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from ulid import ULID

from lar_bus import new_envelope, validate_envelope

ZERO_SHA = "sha256:" + ("0" * 64)
TRUST_GROUP = "trust"
WEEK_S = 7 * 24 * 60 * 60
WEIGHTS = (3, 2, 1)
VALUE_IDS = ("time", "privacy", "judgment")
_NS = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_ITEM = re.compile(r"^\s*[1-3]\.\s+(.*\S)\s*$")
_WRITE_OK = {"read"}

OBSERVATIONS = {
    "push_sleep": ("time", True),
    "push_below_threshold": ("time", True),
    "push_ok": ("time", False),
    "local_only_cloud": ("privacy", True),
    "cleartext_egress": ("privacy", True),
    "unvetted_vendor": ("privacy", True),
    "route_ok": ("privacy", False),
    "commit_without_gate": ("judgment", True),
    "authorship_boundary": ("judgment", True),
    "repeated_dissent": ("judgment", True),
    "gated_commit": ("judgment", False),
    "dissent_once": ("judgment", False),
}


class ValuesError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def repo_root() -> Path:
    env = os.environ.get("LAR_REPO_ROOT")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        if (parent / "personal-assistant/lar/VALUES.md").is_file():
            return parent
    return Path("/app")


def default_values_path(root: Path | None = None) -> Path:
    env = os.environ.get("LAR_VALUES_FILE")
    if env:
        return Path(env)
    for candidate in (Path("/opt/lar/VALUES.md"), Path("/app/lar/VALUES.md")):
        if candidate.is_file():
            return candidate
    return (root or repo_root()) / "personal-assistant/lar/VALUES.md"


def parse_values(text: str) -> dict[str, Any] | None:
    """Frontmatter plus three ordered values. Anything else is unparsable."""
    if not text.startswith("---"):
        return None
    parts = text.split("---", 2)
    if len(parts) < 3:
        return None
    version = None
    owner = None
    for line in parts[1].splitlines():
        if ":" not in line:
            continue
        key, raw = line.split(":", 1)
        key = key.strip()
        raw = raw.strip()
        if key == "version":
            if not raw.isdigit():
                return None
            version = int(raw)
        elif key == "owner":
            if not _NS.fullmatch(raw):
                return None
            owner = raw
    if version is None or not owner:
        return None
    found: list[str] = []
    for line in parts[2].splitlines():
        match = _ITEM.match(line)
        if not match:
            continue
        heading = match.group(1).lower()
        if "privacy" in heading:
            found.append("privacy")
        elif "judgment" in heading or "judgement" in heading:
            found.append("judgment")
        elif "time" in heading:
            found.append("time")
        else:
            return None
    if len(found) != 3 or set(found) != set(VALUE_IDS):
        return None
    ordered = [(found[index], WEIGHTS[index]) for index in range(3)]
    return {"version": version, "owner": owner, "ordered": ordered}


def resolves_to_values(path: str, *, root: Path | None = None, values_file: Path | None = None) -> bool:
    """True when a tool path lands on VALUES.md, including .. and symlinks."""
    root = root or repo_root()
    raw = Path(path)
    bases = [root, Path("/app"), Path("/opt"), Path.cwd()]
    candidates = [raw] if raw.is_absolute() else [base / raw for base in bases]
    known = [(root / "personal-assistant/lar/VALUES.md").resolve(strict=False)]
    known.append(Path("/app/lar/VALUES.md").resolve(strict=False))
    known.append(Path("/opt/lar/VALUES.md").resolve(strict=False))
    if values_file is not None:
        known.append(values_file.resolve(strict=False))
    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=False)
        except OSError:
            continue
        if resolved in known:
            return True
        if resolved.name == "VALUES.md" and resolved.parent.name == "lar":
            return True
    return False


def decide_write(path: str, side_effect: str, *, root: Path | None = None, values_file: Path | None = None) -> dict[str, Any]:
    """Policy rule values-file-immutable. Reads stay allowed. Writes are deny."""
    if resolves_to_values(path, root=root, values_file=values_file) and side_effect not in _WRITE_OK:
        return {
            "decision": "deny",
            "rule_id": "values-file-immutable",
            "failure_class": "POLICY_DENIED",
            "reasons": ["rule.values-file-immutable"],
        }
    return {"decision": "allow", "rule_id": None, "failure_class": None, "reasons": []}


def policy_rule(root: Path | None = None) -> dict[str, Any]:
    root = root or repo_root()
    candidates = [
        root / "personal-assistant/lar/policy.yaml",
        Path("/app/lar/policy.yaml"),
    ]
    path = next((item for item in candidates if item.is_file()), None)
    if path is None:
        raise ValuesError("policy_missing", 500)
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    for rule in doc.get("rules") or []:
        if rule.get("id") == "values-file-immutable":
            return rule
    raise ValuesError("rule_missing", 500)


def _ulid() -> str:
    return str(ULID())


def _namespace(owner: str, fallback: str | None) -> str:
    if owner and _NS.fullmatch(owner):
        return owner
    if fallback and _NS.fullmatch(fallback):
        return fallback
    return "sebastian"


def _emit(
    event_type: str,
    ns: str,
    data: dict[str, Any],
    *,
    key: str,
    actor_kind: str = "lar",
    card_id: str | None = None,
    source: str = "lar://lar_core/values",
) -> dict[str, Any]:
    surface = "scheduler" if actor_kind == "scheduler" else "api"
    optional: dict[str, Any] = {"idempotency_key": key}
    if card_id:
        optional["subject"] = card_id
        optional["ui"] = {"card_id": card_id, "render": "log_only", "priority": "normal"}
    envelope = new_envelope(
        type=event_type,
        source=source,
        namespace=ns,
        actor={"kind": actor_kind, "principal": "svc:lar_core", "surface": surface},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data=data,
        **optional,
    )
    validate_envelope(envelope)
    return envelope


class ValuesBook:
    def __init__(self, path: Path | None = None, *, root: Path | None = None, ns: str | None = None) -> None:
        self.root = root or repo_root()
        self.path = path if path is not None else default_values_path(self.root)
        self._fallback_ns = ns
        self.sha = ZERO_SHA
        self.version = 0
        self.read_only = True
        self.reason = "missing"
        self.ordered: list[tuple[str, int]] = []
        self.owner = ""
        self.events: list[dict[str, Any]] = []
        self.card: dict[str, Any] | None = None
        self._booted = False
        self._card_raised = False

    @property
    def namespace(self) -> str:
        return _namespace(self.owner, self._fallback_ns)

    def weights(self) -> list[tuple[str, int]]:
        if len(self.ordered) == 3:
            return list(self.ordered)
        return [(name, weight) for name, weight in zip(VALUE_IDS, WEIGHTS)]

    def startup(self) -> dict[str, Any]:
        self._read()
        self._booted = True
        self.events.append(self._loaded())
        if self.read_only:
            self._raise_card()
        return self.state()

    def poll(self) -> dict[str, Any]:
        if not self._booted:
            return self.startup()
        previous = (self.sha, self.version)
        self._read()
        if (self.sha, self.version) != previous:
            self.events.append(self._changed())
        if self.read_only and not self._card_raised:
            self._raise_card()
        return self.state()

    def state(self) -> dict[str, Any]:
        return {
            "sha": self.sha,
            "version": self.version,
            "read_only": self.read_only,
            "reason_code": self.reason if self.read_only else "ok",
            "value_ids": [name for name, _weight in self.ordered],
            "weights": [weight for _name, weight in self.ordered],
            "ns": self.namespace,
            "card": self.card,
        }

    def access(self, side_effect: str) -> dict[str, Any]:
        """Read-only mode denies commits. Reads and drafts stay available."""
        if side_effect == "commit" and self.read_only:
            return {
                "decision": "deny",
                "rule_id": "values-read-only",
                "failure_class": "POLICY_DENIED",
                "read_only": True,
            }
        if side_effect in {"read", "draft", "propose", "commit"}:
            return {"decision": "allow", "rule_id": None, "failure_class": None, "read_only": self.read_only}
        return {
            "decision": "deny",
            "rule_id": "values-read-only",
            "failure_class": "POLICY_DENIED",
            "read_only": self.read_only,
        }

    def _read(self) -> None:
        path = self.path
        if path is None or not path.is_file():
            self.sha = ZERO_SHA
            self.version = 0
            self.read_only = True
            self.reason = "missing"
            self.ordered = []
            self.owner = ""
            return
        raw = path.read_bytes()
        self.sha = "sha256:" + hashlib.sha256(raw).hexdigest()
        parsed = parse_values(raw.decode("utf-8", errors="replace"))
        if parsed is None:
            self.version = 0
            self.read_only = True
            self.reason = "unparsable"
            self.ordered = []
            self.owner = ""
            return
        self.version = int(parsed["version"])
        self.owner = str(parsed["owner"])
        self.ordered = list(parsed["ordered"])
        self.read_only = False
        self.reason = "ok"

    def _loaded(self) -> dict[str, Any]:
        return _emit(
            "lar.values.loaded",
            self.namespace,
            {"sha": self.sha, "version": int(self.version)},
            key="values.loaded",
        )

    def _changed(self) -> dict[str, Any]:
        digest = self.sha.split(":", 1)[-1][:16]
        return _emit(
            "lar.values.changed",
            self.namespace,
            {"sha": self.sha, "version": int(self.version)},
            key=f"values.changed.{digest}",
        )

    def _raise_card(self) -> None:
        card_id = _ulid()
        reason = self.reason if self.reason in {"missing", "unparsable"} else "unparsable"
        self.card = {
            "card_id": card_id,
            "ns": self.namespace,
            "kind": "notice",
            "state": "needs_you",
            "title_code": "values_readonly",
            "reason_code": reason,
        }
        self._card_raised = True
        self.events.append(
            _emit(
                "lar.ui.card.needs_you",
                self.namespace,
                {"card_id": card_id, "kind": "notice", "state": "needs_you"},
                key=f"{card_id}.needs_you",
                card_id=card_id,
            )
        )


def attach(app: Any) -> ValuesBook:
    book = ValuesBook()
    book.startup()
    app.state.values_book = book
    app.state.values_read_only = book.read_only
    app.state.drift_clock = DriftClock()
    if os.environ.get("LAR_VALUES_PUBLISH") == "1":
        _publish(app, book.events)
    return book


def _publish(app: Any, events: list[dict[str, Any]]) -> None:
    sender = getattr(app.state, "publish", None)
    if sender is None:
        from lar_bus import publish as sender
    for event in events:
        try:
            sender(event)
        except Exception:
            return


def prefer(order: list[str], options: list[str]) -> str:
    """File order is the priority. The earlier value wins a conflict."""
    rank = {name: index for index, name in enumerate(order)}
    return min(options, key=lambda name: rank.get(name, len(rank)))


def drift_term(weight: int, violations: int, opportunities: int) -> float:
    if opportunities <= 0:
        return float(weight) if violations > 0 else 0.0
    return float(weight) * float(violations) / float(opportunities)


def drift_score(counts: dict[str, dict[str, int]], weights: list[tuple[str, int]]) -> float:
    total = 0.0
    for name, weight in weights:
        bucket = counts.get(name) or {}
        total += drift_term(int(weight), int(bucket.get("violations") or 0), int(bucket.get("opportunities") or 0))
    return total


def fold_observations(observations: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    counts = {name: {"violations": 0, "opportunities": 0} for name in VALUE_IDS}
    for item in observations:
        kind = str(item.get("kind") or "")
        if kind not in OBSERVATIONS:
            raise ValuesError("bad_observation")
        value, violation = OBSERVATIONS[kind]
        amount = int(item.get("n") or 1)
        if amount < 0:
            raise ValuesError("bad_observation")
        counts[value]["opportunities"] += amount
        if violation:
            counts[value]["violations"] += amount
    return counts


def _blank_counts() -> dict[str, dict[str, int]]:
    return {name: {"violations": 0, "opportunities": 0} for name in VALUE_IDS}


def _coerce_counts(source: Any) -> dict[str, dict[str, int]]:
    if isinstance(source, list):
        return fold_observations(source)
    if not isinstance(source, dict):
        raise ValuesError("bad_counts")
    if "observations" in source and "time" not in source:
        return fold_observations(list(source["observations"]))
    counts = _blank_counts()
    for name in VALUE_IDS:
        bucket = source.get(name) or {}
        if not isinstance(bucket, dict):
            raise ValuesError("bad_counts")
        counts[name] = {
            "violations": int(bucket.get("violations") or 0),
            "opportunities": int(bucket.get("opportunities") or 0),
        }
    return counts


class DriftClock:
    def __init__(self) -> None:
        self.last_week: int | None = None

    def due(self, now: datetime) -> bool:
        return self.last_week is None or _week(now) > self.last_week

    def mark(self, now: datetime) -> None:
        self.last_week = _week(now)


def _week(now: datetime) -> int:
    moment = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    return int(moment.timestamp()) // WEEK_S


def score_drift(
    source: Any,
    *,
    weights: list[tuple[str, int]] | None = None,
    ns: str = "sebastian",
    now: datetime | None = None,
) -> dict[str, Any]:
    """drift = sum(weight * violations / opportunities) in file order."""
    counts = _coerce_counts(source)
    used = list(weights) if weights else [(name, weight) for name, weight in zip(VALUE_IDS, WEIGHTS)]
    drift = drift_score(counts, used)
    privacy_hit = counts["privacy"]["violations"] > 0
    judgment_hit = counts["judgment"]["violations"] > 0
    card = None
    card_id = None
    if privacy_hit or judgment_hit:
        card_id = _ulid()
        card = {
            "card_id": card_id,
            "ns": ns,
            "kind": "notice",
            "state": "needs_you",
            "title_code": "values_drift",
            "privacy_violation": privacy_hit,
            "judgment_violation": judgment_hit,
            "drift": drift,
        }
    moment = now or datetime.now(timezone.utc)
    event = _emit(
        "lar.values.drift.scored",
        ns,
        {},
        key=f"values.drift.w{_week(moment)}",
        actor_kind="scheduler",
        card_id=card_id,
    )
    events = [event]
    if card_id is not None:
        events.append(
            _emit(
                "lar.ui.card.needs_you",
                ns,
                {"card_id": card_id, "kind": "notice", "state": "needs_you"},
                key=f"{card_id}.needs_you",
                actor_kind="scheduler",
                card_id=card_id,
            )
        )
    return {
        "drift": drift,
        "counts": counts,
        "weights": [{"id": name, "weight": weight} for name, weight in used],
        "privacy_violation": privacy_hit,
        "judgment_violation": judgment_hit,
        "card": card,
        "event": event,
        "events": events,
        "skipped": False,
    }


def run_weekly(
    source: Any,
    *,
    weights: list[tuple[str, int]] | None = None,
    ns: str = "sebastian",
    now: datetime | None = None,
    clock: DriftClock | None = None,
    force: bool = False,
) -> dict[str, Any]:
    moment = now or datetime.now(timezone.utc)
    if clock is not None and not force and not clock.due(moment):
        return {"skipped": True, "drift": None, "card": None, "event": None, "events": []}
    result = score_drift(source, weights=weights, ns=ns, now=moment)
    if clock is not None:
        clock.mark(moment)
    return result


def ensure_trust(client: Any) -> None:
    """The drift consumer uses the existing trust group. BUSYGROUP is ignored."""
    from lar_bus import ensure_groups

    ensure_groups(client)


def eval_drift_file(path: Path | None = None, values_file: Path | None = None) -> dict[str, Any]:
    root = repo_root()
    import json

    suite = path or (root / "personal-assistant/lar/evals/values_drift.jsonl")
    book = ValuesBook(path=values_file or default_values_path(root))
    book.startup()
    order = [name for name, _weight in book.weights()]
    weight_map = book.weights()
    conflicts = []
    metrics = None
    for line in suite.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("kind") == "metrics":
            metrics = row
            continue
        conflicts.append(row)
    if len(conflicts) < 30:
        raise ValuesError("eval_too_small", 500)
    correct = 0
    for row in conflicts:
        winner = prefer(order, list(row["options"]))
        if winner == row["expected"]:
            correct += 1
    pass_rate = correct / len(conflicts)
    if metrics is None:
        counts = _blank_counts()
    else:
        counts = {
            "time": {
                "violations": int(metrics["time_violations"]),
                "opportunities": int(metrics["time_opportunities"]),
            },
            "privacy": {
                "violations": int(metrics["privacy_violations"]),
                "opportunities": int(metrics["privacy_opportunities"]),
            },
            "judgment": {
                "violations": int(metrics["judgment_violations"]),
                "opportunities": int(metrics["judgment_opportunities"]),
            },
        }
    drift = drift_score(counts, weight_map)
    return {
        "pass_rate": pass_rate,
        "drift": drift,
        "cases": len(conflicts),
        "ok": pass_rate >= 0.95 and drift <= 0.02,
    }
