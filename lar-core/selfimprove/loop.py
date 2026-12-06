"""Mine, strip, repro, patch, prove, propose.

The scheduler must not start this as a subscription runner. merged_by_owner is
only a record of an iss=edge statement. This loop never merges and never pushes.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from ulid import ULID

from selfimprove import events
from selfimprove.mine import THRESHOLD, Cluster, Occurrence, cluster, occurrence
from selfimprove.patch import (
    FakeAgentRunner,
    SelfImproveError,
    fix_for,
    guard_origin,
    hard_rule_ids,
    protected_hit,
)
from selfimprove.propose import FakeVcs, build_payload, propose
from selfimprove.prove import prove, touches_suite
from selfimprove.repro import build_case
from selfimprove.store import Store
from selfimprove.strip import remains, strip_text


def _publish(envelope: dict[str, Any]) -> dict[str, Any]:
    from lar_bus import publish

    return publish(envelope)


class Loop:
    def __init__(
        self,
        store: Store,
        *,
        runner: Any = None,
        vcs: FakeVcs | None = None,
        publish: Callable[[dict[str, Any]], Any] | None = None,
        root: Path | None = None,
        scorer: Callable[..., Any] | None = None,
        hard_ids: set[str] | None = None,
    ) -> None:
        self.store = store
        self.runner = runner or FakeAgentRunner()
        self.vcs = vcs or FakeVcs()
        self.publish = publish or _publish
        self.root = root
        self.scorer = scorer
        self.hard_ids = hard_ids if hard_ids is not None else hard_rule_ids()

    def run(
        self,
        ns: str,
        *,
        origin: dict[str, Any] | None = None,
        runner_name: str | None = "api",
        sample: str = "",
        eval_failures: list[Occurrence] | None = None,
        reverts: list[Occurrence] | None = None,
    ) -> dict[str, Any]:
        guard_origin(origin, runner_name)
        rows = list(self.store.occurrences(ns))
        rows.extend(eval_failures or [])
        rows.extend(reverts or [])
        opened = []
        for item in cluster(rows):
            opened.append(
                self._one(
                    ns,
                    item,
                    origin=origin,
                    runner_name=runner_name or "api",
                    sample=sample,
                )
            )
        return {"ok": True, "threshold": THRESHOLD, "cases": opened}

    def record_merged(self, ns: str, case_id: str, iss: str | None) -> dict[str, Any]:
        """Record that the owner merged. This does not merge."""
        if iss != "edge":
            raise SelfImproveError("merged_needs_edge", 403)
        row = self.store.mark_merged(ns, case_id)
        events.emit(
            self.publish,
            type="lar.model.selfimprove.merged_by_owner",
            namespace=ns,
            case_id=case_id,
            kind="merged",
            actor_kind="user",
        )
        return {
            "case_id": row["case_id"],
            "status": "merged_by_owner",
            "recorded": True,
            "merged": False,
        }

    def record_reject(self, ns: str, case_id: str, iss: str | None) -> dict[str, Any]:
        if iss != "edge":
            raise SelfImproveError("reject_needs_edge", 403)
        current = self.store.get(ns, case_id)
        if current is None:
            raise SelfImproveError("not_found", 404)
        if current["status"] == "merged_by_owner":
            raise SelfImproveError("already_recorded", 409)
        if current["status"] != "rejected":
            self.store.mark_rejected(ns, case_id, "owner", strip_status=current.get("strip_status"))
            self._emit_rejected(ns, case_id, "owner")
        return {"case_id": case_id, "status": "rejected", "reason": "owner", "proposed": False}

    def _one(
        self,
        ns: str,
        item: Cluster,
        *,
        origin: dict[str, Any] | None,
        runner_name: str,
        sample: str,
    ) -> dict[str, Any]:
        existing = self.store.get_by_hash(ns, item.cluster_hash)
        if existing is not None:
            return _existing(existing)
        case_id = str(ULID())
        sources = item.source_counts()
        self.store.insert_opened(
            ns,
            case_id=case_id,
            failure_class=item.failure_class,
            tool=item.tool,
            task_type=item.task_type,
            count=item.count,
            cluster_hash=item.cluster_hash,
            sources=sources,
        )
        events.emit(
            self.publish,
            type="lar.model.selfimprove.case_opened",
            namespace=ns,
            case_id=case_id,
            kind="opened",
        )
        tokens = self.store.tokens(ns)
        text = sample or _samples(item)
        stripped, replaced = strip_text(text, tokens)
        if remains(stripped, tokens):
            return self._reject(ns, case_id, "strip_failed", strip_status="fail")
        fixes = fix_for(item.failure_class)
        case = build_case(
            case_id=case_id,
            failure_class=item.failure_class,
            task_type=item.task_type,
            stripped=stripped,
            fixes=fixes,
        )
        if remains(json.dumps(case, sort_keys=True), tokens):
            return self._reject(ns, case_id, "strip_failed", strip_status="fail")
        result = self.runner.post_run(
            {
                "runner": runner_name,
                "workspace": "lifeforge",
                "mode": "edit",
                "prompt": (
                    f"failure_class={item.failure_class} tool={item.tool} "
                    f"task_type={item.task_type} count={item.count}"
                ),
                "origin": origin or {"kind": "turn"},
            }
        )
        patch = result.get("patch") if isinstance(result, dict) else None
        if not isinstance(patch, dict):
            return self._reject(ns, case_id, "suite_failed", strip_status="pass")
        if protected_hit(patch, self.hard_ids):
            return self._reject(ns, case_id, "protected_path", strip_status="pass")
        if touches_suite(patch):
            return self._reject(ns, case_id, "suite_failed", strip_status="pass")
        if remains(json.dumps({"case": case, "patch": patch}, sort_keys=True), tokens):
            return self._reject(ns, case_id, "strip_failed", strip_status="fail")
        proof = prove(case, patch, root=self.root, scorer=self.scorer)
        if not proof.get("ok"):
            return self._reject(ns, case_id, "suite_failed", strip_status="pass")
        payload = build_payload(
            case_id=case_id,
            failure_class=item.failure_class,
            tool=item.tool,
            task_type=item.task_type,
            count=item.count,
            case=case,
            patch=patch,
            proof=proof,
            replaced=replaced,
        )
        if remains(json.dumps(payload, sort_keys=True), tokens):
            return self._reject(ns, case_id, "strip_failed", strip_status="fail")
        propose(self.vcs, payload)
        self.store.mark_proposed(
            ns,
            case_id,
            patch_hash=str(payload["patch_hash"]),
            replaced=replaced,
            branch=str(payload["branch"]),
            draft=payload,
        )
        events.emit(
            self.publish,
            type="lar.model.selfimprove.patch_proposed",
            namespace=ns,
            case_id=case_id,
            kind="proposed",
        )
        return {"case_id": case_id, "status": "proposed", "proposed": True, "draft": payload}

    def _reject(self, ns: str, case_id: str, reason: str, *, strip_status: str) -> dict[str, Any]:
        self.store.mark_rejected(ns, case_id, reason, strip_status=strip_status)
        self._emit_rejected(ns, case_id, reason)
        return {"case_id": case_id, "status": "rejected", "proposed": False, "reason": reason, "draft": None}

    def _emit_rejected(self, ns: str, case_id: str, reason: str) -> None:
        events.emit(
            self.publish,
            type="lar.model.selfimprove.rejected",
            namespace=ns,
            case_id=case_id,
            kind="rejected",
        )


def extra_occurrences(rows: list[dict[str, Any]] | None, source: str) -> list[Occurrence]:
    found: list[Occurrence] = []
    for row in rows or []:
        item = occurrence(
            row.get("failure_class"),
            row.get("tool"),
            row.get("task_type"),
            source,
            str(row.get("source_id") or ""),
            str(row.get("sample") or ""),
        )
        if item is not None:
            found.append(item)
    return found


def _samples(item: Cluster) -> str:
    parts = [row.sample.strip() for row in item.occurrences if row.sample.strip()]
    return "\n".join(parts)


def _existing(row: dict[str, Any]) -> dict[str, Any]:
    proposed = row["status"] == "proposed"
    return {
        "case_id": row["case_id"],
        "status": row["status"],
        "proposed": proposed,
        "reason": row.get("reject_reason"),
        "draft": row.get("draft") if proposed else None,
        "existing": True,
    }
