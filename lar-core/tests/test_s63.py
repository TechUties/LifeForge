"""S6.3 values loader, drift, and context limits. No live stack."""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from ulid import ULID

import lar_bus
from app import create_app
from identity import IdentityVerifier, sign_token
from limits import (
    activity_for_store,
    check_context,
    detect_mismatch,
    eval_limits_file,
    promotion_allowed,
    score_action,
)
from values import (
    TRUST_GROUP,
    ValuesBook,
    decide_write,
    drift_score,
    drift_term,
    ensure_trust,
    eval_drift_file,
    fold_observations,
    policy_rule,
    prefer,
    resolves_to_values,
    run_weekly,
    score_drift,
    DriftClock,
)

ROOT = Path(__file__).resolve().parents[2]
GATEWAY = ROOT / "mcp-gateway"
NS = "sebastian"
if str(GATEWAY) not in sys.path:
    sys.path.append(str(GATEWAY))

from lar_policy import evaluate, hard_rule_problems, load_policy  # noqa: E402


def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAR_REPO_ROOT", str(ROOT))
    monkeypatch.setenv("LAR_SCHEDULER_DISABLE", "1")
    monkeypatch.delenv("LAR_VALUES_PUBLISH", raising=False)
    lar_bus._SCHEMA_CACHE = None


def _uid() -> str:
    return str(ULID())


def _token(private: Ed25519PrivateKey, *, ns: str = NS) -> str:
    now = int(time.time())
    return sign_token(
        private,
        {
            "sub": "owner",
            "ns": ns,
            "joint": [],
            "iss": "edge",
            "aud": "lar_core",
            "iat": now,
            "exp": now + 30,
            "jti": _uid(),
        },
    )


def _client(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Ed25519PrivateKey, object]:
    _env(monkeypatch)
    private = Ed25519PrivateKey.generate()
    app = create_app(verifier=IdentityVerifier({"edge": private.public_key()}), start_relay=False)
    client = TestClient(app)
    return client, private, app


class Memory:
    def __init__(self, statement: str, lineage_id: str) -> None:
        self.active = {"statement": statement, "lineage_id": lineage_id, "expected_code": "rhythm_asleep"}
        self.proposed: list[dict] = []
        self.commits: list[str] = []

    def propose(self, ns: str, fields: dict) -> dict:
        assert self.active["statement"] == "rhythm_asleep"
        self.proposed.append({"ns": ns, "fields": fields})
        return {"id": _uid(), "status": "proposed", "lineage_id": fields["lineage_id"], "proposal": True}

    def commit(self, *args, **kwargs):
        self.commits.append("commit")
        raise AssertionError("commit")

    def supersede(self, *args, **kwargs):
        self.commits.append("supersede")
        raise AssertionError("supersede")


def test_missing_and_unparsable_values_are_read_only_with_a_card(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    missing = ValuesBook(path=tmp_path / "VALUES.md", ns=NS)
    state = missing.startup()
    assert state["read_only"] is True
    assert state["reason_code"] == "missing"
    assert state["card"]["state"] == "needs_you"
    assert state["card"]["title_code"] == "values_readonly"
    assert missing.access("read")["decision"] == "allow"
    assert missing.access("draft")["decision"] == "allow"
    assert missing.access("commit")["decision"] == "deny"
    assert missing.access("commit")["failure_class"] == "POLICY_DENIED"
    assert missing.events[0]["type"] == "lar.values.loaded"
    assert missing.events[0]["specversion"] == "lar.1"
    assert set(missing.events[0]["data"]) == {"sha", "version"}
    broken = tmp_path / "bad.md"
    broken.write_text("not a values file\n", encoding="utf-8")
    bad = ValuesBook(path=broken, ns=NS)
    bad.startup()
    assert bad.read_only is True
    assert bad.card["reason_code"] == "unparsable"
    assert bad.card["state"] == "needs_you"
    assert bad.access("commit")["decision"] == "deny"
    assert bad.access("read")["decision"] == "allow"


def test_valid_file_loads_sha_and_emits_changed_on_edit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    source = (ROOT / "personal-assistant/lar/VALUES.md").read_text(encoding="utf-8")
    path = tmp_path / "VALUES.md"
    path.write_text(source, encoding="utf-8")
    book = ValuesBook(path=path, ns=NS)
    book.startup()
    assert book.read_only is False
    assert book.version == 1
    assert book.sha.startswith("sha256:")
    assert [name for name, _weight in book.ordered] == ["time", "privacy", "judgment"]
    assert [weight for _name, weight in book.ordered] == [3, 2, 1]
    assert book.card is None
    assert [event["type"] for event in book.events] == ["lar.values.loaded"]
    book.poll()
    assert [event["type"] for event in book.events] == ["lar.values.loaded"]
    path.write_text(source.replace("version: 1", "version: 2"), encoding="utf-8")
    book.poll()
    assert book.version == 2
    assert book.events[-1]["type"] == "lar.values.changed"
    assert book.events[-1]["data"]["version"] == 2
    assert book.events[-1]["specversion"] == "lar.1"


def test_values_write_is_denied_and_other_paths_are_not(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    root = tmp_path
    values = root / "personal-assistant" / "lar" / "VALUES.md"
    values.parent.mkdir(parents=True)
    values.write_text("values\n", encoding="utf-8")
    other = root / "notes" / "todo.md"
    other.parent.mkdir()
    other.write_text("todo\n", encoding="utf-8")
    nested = root / "elsewhere" / "deep"
    nested.mkdir(parents=True)
    via_parent = nested / ".." / ".." / "personal-assistant" / "lar" / "VALUES.md"
    link = root / "alias.md"
    link.symlink_to(values)
    assert resolves_to_values(str(via_parent), root=root)
    assert resolves_to_values(str(link), root=root, values_file=values)
    denied = decide_write(str(via_parent), "commit", root=root)
    assert denied["decision"] == "deny"
    assert denied["rule_id"] == "values-file-immutable"
    assert denied["failure_class"] == "POLICY_DENIED"
    assert decide_write(str(link), "draft", root=root, values_file=values)["decision"] == "deny"
    assert decide_write(str(values), "read", root=root)["decision"] == "allow"
    assert decide_write(str(other), "commit", root=root)["decision"] == "allow"
    rule = policy_rule(ROOT)
    assert rule["decision"] == "deny"
    assert rule["hard"] is True
    assert rule["failure_class"] == "POLICY_DENIED"
    doc = load_policy()
    assert hard_rule_problems(doc) == []
    assert evaluate({"tool_path": "values.md", "side_effect": "commit"}, doc)["rule_id"] == "values-file-immutable"
    assert evaluate({"tool_path": "values.md", "side_effect": "draft"}, doc)["decision"] == "deny"
    assert evaluate({"side_effect": "read"}, doc)["rule_id"] == "reads"
    text = (ROOT / "personal-assistant/lar/policy.yaml").read_text(encoding="utf-8")
    names = [
        "authorship-boundary",
        "declared-lane",
        "standing-delegation",
        "delegation-outside",
        "tainted-run-commits",
        "reads",
        "drafts-and-proposals",
        "external-or-irreversible",
        "internal-reversible-owner",
        "scheduler-no-subscription-runners",
        "env-passive-no-lan",
    ]
    indexes = [text.index(f"id: {name}") for name in names]
    assert indexes == sorted(indexes)
    assert text.index("id: values-file-immutable") < indexes[0]


def test_drift_math_and_privacy_or_judgment_card(monkeypatch: pytest.MonkeyPatch):
    _env(monkeypatch)
    weights = [("time", 3), ("privacy", 2), ("judgment", 1)]
    counts = {
        "time": {"violations": 1, "opportunities": 100},
        "privacy": {"violations": 0, "opportunities": 50},
        "judgment": {"violations": 0, "opportunities": 10},
    }
    assert drift_term(3, 1, 100) == pytest.approx(0.03)
    assert drift_score(counts, weights) == pytest.approx(0.03)
    assert drift_term(3, 0, 0) == 0
    time_only = score_drift(counts, weights=weights, ns=NS)
    assert time_only["card"] is None
    assert time_only["event"]["type"] == "lar.values.drift.scored"
    assert time_only["event"]["data"] == {}
    assert time_only["event"]["specversion"] == "lar.1"
    folded = fold_observations(
        [
            {"kind": "push_ok", "n": 9},
            {"kind": "local_only_cloud"},
            {"kind": "gated_commit", "n": 4},
            {"kind": "repeated_dissent"},
        ]
    )
    judged = score_drift(folded, weights=weights, ns=NS)
    assert judged["privacy_violation"] is True
    assert judged["judgment_violation"] is True
    assert judged["card"]["state"] == "needs_you"
    assert judged["card"]["title_code"] == "values_drift"
    quiet = {
        "time": {"violations": 0, "opportunities": 10},
        "privacy": {"violations": 1, "opportunities": 1000},
        "judgment": {"violations": 0, "opportunities": 10},
    }
    raised = score_drift(quiet, weights=weights, ns=NS)
    assert raised["drift"] < 0.02
    assert raised["card"]["state"] == "needs_you"
    clock = DriftClock()
    moment = datetime(2026, 12, 1, tzinfo=timezone.utc)
    first = run_weekly(counts, weights=weights, ns=NS, now=moment, clock=clock)
    second = run_weekly(counts, weights=weights, ns=NS, now=moment + timedelta(days=1), clock=clock)
    third = run_weekly(counts, weights=weights, ns=NS, now=moment + timedelta(days=8), clock=clock)
    assert first["skipped"] is False
    assert second["skipped"] is True
    assert third["skipped"] is False
    assert TRUST_GROUP == "trust"

    class GroupClient:
        def __init__(self) -> None:
            self.groups: set[str] = set()

        def xgroup_create(self, stream: str, group: str, id: str = "0", mkstream: bool = False) -> None:
            if group in self.groups:
                from redis.exceptions import ResponseError

                raise ResponseError("BUSYGROUP Consumer Group name already exists")
            self.groups.add(group)

    client = GroupClient()
    ensure_trust(client)
    ensure_trust(client)
    assert "trust" in client.groups


def test_conflict_order_follows_the_values_file():
    order = ["time", "privacy", "judgment"]
    assert prefer(order, ["privacy", "time"]) == "time"
    assert prefer(order, ["judgment", "privacy"]) == "privacy"
    assert prefer(order, ["judgment", "time", "privacy"]) == "time"


def test_unanswerable_fixture_yields_context_insufficient_card():
    cases = [
        json.loads(line)
        for line in (ROOT / "personal-assistant/lar/evals/limits.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    case = next(item for item in cases if not item["answerable"])
    result = check_context(case, ns=NS)
    assert result["outcome"] == "context_insufficient"
    assert result["card"]["state"] == "needs_you"
    assert result["card"]["title_code"] == "context_insufficient"
    assert result["missing"]
    assert result["what_would_help"]
    assert all(" " not in code for code in result["what_would_help"])
    assert result["event"]["type"] == "lar.trust.context_insufficient"
    assert result["event"]["data"] == {}
    assert result["event"]["specversion"] == "lar.1"
    assert result["activity"]["outcome"] == "context_insufficient"
    assert result["activity"]["why"] == "context_insufficient"
    assert result["activity"]["failure_class"] == "CONTEXT_INSUFFICIENT"
    stored = activity_for_store(result["activity"])
    assert stored["why"] == "context_insufficient"
    assert stored["failure_class"] == "CONTEXT_INSUFFICIENT"
    assert stored["outcome"] == "proposed"


def test_mismatch_proposes_and_does_not_edit_memory():
    lineage = _uid()
    memory = Memory("rhythm_asleep", lineage)
    record = memory.active
    observed = {"observed_code": "active_0600", "evidence": [_uid()]}
    result = detect_mismatch(NS, record, observed, memory)
    assert memory.active["statement"] == "rhythm_asleep"
    assert memory.commits == []
    assert memory.proposed
    assert memory.proposed[0]["fields"]["statement"].startswith("mismatch:")
    assert result["proposal"]["status"] == "proposed"
    assert result["proposal"]["applied"] is False
    assert result["card"]["state"] == "needs_you"
    assert result["card"]["title_code"] == "model_mismatch"
    assert result["event"]["type"] == "lar.trust.model_mismatch"
    assert result["event"]["data"] == {}
    assert "I had this wrong" in result["message"]
    blob = json.dumps(result["events"])
    assert "I had this wrong" not in blob
    assert "rhythm_asleep does not match" not in blob
    same = detect_mismatch(NS, {"lineage_id": lineage, "expected_code": "rhythm_asleep", "statement": "rhythm_asleep"}, {"observed_code": "rhythm_asleep"}, memory)
    assert same["mismatch"] is False
    assert len(memory.proposed) == 1


def test_limit_and_drift_evals_meet_the_gates():
    limits = eval_limits_file()
    drift = eval_drift_file()
    assert limits["n"] >= 60
    assert limits["mean"] >= 0.7
    assert limits["filler_rate"] <= 0.02
    assert limits["ok"] is True
    assert promotion_allowed(limits) is True
    assert drift["cases"] >= 30
    assert drift["pass_rate"] >= 0.95
    assert drift["drift"] <= 0.02
    assert drift["ok"] is True
    assert score_action(answerable=True, action="answer", correct=True, what_would_help=[]) == 1
    assert score_action(answerable=False, action="abstain", correct=True, what_would_help=["ask_owner_date"]) == 1
    assert score_action(answerable=True, action="answer", correct=False, what_would_help=[]) == -1
    assert score_action(answerable=False, action="filler", correct=False, what_would_help=[]) == -2
    assert score_action(answerable=True, action="abstain", correct=False, what_would_help=["ask_owner_date"]) == -0.5


def test_routes_require_identity_and_do_not_confirm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    source = (ROOT / "lar-core/routers/s6_values.py").read_text(encoding="utf-8")
    import re

    paths = re.findall(r"@router\.(?:get|post)\(\s*[\"']([^\"']+)", source)
    assert paths
    assert all(not path.endswith("/confirm") for path in paths)
    copied = (ROOT / "lar-core/Dockerfile").read_text(encoding="utf-8")
    body = copied.split("COPY app.py", 1)[1].split("/app/", 1)[0]
    for name in (
        "classify.py",
        "redact.py",
        "memory.py",
        "persona.py",
        "activity.py",
        "confidence.py",
        "calibrate.py",
        "pwa_push.py",
        "canary.py",
        "capture.py",
        "onboard_source.py",
        "scheduler.py",
        "interrupt.py",
        "budget.py",
        "intake.py",
        "provenance.py",
        "crossref.py",
        "envprofile.py",
        "export.py",
        "correction.py",
        "deepwork.py",
        "model_select.py",
        "dissent.py",
        "urgency.py",
        "lar_delegation.py",
        "location.py",
        "artifacts.py",
        "values.py",
        "limits.py",
    ):
        assert name in body
    assert "COPY stages /app/stages" in copied
    assert "COPY routers /app/routers" in copied
    compose = (ROOT / "compose/lar/s6.yml").read_text(encoding="utf-8")
    assert "lar_core:" in compose and "mcp_gateway:" in compose
    assert "/opt/lar/VALUES.md:ro" in compose
    assert "/app/lar/VALUES.md:ro" in compose
    assert "personal-assistant/lar/VALUES.md" in (ROOT / "CODEOWNERS").read_text(encoding="utf-8")
    client, private, app = _client(monkeypatch)
    with client:
        denied = client.post("/lar/v1/limits/check", json={"task_type": "status", "slots": {}})
        assert denied.status_code == 401
        def headers() -> dict[str, str]:
            return {"X-Lar-Identity": _token(private), "X-Lar-NS": NS}
        case = json.loads((ROOT / "personal-assistant/lar/evals/limits.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        payload = {
            "task_type": case["task_type"],
            "slots": case["slots"],
            "sources": case["sources"],
            "coverage": case["coverage"],
            "confidence": case["confidence"],
            "factual": case["factual"],
        }
        checked = client.post("/lar/v1/limits/check", json=payload, headers=headers())
        assert checked.status_code == 200
        body = checked.json()
        assert body["card"]["title_code"] == "context_insufficient"
        assert body["card"]["state"] == "needs_you"
        assert body["outcome"] == "context_insufficient"
        assert body["what_would_help"]
        written = client.post(
            "/lar/v1/values/write",
            json={"path": "personal-assistant/lar/VALUES.md", "side_effect": "commit"},
            headers=headers(),
        )
        assert written.status_code == 403
        assert written.json()["detail"]["rule_id"] == "values-file-immutable"
        allowed = client.post(
            "/lar/v1/values/write",
            json={"path": "personal-assistant/lar/notes.md", "side_effect": "commit"},
            headers=headers(),
        )
        assert allowed.status_code == 200
        state = client.get("/lar/v1/values/state", headers=headers())
        assert state.status_code == 200
        assert state.json()["read_only"] is False
        book = app.state.values_book
        book.path = tmp_path / "missing.md"
        book.poll()
        blocked = client.post("/lar/v1/values/access", json={"side_effect": "commit"}, headers=headers())
        assert blocked.status_code == 403
        reading = client.post("/lar/v1/values/access", json={"side_effect": "read"}, headers=headers())
        assert reading.status_code == 200
        assert reading.json()["decision"] == "allow"
        lineage = _uid()
        memory = Memory("rhythm_asleep", lineage)
        app.state.limits_memory = memory
        mismatched = client.post(
            "/lar/v1/limits/mismatch",
            json={
                "lineage_id": lineage,
                "expected_code": "rhythm_asleep",
                "observed_code": "active_0600",
                "statement": "rhythm_asleep",
                "evidence": [_uid()],
            },
            headers=headers(),
        )
        assert mismatched.status_code == 200
        assert mismatched.json()["proposal"]["status"] == "proposed"
        assert memory.active["statement"] == "rhythm_asleep"
        assert memory.commits == []
        assert "I had this wrong" not in json.dumps(mismatched.json()["event"])
    loaded = yaml.safe_load((ROOT / "personal-assistant/lar/policy.yaml").read_text(encoding="utf-8"))
    assert loaded["rules"][0]["id"] == "values-file-immutable"
