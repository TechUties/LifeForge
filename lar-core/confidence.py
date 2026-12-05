"""Calibrated confidence. Personality is the default; the number does not grant power.

Human gate (item 25): calibration is reported for the weekly review. The owner
can force sentence-level display. Abstain proposes instead of acting. No band,
including high, raises a tool's authority.
"""
from __future__ import annotations

from typing import Any

KINDS = ("tool_verified", "source_count", "memory_authority", "model_selfreport", "consistency")
BANDS = ("high", "medium", "low", "abstain")
SHOWS = ("hidden", "badge", "sentence")
SELF_CAP = 0.15


def _clamp01(value: float) -> float:
    if value < 0:
        return 0.0
    if value > 1:
        return 1.0
    return value


def normalize_basis(basis: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Cap model self-report at 0.15. Source counts above 1 saturate at 3."""
    cleaned: list[dict[str, Any]] = []
    for item in basis or []:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        if kind not in KINDS:
            continue
        try:
            value = float(item.get("value"))
            weight = float(item.get("weight"))
        except (TypeError, ValueError):
            continue
        if weight < 0:
            weight = 0.0
        if kind == "model_selfreport" and weight > SELF_CAP:
            weight = SELF_CAP
        if kind == "source_count" and value > 1:
            value = min(value, 3.0) / 3.0
        cleaned.append({"kind": kind, "value": _clamp01(value), "weight": weight})
    return cleaned


def raw_score(basis: list[dict[str, Any]] | None) -> float:
    total = 0.0
    for item in normalize_basis(basis):
        total += item["weight"] * item["value"]
    return _clamp01(total)


def band_for(value: float) -> str:
    if value >= 0.85:
        return "high"
    if value >= 0.6:
        return "medium"
    if value >= 0.35:
        return "low"
    return "abstain"


def show_for(band: str, *, external: bool = False, routine: bool = True) -> str:
    """Sentence for low, abstain, or an external effect. Hidden only when high and routine."""
    if band in {"low", "abstain"} or external:
        return "sentence"
    if band == "medium":
        return "badge"
    if band == "high" and routine and not external:
        return "hidden"
    return "badge"


def _weakest(basis: list[dict[str, Any]]) -> str:
    if not basis:
        return "none"
    worst = min(basis, key=lambda item: (item["value"], item["kind"]))
    return str(worst["kind"])


def signal(
    basis: list[dict[str, Any]] | None,
    *,
    external: bool = False,
    routine: bool = True,
    calibration_model: str = "identity",
) -> dict[str, Any]:
    """Build a confidence object. weakest_link and calibration_model are label codes."""
    cleaned = normalize_basis(basis)
    value = raw_score(cleaned)
    band = band_for(value)
    model = calibration_model if _label(calibration_model) else "identity"
    return {
        "value": value,
        "band": band,
        "show": show_for(band, external=external, routine=routine),
        "basis": cleaned,
        "weakest_link": _weakest(cleaned),
        "calibration_model": model,
        "abstain": band == "abstain",
    }


def tool_verified_signal(verified: bool, *, external: bool = False) -> dict[str, Any]:
    """Supervisor basis: tool_verified is 1 or 0. It does not grant authority."""
    return signal(
        [{"kind": "tool_verified", "value": 1.0 if verified else 0.0, "weight": 1.0}],
        external=external,
        routine=not external,
        calibration_model="identity",
    )


def policy_hook(report: dict[str, Any]) -> str:
    """Abstain makes Lar propose. Any other band leaves the existing gate alone.

    The return is never "allow". Trust calibration must not raise authority.
    """
    if report.get("abstain") or report.get("band") == "abstain":
        return "needs_confirmation"
    return "unchanged"


def force_sentence(report: dict[str, Any]) -> dict[str, Any]:
    """Owner display override. The band and the gate are unchanged."""
    updated = dict(report)
    updated["show"] = "sentence"
    updated.pop("authority", None)
    updated.pop("decision", None)
    return updated


def accept(report: Any) -> dict[str, Any] | None:
    """Keep a content-free confidence object. Prose is dropped."""
    if not isinstance(report, dict):
        return None
    try:
        value = _clamp01(float(report.get("value")))
    except (TypeError, ValueError):
        return None
    band = report.get("band")
    show = report.get("show")
    if band not in BANDS or show not in SHOWS:
        return None
    if bool(report.get("abstain")) != (band == "abstain"):
        band = band_for(value)
        show = show_for(band)
    cleaned = signal(report.get("basis") if isinstance(report.get("basis"), list) else [], calibration_model=str(report.get("calibration_model") or "identity"))
    cleaned["value"] = value
    cleaned["band"] = band if band in BANDS else cleaned["band"]
    cleaned["show"] = show if show in SHOWS else cleaned["show"]
    cleaned["abstain"] = cleaned["band"] == "abstain"
    link = report.get("weakest_link")
    if isinstance(link, str) and _label(link):
        cleaned["weakest_link"] = link
    return cleaned


def _label(value: Any) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= 64 and all(ch.islower() or ch.isdigit() or ch in "_.:-" for ch in value)
