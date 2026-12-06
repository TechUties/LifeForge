"""Replace personal state with fixtures. Any remaining owner token fails the case."""

from __future__ import annotations

import re
from typing import Any, Iterable

_EMAIL = re.compile(r"[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_NAME = re.compile(r"\b[A-Z][a-z]{2,}\b")
_WORD = re.compile(r"\b[A-Za-z][A-Za-z0-9_-]{3,}\b")
_PHONE = re.compile(r"\+?[0-9][0-9][0-9 \-]{5,}[0-9]")
_STOP = frozenset(
    {
        "about",
        "after",
        "again",
        "before",
        "because",
        "been",
        "could",
        "from",
        "have",
        "here",
        "into",
        "please",
        "should",
        "that",
        "their",
        "them",
        "then",
        "there",
        "they",
        "this",
        "through",
        "what",
        "when",
        "where",
        "which",
        "while",
        "with",
        "would",
        "your",
    }
)


def _add_text(bucket: set[str], text: str) -> None:
    raw = text.strip()
    if len(raw) < 3:
        return
    bucket.add(raw)
    for email in _EMAIL.findall(raw):
        bucket.add(email)
    for phone in _PHONE.findall(raw):
        bucket.add(phone.strip())
    redacted = _EMAIL.sub(" ", raw)
    redacted = _PHONE.sub(" ", redacted)
    for name in _NAME.findall(redacted):
        bucket.add(name)
    for word in _WORD.findall(redacted):
        if len(word) >= 4 and word.casefold() not in _STOP:
            bucket.add(word)


def _walk(bucket: set[str], value: Any) -> None:
    if isinstance(value, str):
        _add_text(bucket, value)
    elif isinstance(value, dict):
        for item in value.values():
            _walk(bucket, item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _walk(bucket, item)


def tokens_from_rows(
    memory_rows: Iterable[dict[str, Any]] | None = None,
    identity_rows: Iterable[dict[str, Any]] | None = None,
    intake_rows: Iterable[dict[str, Any]] | None = None,
    claim_rows: Iterable[dict[str, Any]] | None = None,
) -> set[str]:
    """Tokens from memory statements, identity fields, and intake or claim text."""
    bucket: set[str] = set()
    for row in memory_rows or []:
        _walk(bucket, row.get("statement"))
        _walk(bucket, row.get("structured"))
    for row in identity_rows or []:
        for key in (
            "principal_id",
            "tailnet_login",
            "pocket_id_sub",
            "owui_user_id",
            "ntfy_topic",
            "emails",
            "phones",
            "devices",
        ):
            _walk(bucket, row.get(key))
    for row in intake_rows or []:
        _walk(bucket, row.get("record"))
        _walk(bucket, row.get("sender_domain"))
    for row in claim_rows or []:
        _walk(bucket, row.get("text"))
    return bucket


def _fixture(token: str) -> str:
    if "@" in token:
        return "fixture_address"
    if any(ch.isdigit() for ch in token) and sum(ch.isdigit() for ch in token) >= 6:
        return "fixture_id"
    if " " in token or (token[:1].isupper() and token[1:2].islower()):
        return "fixture_person"
    return "fixture_token"


def strip_text(text: str, tokens: set[str]) -> tuple[str, int]:
    """Replace longer tokens first so a full name does not leave a fragment."""
    ordered = sorted((token for token in tokens if len(token.strip()) >= 3), key=len, reverse=True)
    count = 0
    out = text
    for token in ordered:
        pattern = re.compile(re.escape(token.strip()), re.IGNORECASE)
        out, found = pattern.subn(_fixture(token.strip()), out)
        count += found
    return out, count


def remains(text: str, tokens: set[str]) -> list[str]:
    """Owner tokens still visible in text. Short tokens match on a boundary."""
    hay = text.casefold()
    found: list[str] = []
    for token in tokens:
        needle = token.strip().casefold()
        if len(needle) < 3:
            continue
        if len(needle) <= 4:
            if re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", hay):
                found.append(token)
        elif needle in hay:
            found.append(token)
    return found


def strip_check(text: str, tokens: set[str]) -> dict[str, Any]:
    """Fail when any owner token from memory, identities, or intake remains."""
    left = remains(text, tokens)
    return {"ok": not left, "result": "pass" if not left else "fail", "remaining": len(left)}
