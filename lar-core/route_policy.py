"""Live routing policy. Item 40. LiteLLM only executes the named deployment.

The owner can pin a route per task type. Every decision is recorded. Catalog
changes stay a pull request: startup refuses a name that /model/info does not
list. Clearance is CL.1; anything else fails closed to lar-local. A sensitive
span never takes a cloud route unless redaction is actually applied.
Degraded outcomes are not learned.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from budget import SUBSCRIPTION_RUNNERS, reserve_check
from circadian import quiet as circadian_quiet
from model_select import beta_counts, load_hardware, load_priors, local_fits

LAM0 = 0.5
LAM_LAT = 0.3
LAM_URG = 0.4
LAM_QUIET = 0.3
C_REF = 0.01
LAT_MAX_MS = 30_000.0
L_BUDGET_MS = 4_000.0
DELTA_WAIT = 0.05
SWITCH_GAIN = 0.05
SWITCH_SOLVES = 3
RESOLVE_EVERY = timedelta(minutes=5)
HALF_LIFE_DAYS = 30.0
POLICY_VERSION = "route-1"
PRIVACY_RANK = {"local_only": 0, "tailnet": 1, "cloud_ok": 2}
OWNER_PURPOSES = frozenset({"chat", "owner", "answer", "turn"})
EXPLICIT_ALIASES = frozenset({"lar-fast", "lar-default", "lar-local", "lar-deep"})
_STATE: "PolicyState | None" = None


class CatalogError(RuntimeError):
    """A route the policy can name is missing from /model/info."""


class PolicyState:
    def __init__(self) -> None:
        self.cache: dict[tuple[str, str, bool], dict[str, Any]] = {}


def policy_state() -> PolicyState:
    global _STATE
    if _STATE is None:
        _STATE = PolicyState()
    return _STATE


def lam_cost(pacing_factor: float) -> float:
    return LAM0 / max(0.1, float(pacing_factor))


def late_frac(lat_ms: float, budget_ms: float) -> float:
    budget = float(budget_ms)
    if budget <= 0:
        return 0.0 if float(lat_ms) <= 0 else 1.0
    return max(0.0, float(lat_ms) - budget) / budget


def utility(
    *,
    q_sample: float,
    cost: float,
    lat_ms: float,
    cloud: bool,
    pacing_factor: float,
    quiet_hours: bool,
    urgency: float,
    l_budget_ms: float = L_BUDGET_MS,
    lat_max_ms: float = LAT_MAX_MS,
    c_ref: float = C_REF,
) -> float:
    """U = q̃ - λ_cost·c/c_ref - λ_lat·late - λ_quiet·cloud·c/c_ref + λ_urg·u·(1 - l/l_max)."""
    ratio = float(cost) / float(c_ref) if c_ref else 0.0
    quiet_lam = LAM_QUIET if quiet_hours and cloud else 0.0
    span = float(lat_max_ms) if lat_max_ms else 1.0
    return (
        float(q_sample)
        - lam_cost(pacing_factor) * ratio
        - LAM_LAT * late_frac(lat_ms, l_budget_ms)
        - quiet_lam * ratio
        + LAM_URG * float(urgency) * (1.0 - float(lat_ms) / span)
    )


def decay_posterior(
    alpha: float,
    beta: float,
    *,
    updated_at: datetime | None,
    now: datetime,
    prior_alpha: float = 1.0,
    prior_beta: float = 1.0,
    half_life_days: float = HALF_LIFE_DAYS,
) -> tuple[float, float]:
    """Evidence decays toward the prior with a 30-day half-life."""
    if updated_at is None:
        return float(alpha), float(beta)
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    age_days = max(0.0, (now - updated_at).total_seconds() / 86400.0)
    factor = 0.5 ** (age_days / float(half_life_days))
    return (
        float(prior_alpha) + (float(alpha) - float(prior_alpha)) * factor,
        float(prior_beta) + (float(beta) - float(prior_beta)) * factor,
    )


def observe_outcome(
    *,
    success: bool,
    degraded: bool = False,
    alpha: float = 1.0,
    beta: float = 1.0,
    conn: Any = None,
    task_type: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Skip learning when degraded=true. Does not undo model_select's rule."""
    if degraded:
        return {
            "task_type": task_type,
            "model": model,
            "learned": False,
            "degraded": True,
            "alpha": float(alpha),
            "beta": float(beta),
        }
    if conn is not None and task_type and model:
        from model_select import record_outcome

        recorded = record_outcome(conn, task_type, model, success, degraded=False)
        recorded["learned"] = True
        recorded["degraded"] = False
        return recorded
    if success:
        alpha += 1.0
    else:
        beta += 1.0
    return {
        "task_type": task_type,
        "model": model,
        "learned": True,
        "degraded": False,
        "alpha": float(alpha),
        "beta": float(beta),
    }


def nameable_routes(priors: dict[str, Any] | None = None) -> list[str]:
    loaded = priors if priors is not None else load_priors()
    names = []
    for row in loaded.get("priors") or []:
        model = str(row.get("model") or "")
        if model and model not in names and model not in SUBSCRIPTION_RUNNERS:
            names.append(model)
    return names


def _model_names(model_info: dict[str, Any]) -> set[str]:
    found = set()
    rows = model_info.get("data") if isinstance(model_info, dict) else None
    if rows is None and isinstance(model_info, dict):
        rows = model_info.get("models")
    for row in rows or []:
        if isinstance(row, str):
            found.add(row)
            continue
        if not isinstance(row, dict):
            continue
        info = row.get("model_info") if isinstance(row.get("model_info"), dict) else {}
        for key in ("model_name", "model", "id"):
            if row.get(key):
                found.add(str(row[key]))
            if info.get(key):
                found.add(str(info[key]))
    return found


def startup_check(model_info: dict[str, Any], priors: dict[str, Any] | None = None) -> dict[str, Any]:
    """Every route the policy can name must exist in /model/info. defer is not a deployment."""
    named = nameable_routes(priors)
    present = _model_names(model_info)
    missing = [route for route in named if route not in present]
    if missing:
        raise CatalogError("missing " + ",".join(missing))
    return {"ok": True, "routes": named}


def _initiator(purpose: str | None, explicit: str | None) -> str:
    if explicit in {"owner", "scheduler"}:
        return explicit
    if purpose and (purpose in OWNER_PURPOSES or purpose.startswith("chat")):
        return "owner"
    return "scheduler"


def _is_local(name: str, info: dict[str, Any]) -> bool:
    if info.get("local") is True or info.get("lar_privacy") == "local_only":
        return True
    return name == "lar-local" or name.startswith("lar-local/")


def _is_subscription(name: str, info: dict[str, Any]) -> bool:
    runner = str(info.get("lar_runner") or info.get("runner") or "")
    return name in SUBSCRIPTION_RUNNERS or runner in SUBSCRIPTION_RUNNERS


def _catalog_lists_models(model_info: dict[str, Any] | None) -> bool:
    """True when /model/info names at least one deployment the policy can score."""
    if not isinstance(model_info, dict):
        return False
    return bool(_deployments(model_info) or _model_names(model_info))


def _deployments(model_info: dict[str, Any]) -> list[dict[str, Any]]:
    rows = model_info.get("data") if isinstance(model_info, dict) else None
    found = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        info = dict(row.get("model_info") or {})
        name = str(row.get("model_name") or info.get("id") or "")
        if not name or name == "defer":
            continue
        found.append({"name": name, "info": info})
    return found


def _prior_row(priors: dict[str, Any], task_type: str, name: str) -> dict[str, Any] | None:
    for row in priors.get("priors") or []:
        if row["task_type"] == task_type and row["model"] == name:
            return row
    return None


def _mean(alpha: float, beta: float) -> float:
    total = float(alpha) + float(beta)
    if total <= 0:
        return 0.5
    return float(alpha) / total


def _clearance_of(
    spans: list[dict[str, Any]],
    destination: str,
    override: Callable[..., str] | None,
) -> str:
    if override is not None:
        try:
            result = override(spans, destination)
        except Exception:
            return "local_only"
    else:
        try:
            from stages import current

            registry = current()
            if registry.is_placeholder("clearance"):
                return "local_only"
            result = registry.get("clearance")(spans or [], destination)
        except Exception:
            return "local_only"
    if result not in {"local_only", "tailnet", "cloud_ok", "redact", "block"}:
        return "local_only"
    return str(result)


def _sensitive(spans: list[dict[str, Any]]) -> bool:
    for span in spans:
        if isinstance(span, dict) and span.get("class") in {"sensitive", "secret"}:
            return True
    return False


def _privacy_ok(route_privacy: str, request_privacy: str) -> bool:
    if route_privacy not in PRIVACY_RANK or request_privacy not in PRIVACY_RANK:
        return False
    return PRIVACY_RANK[route_privacy] <= PRIVACY_RANK[request_privacy]


def _net_allows(local: bool, net_state: dict[str, Any] | None) -> bool:
    if local or net_state is None:
        return True
    if "vpn_up" not in net_state and "ok" not in net_state:
        return True
    if "ok" in net_state:
        return bool(net_state.get("ok"))
    return bool(net_state.get("vpn_up"))


def resolve_net(net_state: dict[str, Any] | None, client: Any = None) -> dict[str, Any] | None:
    """GET /lar/v1/net/state when a client is present. Missing endpoint stays open."""
    if net_state is not None:
        return net_state
    if client is None:
        return None
    getter = getattr(client, "get", None)
    if getter is None:
        return None
    try:
        response = getter("/lar/v1/net/state")
    except Exception:
        return None
    status = getattr(response, "status_code", 200)
    if status == 404:
        return None
    try:
        body = response.json()
    except Exception:
        return None
    return body if isinstance(body, dict) else None


def _consider(
    state: PolicyState,
    key: tuple[str, str, bool],
    route: str,
    score: float,
    now: datetime,
) -> tuple[str, float, bool]:
    """Re-solve every 5 minutes. Switch only after gain > 0.05 for 3 solves."""
    cached = state.cache.get(key)
    if cached is not None and now - cached["at"] < RESOLVE_EVERY:
        return str(cached["route"]), float(cached["utility"]), False
    if cached is None:
        state.cache[key] = {"route": route, "utility": float(score), "at": now, "streak": 0, "challenger": None}
        return route, float(score), True
    gain = float(score) - float(cached["utility"])
    if route != cached["route"] and gain > SWITCH_GAIN:
        streak = int(cached["streak"]) + 1 if cached.get("challenger") == route else 1
        if streak >= SWITCH_SOLVES:
            state.cache[key] = {"route": route, "utility": float(score), "at": now, "streak": 0, "challenger": None}
            return route, float(score), True
        cached["streak"] = streak
        cached["challenger"] = route
        cached["at"] = now
        return str(cached["route"]), float(cached["utility"]), False
    cached["at"] = now
    cached["streak"] = 0
    cached["challenger"] = None
    if route == cached["route"]:
        cached["utility"] = float(score)
    return str(cached["route"]), float(cached["utility"]), False


def _event(ns: str, decision_id: str, chosen: str) -> dict[str, Any]:
    from ulid import ULID

    from lar_bus import new_envelope, validate_envelope

    if not decision_id:
        decision_id = str(ULID())
    event = new_envelope(
        type="lar.model.route.decided",
        source="lar://core/route",
        namespace=ns,
        actor={"kind": "system", "principal": "svc:lar_core"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={"decision_id": decision_id, "chosen": chosen},
        subject=decision_id,
    )
    validate_envelope(event)
    return event


def _store(conn: Any, ns: str, record: dict[str, Any]) -> None:
    if conn is None:
        return
    import json

    with conn.transaction():
        role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
        if role:
            conn.execute("SET LOCAL ROLE lar_app")
        conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
        conn.execute(
            """
            INSERT INTO lar.route_decisions (
              decision_id, ns, request_id, run_id, task_type, initiator, chosen,
              defer, explore, policy_version, quiet, privacy, q_min, urgency,
              pacing_factor, remaining_eur, refused, redacted, candidates, record
            ) VALUES (
              %s, %s, %s, %s, %s, %s, %s,
              %s, %s, %s, %s, %s, %s, %s,
              %s, %s, %s, %s, %s::jsonb, %s::jsonb
            )
            """,
            (
                record["decision_id"],
                ns,
                record.get("request_id"),
                record.get("run_id"),
                record["task_type"],
                record["initiator"],
                record["chosen"],
                bool(record.get("defer")),
                bool(record.get("explore")),
                record["policy_version"],
                bool(record.get("inputs", {}).get("quiet")),
                record.get("inputs", {}).get("privacy"),
                record.get("inputs", {}).get("q_min"),
                record.get("inputs", {}).get("urgency"),
                record.get("inputs", {}).get("budget", {}).get("pacing_factor"),
                record.get("inputs", {}).get("budget", {}).get("remaining_eur"),
                record.get("refused"),
                bool(record.get("redacted")),
                json.dumps(record.get("candidates") or []),
                json.dumps(record),
            ),
        )


def decide(
    ns: str,
    purpose: str | None = None,
    spans: list[dict[str, Any]] | None = None,
    hint: str | None = None,
    cleared: str | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """route.decide implementation. Callers pass lar_decision_id through metadata."""
    from ulid import ULID

    if not ns:
        raise ValueError("namespace required")
    spans = list(spans or [])
    now = kwargs.get("now") or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    initiator = _initiator(purpose, kwargs.get("initiator"))
    task_type = str(kwargs.get("task_type") or purpose or "chat")
    request_privacy = str(kwargs.get("privacy") or "cloud_ok")
    q_min = float(kwargs.get("q_min") if kwargs.get("q_min") is not None else 0.0)
    urgency = float(kwargs.get("urgency") or 0.0)
    pacing = float(kwargs.get("pacing_factor") if kwargs.get("pacing_factor") is not None else 1.0)
    remaining = float(kwargs.get("remaining_eur") if kwargs.get("remaining_eur") is not None else 1.0e9)
    l_budget = float(kwargs.get("l_budget_ms") or L_BUDGET_MS)
    lat_max = float(kwargs.get("lat_max_ms") or LAT_MAX_MS)
    hard = bool(kwargs.get("deadline_hard") or kwargs.get("hard"))
    time_left = kwargs.get("time_left_ms")
    time_left_f = None if time_left is None else float(time_left)
    if kwargs.get("deadline_allows") is not None:
        deadline_allows = bool(kwargs.get("deadline_allows"))
    else:
        deadline_allows = (not hard) or (time_left_f is not None and time_left_f > l_budget)
    rhythm = kwargs.get("rhythm")
    last_activity = kwargs.get("last_activity")
    quiet_hours = bool(kwargs.get("quiet")) if "quiet" in kwargs and kwargs.get("quiet") is not None else circadian_quiet(now, rhythm, last_activity)
    if initiator == "owner":
        quiet_hours = False
    model_info = kwargs.get("model_info") or {"data": []}
    priors = kwargs.get("priors") if kwargs.get("priors") is not None else load_priors()
    hardware = kwargs.get("hardware") if kwargs.get("hardware") is not None else load_hardware()
    posteriors = kwargs.get("posteriors") or {}
    samples = kwargs.get("samples") or {}
    q_means = kwargs.get("q_means") or {}
    rng = kwargs.get("rng") or random.Random()
    clearance = kwargs.get("clearance")
    net_state = resolve_net(kwargs.get("net_state"), kwargs.get("net_client"))
    pin = kwargs.get("pin")
    pins = kwargs.get("pins") or {}
    if not pin and task_type in pins:
        pin = pins[task_type]
    state = kwargs.get("state") if kwargs.get("state") is not None else policy_state()
    use_cache = bool(kwargs.get("use_cache", initiator != "owner"))
    quiet_spent = float(kwargs.get("quiet_spent") or 0.0)
    quiet_cap = kwargs.get("quiet_cap")

    sensitive = _sensitive(spans)
    evaluated: list[dict[str, Any]] = []
    for item in _deployments(model_info):
        name = item["name"]
        info = item["info"]
        local = _is_local(name, info)
        route_privacy = str(info.get("lar_privacy") or ("local_only" if local else "cloud_ok"))
        cost = float(info.get("lar_cost_eur") if info.get("lar_cost_eur") is not None else info.get("cost_eur") or 0)
        lat = float(info.get("lar_latency_ms") if info.get("lar_latency_ms") is not None else info.get("latency_ms") or L_BUDGET_MS)
        size = info.get("size_mb")
        prior = _prior_row(priors, task_type, name)
        prior_alpha, prior_beta = (1.0, 1.0)
        if prior is not None:
            prior_alpha, prior_beta = beta_counts(prior["p"], priors.get("n0") or 10)
            if prior.get("latency_ms") and "lar_latency_ms" not in info and "latency_ms" not in info:
                lat = float(prior["latency_ms"])
            if prior.get("cost_eur") and "lar_cost_eur" not in info and "cost_eur" not in info:
                cost = float(prior["cost_eur"])
        stored = posteriors.get((task_type, name)) or posteriors.get(name)
        updated_at = None
        if isinstance(stored, dict):
            alpha = float(stored.get("alpha", prior_alpha))
            beta = float(stored.get("beta", prior_beta))
            updated_at = stored.get("updated_at")
        elif isinstance(stored, (tuple, list)) and len(stored) >= 2:
            alpha, beta = float(stored[0]), float(stored[1])
        else:
            alpha, beta = prior_alpha, prior_beta
        alpha, beta = decay_posterior(
            alpha, beta, updated_at=updated_at, now=now, prior_alpha=prior_alpha, prior_beta=prior_beta
        )
        q_mean = float(q_means[name]) if name in q_means else _mean(alpha, beta)
        if name in samples:
            q_sample = float(samples[name])
        else:
            q_sample = float(rng.betavariate(max(alpha, 1e-6), max(beta, 1e-6)))
        violated: list[str] = []
        destination = "lar-local" if local else name.split("/", 1)[0]
        decision = _clearance_of(spans, "lar-local" if local else destination, clearance)
        if cleared == "block":
            decision = "block"
        if decision == "block" or (not local and decision not in {"cloud_ok", "redact"}):
            violated.append("privacy")
        if not local and cleared in {"local_only", "redact", "block"}:
            violated.append("privacy" if cleared != "redact" else "redaction")
        if sensitive and not local:
            violated.append("redaction")
        if not _privacy_ok(route_privacy, request_privacy):
            violated.append("privacy")
        if local and not local_fits(name, hardware, None if size is None else float(size)):
            violated.append("hardware_ok")
        budget_limit = remaining * pacing
        if cost > budget_limit and not local:
            violated.append("budget")
        if not _net_allows(local, net_state):
            violated.append("net_ok")
        if q_mean < q_min:
            violated.append("q_min")
        if hard and time_left_f is not None and lat > time_left_f:
            violated.append("latency")
        if initiator == "scheduler" and _is_subscription(name, info):
            violated.append("subscription")
        cloud = not local
        score = utility(
            q_sample=q_sample,
            cost=cost,
            lat_ms=lat,
            cloud=cloud,
            pacing_factor=pacing,
            quiet_hours=quiet_hours,
            urgency=urgency,
            l_budget_ms=l_budget,
            lat_max_ms=lat_max,
        )
        evaluated.append(
            {
                "route": name,
                "q_mean": q_mean,
                "q_sample": q_sample,
                "cost_eur": cost,
                "lat_ms": lat,
                "local": local,
                "feasible": not violated,
                "violated": violated,
                "utility": score if not violated else None,
                "clearance": decision,
            }
        )

    feasible = [row for row in evaluated if row["feasible"]]
    local_feasible = [row for row in feasible if row["local"]]
    later = [row for row in evaluated if "q_min" not in row["violated"] and "privacy" not in row["violated"] and "hardware_ok" not in row["violated"]]
    best_later = max((row["q_mean"] for row in later), default=0.0)
    defer_u = float("-inf")
    defer_ok = (quiet_hours or pacing < 1.0) and initiator == "scheduler"
    if defer_ok and not (hard and time_left_f is not None and not deadline_allows):
        if deadline_allows:
            defer_u = best_later - DELTA_WAIT
    forced_defer = False
    if (
        initiator == "scheduler"
        and quiet_hours
        and not local_feasible
        and deadline_allows
        and not (hard and time_left_f is not None and time_left_f <= l_budget)
    ):
        forced_defer = True

    refused = None
    warning = False
    breach = None
    chosen_row = None
    defer = False
    if forced_defer:
        defer = True
        chosen_row = None
    elif feasible:
        chosen_row = max(feasible, key=lambda row: row["utility"])
        if defer_u > float(chosen_row["utility"]):
            defer = True
            chosen_row = None
    elif any("privacy" in row["violated"] or "redaction" in row["violated"] or row["clearance"] == "block" for row in evaluated) and not any(
        row["local"] and "hardware_ok" not in row["violated"] and "privacy" not in row["violated"] for row in evaluated
    ):
        if any("subscription" in row["violated"] for row in evaluated) and not any(
            "privacy" in row["violated"] for row in evaluated
        ):
            refused = "POLICY_DENIED"
        else:
            refused = "PRIVACY_BLOCKED" if any(row["clearance"] == "block" or "privacy" in row["violated"] for row in evaluated) else "POLICY_DENIED"
        if any(row["clearance"] == "block" for row in evaluated) or sensitive:
            refused = "PRIVACY_BLOCKED"
        if any("subscription" in row["violated"] for row in evaluated) and not sensitive and not any(
            row["clearance"] == "block" for row in evaluated
        ):
            only_policy = all((not row["feasible"]) and set(row["violated"]) <= {"subscription", "budget", "q_min"} for row in evaluated)
            if only_policy:
                refused = "POLICY_DENIED"
    else:
        budget_blocked = evaluated and all((not row["feasible"]) and "budget" in row["violated"] or row["local"] for row in evaluated)
        if initiator == "owner":
            pool = [row for row in evaluated if not [item for item in row["violated"] if item != "budget"]]
            if pool:
                chosen_row = min(pool, key=lambda row: (row["cost_eur"], -(row["q_mean"])))
                warning = True
                refused = None
            else:
                refused = "PRIVACY_BLOCKED"
        elif budget_blocked or any("budget" in row["violated"] for row in evaluated):
            defer = True
        else:
            refused = "POLICY_DENIED"
            if any(row["clearance"] == "block" for row in evaluated):
                refused = "PRIVACY_BLOCKED"

    if pin:
        pinned = next((row for row in evaluated if row["route"] == pin), None)
        if pinned is not None and pinned["feasible"]:
            chosen_row = pinned
            defer = False
            refused = None
        elif pinned is not None:
            warning = True

    if defer:
        chosen = "defer"
        alias = "defer"
    elif chosen_row is not None:
        chosen = str(chosen_row["route"])
        alias = chosen.split("/", 1)[0] if not chosen.startswith("lar-") else chosen
        if "/" in chosen:
            alias = chosen.split("/", 1)[0]
        else:
            alias = chosen
    else:
        chosen = "lar-local"
        alias = "lar-local"
        if refused is None and not any(row["route"] == "lar-local" and row["feasible"] for row in evaluated):
            alias = "lar-local"

    if initiator != "owner" and use_cache and refused is None and isinstance(state, PolicyState):
        raw_score = chosen_row["utility"] if chosen_row is not None else (defer_u if defer else 0.0)
        score = 0.0 if raw_score is None or raw_score == float("-inf") else float(raw_score)
        chosen, _kept, _switched = _consider(state, (task_type, initiator, quiet_hours), chosen, score, now)
        if chosen == "defer":
            defer = True
            alias = "defer"
        else:
            defer = False
            alias = chosen.split("/", 1)[0] if "/" in chosen else chosen
            chosen_row = next((row for row in evaluated if row["route"] == chosen), chosen_row)

    redacted = False
    if chosen_row is not None and not chosen_row["local"] and sensitive:
        alias = "lar-local"
        chosen = "lar-local"
        redacted = False
        defer = False

    # An empty catalog is not a scored choice. A cleared explicit alias stays;
    # an absent alias, a sensitive span, or a blocked clearance fails closed.
    if not _catalog_lists_models(model_info):
        if hint in EXPLICIT_ALIASES and not sensitive and cleared == "cloud_ok":
            alias = str(hint)
            chosen = str(hint)
            defer = False
            refused = None
            redacted = False
            chosen_row = None
        else:
            alias = "lar-local"
            chosen = "lar-local"
            defer = False
            redacted = False
            chosen_row = None

    if quiet_cap is not None and chosen_row is not None and not chosen_row["local"] and quiet_hours:
        breach = reserve_check(ns, cost=chosen_row["cost_eur"], quiet_spent=quiet_spent, cap=float(quiet_cap))

    decision_id = str(ULID())
    explore = False
    if chosen_row is not None:
        explore = abs(float(chosen_row["q_sample"]) - float(chosen_row["q_mean"])) > 0.02
    public_candidates = []
    for row in evaluated:
        public_candidates.append(
            {
                "route": row["route"],
                "q_mean": row["q_mean"],
                "q_sample": row["q_sample"],
                "cost_eur": row["cost_eur"],
                "lat_ms": row["lat_ms"],
                "feasible": row["feasible"],
                "violated": list(row["violated"]),
                "utility": row["utility"],
            }
        )
    record = {
        "decision_id": decision_id,
        "request_id": kwargs.get("request_id"),
        "run_id": kwargs.get("run_id"),
        "task_type": task_type,
        "initiator": initiator,
        "inputs": {
            "privacy": request_privacy,
            "q_min": q_min,
            "urgency": urgency,
            "quiet": quiet_hours if initiator != "owner" else False,
            "budget": {"remaining_eur": remaining, "pacing_factor": pacing},
            "net": {"vpn_up": None if net_state is None else bool(net_state.get("vpn_up", True))},
        },
        "candidates": public_candidates,
        "chosen": chosen,
        "defer": defer,
        "explore": explore,
        "refused": refused,
        "redacted": redacted,
        "warning": warning,
        "executor": {
            "litellm_model": "lar-local" if defer or alias == "defer" else alias,
            "fallbacks": [],
            "metadata": {"lar_decision_id": decision_id},
        },
        "policy_version": POLICY_VERSION,
        "decided_at": now.isoformat(),
    }
    event = _event(ns, decision_id, chosen if chosen != "defer" else "defer")
    try:
        _store(kwargs.get("conn"), ns, record)
    except Exception:
        if kwargs.get("conn") is not None and kwargs.get("strict_store"):
            raise
    return {
        "alias": alias,
        "defer": defer,
        "decision_id": decision_id,
        "chosen": chosen,
        "refused": refused,
        "redacted": redacted,
        "warning": warning,
        "blocked": False,
        "breach": breach,
        "explore": explore,
        "candidates": public_candidates,
        "executor": record["executor"],
        "record": record,
        "event": event,
        "quiet": quiet_hours if initiator != "owner" else False,
    }
