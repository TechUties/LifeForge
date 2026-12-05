"""26-character Crockford ids that match the event schema."""
from __future__ import annotations

import os

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_id() -> str:
    raw = int.from_bytes(os.urandom(16), "big")
    chars = []
    for _ in range(26):
        chars.append(ALPHABET[raw & 31])
        raw >>= 5
    return "".join(reversed(chars))
