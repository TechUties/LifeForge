"""Item 53 classification and clearance.

Why this exists: trusted is a policy decision, not a guarantee. Every span is
tagged before it leaves the box, so a cloud model that does not need bank
details gets a redacted version, a local model gets the real thing, and secrets
never leave.

Gate: the owner-owned clearance matrix (a pull request) and owner-only
declassification. Classification cannot grant a higher clearance than the class
the owner confirmed. A lower clearance cannot read a higher one. Secret never
leaves the box, and that rule is not overridable.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

import yaml

from lar_bus import new_envelope
from redact import Vault, get_vault, redact

CLASSES = ("public", "personal", "sensitive", "secret")
RANK = {name: index for index, name in enumerate(CLASSES)}
SOURCE_CLASS = {
    "bank": "sensitive",
    "health_portal": "sensitive",
    "password_manager": "secret",
    "public_web": "public",
}
CLOUD_DESTINATIONS = {"cloud_llm_default", "cloud_llm_zdr"}
MODEL_DESTINATION = {
    "lar-local": "lar-local",
    "lar-default": "cloud_llm_default",
    "lar-fast": "cloud_llm_default",
    "lar-deep": "cloud_llm_default",
    "lar-batch": "cloud_llm_default",
    "lar-zdr": "cloud_llm_zdr",
    "tailnet": "tailnet_surface",
}
_TAG = re.compile(r"^(restricted|pii):[a-z_]+$")
_TOKEN = re.compile(r"^[a-z0-9_.:-]{1,64}$")
_REF = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_LOCAL_MODEL: Callable[[str], tuple[str, float]] | None = None

_HEALTH = (
    "diagnosis",
    "prescription",
    "patient",
    "icd10",
    "dosage",
    "pharmacy",
    "tumor",
    "cancer",
    "hiv",
    "antidepressant",
    "surgery",
    "hospital",
    "physician",
    "symptom",
    "medication",
    "krankenkasse",
    "rezept",
    "diagnose",
)
_HEALTH_RE = re.compile(r"\b(?:" + "|".join(_HEALTH) + r")\b", re.I)
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}\s?[A-Z0-9]{1,4}\b", re.I)
_CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_AHV_RE = re.compile(r"(?<!\d)756(?:[.\s]?\d{4}){2}[.\s]?\d{2}(?!\d)")
_SSN_RE = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
_BIC_RE = re.compile(r"\b(?:BIC|SWIFT)[:\s]+([A-Z]{4}[A-Z]{2}[A-Z0-9]{2}(?:[A-Z0-9]{3})?)\b")
_KEY_RES = (
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
)
_PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_PHONE_RE = re.compile(r"(?<!\w)\+\d{8,15}(?!\d)|\b0\d{2}\s\d{3}\s\d{2}\s\d{2}\b")
_ADDRESS_RE = re.compile(
    r"\b\d{1,5}\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}\s+(?:Street|Avenue|Road|Boulevard|Lane|Drive)\b"
    r"|\b[A-Z][a-z]+(?:strasse|gasse|weg)\s+\d{1,4}\b"
)
_PRIORITY = {
    "private_key": 100,
    "api_key": 90,
    "iban": 80,
    "card": 70,
    "ahv": 70,
    "ssn": 70,
    "bic": 60,
    "health": 50,
    "address": 40,
    "phone": 40,
    "owner_confirmed": 30,
    "source_default": 20,
    "local_model": 10,
}


class ClassificationError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        self.code = code
        self.status = status
        super().__init__(code)


@dataclass(frozen=True)
class Match:
    start: int
    end: int
    kind: str
    span_class: str
    tags: tuple[str, ...]
    detector: str
    confidence: float

    @property
    def span_id(self) -> str:
        return ""


@dataclass
class Classification:
    spans: list[dict[str, Any]]
    matches: list[Match]


@dataclass
class Assessment:
    decision: str
    code: str | None
    destination: str
    outbound: str | None
    redactions: list[str]
    spans: list[dict[str, Any]]
    events: list[dict[str, Any]]


def rank(kind: str | None) -> int:
    if kind not in RANK:
        return len(RANK)
    return RANK[kind]


def allows_read(reader_clearance: str, record_class: str) -> bool:
    """A lower clearance cannot read a higher class."""
    if reader_clearance not in RANK or record_class not in RANK:
        return False
    return rank(record_class) <= rank(reader_clearance)


def set_local_model(fn: Callable[[str], tuple[str, float]] | None) -> None:
    """Test seam. The live lar-local model is not called from this stage (it would recurse)."""
    global _LOCAL_MODEL
    _LOCAL_MODEL = fn


def clearance_path() -> Path:
    env = os.environ.get("LAR_CLEARANCE_FILE")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "personal-assistant/lar/clearance.yaml"
        if candidate.is_file():
            return candidate
    raise ClassificationError("CLEARANCE_MATRIX_MISSING")


def load_matrix(path: Path | None = None) -> dict[str, Any]:
    raw = yaml.safe_load((path or clearance_path()).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ClassificationError("CLEARANCE_MATRIX_INVALID")
    destinations = raw.get("destinations") or {}
    rules = dict(raw.get("rules") or {})
    rules["secret_never_leaves_box"] = True
    on_exceed = rules.get("on_exceed")
    if on_exceed not in {"redact", "block"}:
        rules["on_exceed"] = "redact"
    return {"destinations": destinations, "rules": rules}


def _require_ns(ns: str | None) -> str:
    if not ns or not str(ns).strip():
        raise ClassificationError("NEEDS_IDENTITY", 401)
    return str(ns)


def _local_classifier(text: str) -> tuple[str, float]:
    """Ambiguous spans stay at least personal. Never a cloud route and never a socket."""
    if _LOCAL_MODEL is None:
        return "personal", 0.5
    label, confidence = _LOCAL_MODEL(text)
    if label not in RANK or rank(label) < rank("personal"):
        label = "personal"
    try:
        confidence = float(confidence)
    except (TypeError, ValueError):
        confidence = 0.5
    return label, min(1.0, max(0.0, confidence))


def _iban_ok(raw: str) -> bool:
    compact = re.sub(r"[^A-Za-z0-9]", "", raw).upper()
    if not 15 <= len(compact) <= 34 or not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]+", compact):
        return False
    rearranged = compact[4:] + compact[:4]
    digits = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    return int(digits) % 97 == 1


def _luhn_ok(digits: str) -> bool:
    if not 13 <= len(digits) <= 19 or not digits.isdigit():
        return False
    total = 0
    alt = False
    for ch in reversed(digits):
        number = int(ch)
        if alt:
            number *= 2
            if number > 9:
                number -= 9
        total += number
        alt = not alt
    return total % 10 == 0


def _ean13_ok(digits: str) -> bool:
    if len(digits) != 13 or not digits.isdigit() or not digits.startswith("756"):
        return False
    total = 0
    for index, ch in enumerate(digits[:12]):
        number = int(ch)
        total += number if index % 2 == 0 else number * 3
    check = (10 - (total % 10)) % 10
    return check == int(digits[12])


def _ssn_ok(raw: str) -> bool:
    area, group, serial = raw.split("-")
    if area in {"000", "666"} or area.startswith("9") or group == "00" or serial == "0000":
        return False
    return True


def _add(found: list[Match], start: int, end: int, kind: str, span_class: str, tags: tuple[str, ...], detector: str, confidence: float) -> None:
    if end <= start:
        return
    found.append(Match(start, end, kind, span_class, tags, detector, confidence))


def _detect(text: str) -> list[Match]:
    found: list[Match] = []
    for match in _PRIVATE_KEY_RE.finditer(text):
        _add(found, match.start(), match.end(), "PRIVATE_KEY", "secret", ("pii:credential",), "private_key", 0.99)
    for pattern in _KEY_RES:
        for match in pattern.finditer(text):
            _add(found, match.start(), match.end(), "API_KEY", "secret", ("pii:credential",), "api_key", 0.99)
    for match in _IBAN_RE.finditer(text):
        if _iban_ok(match.group(0)):
            _add(found, match.start(), match.end(), "IBAN", "sensitive", ("pii:iban",), "iban", 0.99)
    for match in _CARD_RE.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if _luhn_ok(digits):
            _add(found, match.start(), match.end(), "CARD", "sensitive", ("pii:card",), "card", 0.99)
    for match in _AHV_RE.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if _ean13_ok(digits):
            _add(found, match.start(), match.end(), "AHV", "sensitive", ("pii:ahv",), "ahv", 0.99)
    for match in _SSN_RE.finditer(text):
        if _ssn_ok(match.group(0)):
            _add(found, match.start(), match.end(), "SSN", "sensitive", ("pii:ssn",), "ssn", 0.95)
    for match in _BIC_RE.finditer(text):
        _add(found, match.start(), match.end(), "BIC", "sensitive", ("pii:bic",), "bic", 0.9)
    for match in _HEALTH_RE.finditer(text):
        _add(found, match.start(), match.end(), "HEALTH", "sensitive", ("restricted:hospital",), "health", 0.9)
    for match in _ADDRESS_RE.finditer(text):
        _add(found, match.start(), match.end(), "ADDRESS", "sensitive", ("pii:address",), "address", 0.8)
    for match in _PHONE_RE.finditer(text):
        _add(found, match.start(), match.end(), "PHONE", "sensitive", ("pii:phone",), "phone", 0.9)
    return _select(found)


def _overlaps(left: Match, right: Match) -> bool:
    return not (left.end <= right.start or left.start >= right.end)


def _select(matches: list[Match]) -> list[Match]:
    ordered = sorted(
        matches,
        key=lambda item: (-rank(item.span_class), -_PRIORITY.get(item.detector, 0), -(item.end - item.start), item.start),
    )
    chosen: list[Match] = []
    for match in ordered:
        if any(_overlaps(match, other) for other in chosen):
            continue
        chosen.append(match)
    return sorted(chosen, key=lambda item: item.start)


def _floor_class(source: str | None, default_class: str | None, owner_confirmed: str | None) -> tuple[str | None, str | None]:
    if owner_confirmed is not None and owner_confirmed not in RANK:
        raise ClassificationError("CONFIRMED_CLASS_INVALID")
    if default_class is not None and default_class not in RANK:
        raise ClassificationError("DEFAULT_CLASS_INVALID")
    source_class = SOURCE_CLASS.get(source or "", default_class)
    if source and source in SOURCE_CLASS:
        source_class = SOURCE_CLASS[source]
    winner = source_class
    detector = "source_default" if source_class else None
    if owner_confirmed and (winner is None or rank(owner_confirmed) >= rank(winner)):
        winner = owner_confirmed
        detector = "owner_confirmed"
    return winner, detector


def _raise_floor(match: Match, floor: str | None, detector: str | None) -> Match:
    if floor and rank(floor) > rank(match.span_class):
        return replace(match, span_class=floor, detector=detector or "owner_confirmed", confidence=1.0)
    return match


def classify_text(
    text: str,
    *,
    ns: str,
    source: str | None = None,
    default_class: str | None = None,
    source_ref: str | None = None,
    owner_confirmed: str | None = None,
) -> Classification:
    """Tag text at intake. The maximum of source, detectors, the local classifier, and the owner floor wins."""
    _require_ns(ns)
    if source_ref is not None and not _REF.fullmatch(source_ref):
        raise ClassificationError("SOURCE_REF_INVALID")
    floor, floor_detector = _floor_class(source, default_class, owner_confirmed)
    body = text or ""
    matches = [_raise_floor(match, floor, floor_detector) for match in _detect(body)]
    if not matches:
        if not body.strip():
            span_class, detector, confidence = "public", "source_default", 1.0
        elif floor is None:
            span_class, confidence = _local_classifier(body)
            detector = "local_model"
        else:
            span_class, detector, confidence = floor, floor_detector or "source_default", 1.0
        if floor and rank(floor) > rank(span_class):
            span_class, detector, confidence = floor, floor_detector or "owner_confirmed", 1.0
        kind = "SENSITIVE" if span_class == "sensitive" else "SECRET" if span_class == "secret" else "TEXT"
        matches = [Match(0, len(body), kind, span_class, (), detector, confidence)]
    spans: list[dict[str, Any]] = []
    tagged: list[Match] = []
    for index, match in enumerate(matches, start=1):
        span_id = f"s{index}"
        tags = [tag for tag in match.tags if _TAG.fullmatch(tag)]
        detector = match.detector if _TOKEN.fullmatch(match.detector) else "detector"
        span: dict[str, Any] = {
            "span_id": span_id,
            "class": match.span_class if match.span_class in RANK else "secret",
            "tags": tags,
            "detector": detector,
            "confidence": round(float(match.confidence), 4),
        }
        if source_ref:
            span["source_ref"] = source_ref
        spans.append(span)
        tagged.append(replace(match, tags=tuple(tags), detector=detector))
    return Classification(spans=spans, matches=tagged)


def canonical_destination(destination: str | None) -> str:
    if destination in (None, "", "local"):
        return "lar-local"
    if destination in MODEL_DESTINATION:
        return MODEL_DESTINATION[destination]
    return str(destination)


def _normalize(spans: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for index, span in enumerate(spans or [], start=1):
        if not isinstance(span, dict):
            kind = "secret"
            tags: list[str] = []
            detector = "given"
            confidence = 1.0
            source_ref = None
            span_id = f"s{index}"
        else:
            kind = span.get("class")
            if kind not in RANK:
                kind = "secret"
            raw_tags = span.get("tags") if isinstance(span.get("tags"), list) else []
            tags = [tag for tag in raw_tags if isinstance(tag, str)]
            detector = span.get("detector") if isinstance(span.get("detector"), str) else "given"
            try:
                confidence = float(span.get("confidence", 1.0))
            except (TypeError, ValueError):
                confidence = 1.0
            source_ref = span.get("source_ref") if isinstance(span.get("source_ref"), str) else None
            span_id = span.get("span_id") if isinstance(span.get("span_id"), str) and _TOKEN.fullmatch(span["span_id"]) else f"s{index}"
        item: dict[str, Any] = {
            "span_id": span_id,
            "class": kind,
            "tags": tags,
            "detector": detector if _TOKEN.fullmatch(detector) else "given",
            "confidence": min(1.0, max(0.0, confidence)),
        }
        if source_ref and _REF.fullmatch(source_ref):
            item["source_ref"] = source_ref
        normalized.append(item)
    return normalized


def _tag_allowed(tag: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        if pattern == "*":
            return True
        if pattern.endswith("*") and tag.startswith(pattern[:-1]):
            return True
        if tag == pattern:
            return True
    return False


def _tags_ok(tags: list[str], patterns: list[str]) -> bool:
    return all(_tag_allowed(tag, patterns) for tag in tags)


def _destination_rule(matrix: dict[str, Any], destination: str) -> dict[str, Any] | None:
    rule = (matrix.get("destinations") or {}).get(destination)
    if not isinstance(rule, dict):
        return None
    max_class = rule.get("max_class")
    if max_class not in RANK:
        return None
    tags = rule.get("tags_allowed") if isinstance(rule.get("tags_allowed"), list) else []
    return {"max_class": max_class, "tags_allowed": [str(tag) for tag in tags]}


def _span_outcome(span: dict[str, Any], rule: dict[str, Any], *, local: bool, on_exceed: str) -> str:
    if local:
        return "allow"
    kind = span["class"]
    if kind == "secret":
        return "block"
    if rank(kind) > rank(rule["max_class"]):
        if on_exceed == "redact":
            return "redact"
        return "block"
    if not _tags_ok(span.get("tags") or [], rule["tags_allowed"]):
        return "block"
    return "allow"


def _decision(outcomes: list[str], destination: str) -> str:
    if any(item == "block" for item in outcomes):
        return "block"
    if any(item == "redact" for item in outcomes):
        return "redact"
    if destination == "lar-local":
        return "local_only"
    if destination == "tailnet_surface":
        return "tailnet"
    if destination in CLOUD_DESTINATIONS or destination in {"web_push", "external_delivery"}:
        return "cloud_ok"
    return "block"


def assess(
    spans: list[dict[str, Any]] | None,
    destination: str | None = None,
    *,
    matrix: dict[str, Any] | None = None,
    text: str | None = None,
    matches: list[Match] | None = None,
    conversation_id: str | None = None,
    vault: Vault | None = None,
    ns: str | None = None,
) -> Assessment:
    matrix = matrix or load_matrix()
    destination = canonical_destination(destination)
    normalized = _normalize(spans)
    if ns is not None:
        _require_ns(ns)
    if not normalized:
        return Assessment("local_only", None, destination, text, [], [], [])
    rule = _destination_rule(matrix, destination)
    on_exceed = (matrix.get("rules") or {}).get("on_exceed", "redact")
    local = destination == "lar-local"
    if rule is None and not local:
        outcomes = ["block"]
    else:
        outcomes = [
            _span_outcome(span, rule or {"max_class": "secret", "tags_allowed": ["*"]}, local=local, on_exceed=on_exceed)
            for span in normalized
        ]
    decision = _decision(outcomes, destination)
    code = "PRIVACY_BLOCKED" if decision == "block" else None
    redactions: list[str] = []
    outbound = text
    if text is not None and matches is not None:
        if decision == "block":
            outbound = ""
        elif decision == "redact":
            if not conversation_id:
                raise ClassificationError("CONVERSATION_REQUIRED")
            redact_matches = [match for match, outcome in _pair(matches, outcomes) if outcome == "redact" or match.span_class == "sensitive"]
            outbound, redactions = redact(text, redact_matches, conversation_id=conversation_id, vault=vault)
        elif decision == "local_only":
            outbound = text
    return Assessment(decision, code, destination, outbound, redactions, normalized, [])


def _pair(matches: list[Match], outcomes: list[str]) -> list[tuple[Match, str]]:
    if len(matches) == len(outcomes):
        return list(zip(matches, outcomes))
    return [(match, "redact" if match.span_class == "sensitive" else "allow") for match in matches]


def check(spans: list[dict[str, Any]] | str | None = None, destination: str | list[dict[str, Any]] | None = None) -> str:
    """Clearance stage. Callers pass (spans, destination). check(dest, spans) is accepted too.

    Returns local_only, tailnet, cloud_ok, redact, or block. Secret to a non-local
    destination is block. The placeholder callers treat anything other than cloud_ok
    as not a cloud model route.
    """
    if isinstance(spans, str) and isinstance(destination, list):
        spans, destination = destination, spans
    if spans is not None and not isinstance(spans, list):
        raise ClassificationError("SPANS_REQUIRED")
    return assess(spans, destination if isinstance(destination, str) or destination is None else None).decision


def _counts(spans: list[dict[str, Any]]) -> dict[str, int]:
    counts = {name: 0 for name in CLASSES}
    for span in spans:
        kind = span.get("class")
        if kind in counts:
            counts[kind] += 1
    return counts


def _event(ns: str, event_type: str, data: dict[str, Any], *, sensitivity: str, actor_kind: str = "system", principal: str = "svc:lar_core") -> dict[str, Any]:
    _require_ns(ns)
    if sensitivity not in RANK:
        sensitivity = "personal"
    return new_envelope(
        type=event_type,
        source="lar://core/classify",
        namespace=ns,
        actor={"kind": actor_kind, "principal": principal},
        privacy={"class": "local_only", "sensitivity": sensitivity, "content_trust": "trusted"},
        data=data,
    )


def _assert_content_free(payload: dict[str, Any], secrets: list[str]) -> None:
    blob = json.dumps(payload, sort_keys=True)
    for secret in secrets:
        if secret and len(secret) >= 8 and secret in blob:
            raise ClassificationError("CONTENT_IN_EVENT")


def prepare(
    text: str,
    *,
    ns: str,
    destination: str | None,
    source: str | None = None,
    default_class: str | None = None,
    source_ref: str | None = None,
    owner_confirmed: str | None = None,
    conversation_id: str | None = None,
    vault: Vault | None = None,
) -> Assessment:
    """Classify, clear, and either keep, redact, or block. Events carry counts only."""
    ns = _require_ns(ns)
    classified = classify_text(
        text,
        ns=ns,
        source=source,
        default_class=default_class,
        source_ref=source_ref,
        owner_confirmed=owner_confirmed,
    )
    result = assess(
        classified.spans,
        destination,
        text=text,
        matches=classified.matches,
        conversation_id=conversation_id,
        vault=vault,
        ns=ns,
    )
    counts = _counts(classified.spans)
    sensitivity = next((name for name in reversed(CLASSES) if counts[name]), "public")
    events = [
        _event(
            ns,
            "lar.class.tagged",
            {"span_count": len(classified.spans), **counts},
            sensitivity=sensitivity,
        )
    ]
    if result.decision == "redact":
        events.append(
            _event(
                ns,
                "lar.class.redacted",
                {
                    "destination": result.destination,
                    "span_count": len(classified.spans),
                    "placeholder_count": len(result.redactions),
                },
                sensitivity=sensitivity,
            )
        )
    if result.decision == "block":
        events.append(
            _event(
                ns,
                "lar.class.blocked",
                {"destination": result.destination, "decision": "block", "span_count": len(classified.spans)},
                sensitivity="secret" if counts["secret"] else sensitivity,
            )
        )
    secrets = [text[match.start:match.end] for match in classified.matches if match.span_class in {"sensitive", "secret"}]
    for event in events:
        _assert_content_free(event, secrets)
    result.events = events
    result.spans = classified.spans
    return result


def declassify(
    *,
    ns: str,
    span_id: str,
    from_class: str,
    to_class: str,
    owner: bool,
    principal: str,
) -> dict[str, Any]:
    """Only the owner can lower a class. The classifier never calls this."""
    ns = _require_ns(ns)
    if not owner:
        raise ClassificationError("OWNER_REQUIRED", 403)
    if not principal:
        raise ClassificationError("NEEDS_IDENTITY", 401)
    if from_class not in RANK or to_class not in RANK:
        raise ClassificationError("CLASS_INVALID")
    if not _TOKEN.fullmatch(span_id):
        raise ClassificationError("SPAN_INVALID")
    if rank(to_class) >= rank(from_class):
        raise ClassificationError("NOT_A_DECLASSIFICATION")
    return _event(
        ns,
        "lar.class.declassified",
        {"span_id": span_id, "from_class": from_class, "to_class": to_class},
        sensitivity=from_class,
        actor_kind="user",
        principal=principal,
    )


def dock_provenance(
    *,
    ns: str,
    source_ref: str,
    days: list[tuple[int, int]],
    marked_sensitive: bool,
    unknown_sender: bool,
    has_secret: bool,
    score: float,
) -> dict[str, Any]:
    """sens_rate over the supplied day counts. Unsolicited secret content is quarantined."""
    ns = _require_ns(ns)
    if not _REF.fullmatch(source_ref):
        raise ClassificationError("SOURCE_REF_INVALID")
    spans = sum(int(count) for count, _hot in days)
    hot = sum(int(hot) for _count, hot in days)
    rate = 0.0 if spans <= 0 else hot / spans
    delta = 0.0
    if rate > 0.2 and not marked_sensitive:
        delta = min(0.3, 0.5 * (rate - 0.2))
    quarantine = bool(unknown_sender and has_secret)
    event = _event(
        ns,
        "lar.class.provenance_docked",
        {
            "source_ref": source_ref,
            "span_count": spans,
            "sens_rate_millis": int(round(rate * 1000)),
            "score_delta_millis": int(round(delta * 1000)),
            "quarantine": quarantine,
        },
        sensitivity="secret" if quarantine else "personal",
    )
    return {
        "sens_rate": rate,
        "delta": delta,
        "score": score - delta,
        "quarantine": quarantine,
        "event": event,
    }
