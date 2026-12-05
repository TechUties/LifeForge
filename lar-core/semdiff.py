"""Semantic diff of draft revisions (item 69).

Why this exists: a revised draft shows what the meaning did, not only the
words. Each change stays proposed until a direct iss=edge token accepts or
rejects that change. Accepting does not rewrite the draft. A rejected change
is put back in the next revision, and the rejection is a proposed edit signal
for item 12. Unmapped changes are flagged and kept.

Claim text stays in the draft tables and the review folder. The bus and the
.diff.json schema object carry ids only. Extraction rules cover numbers and
dates. The model slot is llm.call() with no draft text, and a cloud route is
refused.
"""
from __future__ import annotations

import json
import math
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any, Callable

import jsonschema
import psycopg
from jsonschema import Draft202012Validator
from ulid import ULID

from lar_bus import new_envelope, publish
from llm import call as llm_call

SCHEMA_ID = "lar://schemas/semantic_diff/1"
SIMILARITY = 0.8
_RANK = {"hedged": 0, "plain": 1, "emphatic": 2}
_OPS = frozenset({"added", "softened", "removed", "strengthened", "replaced"})
_TYPES = frozenset({"fact", "commitment", "request", "opinion", "number"})
_ID = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_REF = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
_WORD = re.compile(r"[A-Za-z0-9%]+")
_NUM = re.compile(r"\d+(?:[.,]\d+)?")
_ISO = re.compile(r"\b20\d{2}-\d{2}-\d{2}\b")
_MONTH = re.compile(
    r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\b",
    re.I,
)
_CAP = re.compile(r"\b[A-Z][A-Za-z0-9]{1,}\b")
_HEDGE = re.compile(r"\b(could|might|may|perhaps|possibly|maybe)\b|\bup to\b", re.I)
_EMPH = re.compile(r"\b(will|must|shall|definitely|certainly|always)\b|!", re.I)
_COMMIT = re.compile(r"\b(will|shall|commit|promise|deliver)\b", re.I)
_REQUEST = re.compile(r"\b(please|could you|would you)\b", re.I)
_OPINION = re.compile(r"\b(i think|i believe|seems|in my view)\b", re.I)
_DROP = frozenset({
    "a", "an", "the", "this", "that", "these", "those", "of", "by", "to", "up",
    "and", "or", "we", "our", "it", "is", "are", "be", "in", "on", "for", "with",
    "from", "at", "will", "could", "might", "may", "perhaps", "possibly", "maybe",
    "must", "shall", "definitely", "certainly", "always", "please",
})
EVENT_TYPES = frozenset({
    "lar.draft.diff.computed",
    "lar.draft.diff.change_accepted",
    "lar.draft.diff.change_rejected",
})
_EVENT_STRINGS = _OPS | frozenset({"accepted", "rejected", "proposed"})


class SemdiffError(Exception):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _ulid() -> str:
    return str(ULID())


def content_tokens(text: str) -> list[str]:
    found: list[str] = []
    for raw in _WORD.findall(text.lower()):
        token = raw.replace("%", "")
        if not token or token in _DROP:
            continue
        found.append(token)
    return found


def entities_of(text: str) -> list[str]:
    found: set[str] = set()
    for match in _NUM.findall(text):
        found.add(match.replace(",", "").replace("%", ""))
    for match in _ISO.findall(text):
        found.add(match)
    for match in _MONTH.findall(text):
        found.add(match.lower())
    for match in _CAP.findall(text):
        if match.lower() not in _DROP:
            found.add(match.lower())
    return sorted(found)


def _strength(text: str) -> str:
    if _HEDGE.search(text):
        return "hedged"
    if _EMPH.search(text):
        return "emphatic"
    return "plain"


def _claim_type(text: str) -> str:
    if _COMMIT.search(text):
        return "commitment"
    if _REQUEST.search(text):
        return "request"
    if _OPINION.search(text):
        return "opinion"
    if _NUM.search(text):
        return "number"
    return "fact"


def _cosine(left: list[str], right: list[str]) -> float:
    if not left or not right:
        return 0.0
    first, second = Counter(left), Counter(right)
    keys = set(first) | set(second)
    dot = sum(first[key] * second[key] for key in keys)
    left_norm = math.sqrt(sum(value * value for value in first.values()))
    right_norm = math.sqrt(sum(value * value for value in second.values()))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)


def _entities_ok(left: list[str], right: list[str]) -> bool:
    if not left and not right:
        return True
    return bool(set(left) & set(right))


def rule_claims(text: str) -> list[dict[str, Any]]:
    """Split a draft into claims. Numbers and dates are rule entities."""
    claims: list[dict[str, Any]] = []
    for piece in _SPLIT.split(text.strip()):
        sentence = " ".join(piece.split())
        if not sentence:
            continue
        if sentence[-1] not in ".!?":
            sentence = sentence + "."
        claims.append({
            "id": _ulid(),
            "text": sentence,
            "type": _claim_type(sentence),
            "strength": _strength(sentence),
            "tokens": content_tokens(sentence),
            "entities": entities_of(sentence),
        })
    return claims


def extract_claims(text: str, *, ns: str, llm: Callable[..., dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Rules extract the claims. llm.call sees no draft text and must stay local."""
    if not ns:
        raise SemdiffError("namespace_required", 401)
    caller = llm or llm_call
    result = caller(ns, "semdiff.extract", "lar-local", None, [])
    if str(result.get("route") or "") != "lar-local":
        raise SemdiffError("cloud_refused", 403)
    return rule_claims(text)


def _op(previous: dict[str, Any], current: dict[str, Any]) -> str | None:
    if previous["tokens"] == current["tokens"] and previous["strength"] == current["strength"]:
        return None
    before = _RANK[previous["strength"]]
    after = _RANK[current["strength"]]
    if after < before:
        return "softened"
    if after > before:
        return "strengthened"
    return "replaced"


def align(previous: list[dict[str, Any]], current: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Align on local embedding similarity >= 0.8 plus entity overlap."""
    pairs: list[tuple[float, int, int]] = []
    for new_index, new_claim in enumerate(current):
        for old_index, old_claim in enumerate(previous):
            score = _cosine(new_claim["tokens"], old_claim["tokens"])
            if score >= SIMILARITY and _entities_ok(new_claim["entities"], old_claim["entities"]):
                pairs.append((score, new_index, old_index))
    pairs.sort(reverse=True)
    used_new: set[int] = set()
    used_old: set[int] = set()
    matched: dict[int, int] = {}
    for _score, new_index, old_index in pairs:
        if new_index in used_new or old_index in used_old:
            continue
        used_new.add(new_index)
        used_old.add(old_index)
        matched[new_index] = old_index
    changes: list[dict[str, Any]] = []
    for new_index, new_claim in enumerate(current):
        if new_index not in matched:
            changes.append({"op": "added", "claim": new_claim, "before": None, "after": new_claim})
            continue
        old_claim = previous[matched[new_index]]
        kind = _op(old_claim, new_claim)
        if kind is None:
            continue
        changes.append({"op": kind, "claim": new_claim, "before": old_claim, "after": new_claim})
    for old_index, old_claim in enumerate(previous):
        if old_index not in used_old:
            changes.append({"op": "removed", "claim": old_claim, "before": old_claim, "after": None})
    return changes


def _maps_to(claim: dict[str, Any], groups: list[tuple[str, list[dict[str, str]]]]) -> list[dict[str, str]]:
    tokens = {token for token in claim["tokens"] if len(token) >= 4}
    found: list[dict[str, str]] = []
    for kind, items in groups:
        for item in items:
            if tokens & set(content_tokens(item["text"])):
                found.append({"kind": kind, "ref": item["ref"]})
    return found


def _check_maps(items: list[dict[str, str]]) -> list[dict[str, str]]:
    checked: list[dict[str, str]] = []
    for item in items:
        ref = str(item.get("ref") or "")
        text = str(item.get("text") or "")
        if not _REF.fullmatch(ref) or not text.strip():
            raise SemdiffError("bad_ref")
        checked.append({"ref": ref, "text": text.strip()})
    return checked


def build_diff(
    *,
    diff_id: str,
    draft_id: str,
    from_rev: int,
    to_rev: int,
    previous: list[dict[str, Any]],
    current: list[dict[str, Any]],
    requirements: list[dict[str, str]],
    edits: list[dict[str, str]],
    critiques: list[dict[str, str]],
    lessons: list[dict[str, str]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    groups = [
        ("requirement", requirements),
        ("edit", edits),
        ("critique", critiques),
        ("feedback", lessons),
    ]
    rows: list[dict[str, Any]] = []
    payload_changes: list[dict[str, Any]] = []
    unmapped: list[str] = []
    for index, change in enumerate(align(previous, current), start=1):
        claim = change["claim"]
        change_id = f"c{index}"
        maps = _maps_to(claim, groups)
        if not maps:
            unmapped.append(change_id)
        item: dict[str, Any] = {
            "change_id": change_id,
            "op": change["op"],
            "claim_ref": f"lar://claims/{claim['id']}",
            "type": claim["type"],
            "maps_to": maps,
        }
        if change["op"] in {"softened", "strengthened"} and change["before"] and change["after"]:
            item["strength"] = {"from": change["before"]["strength"], "to": change["after"]["strength"]}
        payload_changes.append(item)
        before = change["before"]["text"] if change["before"] else None
        after = change["after"]["text"] if change["after"] else None
        rows.append({
            "change_id": change_id,
            "op": change["op"],
            "status": "proposed",
            "claim_ref": item["claim_ref"],
            "claim_type": claim["type"],
            "before_text": before,
            "after_text": after,
            "claim_text": claim["text"],
            "maps_to": maps,
            "unmapped": change_id in unmapped,
        })
    payload = {
        "diff_id": diff_id,
        "draft_id": draft_id,
        "from_rev": from_rev,
        "to_rev": to_rev,
        "changes": payload_changes,
        "unmapped_changes": unmapped,
    }
    _validate(payload)
    return payload, rows


def _schema_path() -> Path:
    env = os.environ.get("LAR_REPO_ROOT")
    if env:
        return Path(env) / "personal-assistant/lar/schemas/semantic_diff.json"
    return Path(__file__).resolve().parents[1] / "personal-assistant/lar/schemas/semantic_diff.json"


def _validate(payload: dict[str, Any]) -> None:
    schema = json.loads(_schema_path().read_text(encoding="utf-8"))
    try:
        Draft202012Validator(schema).validate(payload)
    except jsonschema.ValidationError as exc:
        raise SemdiffError("diff_schema", 500) from exc
    for change in payload["changes"]:
        if "claim" in change or "before" in change or "after" in change:
            raise SemdiffError("diff_schema", 500)


def review_dir() -> Path:
    root = Path(os.environ.get("LAR_REVIEW_DIR") or "/tmp/lar-review")
    root.mkdir(parents=True, exist_ok=True)
    return root


def write_review(draft_id: str, rev: int, body: str, payload: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, str]:
    folder = review_dir()
    safe = draft_id.replace("/", "_").replace("..", "_")
    diff_path = folder / f"{safe}.diff.json"
    text_path = folder / f"{safe}.diff.txt"
    draft_path = folder / f"{safe}.v{rev}.md"
    diff_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    draft_path.write_text(body, encoding="utf-8")
    lines: list[str] = []
    for row in rows:
        flag = " UNMAPPED" if row["unmapped"] else ""
        kinds = ",".join(item["kind"] for item in row["maps_to"]) or "none"
        lines.append(f"{row['change_id']} {row['op']} {row['claim_type']}{flag} {kinds}")
        lines.append(row["claim_text"])
    text_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return {"diff_json": str(diff_path), "diff_txt": str(text_path), "draft": str(draft_path)}


def revert_rejected(submitted: str, rejected: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """Put rejected changes back. The current revision is left untouched."""
    text = submitted
    done: list[str] = []
    for change in rejected:
        op = change["op"]
        claim = str(change.get("claim_text") or "")
        before = str(change.get("before_text") or "")
        after = str(change.get("after_text") or "")
        if op == "added" and claim and claim in text:
            text = text.replace(claim, " ")
            done.append(change["change_id"])
        elif op == "removed" and claim and claim not in text:
            text = f"{text.rstrip()} {claim}".strip()
            done.append(change["change_id"])
        elif op in {"softened", "strengthened", "replaced"} and after and before and after in text:
            text = text.replace(after, before, 1)
            done.append(change["change_id"])
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text, done


def _assume(conn: psycopg.Connection, ns: str) -> None:
    if not ns:
        raise SemdiffError("namespace_required", 401)
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'lar_app'").fetchone()
    if row:
        conn.execute("SET LOCAL ROLE lar_app")
    conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))
    conn.execute("SELECT set_config('lar.ns_joint', '', true)")


def _require_edge(iss: str, act: Any) -> None:
    if iss != "edge" or act is not None:
        raise SemdiffError("CONFIRM_NEEDS_EDGE", 403)


class SemdiffStore:
    def __init__(self, conn: psycopg.Connection, *, llm: Callable[..., dict[str, Any]] | None = None) -> None:
        self.conn = conn
        self.llm = llm

    def revise(
        self,
        ns: str,
        draft_id: str,
        rev: int,
        text: str,
        *,
        requirements: list[dict[str, str]] | None = None,
        edits: list[dict[str, str]] | None = None,
        critiques: list[dict[str, str]] | None = None,
        lessons: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        if not _ID.fullmatch(draft_id):
            raise SemdiffError("bad_draft")
        if rev < 1:
            raise SemdiffError("bad_rev")
        if not str(text or "").strip():
            raise SemdiffError("empty_draft")
        requirement_rows = _check_maps(requirements or [])
        edit_rows = _check_maps(edits or [])
        critique_rows = _check_maps(critiques or [])
        lesson_rows = _check_maps(lessons or [])
        with self.conn.transaction():
            _assume(self.conn, ns)
            latest = self._latest_rev(ns, draft_id)
            if latest is None and rev != 1:
                raise SemdiffError("bad_rev", 409)
            if latest is not None and rev != latest + 1:
                raise SemdiffError("bad_rev", 409)
            if self._draft_status(ns, draft_id) == "final":
                raise SemdiffError("draft_final", 409)
            rejected = self._rejected(ns, draft_id) if latest else []
            body, reverted = revert_rejected(text.strip(), rejected)
            if not body:
                raise SemdiffError("empty_draft")
            current = extract_claims(body, ns=ns, llm=self.llm)
            previous = self._claims(ns, draft_id, latest) if latest else []
            diff_id = _ulid()
            payload, rows = build_diff(
                diff_id=diff_id,
                draft_id=draft_id,
                from_rev=0 if latest is None else latest,
                to_rev=rev,
                previous=previous,
                current=current,
                requirements=requirement_rows,
                edits=edit_rows,
                critiques=critique_rows,
                lessons=lesson_rows,
            )
            draft_row = _ulid()
            self.conn.execute(
                """
                INSERT INTO lar.semantic_drafts (id, ns, draft_id, rev, body, status)
                VALUES (%s, %s, %s, %s, %s, 'open')
                """,
                (draft_row, ns, draft_id, rev, body),
            )
            for claim in current:
                self.conn.execute(
                    """
                    INSERT INTO lar.semantic_claims (id, ns, draft_id, rev, claim_type, strength, claim_text)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (claim["id"], ns, draft_id, rev, claim["type"], claim["strength"], claim["text"]),
                )
            self.conn.execute(
                """
                INSERT INTO lar.semantic_diffs (id, ns, draft_id, from_rev, to_rev, payload)
                VALUES (%s, %s, %s, %s, %s, %s::jsonb)
                """,
                (diff_id, ns, draft_id, payload["from_rev"], rev, json.dumps(payload)),
            )
            for row in rows:
                self.conn.execute(
                    """
                    INSERT INTO lar.semantic_changes (
                      id, ns, diff_id, change_id, op, status, claim_ref, claim_type,
                      before_text, after_text, claim_text
                    ) VALUES (%s, %s, %s, %s, %s, 'proposed', %s, %s, %s, %s, %s)
                    """,
                    (
                        _ulid(), ns, diff_id, row["change_id"], row["op"], row["claim_ref"],
                        row["claim_type"], row["before_text"], row["after_text"], row["claim_text"],
                    ),
                )
            paths = write_review(draft_id, rev, body, payload, rows)
            secrets = [row["claim_text"] for row in rows if row.get("claim_text")]
            self._emit(
                "lar.draft.diff.computed",
                ns,
                diff_id,
                {
                    "diff_id": diff_id,
                    "draft_id": draft_id,
                    "from_rev": payload["from_rev"],
                    "to_rev": rev,
                    "change_count": len(rows),
                },
                secrets,
            )
        return {
            "draft_id": draft_id,
            "rev": rev,
            "diff_id": diff_id,
            "diff": payload,
            "body": body,
            "reverted": reverted,
            "applied": False,
            "status": "open",
            "review": [
                {
                    "change_id": row["change_id"],
                    "op": row["op"],
                    "status": "proposed",
                    "unmapped": row["unmapped"],
                    "maps_to": row["maps_to"],
                    "claim": row["claim_text"],
                }
                for row in rows
            ],
            "paths": paths,
        }

    def decide_change(
        self,
        ns: str,
        draft_id: str,
        diff_id: str,
        change_id: str,
        decision: str,
        *,
        iss: str,
        act: Any,
    ) -> dict[str, Any]:
        _require_edge(iss, act)
        if decision not in {"accept", "reject"}:
            raise SemdiffError("bad_decision")
        with self.conn.transaction():
            _assume(self.conn, ns)
            row = self._change(ns, draft_id, diff_id, change_id)
            if row is None:
                raise SemdiffError("not_found", 404)
            if row["status"] != "proposed":
                raise SemdiffError("not_proposed", 409)
            body = self._body(ns, draft_id, row["to_rev"])
            signal = None
            if decision == "accept":
                status = "accepted"
                self.conn.execute(
                    """
                    UPDATE lar.semantic_changes SET status = 'accepted'
                    WHERE ns = %s AND diff_id = %s AND change_id = %s
                    """,
                    (ns, diff_id, change_id),
                )
                event = "lar.draft.diff.change_accepted"
            else:
                status = "rejected"
                self.conn.execute(
                    """
                    UPDATE lar.semantic_changes SET status = 'rejected'
                    WHERE ns = %s AND diff_id = %s AND change_id = %s
                    """,
                    (ns, diff_id, change_id),
                )
                signal = _ulid()
                self.conn.execute(
                    """
                    INSERT INTO lar.semantic_edit_signals (id, ns, diff_id, change_id, status)
                    VALUES (%s, %s, %s, %s, 'proposed')
                    """,
                    (signal, ns, diff_id, change_id),
                )
                event = "lar.draft.diff.change_rejected"
            self._emit(
                event,
                ns,
                f"{diff_id}.{change_id}.{status}",
                {
                    "diff_id": diff_id,
                    "draft_id": draft_id,
                    "change_id": change_id,
                    "op": row["op"],
                    "status": status,
                },
                [row["claim_text"] or "", row["before_text"] or "", row["after_text"] or ""],
            )
            stored = self._body(ns, draft_id, row["to_rev"])
        return {
            "change_id": change_id,
            "status": status,
            "applied": False,
            "body": stored,
            "body_unchanged": stored == body,
            "edit_signal_id": signal,
            "edit_signal_status": None if signal is None else "proposed",
        }

    def finalize(self, ns: str, draft_id: str, decision: str, *, iss: str, act: Any) -> dict[str, Any]:
        _require_edge(iss, act)
        if decision not in {"accept", "accept_all"}:
            raise SemdiffError("bad_decision")
        with self.conn.transaction():
            _assume(self.conn, ns)
            latest = self._latest_rev(ns, draft_id)
            if latest is None:
                raise SemdiffError("not_found", 404)
            body_before = self._body(ns, draft_id, latest)
            diff_id = self._latest_diff(ns, draft_id)
            proposed = self._proposed(ns, diff_id)
            if decision == "accept" and proposed:
                raise SemdiffError("undecided", 409)
            if decision == "accept_all":
                for row in proposed:
                    self.conn.execute(
                        """
                        UPDATE lar.semantic_changes SET status = 'accepted'
                        WHERE ns = %s AND diff_id = %s AND change_id = %s AND status = 'proposed'
                        """,
                        (ns, diff_id, row["change_id"]),
                    )
                    self._emit(
                        "lar.draft.diff.change_accepted",
                        ns,
                        f"{diff_id}.{row['change_id']}.accepted",
                        {
                            "diff_id": diff_id,
                            "draft_id": draft_id,
                            "change_id": row["change_id"],
                            "op": row["op"],
                            "status": "accepted",
                        },
                        [row["claim_text"] or ""],
                    )
            self.conn.execute(
                """
                UPDATE lar.semantic_drafts SET status = 'final'
                WHERE ns = %s AND draft_id = %s AND rev = %s
                """,
                (ns, draft_id, latest),
            )
            body_after = self._body(ns, draft_id, latest)
        return {
            "draft_id": draft_id,
            "rev": latest,
            "status": "final",
            "applied": False,
            "body_unchanged": body_before == body_after,
            "body": body_after,
        }

    def _latest_rev(self, ns: str, draft_id: str) -> int | None:
        row = self.conn.execute(
            "SELECT MAX(rev) FROM lar.semantic_drafts WHERE ns = %s AND draft_id = %s",
            (ns, draft_id),
        ).fetchone()
        if row is None or row[0] is None:
            return None
        return int(row[0])

    def _draft_status(self, ns: str, draft_id: str) -> str | None:
        row = self.conn.execute(
            """
            SELECT status FROM lar.semantic_drafts
            WHERE ns = %s AND draft_id = %s
            ORDER BY rev DESC LIMIT 1
            """,
            (ns, draft_id),
        ).fetchone()
        return None if row is None else str(row[0])

    def _body(self, ns: str, draft_id: str, rev: int) -> str:
        row = self.conn.execute(
            "SELECT body FROM lar.semantic_drafts WHERE ns = %s AND draft_id = %s AND rev = %s",
            (ns, draft_id, rev),
        ).fetchone()
        if row is None:
            raise SemdiffError("not_found", 404)
        return str(row[0])

    def _claims(self, ns: str, draft_id: str, rev: int | None) -> list[dict[str, Any]]:
        if rev is None:
            return []
        rows = self.conn.execute(
            """
            SELECT id, claim_type, strength, claim_text
            FROM lar.semantic_claims
            WHERE ns = %s AND draft_id = %s AND rev = %s
            ORDER BY created_at, id
            """,
            (ns, draft_id, rev),
        ).fetchall()
        return [
            {
                "id": row[0],
                "type": row[1],
                "strength": row[2],
                "text": row[3],
                "tokens": content_tokens(row[3]),
                "entities": entities_of(row[3]),
            }
            for row in rows
        ]

    def _rejected(self, ns: str, draft_id: str) -> list[dict[str, Any]]:
        diff_id = self._latest_diff(ns, draft_id)
        if diff_id is None:
            return []
        rows = self.conn.execute(
            """
            SELECT change_id, op, claim_text, before_text, after_text
            FROM lar.semantic_changes
            WHERE ns = %s AND diff_id = %s AND status = 'rejected'
            ORDER BY change_id
            """,
            (ns, diff_id),
        ).fetchall()
        return [
            {
                "change_id": row[0],
                "op": row[1],
                "claim_text": row[2],
                "before_text": row[3],
                "after_text": row[4],
            }
            for row in rows
        ]

    def _latest_diff(self, ns: str, draft_id: str) -> str | None:
        row = self.conn.execute(
            """
            SELECT id FROM lar.semantic_diffs
            WHERE ns = %s AND draft_id = %s
            ORDER BY to_rev DESC LIMIT 1
            """,
            (ns, draft_id),
        ).fetchone()
        return None if row is None else str(row[0])

    def _change(self, ns: str, draft_id: str, diff_id: str, change_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT c.change_id, c.op, c.status, c.claim_text, c.before_text, c.after_text, d.to_rev
            FROM lar.semantic_changes c
            JOIN lar.semantic_diffs d ON d.id = c.diff_id AND d.ns = c.ns
            WHERE c.ns = %s AND c.diff_id = %s AND c.change_id = %s AND d.draft_id = %s
            """,
            (ns, diff_id, change_id, draft_id),
        ).fetchone()
        if row is None:
            return None
        return {
            "change_id": row[0],
            "op": row[1],
            "status": row[2],
            "claim_text": row[3],
            "before_text": row[4],
            "after_text": row[5],
            "to_rev": int(row[6]),
        }

    def _proposed(self, ns: str, diff_id: str | None) -> list[dict[str, Any]]:
        if diff_id is None:
            return []
        rows = self.conn.execute(
            """
            SELECT change_id, op, claim_text
            FROM lar.semantic_changes
            WHERE ns = %s AND diff_id = %s AND status = 'proposed'
            ORDER BY change_id
            """,
            (ns, diff_id),
        ).fetchall()
        return [{"change_id": row[0], "op": row[1], "claim_text": row[2]} for row in rows]

    def _emit(self, event_type: str, ns: str, subject: str, data: dict[str, Any], secrets: list[str]) -> None:
        if event_type not in EVENT_TYPES:
            raise SemdiffError("bad_event", 500)
        for key, value in data.items():
            if isinstance(value, bool) or not isinstance(value, (int, float, str)):
                raise SemdiffError("event_has_content", 500)
            if isinstance(value, str) and value not in _EVENT_STRINGS:
                if not value or " " in value or len(value) > 128:
                    raise SemdiffError("event_has_content", 500)
        blob = json.dumps(data, sort_keys=True)
        for secret in secrets:
            if secret and secret in blob:
                raise SemdiffError("event_has_content", 500)
        suffix = event_type.rsplit(".", 1)[-1]
        envelope = new_envelope(
            type=event_type,
            source="lar://lar_core/semdiff",
            namespace=ns,
            actor={"kind": "lar", "principal": "svc:lar_core", "surface": "api"},
            privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
            data=data,
            subject=subject.replace(".", "-"),
            idempotency_key=f"{subject}.{suffix}" if "." not in subject else subject,
        )
        publish(envelope, conn=self.conn)
