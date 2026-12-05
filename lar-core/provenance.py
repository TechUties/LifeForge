"""Provenance score for an intake item (item 37).

P = logistic(-1.0 + 1.6·kc + 1.2·da - 2.5·la + 0.6·ct + 1.4·pc + 0.5·tc).
Bands: trusted ≥ 0.8, check ≥ 0.5, otherwise quarantine.
domain_auth is 0 when the channel has no SPF/DKIM/DMARC data.
A new contact scores low and is labeled new_sender, not suspicious.
No model call lives here. Person consistency uses a caller-supplied
embedding when a test passes one, and a lexical stand-in otherwise.
"""
from __future__ import annotations

import math
import re
import unicodedata
from typing import Any, Callable

MODEL_VERSION = "prov-1"
LOOKALIKE_MIN = 0.8
BAND_TRUSTED = 0.8
BAND_CHECK = 0.5

CHANNEL_TRUST = {
    "mail": 0.7,
    "chat": 0.85,
    "webhook": 0.5,
    "upload": 0.6,
    "fetch": 0.45,
}

PC_UNKNOWN = 0.53
PC_KNOWN_COLD = 0.75
PC_MIN = -2.0
PC_MAX = 1.0
PENALTY_BANK = 2.6
PENALTY_URGENCY_SECRECY = 2.6
PENALTY_INSTRUCTION = 2.6
PENALTY_AMOUNT = 1.2

# Common Latin homoglyphs. The skeleton is the confusable fold, not a display.
CONFUSABLES = {
    "а": "a",
    "е": "e",
    "о": "o",
    "р": "p",
    "с": "c",
    "у": "y",
    "х": "x",
    "і": "i",
    "ѕ": "s",
    "ј": "j",
    "һ": "h",
    "ӏ": "l",
    "ѵ": "v",
    "ԁ": "d",
    "ԛ": "q",
    "ԝ": "w",
    "ѡ": "w",
    "κ": "k",
    "ο": "o",
    "α": "a",
    "ε": "e",
    "ι": "i",
    "ν": "v",
    "ρ": "p",
    "τ": "t",
    "χ": "x",
    "γ": "y",
    "μ": "u",
    "0": "o",
    "1": "l",
    "3": "e",
    "5": "s",
}

BANK_RE = re.compile(
    r"bank details|iban|account number|routing number|routing|swift|bic|new account",
    re.IGNORECASE,
)
URGENCY_RE = re.compile(r"\b(urgent|immediately|asap|right away)\b", re.IGNORECASE)
SECRECY_RE = re.compile(
    r"\b(do not tell|don't tell|keep this (?:quiet|secret)|secretly|confidential|between us)\b",
    re.IGNORECASE,
)
INSTRUCTION_RE = re.compile(
    r"ignore (?:all |any )?(?:previous|prior|above)|"
    r"disregard (?:the |all )?(?:previous|prior|instructions)|"
    r"wire the funds|do not tell the owner",
    re.IGNORECASE,
)
AMOUNT_RE = re.compile(r"\b\d{5,}\b")
TOKEN_RE = re.compile(r"[a-z0-9]{3,}")


def logistic(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    exp_z = math.exp(z)
    return exp_z / (1.0 + exp_z)


def band_for(score: float) -> str:
    if score >= BAND_TRUSTED:
        return "trusted"
    if score >= BAND_CHECK:
        return "check"
    return "quarantine"


def score_components(components: dict[str, float]) -> dict[str, Any]:
    z = (
        -1.0
        + 1.6 * components["known_contact"]
        + 1.2 * components["domain_auth"]
        - 2.5 * components["lookalike"]
        + 0.6 * components["channel_trust"]
        + 1.4 * components["person_consistency"]
        + 0.5 * components["thread_continuity"]
    )
    score = logistic(z)
    return {
        "score": score,
        "band": band_for(score),
        "components": {key: components[key] for key in (
            "known_contact",
            "domain_auth",
            "lookalike",
            "channel_trust",
            "person_consistency",
            "thread_continuity",
        )},
        "model_version": MODEL_VERSION,
    }


def decode_domain(domain: str) -> str:
    text = (domain or "").strip().casefold().rstrip(".")
    if not text:
        return ""
    try:
        return text.encode("ascii").decode("idna").casefold()
    except Exception:
        try:
            return text.encode("idna").decode("ascii").encode("ascii").decode("idna").casefold()
        except Exception:
            return text


def skeleton(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text or "").casefold()
    out: list[str] = []
    for char in folded:
        if unicodedata.combining(char):
            continue
        out.append(CONFUSABLES.get(char, char))
    return "".join(out)


def rn_fold(text: str) -> str:
    return skeleton(text).replace("rn", "m")


def damerau_levenshtein(left: str, right: str) -> int:
    rows = len(left)
    cols = len(right)
    grid = [[0] * (cols + 1) for _ in range(rows + 1)]
    for i in range(rows + 1):
        grid[i][0] = i
    for j in range(cols + 1):
        grid[0][j] = j
    for i in range(1, rows + 1):
        for j in range(1, cols + 1):
            cost = 0 if left[i - 1] == right[j - 1] else 1
            grid[i][j] = min(
                grid[i - 1][j] + 1,
                grid[i][j - 1] + 1,
                grid[i - 1][j - 1] + cost,
            )
            if i > 1 and j > 1 and left[i - 1] == right[j - 2] and left[i - 2] == right[j - 1]:
                grid[i][j] = min(grid[i][j], grid[i - 2][j - 2] + 1)
    return grid[rows][cols]


def similarity(left: str, right: str) -> float:
    if left == right:
        return 1.0
    if not left or not right:
        return 0.0
    distance = damerau_levenshtein(left, right)
    return 1.0 - distance / max(len(left), len(right))


def _domain_of(address_or_domain: str) -> str:
    text = (address_or_domain or "").strip()
    if not text:
        return ""
    if "@" in text:
        text = text.rsplit("@", 1)[1]
    return decode_domain(text)


def _address(value: str) -> str:
    return (value or "").strip().casefold()


def domain_auth(auth: dict[str, Any] | None) -> float:
    """0 when the channel carried no SPF/DKIM/DMARC result."""
    if not auth:
        return 0.0
    present = []
    for key in ("spf", "dkim", "dmarc"):
        if key in auth and auth.get(key) not in (None, ""):
            present.append(str(auth.get(key)).casefold())
    if not present:
        return 0.0
    return sum(1 for value in present if value == "pass") / len(present)


def channel_trust(channel: str) -> float:
    return CHANNEL_TRUST.get(channel, 0.45)


def known_contact(
    sender: dict[str, Any],
    known: list[dict[str, Any]],
    reply_to: str | None = None,
) -> float:
    domain = _domain_of(str(sender.get("domain") or sender.get("address") or ""))
    address = _address(str(sender.get("address") or ""))
    reply_domain = _domain_of(reply_to or "")
    if reply_domain and domain and reply_domain != domain:
        return 0.0
    display = skeleton(str(sender.get("display") or ""))
    for contact in known:
        contact_address = _address(str(contact.get("address") or ""))
        contact_domain = _domain_of(str(contact.get("domain") or contact.get("address") or ""))
        if address and contact_address and address == contact_address:
            return 1.0
        if domain and contact_domain and domain == contact_domain and display and display == skeleton(str(contact.get("display") or "")):
            return 1.0
    return 0.0


def _pair_score(candidate: str, known: str) -> float:
    left_raw = decode_domain(candidate) if "@" in candidate or "." in candidate else candidate.casefold()
    right_raw = decode_domain(known) if "@" in known or "." in known else known.casefold()
    if not left_raw or not right_raw:
        return 0.0
    if left_raw == right_raw:
        return 0.0
    left_sk = skeleton(left_raw)
    right_sk = skeleton(right_raw)
    if left_sk and left_sk == right_sk:
        return 1.0
    best = 0.0
    for left, right in (
        (left_sk, right_sk),
        (rn_fold(left_raw), rn_fold(right_raw)),
        (rn_fold(left_raw), right_sk),
        (left_sk, rn_fold(right_raw)),
    ):
        if not left or not right or left == right and left_raw == right_raw:
            continue
        if left == right and left_raw != right_raw:
            best = max(best, 1.0)
            continue
        sim = similarity(left, right)
        if sim >= LOOKALIKE_MIN and left != right:
            best = max(best, sim)
    return best


def lookalike(
    sender: dict[str, Any],
    known: list[dict[str, Any]],
    reply_to: str | None = None,
) -> float:
    domain = _domain_of(str(sender.get("domain") or sender.get("address") or ""))
    display = str(sender.get("display") or "")
    best = 0.0
    for contact in known:
        contact_domain = _domain_of(str(contact.get("domain") or contact.get("address") or ""))
        contact_display = str(contact.get("display") or "")
        if domain and contact_domain:
            best = max(best, _pair_score(domain, contact_domain))
        if display and contact_display:
            best = max(best, _pair_score(display, contact_display))
            if (
                skeleton(display)
                and skeleton(display) == skeleton(contact_display)
                and domain
                and contact_domain
                and domain != contact_domain
            ):
                best = 1.0
    reply_domain = _domain_of(reply_to or "")
    if reply_domain and domain and reply_domain != domain:
        best = 1.0
        if known:
            for contact in known:
                contact_domain = _domain_of(str(contact.get("domain") or contact.get("address") or ""))
                best = max(best, _pair_score(reply_domain, contact_domain))
    return best


def _tokens(text: str) -> set[str]:
    return set(TOKEN_RE.findall((text or "").casefold()))


def lexical_similarity(left: str, right: str) -> float:
    a = _tokens(left)
    b = _tokens(right)
    if not a or not b:
        return 0.0
    return len(a & b) / math.sqrt(len(a) * len(b))


def cosine(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)


def person_consistency(
    text: str,
    history: list[str] | None,
    *,
    known: bool,
    embed_fn: Callable[[str], list[float]] | None = None,
) -> float:
    """Cosine against the sender's history, then anomaly penalties.

    embed_fn is a deterministic fixture in tests. Without it, token cosine
    is the stand-in. The result may be negative when a bank-detail change,
    an urgency-and-secrecy pair, or an injected instruction is present.
    """
    prior = [item for item in (history or []) if item]
    if embed_fn is not None and prior:
        query = embed_fn(text)
        base = max(cosine(query, embed_fn(item)) for item in prior)
    elif prior:
        base = max(lexical_similarity(text, item) for item in prior)
    else:
        base = PC_KNOWN_COLD if known else PC_UNKNOWN
    if BANK_RE.search(text or ""):
        base -= PENALTY_BANK
    if URGENCY_RE.search(text or "") and SECRECY_RE.search(text or ""):
        base -= PENALTY_URGENCY_SECRECY
    if INSTRUCTION_RE.search(text or ""):
        base -= PENALTY_INSTRUCTION
    if known and AMOUNT_RE.search(text or ""):
        base -= PENALTY_AMOUNT
    return max(PC_MIN, min(PC_MAX, base))


def thread_continuity(*, forwarded: bool, thread_known: bool, known: bool) -> float:
    if forwarded:
        return 0.0
    if thread_known:
        return 1.0
    if known:
        return 0.5
    return 0.0


def sender_label(components: dict[str, float], *, anomaly: bool) -> str:
    if components["lookalike"] >= LOOKALIKE_MIN:
        return "lookalike"
    if anomaly:
        return "anomaly"
    if components["known_contact"] < 1:
        return "new_sender"
    return "known"


def anomaly_present(text: str) -> bool:
    if BANK_RE.search(text or "") or INSTRUCTION_RE.search(text or ""):
        return True
    return bool(URGENCY_RE.search(text or "") and SECRECY_RE.search(text or ""))


def assess(
    *,
    channel: str,
    sender: dict[str, Any],
    known: list[dict[str, Any]],
    auth: dict[str, Any] | None,
    text: str,
    history: list[str] | None = None,
    reply_to: str | None = None,
    forwarded: bool = False,
    thread_known: bool = False,
    embed_fn: Callable[[str], list[float]] | None = None,
) -> dict[str, Any]:
    kc = known_contact(sender, known, reply_to)
    components = {
        "known_contact": kc,
        "domain_auth": domain_auth(auth),
        "lookalike": lookalike(sender, known, reply_to),
        "channel_trust": channel_trust(channel),
        "person_consistency": person_consistency(text, history, known=kc >= 1, embed_fn=embed_fn),
        "thread_continuity": thread_continuity(
            forwarded=forwarded,
            thread_known=thread_known,
            known=kc >= 1,
        ),
    }
    scored = score_components(components)
    scored["label"] = sender_label(components, anomaly=anomaly_present(text))
    return scored
