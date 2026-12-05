"""Stable placeholders per conversation. The mapping stays local and is re-hydrated locally."""
from __future__ import annotations

import threading
from typing import Iterable, Protocol


class _Span(Protocol):
    start: int
    end: int
    kind: str
    span_class: str


class Vault:
    """Placeholder map for one process. Secrets never leave this object."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._forward: dict[tuple[str, str, str], str] = {}
        self._reverse: dict[tuple[str, str], str] = {}
        self._counts: dict[tuple[str, str], int] = {}

    def placeholder(self, conversation_id: str, kind: str, secret: str) -> str:
        if not conversation_id:
            raise ValueError("conversation required")
        key = (conversation_id, kind, secret)
        with self._lock:
            found = self._forward.get(key)
            if found:
                return found
            count = self._counts.get((conversation_id, kind), 0) + 1
            self._counts[(conversation_id, kind)] = count
            token = f"[{kind}_{count}]"
            self._forward[key] = token
            self._reverse[(conversation_id, token)] = secret
            return token

    def rehydrate(self, conversation_id: str, text: str) -> str:
        with self._lock:
            pairs = [(token, secret) for (cid, token), secret in self._reverse.items() if cid == conversation_id]
        for token, secret in sorted(pairs, key=lambda item: len(item[0]), reverse=True):
            text = text.replace(token, secret)
        return text


_VAULT = Vault()


def get_vault() -> Vault:
    return _VAULT


def reset_vault() -> None:
    global _VAULT
    _VAULT = Vault()


def redact(
    text: str,
    matches: Iterable[_Span],
    *,
    conversation_id: str,
    vault: Vault | None = None,
) -> tuple[str, list[str]]:
    """Replace sensitive spans with stable placeholders. Secret spans are not copied out."""
    store = vault or get_vault()
    ordered = sorted(matches, key=lambda item: item.start, reverse=True)
    tokens: list[str] = []
    for match in ordered:
        if match.span_class == "secret":
            continue
        secret = text[match.start:match.end]
        token = store.placeholder(conversation_id, match.kind, secret)
        text = text[: match.start] + token + text[match.end :]
        tokens.append(token)
    tokens.reverse()
    deduped: list[str] = []
    for token in tokens:
        if token not in deduped:
            deduped.append(token)
    return text, deduped
