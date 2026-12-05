"""Cron across the Zurich DST change, delivery, and unconfirmed proposals."""
import asyncio
from datetime import datetime, timedelta
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app import create_app
from dispatcher import call_decision
from identity import IdentityVerifier
from scheduler import (
    SUBSCRIPTION_RUNNERS,
    TICK_S,
    Scheduler,
    cron_between,
    start_scheduled,
)

ZURICH_IMPORT = __import__("zoneinfo").ZoneInfo
ZURICH = ZURICH_IMPORT("Europe/Zurich")
ROOT = Path(__file__).resolve().parents[2]


def test_requirements_and_image_keep_the_existing_stack():
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    for name in ("scikit-learn", "pywebpush", "py-vapid", "http-ece", "python-dateutil"):
        assert name in requirements
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    for name in (
        "classify.py", "redact.py", "memory.py", "persona.py", "activity.py",
        "confidence.py", "calibrate.py", "pwa_push.py", "canary.py", "capture.py",
        "onboard_source.py", "stages", "routers", "scheduler.py", "interrupt.py", "budget.py",
    ):
        assert name in dockerfile
    source = (ROOT / "scheduler.py").read_text(encoding="utf-8").lower()
    assert "import apscheduler" not in source
    assert "from apscheduler" not in source
    assert not (ROOT.parent / "personal-assistant/lar/migrations").joinpath("011_routing.sql").exists()


def test_zurich_dst_cron_skips_the_gap_and_keeps_both_fall_back_hours():
    rule = "FREQ=DAILY;BYHOUR=2;BYMINUTE=30;BYSECOND=0"
    spring = cron_between(
        rule,
        datetime(2026, 3, 28, 0, 0, tzinfo=ZURICH),
        datetime(2026, 3, 31, 0, 0, tzinfo=ZURICH),
    )
    days = {item.date() for item in spring}
    assert datetime(2026, 3, 28, tzinfo=ZURICH).date() in days
    assert datetime(2026, 3, 29, tzinfo=ZURICH).date() not in days
    assert datetime(2026, 3, 30, tzinfo=ZURICH).date() in days
    fall = cron_between(
        rule,
        datetime(2026, 10, 24, 0, 0, tzinfo=ZURICH),
        datetime(2026, 10, 27, 0, 0, tzinfo=ZURICH),
    )
    repeated = [item for item in fall if item.date() == datetime(2026, 10, 25, tzinfo=ZURICH).date()]
    assert len(repeated) == 2
    assert {item.utcoffset() for item in repeated} == {timedelta(hours=1), timedelta(hours=2)}


def test_tick_waits_thirty_seconds():
    sleeps: list[float] = []

    async def pause(seconds: float) -> None:
        sleeps.append(seconds)
        sched.stop()

    sched = Scheduler()
    asyncio.run(sched.serve(sleep=pause))
    assert TICK_S == 30
    assert sleeps == [30]


def test_unconfirmed_trigger_runs_and_commit_is_a_proposal():
    now = datetime(2026, 12, 5, 10, 0, tzinfo=ZURICH)
    sched = Scheduler(topic="lar-topic")
    sched.add_trigger({
        "id": "trig_open",
        "ns": "sebastian",
        "kind": "deadline",
        "confirmed_by": None,
        "enabled": True,
        "created_at": now - timedelta(hours=2),
        "spec": {
            "deadline": "2026-12-05T18:00:00+01:00",
            "lead_time_h": 24,
            "importance": 1,
            "actionability": 1,
            "confidence": 1,
            "interrupt_cost": 0.1,
            "route_hint": "claude_code",
            "task_kind": "reminder",
        },
    })
    fired = sched.tick(now)
    assert len(fired) == 1
    result = fired[0]
    assert "run_id" in result["run"]
    assert result["run"].get("refused") in (None, False)
    assert result["run"]["act"] is None
    assert result["commit"]["decision"] == "allow_as_proposal"
    assert result["commit"]["executed"] is False
    assert result["commit"]["proposal"] is True
    assert result["task"]["proposal"] is True
    assert result["route"]["route"] not in SUBSCRIPTION_RUNNERS
    direct = start_scheduled(
        "sebastian",
        {"id": "trig_open", "ns": "sebastian", "confirmed_by": None},
        "01ARZ3NDEKTSV4RRFFQ69G5FAV",
        scope_valid=lambda *_args: False,
    )
    assert direct["run"]["act"] is None
    assert call_decision(direct["run"], "commit")["decision"] == "allow_as_proposal"


def test_push_digest_and_silent_delivery(monkeypatch):
    monkeypatch.setenv("LAR_NTFY_TOPIC", "lar-topic")
    now = datetime(2026, 12, 5, 10, 0, tzinfo=ZURICH)
    night = datetime(2026, 12, 5, 23, 0, tzinfo=ZURICH)
    sched = Scheduler(topic="lar-topic")
    task = {"task_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV", "ns": "sebastian", "status": "running", "route": "lar-local"}
    push = {
        "S": 0.7,
        "decision": "push",
        "features": {
            "urgency": 0.8, "importance": 1.0, "actionability": 1.0, "confidence": 1.0,
            "interrupt_cost": 0.1, "recent_interrupts": 0.0, "cost_norm": 0.0,
        },
    }
    sched.deliver("sebastian", task, push, now)
    assert sched.ntfy.posts
    assert sched.ntfy.posts[0]["topic"] == "lar-topic"
    assert sched.cards[-1]["state"] == "needs_you"
    assert sched.cards[-1]["title_code"] == "sched.needs_you"
    held = dict(push, decision="digest")
    digest_task = dict(task, task_id="01ARZ3NDEKTSV4RRFFQ69G5FB0")
    sched.deliver("sebastian", digest_task, held, night)
    assert len(sched.ntfy.posts) == 1
    assert sched.digest
    flushed = sched.tick(datetime(2026, 12, 6, 7, 5, tzinfo=ZURICH))
    assert flushed == []
    assert any(card["kind"] == "digest" for card in sched.cards)
    assert sched.digest == []
    silent = dict(push, decision="silent", S=0.1)
    before = len(sched.cards)
    sched.deliver("sebastian", dict(task, task_id="01ARZ3NDEKTSV4RRFFQ69G5FB1"), silent, now)
    assert len(sched.cards) == before
    assert sched.activity[-1]["action"] == "sched.silent"
    assert sched.activity[-1]["target"] == "01ARZ3NDEKTSV4RRFFQ69G5FB1"


def _app():
    verifier = IdentityVerifier({"edge": Ed25519PrivateKey.generate().public_key()})
    return create_app(verifier=verifier, start_relay=False)


def test_lifespan_creates_and_cancels_the_scheduler_loop(monkeypatch):
    monkeypatch.delenv("LAR_SCHEDULER_DISABLE", raising=False)
    from stages import load_stages

    app = _app()
    with TestClient(app) as client:
        task = app.state.scheduler_task
        assert isinstance(task, asyncio.Task)
        assert task.get_name() == "lar-scheduler"
        assert not task.done()
        assert app.state.scheduler.tick_s == 30
        assert client.get("/health").status_code == 200
        assert client.get("/lar/v1/budget").status_code == 401
        slots = client.get("/lar/v1/health/stages").json()["slots"]
        assert any(slot["slot"] == "canary" for slot in slots)
        load_stages()
        assert app.state.scheduler_task is task
        assert not task.done()
    assert task.cancelled()


def test_disabled_scheduler_does_not_start_a_loop(monkeypatch):
    monkeypatch.setenv("LAR_SCHEDULER_DISABLE", "1")
    app = _app()
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert getattr(app.state, "scheduler_task", None) is None
        assert getattr(app.state, "scheduler", None) is None
