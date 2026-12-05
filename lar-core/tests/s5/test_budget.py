"""Pacing math, downgrade, and the budget route."""
from datetime import datetime
from zoneinfo import ZoneInfo

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app import create_app
from budget import (
    SUBSCRIPTION_RUNNERS,
    load_budgets,
    owner_turn,
    pacing_factor,
    scheduled_route,
    view,
)
from identity import IdentityVerifier, sign_token
from ulid import ULID

ZURICH = ZoneInfo("Europe/Zurich")


def test_pacing_factor_at_half_one_point_two_and_double():
    assert pacing_factor(0.5) == 1.0
    assert pacing_factor(1.2) == 1.0 / 1.2
    assert pacing_factor(2.0) == 0.0
    assert pacing_factor(1.2, ratio=1.0, hard_pct=1.0) == 0.0


def test_scheduled_work_downgrades_and_stops_and_owner_turns_do_not():
    soft = {"ratio": 0.85, "soft_pct": 0.8, "hard_pct": 1.0}
    hard = {"ratio": 1.0, "soft_pct": 0.8, "hard_pct": 1.0}
    assert scheduled_route("lar-deep", soft)["route"] == "lar-default"
    assert scheduled_route("lar-default", soft)["route"] == "lar-local"
    stopped = scheduled_route("lar-deep", hard)
    assert stopped["stopped"] is True
    assert stopped["route"] is None
    assert stopped["notice"] is True
    warned = owner_turn("lar-deep", hard)
    assert warned["blocked"] is False
    assert warned["warning"] is True
    assert warned["route"] == "lar-deep"
    for runner in ("claude_code", "cursor", "cursor_cli"):
        chosen = scheduled_route(runner, {"ratio": 0.1, "soft_pct": 0.8, "hard_pct": 1.0})
        assert chosen["route"] not in SUBSCRIPTION_RUNNERS
        assert chosen["route"] != runner


def test_subscription_pools_are_count_only_while_limits_are_null():
    budgets = load_budgets()
    assert budgets["currency"] == "EUR"
    assert budgets["api_envelopes"][0]["month_cap"] == 30.0
    snapshot = view(
        budgets,
        [
            {"envelope_id": "cloud-api", "route": "lar-default", "spent_eur": 7.5},
            {"pool_id": "claude-code-max", "used": 3},
        ],
        elapsed=0.5,
    )
    cloud = snapshot["envelopes"][0]
    assert cloud["spent_eur"] == 7.5
    assert cloud["pace"] == 0.5
    assert cloud["pacing_factor"] == 1.0
    assert snapshot["subscription_pools"][0]["used"] == 3
    assert snapshot["subscription_pools"][0]["limit"] is None
    assert snapshot["subscription_pools"][0]["forecast"] is None
    assert snapshot["subscription_pools"][1]["forecast"] is None
    assert "litellm" not in open(__file__.replace("tests/s5/test_budget.py", "budget.py"), encoding="utf-8").read().lower()


def _token(private, *, iss: str, ns: str = "sebastian", act: dict | None = None) -> str:
    now = int(datetime.now().timestamp())
    payload = {
        "sub": "owner" if not iss.startswith("svc:") else iss,
        "ns": ns,
        "joint": [],
        "iss": iss,
        "aud": "lar_core",
        "iat": now,
        "exp": now + 30,
        "jti": str(ULID()),
    }
    if act is not None:
        payload["act"] = act
    return sign_token(private, payload)


def test_budget_route_requires_identity_and_sums_fixture_spend():
    edge = Ed25519PrivateKey.generate()
    verifier = IdentityVerifier({"edge": edge.public_key()})
    app = create_app(verifier=verifier, start_relay=False)
    app.state.budget_rows = [{"ns": "sebastian", "envelope_id": "cloud-api", "route": "lar-default", "spent_eur": 15.0}]
    app.state.clock = lambda: datetime(2026, 12, 16, 12, 0, tzinfo=ZURICH)
    client = TestClient(app)
    assert client.get("/lar/v1/budget").status_code == 401
    response = client.get(
        "/lar/v1/budget",
        headers={"X-Lar-Identity": _token(edge, iss="edge"), "X-Lar-NS": "sebastian"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["currency"] == "EUR"
    assert body["envelopes"][0]["month_cap"] == 30.0
    assert body["envelopes"][0]["spent_eur"] == 15.0
    assert body["envelopes"][0]["pace"] > 0
    assert body["subscription_pools"][0]["forecast"] is None
    assert "litellm" not in response.text.lower()
