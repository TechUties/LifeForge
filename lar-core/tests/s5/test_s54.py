"""S5.4 circadian cost, quiet reserve, and the live routing policy.

Static checks only. Postgres, when used, is an ephemeral container on
LAR_MIGRATE_TEST_PG_PORT (default 55730), never the live stack database.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from ulid import ULID

from app import create_app
from budget import daily_allowance, load_budgets, quiet_cloud_cap, remaining_days, reserve_check, reserve_rho
from circadian import (
    circ,
    confirm_rhythm,
    effective,
    infer_rhythm,
    observe_tz,
    phase,
    suggest_send_time,
)
from identity import IdentityVerifier, sign_token
from interrupt import interrupt_cost, judge
from route_policy import (
    CatalogError,
    PolicyState,
    _consider,
    decay_posterior,
    decide,
    observe_outcome,
    startup_check,
    utility,
)
from stages import load_stages
from stages.s5_local_queue import LocalQueue

ROOT = Path(__file__).resolve().parents[3]
ZURICH = ZoneInfo("Europe/Zurich")
NY = ZoneInfo("America/New_York")
HW = {"ollama_mem_mb": 2048, "models": [{"name": "lar-local", "size_mb": 900}]}
PRIORS = {"n0": 10, "priors": []}
NIGHT = datetime(2026, 12, 6, 3, 0, tzinfo=ZURICH)
DAY = datetime(2026, 12, 5, 15, 0, tzinfo=ZURICH)


def _info(*rows: dict) -> dict:
    data = []
    for row in rows:
        data.append(
            {
                "model_name": row["name"],
                "model_info": {
                    "lar_privacy": row.get("privacy", "cloud_ok"),
                    "lar_cost_eur": row.get("cost", 0.0),
                    "lar_latency_ms": row.get("lat", 800),
                    "size_mb": row.get("size_mb"),
                    "local": row.get("local", False),
                    "lar_runner": row.get("runner"),
                },
            }
        )
    return {"data": data}


def _route(**kwargs):
    base = dict(
        model_info=_info(
            {"name": "lar-local", "privacy": "local_only", "cost": 0.0, "lat": 1500, "local": True, "size_mb": 900},
            {"name": "lar-fast", "privacy": "cloud_ok", "cost": 0.0008, "lat": 800},
        ),
        hardware=HW,
        priors=PRIORS,
        q_means={"lar-local": 0.75, "lar-fast": 0.80},
        samples={"lar-local": 0.75, "lar-fast": 0.80},
        q_min=0.6,
        urgency=0.2,
        pacing_factor=1.0,
        remaining_eur=10.0,
        state=PolicyState(),
        use_cache=False,
        clearance=lambda spans, destination: "local_only" if destination == "lar-local" else "cloud_ok",
    )
    base.update(kwargs)
    purpose = base.pop("purpose", "deepwork.draft")
    spans = base.pop("spans", None)
    hint = base.pop("hint", None)
    return decide("sebastian", purpose, spans, hint, None, **base)


def test_circ_table_including_dst_and_activity_override():
    assert circ(datetime(2026, 3, 28, 3, 0, tzinfo=ZURICH)) == 1.0
    assert circ(datetime(2026, 3, 29, 1, 30, tzinfo=ZURICH)) == 1.0
    assert circ(datetime(2026, 3, 29, 3, 0, tzinfo=ZURICH)) == 1.0
    assert circ(datetime(2026, 3, 29, 7, 15, tzinfo=ZURICH)) == 1.0
    assert circ(datetime(2026, 10, 25, 1, 30, tzinfo=ZURICH)) == 1.0
    assert circ(datetime(2026, 10, 25, 3, 0, tzinfo=ZURICH)) == 1.0
    assert circ(datetime(2026, 7, 1, 12, 0, tzinfo=ZURICH)) == 0.2
    assert circ(datetime(2026, 7, 1, 21, 30, tzinfo=ZURICH)) == 0.7
    assert circ(datetime(2026, 7, 1, 7, 40, tzinfo=ZURICH)) == 0.7
    assert circ(datetime(2026, 7, 1, 8, 0, tzinfo=ZURICH)) == 0.2
    awake = datetime(2026, 7, 1, 3, 10, tzinfo=ZURICH)
    assert circ(awake, last_activity=awake - timedelta(minutes=10)) == 0.2
    stated = {
        "source": "owner_stated",
        "tz": "Europe/Zurich",
        "weekly": {
            "sat": {
                "sleep": ["01:00", "09:00"],
                "peak": [["10:00", "12:00"]],
                "winddown_min": 60,
                "wake_buffer_min": 30,
            }
        },
    }
    assert phase(datetime(2026, 12, 5, 2, 0, tzinfo=ZURICH), stated) == "sleep"
    assert circ(datetime(2026, 12, 5, 10, 30, tzinfo=ZURICH), stated) == 0.4
    recent = datetime(2026, 12, 5, 2, 0, tzinfo=ZURICH)
    assert circ(recent, stated, recent - timedelta(minutes=5)) == 0.2


def test_owner_stated_wins_and_inference_waits_for_confirmation():
    now = datetime(2026, 12, 6, 12, 0, tzinfo=ZURICH)
    activity = []
    for day in range(21):
        base = datetime(2026, 11, 16, tzinfo=ZURICH) + timedelta(days=day)
        activity.append(base.replace(hour=23, minute=0))
        activity.append(base.replace(hour=7, minute=30))
    inferred = infer_rhythm(activity, now=now, tz="Europe/Zurich")
    assert inferred["source"] == "inferred"
    assert inferred["confirmed"] is False
    inferred["age_days"] = 30
    assert effective(inferred, now)["source"] == "default"
    with pytest.raises(PermissionError):
        confirm_rhythm(inferred, owner=False)
    confirmed = confirm_rhythm(inferred, owner=True)
    applied = effective(confirmed, now)
    assert applied["source"] == "inferred"
    monday = applied["weekly"]["mon"]["sleep"]
    assert monday == ["23:00", "07:30"]
    young = dict(confirmed)
    young["age_days"] = 10
    assert effective(young, now)["source"] == "default"
    stated = {
        "source": "owner_stated",
        "tz": "Europe/Zurich",
        "age_days": 1,
        "weekly": {"sun": {"sleep": ["00:30", "08:30"], "peak": [], "winddown_min": 60, "wake_buffer_min": 60}},
    }
    assert effective(stated, now)["weekly"]["sun"]["sleep"] == ["00:30", "08:30"]


def test_timezone_shift_over_six_hours_is_marked():
    body = {"source": "owner_stated", "tz": "Europe/Zurich", "weekly": {}}
    when = datetime(2026, 12, 6, 12, 0, tzinfo=ZURICH)
    same, changed = observe_tz(body, "Europe/Berlin", when)
    assert changed is False
    moved, changed = observe_tz(body, "America/Los_Angeles", when)
    assert changed is True
    assert moved["tz"] == "America/Los_Angeles"


def test_suggest_send_time_stays_inside_working_hours():
    person = {
        "tz": "America/New_York",
        "working_hours": {"start": "09:00", "end": "17:00", "days": ["mon", "tue", "wed", "thu", "fri"]},
    }
    night = suggest_send_time(person, datetime(2026, 12, 5, 23, 30, tzinfo=NY))
    assert night.weekday() == 0
    assert night.hour == 9
    assert night.minute == 0
    midday = suggest_send_time(person, datetime(2026, 12, 2, 10, 15, tzinfo=NY))
    assert midday.hour == 10 and midday.minute == 15
    late = suggest_send_time(person, datetime(2026, 12, 2, 18, 0, tzinfo=NY))
    assert late.hour == 9 and late.weekday() == 3
    for moment in (night, midday, late):
        assert not (moment.hour >= 22 or moment.hour < 7)


def test_sleep_push_rule_and_wake_digest():
    weights = [0.50, 0.40, 0.15, 0.10, 0.0, 0.0, 0.0]
    features = {
        "urgency": 1.0,
        "importance": 1.0,
        "actionability": 1.0,
        "confidence": 1.0,
        "interrupt_cost": 0.1,
        "recent_interrupts": 0.0,
        "cost_norm": 0.0,
    }
    now = datetime(2026, 12, 6, 3, 0, tzinfo=ZURICH)
    assert interrupt_cost(0.1, now) == 1.0
    assert interrupt_cost(0.95, DAY) == 0.95
    pushed = judge(features, now=now, context_cost=0.1, weights=weights, ns="sebastian")
    assert pushed["decision"] == "push"
    assert pushed["circ"] == 1.0
    assert pushed["features"]["interrupt_cost"] == 1.0
    assert pushed["deferred_event"] is None
    quiet = dict(features, urgency=0.5)
    held = judge(quiet, now=now, context_cost=0.1, weights=weights, ns="sebastian")
    assert held["decision"] == "digest"
    assert held["held"] is True
    assert held["deferred_until"].astimezone(ZURICH).hour == 8
    assert held["deferred_until"].astimezone(ZURICH).minute == 0
    assert held["deferred_event"]["type"] == "lar.sched.delivery.deferred"
    assert held["deferred_event"]["data"] == {}
    evening = datetime(2026, 12, 5, 23, 0, tzinfo=ZURICH)
    later = judge(quiet, now=evening, context_cost=0.1, weights=weights)
    assert later["deferred_until"].astimezone(ZURICH).date().isoformat() == "2026-12-06"


def test_reserve_math_does_not_block_the_owner():
    assert reserve_rho(load_budgets()) == 0.75
    assert daily_allowance(30, 10, 1) == 3
    assert daily_allowance(30, 10, 0.5) == 1.5
    assert quiet_cloud_cap(3, rho=0.75) == pytest.approx(0.75)
    assert quiet_cloud_cap(1.5, rho=0.75) == pytest.approx(0.375)
    assert remaining_days(datetime(2026, 12, 6, 12, tzinfo=ZURICH)) == 26
    assert remaining_days(datetime(2026, 12, 31, 23, tzinfo=ZURICH)) == 1
    breach = reserve_check("sebastian", cost=0.1, quiet_spent=0.7, cap=0.75)
    assert breach["exceeded"] is True
    assert breach["blocked"] is False
    assert breach["event"]["type"] == "lar.budget.reserve_breach"
    assert breach["event"]["data"] == {}
    room = reserve_check("sebastian", cost=0.1, quiet_spent=0.1, cap=0.75)
    assert room["exceeded"] is False
    assert room["blocked"] is False


def test_utility_matches_the_objective():
    score = utility(
        q_sample=0.8,
        cost=0.0008,
        lat_ms=800,
        cloud=True,
        pacing_factor=1.0,
        quiet_hours=True,
        urgency=0.2,
    )
    ratio = 0.0008 / 0.01
    expected = 0.8 - 0.5 * ratio - 0.3 * 0 - 0.3 * ratio + 0.4 * 0.2 * (1 - 800 / 30000)
    assert score == pytest.approx(expected)


def test_objective_fixtures_quiet_awake_pacing_deadline_and_privacy():
    night = _route(now=NIGHT, initiator="scheduler", purpose="deepwork.draft")
    assert night["chosen"] == "lar-local"
    assert night["defer"] is False
    owner = _route(now=NIGHT, initiator="owner", purpose="chat")
    assert owner["chosen"] == "lar-fast"
    assert owner["quiet"] is False
    low = _route(
        now=DAY,
        initiator="scheduler",
        quiet=False,
        pacing_factor=0.2,
        q_means={"lar-local": 0.80, "lar-fast": 0.88},
        samples={"lar-local": 0.80, "lar-fast": 0.88},
        model_info=_info(
            {"name": "lar-local", "privacy": "local_only", "cost": 0.0, "lat": 1500, "local": True, "size_mb": 900},
            {"name": "lar-fast", "privacy": "cloud_ok", "cost": 0.001, "lat": 800},
        ),
    )
    high = _route(
        now=DAY,
        initiator="scheduler",
        quiet=False,
        pacing_factor=1.0,
        q_means={"lar-local": 0.80, "lar-fast": 0.88},
        samples={"lar-local": 0.80, "lar-fast": 0.88},
        model_info=_info(
            {"name": "lar-local", "privacy": "local_only", "cost": 0.0, "lat": 1500, "local": True, "size_mb": 900},
            {"name": "lar-fast", "privacy": "cloud_ok", "cost": 0.001, "lat": 800},
        ),
    )
    assert low["chosen"] == "lar-local"
    assert high["chosen"] == "lar-fast"
    urgent = _route(
        now=NIGHT,
        initiator="scheduler",
        deadline_hard=True,
        time_left_ms=2000,
        urgency=0.95,
        q_min=0.5,
        model_info=_info(
            {"name": "lar-local", "privacy": "local_only", "cost": 0.0, "lat": 8000, "local": True, "size_mb": 900},
            {"name": "lar-fast", "privacy": "cloud_ok", "cost": 0.001, "lat": 800},
        ),
        q_means={"lar-local": 0.7, "lar-fast": 0.8},
        samples={"lar-local": 0.7, "lar-fast": 0.8},
    )
    assert urgent["chosen"] == "lar-fast"
    private = _route(now=DAY, initiator="owner", privacy="local_only", quiet=False)
    assert private["chosen"] == "lar-local"


def test_infeasible_privacy_policy_and_budget():
    blocked = _route(
        now=DAY,
        initiator="scheduler",
        quiet=False,
        spans=[{"class": "secret", "tags": ["pii:secret"]}],
        hardware={"ollama_mem_mb": 2048, "models": []},
        clearance=lambda spans, destination: "block" if destination != "lar-local" else "local_only",
    )
    assert blocked["refused"] == "PRIVACY_BLOCKED"
    assert blocked["alias"] == "lar-local"
    policy = decide(
        "sebastian",
        "deepwork.draft",
        [],
        None,
        None,
        now=DAY,
        initiator="scheduler",
        quiet=False,
        model_info=_info({"name": "cursor_cli", "privacy": "cloud_ok", "cost": 0.0, "lat": 800, "runner": "cursor_cli"}),
        hardware=HW,
        priors=PRIORS,
        q_means={"cursor_cli": 0.9},
        samples={"cursor_cli": 0.9},
        state=PolicyState(),
        use_cache=False,
        clearance=lambda spans, destination: "cloud_ok",
    )
    assert policy["refused"] == "POLICY_DENIED"
    starved = _route(
        now=DAY,
        initiator="scheduler",
        quiet=False,
        pacing_factor=0.0,
        q_means={"lar-local": 0.2, "lar-fast": 0.9},
        samples={"lar-local": 0.2, "lar-fast": 0.9},
        q_min=0.6,
        remaining_eur=0.0001,
    )
    assert starved["defer"] is True
    warned = _route(
        now=DAY,
        initiator="owner",
        quiet=False,
        pacing_factor=0.0,
        q_means={"lar-local": 0.2, "lar-fast": 0.9},
        samples={"lar-local": 0.2, "lar-fast": 0.9},
        q_min=0.6,
        remaining_eur=0.0001,
    )
    assert warned["blocked"] is False
    assert warned["warning"] is True
    assert warned["chosen"] == "lar-fast"


def test_hysteresis_and_startup_catalog():
    state = PolicyState()
    key = ("draft_reply", "scheduler", False)
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    first, _, switched = _consider(state, key, "lar-local", 0.50, now)
    assert first == "lar-local" and switched is True
    held, _, switched = _consider(state, key, "lar-fast", 0.90, now + timedelta(minutes=1))
    assert held == "lar-local" and switched is False
    held, _, _ = _consider(state, key, "lar-fast", 0.54, now + timedelta(minutes=5))
    assert held == "lar-local"
    held, _, _ = _consider(state, key, "lar-fast", 0.60, now + timedelta(minutes=10))
    assert held == "lar-local"
    held, _, _ = _consider(state, key, "lar-fast", 0.60, now + timedelta(minutes=15))
    assert held == "lar-local"
    switched_route, _, switched = _consider(state, key, "lar-fast", 0.60, now + timedelta(minutes=20))
    assert switched_route == "lar-fast" and switched is True
    flat = PolicyState()
    _consider(flat, key, "lar-local", 0.50, now)
    stayed, _, _ = _consider(flat, key, "lar-fast", 0.54, now + timedelta(minutes=5))
    assert stayed == "lar-local"
    catalog = _info(
        {"name": "lar-local", "privacy": "local_only", "local": True},
        {"name": "lar-fast"},
        {"name": "lar-default"},
        {"name": "lar-deep"},
    )
    assert startup_check(catalog)["ok"] is True
    with pytest.raises(CatalogError):
        startup_check(_info({"name": "lar-local", "privacy": "local_only", "local": True}))


def test_degraded_outcomes_are_not_learned_and_posteriors_decay():
    skipped = observe_outcome(success=True, degraded=True, alpha=2, beta=2)
    assert skipped["learned"] is False
    assert skipped["alpha"] == 2 and skipped["beta"] == 2
    learned = observe_outcome(success=True, degraded=False, alpha=2, beta=2)
    assert learned["learned"] is True
    assert learned["alpha"] == 3
    now = datetime(2026, 12, 6, tzinfo=timezone.utc)
    alpha, beta = decay_posterior(21, 1, updated_at=now - timedelta(days=30), now=now)
    assert alpha == pytest.approx(11)
    assert beta == pytest.approx(1)
    text = (ROOT / "lar-core/model_select.py").read_text(encoding="utf-8")
    assert "if degraded:" in text


def test_three_am_records_sensitive_spans_and_local_queue():
    deep = _route(now=NIGHT, initiator="scheduler", purpose="deepwork.draft", task_type="deep_work")
    assert deep["chosen"] in {"lar-local", "defer"}
    assert deep["event"]["type"] == "lar.model.route.decided"
    assert deep["event"]["data"]["decision_id"] == deep["decision_id"]
    assert deep["event"]["data"]["chosen"] == deep["chosen"]
    assert deep["executor"]["metadata"]["lar_decision_id"] == deep["decision_id"]
    owner = _route(now=NIGHT, initiator="owner", purpose="chat", task_type="draft_reply")
    assert owner["chosen"] == "lar-fast"
    deferred = _route(
        now=NIGHT,
        initiator="scheduler",
        purpose="deepwork.draft",
        task_type="deep_work",
        q_means={"lar-local": 0.4, "lar-fast": 0.8},
        samples={"lar-local": 0.4, "lar-fast": 0.8},
        q_min=0.6,
    )
    assert deferred["chosen"] == "defer"
    sensitive = _route(
        now=DAY,
        initiator="owner",
        quiet=False,
        spans=[{"class": "sensitive", "tags": ["pii:iban"]}],
        clearance=lambda spans, destination: "local_only" if destination == "lar-local" else "redact",
    )
    cloud = sensitive["chosen"] not in {"lar-local", "defer"} and not str(sensitive["chosen"]).startswith("lar-local")
    if cloud:
        assert sensitive["redacted"] is True
    else:
        assert sensitive["chosen"] == "lar-local"
    queue = LocalQueue()
    held = queue.lease("sebastian", priority="background")
    assert held
    moment = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    queue.enqueue("sebastian", "background", "b", enqueued_at=moment, now=moment)
    queue.enqueue("sebastian", "owner_chat", "c", enqueued_at=moment, now=moment)
    queue.enqueue("sebastian", "classification", "k", enqueued_at=moment, now=moment)
    assert queue.ordered() == ["classification", "owner_chat", "background"]
    assert queue.release(held) == "classification"
    fresh = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    waiting = LocalQueue()
    busy = waiting.lease("sebastian")
    waiting.enqueue("sebastian", "background", "old", enqueued_at=fresh - timedelta(hours=23), now=fresh)
    assert waiting.cards == []
    waiting.enqueue("sebastian", "background", "stale", enqueued_at=fresh - timedelta(hours=25), now=fresh)
    assert busy
    assert waiting.cards[-1]["card"]["state"] == "needs_you"
    assert waiting.cards[-1]["event"]["type"] == "lar.ui.card.needs_you"
    assert waiting.cards[-1]["event"]["data"]["kind"] == "notice"


def test_route_requires_identity_and_records_the_decision():
    edge = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"edge": edge.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    app.state.clock = lambda: NIGHT
    client = TestClient(app)
    catalog = _info(
        {"name": "lar-local", "privacy": "local_only", "cost": 0.0, "lat": 1500, "local": True, "size_mb": 900},
        {"name": "lar-fast", "privacy": "cloud_ok", "cost": 0.0008, "lat": 800},
        {"name": "lar-default", "privacy": "cloud_ok", "cost": 0.01, "lat": 2000},
        {"name": "lar-deep", "privacy": "cloud_ok", "cost": 0.02, "lat": 4000},
    )
    body = {
        "purpose": "deepwork.draft",
        "task_type": "deep_work",
        "initiator": "scheduler",
        "model_info": catalog,
        "hardware": HW,
        "priors": PRIORS,
        "q_means": {"lar-local": 0.75, "lar-fast": 0.80},
        "samples": {"lar-local": 0.75, "lar-fast": 0.80},
        "q_min": 0.6,
        "urgency": 0.2,
        "spans": [{"class": "public"}],
    }
    assert client.post("/lar/v1/route", json=body).status_code == 401
    now = int(time.time())
    token = sign_token(
        edge,
        {
            "sub": "owner",
            "ns": "sebastian",
            "joint": [],
            "iss": "edge",
            "aud": "lar_core",
            "iat": now,
            "exp": now + 30,
            "jti": str(ULID()),
        },
    )
    response = client.post(
        "/lar/v1/route",
        headers={"X-Lar-Identity": token, "X-Lar-NS": "sebastian"},
        json=body,
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["chosen"] in {"lar-local", "defer"}
    assert payload["executor"]["metadata"]["lar_decision_id"] == payload["decision_id"]
    assert payload["blocked"] is False
    source = (ROOT / "lar-core/routers/s5_route.py").read_text(encoding="utf-8")
    assert "/confirm" not in source
    registry = load_stages()
    assert registry.is_placeholder("routing") is False
    assert registry.meta["routing"]["owner"] == "S5.4"
    assert registry.meta["local_queue"]["owner"] == "S5.4"


def test_slice_files_keep_the_frozen_boundaries():
    dockerfile = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    copied = dockerfile.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in (
        "circadian.py",
        "route_policy.py",
        "values.py",
        "limits.py",
        "health.py",
        "diagnose.py",
        "ritual.py",
        "rhythm.py",
        "semdiff.py",
        "lang.py",
        "deepwork.py",
        "model_select.py",
        "dissent.py",
        "urgency.py",
        "lar_delegation.py",
        "location.py",
        "artifacts.py",
    ):
        assert name in copied
    assert not (ROOT / "lar-core/routers/s5_select.py").exists()
    allow = (ROOT / "tests/contracts/test_nginx_paths.py").read_text(encoding="utf-8")
    assert '"s5_route.py"' in allow
    assert "s5_select.py" not in allow
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://172.20.0.40:8000;" in nginx
    app_text = (ROOT / "lar-core/app.py").read_text(encoding="utf-8").split("def create_app", 1)[1]
    assert app_text.index("reset()") < app_text.index("load_stages()")
    compose = (ROOT / "compose/lar/s5.yml").read_text(encoding="utf-8")
    assert "OLLAMA_NUM_PARALLEL" in compose
    sql = (ROOT / "personal-assistant/lar/migrations/011_circadian.sql").read_text(encoding="utf-8")
    assert "ADD COLUMN tz" in sql
    assert "ADD COLUMN working_hours" in sql
    assert "CREATE TABLE lar.identities" not in sql
    assert "CREATE TABLE lar.model_posteriors" not in sql
    assert "CREATE TABLE lar.route_decisions" in sql
    migrations = ROOT / "personal-assistant/lar/migrations"
    expected = {
        "008b": [
            "008b_storage.down.sql",
            "008b_storage.manifest.yaml",
            "008b_storage.sql",
        ],
        "008c": [
            "008c_delivery.down.sql",
            "008c_delivery.manifest.yaml",
            "008c_delivery.sql",
        ],
        "026": [
            "026_witness.down.sql",
            "026_witness.manifest.yaml",
            "026_witness.sql",
        ],
    }
    spec = importlib.util.spec_from_file_location(
        "ns_rls_s54", ROOT / "tests/contracts/test_migration_ns_rls.py"
    )
    assert spec and spec.loader
    lint_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lint_mod)
    for stem, names in expected.items():
        assert sorted(path.name for path in migrations.glob(f"{stem}*")) == names
        up = next(name for name in names if name.endswith(".sql") and ".down." not in name)
        assert lint_mod.lint((migrations / up).read_text(encoding="utf-8")) == []
    assert sorted(path.name for path in migrations.glob("015*")) == [
        "015_attention.down.sql",
        "015_attention.manifest.yaml",
        "015_attention.sql",
    ]
    assert lint_mod.lint((migrations / "015_attention.sql").read_text(encoding="utf-8")) == []
    assert not (migrations / "021_reflection.sql").exists()
    for name in ("road.py",):
        assert not (ROOT / "lar-core" / name).exists()


def _ports() -> list[str]:
    chosen = os.environ.get("LAR_MIGRATE_TEST_PG_PORT", "55730")
    if chosen in {"55432", "5432", "55442"}:
        chosen = "55730"
    return [chosen]


def _ready(url: str) -> bool:
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            import psycopg

            with psycopg.connect(url, connect_timeout=2):
                return True
        except Exception:
            time.sleep(0.4)
    return False


@pytest.fixture(scope="module")
def s54_pg():
    import psycopg

    if shutil.which("docker") is None:
        pytest.fail("S5.4 migration check needs ephemeral Postgres; docker is not available")
    errors: list[str] = []
    for port in _ports():
        container = f"lar-s54-pg-{port}"
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        started = subprocess.run(
            [
                "docker", "run", "-d", "--rm", "--name", container,
                "-e", "POSTGRES_PASSWORD=lar_s54_test",
                "-e", "POSTGRES_DB=lar",
                "-p", f"127.0.0.1:{port}:5432",
                "postgres:15-alpine",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if started.returncode != 0:
            errors.append(started.stderr.strip() or "docker run failed")
            continue
        url = f"postgresql://postgres:lar_s54_test@127.0.0.1:{port}/lar"
        if not _ready(url):
            subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
            errors.append(f"{port} not ready")
            continue
        try:
            mig = ROOT / "personal-assistant/lar/migrations"
            with psycopg.connect(url) as conn:
                for name in (
                    "000_ledger.sql",
                    "001_bus.sql",
                    "001b_namespaces.sql",
                    "005_identity_graph.sql",
                    "011_circadian.sql",
                ):
                    conn.execute((mig / name).read_text(encoding="utf-8"))
                conn.commit()
            yield url
        finally:
            subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
        return
    pytest.fail("ephemeral Postgres did not start: " + "; ".join(errors))


def test_migration_adds_identity_columns_and_route_decisions_rls(s54_pg: str):
    import psycopg

    with psycopg.connect(s54_pg) as conn:
        tables = conn.execute(
            """
            SELECT table_name FROM information_schema.tables
            WHERE table_schema = 'lar' AND table_name = 'identities'
            """
        ).fetchall()
        assert len(tables) == 1
        columns = {
            row[0]
            for row in conn.execute(
                """
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = 'lar' AND table_name = 'identities'
                  AND column_name IN ('tz', 'working_hours')
                """
            )
        }
        assert columns == {"tz", "working_hours"}
        assert conn.execute("SELECT to_regclass('lar.model_posteriors')").fetchone()[0] is None
        secured = conn.execute(
            """
            SELECT relrowsecurity FROM pg_class
            WHERE oid = 'lar.route_decisions'::regclass
            """
        ).fetchone()
        assert secured[0] is True
        conn.execute(
            """
            INSERT INTO lar.route_decisions (
              decision_id, ns, task_type, initiator, chosen, policy_version, record
            ) VALUES ('01ARZ3NDEKTSV4RRFFQ69G5FAV', 'sebastian', 'draft_reply', 'owner', 'lar-local', 'route-1', '{}'::jsonb)
            """
        )
        conn.commit()
        with conn.transaction():
            conn.execute("SET LOCAL ROLE lar_app")
            conn.execute("SELECT set_config('lar.ns', 'other', true)")
            seen = conn.execute("SELECT count(*) FROM lar.route_decisions").fetchone()
        assert seen[0] == 0
