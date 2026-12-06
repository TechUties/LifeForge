"""Privacy-network state, classification, and the owner gate.

Item 35's gate is the hold card. The owner chooses a config-PR draft, a logged
allow-direct exception, or lar-local. None of those choices edits a config file.
Scheduled cloud work waits while the tunnel is down. Owner turns are not held.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

THRESHOLD = 3
FORBIDDEN_KEYS = {"body", "path", "url", "uri", "payload", "query", "content", "text", "message"}
_LOCAL = {"", "lar-local", "defer", "local"}

_notes: list[tuple[datetime, str]] = []
_held: list[dict[str, str]] = []
_observed: dict[str, Any] | None = None


def _now(clock: Callable[[], datetime] | None = None) -> datetime:
    moment = datetime.now(timezone.utc) if clock is None else clock()
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _ulid() -> str:
    from ulid import ULID

    return str(ULID())


def reset() -> None:
    global _observed
    _notes.clear()
    _held.clear()
    _observed = None
    watch.counts.clear()
    watch.raised.clear()
    watch.drafts.clear()
    watch.exceptions.clear()
    watch.choices.clear()


def state_from_public_ip(public_ip: str | None, baseline: str) -> dict[str, Any]:
    """Gluetun /v1/publicip/ip compared with the recorded ISP baseline."""
    if not public_ip or not baseline:
        return {"vpn_up": False, "egress_path": "unavailable"}
    if public_ip.strip() == baseline.strip():
        return {"vpn_up": False, "egress_path": "isp_direct"}
    return {"vpn_up": True, "egress_path": "vpn_tunnel"}


def current_net_state() -> dict[str, Any] | None:
    """None when no probe is configured, so an unconfigured host does not hold."""
    url = os.environ.get("GLUETUN_CONTROL_URL", "").strip()
    if not url:
        return None
    baseline = os.environ.get("LAR_ISP_BASELINE_IP", "")
    import json
    import urllib.request

    try:
        with urllib.request.urlopen(url.rstrip("/") + "/v1/publicip/ip", timeout=2) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
    except Exception:
        return {"vpn_up": False, "egress_path": "unavailable"}
    ip = body.get("public_ip") or body.get("ip")
    return state_from_public_ip(None if ip is None else str(ip), baseline)


def set_observed(state: dict[str, Any] | None) -> None:
    global _observed
    if state is None:
        _observed = None
        return
    path = str(state.get("egress_path") or ("vpn_tunnel" if state.get("vpn_up") else "unavailable"))
    _observed = {"vpn_up": bool(state.get("vpn_up")), "egress_path": path}


def note_classification(record: dict[str, Any], *, now: datetime | None = None) -> None:
    if set(record) & FORBIDDEN_KEYS:
        raise ValueError("classification record")
    for key, value in record.items():
        if isinstance(value, str) and ("/" in value or " " in value):
            raise ValueError("classification record")
        if key in {"body", "path"}:
            raise ValueError("classification record")
    _notes.append((_now(lambda: now) if now is not None else _now(), str(record.get("protection") or "")))


def protected_ratio(now: datetime | None = None) -> float:
    moment = _now(lambda: now) if now is not None else _now()
    cutoff = moment - timedelta(hours=1)
    window = [label for stamp, label in _notes if stamp >= cutoff]
    if not window:
        return 1.0
    return sum(1 for label in window if label == "protected") / len(window)


def snapshot() -> dict[str, Any]:
    if _observed is not None:
        vpn_up = bool(_observed["vpn_up"])
        path = str(_observed["egress_path"])
    else:
        probed = current_net_state()
        if probed is None:
            vpn_up = False
            path = "unavailable"
        else:
            vpn_up = bool(probed.get("vpn_up"))
            path = str(probed.get("egress_path") or "unavailable")
    return {
        "vpn_up": vpn_up,
        "egress_path": path,
        "protected_ratio_1h": protected_ratio(),
        "held_requests": len(_held),
    }


def _cloud(route: str | None) -> bool:
    if route is None:
        return False
    name = str(route)
    if name in _LOCAL or name.startswith("lar-local"):
        return False
    return True


def _tunnel(state: dict[str, Any]) -> bool:
    path = state.get("egress_path")
    if path == "vpn_tunnel":
        return True
    if path in {"isp_direct", "unavailable", "local"}:
        return False
    return bool(state.get("vpn_up"))


def _envelope(event_type: str, ns: str, *, detail: str, idempotency_key: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    from lar_bus import new_envelope, validate_envelope

    event = new_envelope(
        type=event_type,
        source="lar://core/net",
        namespace=ns,
        actor={"kind": "scheduler", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "public", "content_trust": "untrusted"},
        data={} if data is None else data,
        failure={"class": "NETWORK_UNPROTECTED", "retryable": True, "detail": detail},
        idempotency_key=idempotency_key,
    )
    validate_envelope(event)
    return event


def _choices() -> list[dict[str, Any]]:
    return [
        {
            "id": "switch_alias",
            "label_code": "net.switch_alias",
            "kind": "config_pr_draft",
            "target": "litellm/config.yaml",
            "applied": False,
        },
        {
            "id": "allow_direct",
            "label_code": "net.allow_direct",
            "kind": "logged_exception",
            "applied": False,
        },
        {
            "id": "lar_local",
            "label_code": "net.lar_local",
            "kind": "route",
            "route": "lar-local",
            "applied": False,
        },
    ]


def _card(ns: str, title_code: str, provider: str | None, detail: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    card_id = _ulid()
    card = {
        "card_id": card_id,
        "ns": ns,
        "kind": "notice",
        "state": "needs_you",
        "title_code": title_code,
        "provider_id": provider,
        "options": _choices(),
    }
    signal = "lar.net.provider.unprotected" if title_code == "net.provider_unprotected" else "lar.net.policy.held"
    events = [
        _envelope(signal, ns, detail=detail, idempotency_key=f"{signal}.{card_id}"),
        _envelope(
            "lar.ui.card.needs_you",
            ns,
            detail=detail,
            idempotency_key=f"card.needs_you.{card_id}",
            data={"card_id": card_id, "kind": "notice", "state": "needs_you"},
        ),
    ]
    return card, events


class NetWatch:
    """Counts VPN-path failures and records the owner's choice. It does not edit config."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.raised: set[str] = set()
        self.drafts: list[dict[str, Any]] = []
        self.exceptions: list[dict[str, Any]] = []
        self.choices: list[dict[str, Any]] = []

    def observe(
        self,
        *,
        ns: str,
        provider: str,
        egress_path: str,
        status: int | None = None,
        captcha: bool = False,
        connect_failed: bool = False,
    ) -> dict[str, Any]:
        if egress_path != "vpn_tunnel":
            return {"raised": False, "event": None, "events": [], "card": None}
        bad = connect_failed or captcha or status in {403, 451}
        if not bad or not provider:
            return {"raised": False, "event": None, "events": [], "card": None}
        self.counts[provider] = self.counts.get(provider, 0) + 1
        if self.counts[provider] < THRESHOLD or provider in self.raised:
            return {"raised": False, "event": None, "events": [], "card": None}
        self.raised.add(provider)
        card, events = _card(ns, "net.provider_unprotected", provider, "provider_blocked")
        signal = next(item for item in events if item["type"] == "lar.net.provider.unprotected")
        return {
            "raised": True,
            "event": signal,
            "events": events,
            "card": card,
            "failure_class": "NETWORK_UNPROTECTED",
        }

    def choose(self, provider: str, choice: str) -> dict[str, Any]:
        """Record the owner's choice. A config draft is not written to disk."""
        if choice == "switch_alias":
            draft = {
                "kind": "config_pr_draft",
                "target": "litellm/config.yaml",
                "applied": False,
                "provider": provider,
                "alias": "lar-local",
            }
            self.drafts.append(draft)
            return {"applied": False, "draft": draft}
        if choice == "allow_direct":
            row = {"provider": provider, "choice": "allow_direct", "revocable": True}
            self.exceptions.append(row)
            return {"applied": False, "logged": row}
        if choice == "lar_local":
            self.choices.append({"provider": provider, "route": "lar-local"})
            return {"applied": False, "route": "lar-local"}
        raise ValueError("choice")


watch = NetWatch()


def hold_scheduled_cloud(
    ns: str,
    route: str | None,
    *,
    origin_kind: str,
    net_state: dict[str, Any] | None,
    publish: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Queue a scheduled cloud call while the tunnel is down. Owner turns proceed."""
    if not ns:
        raise ValueError("namespace required")
    path = None if net_state is None else net_state.get("egress_path")
    if origin_kind != "scheduler" or not _cloud(route) or net_state is None:
        recorded = "vpn_tunnel" if path == "vpn_tunnel" else path
        return {
            "held": False,
            "proceed": True,
            "egress_path": recorded,
            "card": None,
            "events": [],
            "failure_class": None,
        }
    if _tunnel(net_state):
        _held.clear()
        return {
            "held": False,
            "proceed": True,
            "egress_path": "vpn_tunnel",
            "card": None,
            "events": [],
            "failure_class": None,
        }
    card, events = _card(ns, "net.tunnel_down", None, "vpn_down")
    _held.append({"ns": ns, "route": str(route)})
    if publish is not None:
        for event in events:
            publish(event)
    return {
        "held": True,
        "proceed": False,
        "egress_path": path,
        "card": card,
        "events": events,
        "failure_class": "NETWORK_UNPROTECTED",
        "queued": True,
    }
