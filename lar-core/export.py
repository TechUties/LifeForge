"""Portable namespace export (item 52, slice S11.5).

The archive is lar-export/1: a tar, zstd-compressed, then age-encrypted to the
owner recipient. witness_sign covers the zstd bytes. The stage slot stays the
BUS.1 placeholder until S13.3, and that placeholder raises WITNESS_UNAVAILABLE.
An export that cannot get a signature writes no archive and raises a needs_you
card. Credentials, raw mail, raw captures, and activity payloads are not members.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import io
import json
import os
import re
import shutil
import struct
import subprocess
import tarfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from jsonschema import Draft202012Validator, FormatChecker
from ulid import ULID

from lar_bus import new_envelope, validate_envelope

FORMAT = "lar-export/1"
EXCLUDED = ["credentials", "raw_intake", "activity_payloads"]
SCHEMA_VERSIONS = {"memory": "1", "connector_manifest": "1", "envelope": "1"}
_CHUNK = 64 * 1024
_ZSTD_BLOCK = 128 * 1024
_AGE_INFO = b"age-encryption.org/v1/X25519"
_BECH32_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_SECRET_KEYS = {
    "password",
    "secret",
    "token",
    "access_token",
    "refresh_token",
    "api_key",
    "authorization",
    "credential",
    "credentials",
    "raw",
    "raw_mail",
    "raw_intake",
    "rfc822",
    "messages",
    "mail",
    "transcript",
    "activity_payload",
    "activity_payloads",
    "ciphertext",
    "dek",
    "key_wrapped",
    "object_b64",
}
_RELATIONS = {"colleague", "manager", "report", "client", "vendor", "friend", "family", "official", "other"}
_TIERS = {"read", "propose", "commit"}
_CLASSES = {"public", "personal", "sensitive", "secret"}
_AUTH_KINDS = {"password", "oauth", "token", "none"}
_ID_RE = re.compile(r"^[a-z0-9_.:-]{1,64}$")
_TEMPLATE_RE = re.compile(r"^[a-z0-9_.:-]{1,64}$")
_VERSION_RE = re.compile(r"^[0-9]+(\.[0-9]+){0,2}$")
_HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
_POLL_RE = re.compile(r"^P(T)?[0-9A-Z]+$")
_CONFIRMED_RE = re.compile(r"^[A-Za-z0-9_.:@+/-]{1,128}$")
_ONBOARD_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_REF_RE = re.compile(r"^lar://[a-z_]+/[0-9A-Za-z_-]+(#[0-9A-Za-z_.-]+)?$")
_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_NS_FILE_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_OCCUPIED = ("memory", "persona", "graph", "connector", "values")
_SCHEMA: dict[str, Any] | None = None


class ExportError(Exception):
    def __init__(self, code: str, status: int = 400, card: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.card = card


@dataclass
class Bundle:
    ns: str
    memory: list[dict[str, Any]] = field(default_factory=list)
    persona: list[dict[str, Any]] = field(default_factory=list)
    graph: list[dict[str, Any]] = field(default_factory=list)
    connectors: list[dict[str, Any]] = field(default_factory=list)
    values_md: str = ""
    erasures: list[str] = field(default_factory=list)
    road_not_taken: list[dict[str, Any]] | None = None
    witness_index: list[dict[str, Any]] | None = None
    qdrant_snapshot: bytes | None = None
    activity_payloads: list[Any] = field(default_factory=list)
    captures: list[Any] = field(default_factory=list)
    cards: list[dict[str, Any]] = field(default_factory=list)


def _repo() -> Path:
    env = os.environ.get("LAR_REPO_ROOT")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[1]


def _connector_schema() -> dict[str, Any]:
    global _SCHEMA
    if _SCHEMA is None:
        path = _repo() / "personal-assistant/lar/schemas/export_connector.json"
        _SCHEMA = json.loads(path.read_text(encoding="utf-8"))
    return _SCHEMA


def _validate_connector(line: dict[str, Any]) -> None:
    Draft202012Validator(_connector_schema(), format_checker=FormatChecker()).validate(line)


def _moment(clock: Any) -> datetime:
    if clock is None:
        value = datetime.now(timezone.utc)
    else:
        value = clock() if callable(clock) else clock
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _file_stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _version(explicit: str | None) -> str:
    if explicit:
        return explicit
    env = os.environ.get("LAR_VERSION")
    if env:
        return env
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=_repo(),
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _jsonl(rows: list[dict[str, Any]]) -> bytes:
    if not rows:
        return b""
    return b"".join(_json_bytes(row) + b"\n" for row in rows)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    if "=" in text or not text:
        raise ExportError("ARCHIVE_INVALID", 400)
    pad = "=" * (-len(text) % 4)
    try:
        raw = base64.b64decode(text + pad, validate=True)
    except Exception as exc:
        raise ExportError("ARCHIVE_INVALID", 400) from exc
    if _b64(raw) != text:
        raise ExportError("ARCHIVE_INVALID", 400)
    return raw


def _bech32_polymod(values: list[int]) -> int:
    generator = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    chk = 1
    for value in values:
        top = chk >> 25
        chk = ((chk & 0x1FFFFFF) << 5) ^ value
        for index in range(5):
            if (top >> index) & 1:
                chk ^= generator[index]
    return chk


def _bech32_hrp_expand(hrp: str) -> list[int]:
    return [ord(char) >> 5 for char in hrp] + [0] + [ord(char) & 31 for char in hrp]


def _convertbits(data: list[int], frombits: int, tobits: int, pad: bool) -> list[int] | None:
    acc = 0
    bits = 0
    ret: list[int] = []
    maxv = (1 << tobits) - 1
    max_acc = (1 << (frombits + tobits - 1)) - 1
    for value in data:
        if value < 0 or (value >> frombits):
            return None
        acc = ((acc << frombits) | value) & max_acc
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            ret.append((acc >> bits) & maxv)
    if pad:
        if bits:
            ret.append((acc << (tobits - bits)) & maxv)
    elif bits >= frombits or ((acc << (tobits - bits)) & maxv):
        return None
    return ret


def _bech32_encode(hrp: str, raw: bytes, *, upper: bool = False) -> str:
    hrp_l = hrp.lower()
    data = _convertbits(list(raw), 8, 5, True)
    if data is None:
        raise ExportError("EXPORT_RECIPIENT_UNAVAILABLE", 503)
    polymod = _bech32_polymod(_bech32_hrp_expand(hrp_l) + data + [0, 0, 0, 0, 0, 0]) ^ 1
    checksum = [(polymod >> 5 * (5 - index)) & 31 for index in range(6)]
    encoded = hrp_l + "1" + "".join(_BECH32_CHARSET[item] for item in data + checksum)
    return encoded.upper() if upper else encoded


def _bech32_decode(text: str) -> tuple[str, bytes]:
    if text.lower() != text and text.upper() != text:
        raise ExportError("ARCHIVE_INVALID", 400)
    lowered = text.lower()
    hrp, separator, data_part = lowered.rpartition("1")
    if not separator or not hrp or len(data_part) < 6:
        raise ExportError("ARCHIVE_INVALID", 400)
    try:
        data = [_BECH32_CHARSET.index(char) for char in data_part]
    except ValueError as exc:
        raise ExportError("ARCHIVE_INVALID", 400) from exc
    if _bech32_polymod(_bech32_hrp_expand(hrp) + data) != 1:
        raise ExportError("ARCHIVE_INVALID", 400)
    converted = _convertbits(data[:-6], 5, 8, False)
    if converted is None:
        raise ExportError("ARCHIVE_INVALID", 400)
    return hrp, bytes(converted)


def _public_from_secret(secret: bytes) -> bytes:
    key = X25519PrivateKey.from_private_bytes(secret)
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def recipient_from_identity(identity: str) -> str:
    hrp, secret = _bech32_decode(identity)
    if hrp != "age-secret-key-" or len(secret) != 32:
        raise ExportError("EXPORT_RECIPIENT_UNAVAILABLE", 503)
    return _bech32_encode("age", _public_from_secret(secret))


def generate_identity() -> tuple[str, str]:
    secret = os.urandom(32)
    identity = _bech32_encode("age-secret-key-", secret, upper=True)
    return _bech32_encode("age", _public_from_secret(secret)), identity


def _hkdf(ikm: bytes, info: bytes, salt: bytes | None) -> bytes:
    if not salt:
        salt = b"\x00" * 32
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=info).derive(ikm)


def _recipient_bytes(recipient: str) -> bytes:
    hrp, raw = _bech32_decode(recipient)
    if hrp != "age" or len(raw) != 32:
        raise ExportError("EXPORT_RECIPIENT_UNAVAILABLE", 503)
    return raw


def _identity_bytes(identity: str) -> bytes:
    hrp, raw = _bech32_decode(identity)
    if hrp != "age-secret-key-" or len(raw) != 32:
        raise ExportError("EXPORT_RECIPIENT_UNAVAILABLE", 503)
    return raw


def age_encrypt(plaintext: bytes, recipient: str) -> bytes:
    recipient_pub = _recipient_bytes(recipient)
    file_key = os.urandom(16)
    ephemeral = os.urandom(32)
    ephemeral_pub = _public_from_secret(ephemeral)
    shared = X25519PrivateKey.from_private_bytes(ephemeral).exchange(X25519PublicKey.from_public_bytes(recipient_pub))
    if shared == b"\x00" * 32:
        raise ExportError("ARCHIVE_INVALID", 400)
    wrap_key = _hkdf(shared, _AGE_INFO, ephemeral_pub + recipient_pub)
    wrapped = ChaCha20Poly1305(wrap_key).encrypt(b"\x00" * 12, file_key, None)
    body = _b64(wrapped)
    header = (
        "age-encryption.org/v1\n"
        f"-> X25519 {_b64(ephemeral_pub)}\n"
        + "\n".join(body[index : index + 64] for index in range(0, len(body), 64))
        + "\n---"
    ).encode("ascii")
    mac_key = _hkdf(file_key, b"header", None)
    mac = hmac.new(mac_key, header, hashlib.sha256).digest()
    header = header + b" " + _b64(mac).encode("ascii") + b"\n"
    return header + _stream_encrypt(file_key, plaintext)


def age_decrypt(blob: bytes, identity: str) -> bytes:
    marker = b"\n--- "
    index = blob.find(marker)
    if index < 0 or not blob.startswith(b"age-encryption.org/v1\n"):
        raise ExportError("ARCHIVE_INVALID", 400)
    mac_input = blob[: index + 4]
    mac_end = blob.find(b"\n", index + 5)
    if mac_end < 0:
        raise ExportError("ARCHIVE_INVALID", 400)
    try:
        mac = _b64d(blob[index + 5 : mac_end].decode("ascii"))
    except ExportError:
        raise
    payload = blob[mac_end + 1 :]
    file_key = _unwrap_file_key(mac_input, _identity_bytes(identity))
    mac_key = _hkdf(file_key, b"header", None)
    expect = hmac.new(mac_key, mac_input, hashlib.sha256).digest()
    if not hmac.compare_digest(expect, mac):
        raise ExportError("ARCHIVE_INVALID", 400)
    return _stream_decrypt(file_key, payload)


def _unwrap_file_key(header: bytes, identity: bytes) -> bytes:
    text = header.decode("ascii")
    lines = text.split("\n")
    if not lines or lines[0] != "age-encryption.org/v1":
        raise ExportError("ARCHIVE_INVALID", 400)
    recipient_pub = _public_from_secret(identity)
    cursor = 1
    found: bytes | None = None
    while cursor < len(lines):
        line = lines[cursor]
        if line == "---":
            break
        if not line.startswith("-> "):
            raise ExportError("ARCHIVE_INVALID", 400)
        args = line.split(" ")[1:]
        cursor += 1
        chunks: list[str] = []
        while cursor < len(lines) and not lines[cursor].startswith("->") and lines[cursor] != "---":
            chunks.append(lines[cursor])
            short = len(lines[cursor]) < 64
            cursor += 1
            if short:
                break
        if args[:1] != ["X25519"] or len(args) != 2:
            continue
        share = _b64d(args[1])
        body = _b64d("".join(chunks))
        if len(share) != 32 or len(body) != 32:
            raise ExportError("ARCHIVE_INVALID", 400)
        shared = X25519PrivateKey.from_private_bytes(identity).exchange(X25519PublicKey.from_public_bytes(share))
        if shared == b"\x00" * 32:
            raise ExportError("ARCHIVE_INVALID", 400)
        wrap_key = _hkdf(shared, _AGE_INFO, share + recipient_pub)
        try:
            file_key = ChaCha20Poly1305(wrap_key).decrypt(b"\x00" * 12, body, None)
        except Exception:
            continue
        if len(file_key) != 16:
            raise ExportError("ARCHIVE_INVALID", 400)
        found = file_key
        break
    if found is None:
        raise ExportError("ARCHIVE_INVALID", 400)
    return found


def _stream_nonce(counter: int, last: bool) -> bytes:
    return counter.to_bytes(11, "big") + (b"\x01" if last else b"\x00")


def _stream_encrypt(file_key: bytes, plaintext: bytes) -> bytes:
    nonce = os.urandom(16)
    key = _hkdf(file_key, b"payload", nonce)
    aead = ChaCha20Poly1305(key)
    parts = [nonce]
    offset = 0
    counter = 0
    while True:
        last = offset + _CHUNK >= len(plaintext)
        chunk = plaintext[offset : offset + _CHUNK]
        parts.append(aead.encrypt(_stream_nonce(counter, last), chunk, None))
        offset += len(chunk)
        counter += 1
        if last:
            break
    return b"".join(parts)


def _stream_decrypt(file_key: bytes, payload: bytes) -> bytes:
    if len(payload) < 16:
        raise ExportError("ARCHIVE_INVALID", 400)
    nonce = payload[:16]
    body = payload[16:]
    key = _hkdf(file_key, b"payload", nonce)
    aead = ChaCha20Poly1305(key)
    out = bytearray()
    offset = 0
    counter = 0
    while True:
        remaining = len(body) - offset
        if remaining <= 0:
            raise ExportError("ARCHIVE_INVALID", 400)
        last = remaining <= _CHUNK + 16
        size = remaining if last else _CHUNK + 16
        try:
            plain = aead.decrypt(_stream_nonce(counter, last), body[offset : offset + size], None)
        except Exception as exc:
            raise ExportError("ARCHIVE_INVALID", 400) from exc
        out += plain
        offset += size
        counter += 1
        if last:
            break
    return bytes(out)


def zstd_compress(data: bytes) -> bytes:
    if len(data) >= 2**32:
        raise ExportError("ARCHIVE_TOO_LARGE", 400)
    out = bytearray(struct.pack("<I", 0xFD2FB528))
    out.append(0xA0)
    out += struct.pack("<I", len(data))
    if not data:
        out += struct.pack("<I", 1)[:3]
        return bytes(out)
    offset = 0
    while offset < len(data):
        chunk = data[offset : offset + _ZSTD_BLOCK]
        offset += len(chunk)
        last = offset >= len(data)
        header = (len(chunk) << 3) | (1 if last else 0)
        out += struct.pack("<I", header)[:3]
        out += chunk
    return bytes(out)


def zstd_decompress(frame: bytes) -> bytes:
    if len(frame) < 6 or frame[:4] != struct.pack("<I", 0xFD2FB528):
        raise ExportError("ARCHIVE_INVALID", 400)
    descriptor = frame[4]
    if descriptor & 0x08:
        raise ExportError("ARCHIVE_INVALID", 400)
    fcs_flag = (descriptor >> 6) & 0x03
    single = bool(descriptor & 0x20)
    checksum = bool(descriptor & 0x04)
    dictionary = descriptor & 0x03
    pos = 5
    if not single:
        pos += 1
    if dictionary:
        return _zstd_cli(frame)
    fcs_size = {0: 1 if single else 0, 1: 2, 2: 4, 3: 8}[fcs_flag]
    content_size = None
    if fcs_size:
        if pos + fcs_size > len(frame):
            raise ExportError("ARCHIVE_INVALID", 400)
        content_size = int.from_bytes(frame[pos : pos + fcs_size], "little")
        pos += fcs_size
        if fcs_flag == 1:
            content_size += 256
    out = bytearray()
    while True:
        if pos + 3 > len(frame):
            raise ExportError("ARCHIVE_INVALID", 400)
        header = int.from_bytes(frame[pos : pos + 3], "little")
        pos += 3
        last = bool(header & 1)
        block_type = (header >> 1) & 0x03
        size = header >> 3
        if pos + size > len(frame):
            raise ExportError("ARCHIVE_INVALID", 400)
        block = frame[pos : pos + size]
        pos += size
        if block_type != 0:
            return _zstd_cli(frame)
        out += block
        if last:
            break
    if checksum:
        pos += 4
    if content_size is not None and len(out) != content_size:
        raise ExportError("ARCHIVE_INVALID", 400)
    return bytes(out)


def _zstd_cli(frame: bytes) -> bytes:
    binary = shutil.which("zstd")
    if not binary:
        raise ExportError("ARCHIVE_INVALID", 400)
    completed = subprocess.run([binary, "-d", "-c"], input=frame, capture_output=True, check=False)
    if completed.returncode != 0:
        raise ExportError("ARCHIVE_INVALID", 400)
    return completed.stdout


def _tar(members: list[tuple[str, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name, payload in members:
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            info.mtime = 0
            info.uid = 0
            info.gid = 0
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


def _untar(blob: bytes) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    try:
        archive = tarfile.open(fileobj=io.BytesIO(blob), mode="r:")
    except tarfile.TarError as exc:
        raise ExportError("ARCHIVE_INVALID", 400) from exc
    for member in archive.getmembers():
        name = member.name
        parts = Path(name).parts
        if member.issym() or member.islnk() or name.startswith("/") or ".." in parts or not member.isfile():
            raise ExportError("ARCHIVE_INVALID", 400)
        extracted = archive.extractfile(member)
        if extracted is None:
            raise ExportError("ARCHIVE_INVALID", 400)
        files[name] = extracted.read()
    return files


def _harvest(value: Any, found: list[bytes]) -> None:
    if isinstance(value, str):
        if len(value) >= 8:
            found.append(value.encode("utf-8"))
        return
    if isinstance(value, dict):
        for item in value.values():
            _harvest(item, found)
        return
    if isinstance(value, list):
        for item in value:
            _harvest(item, found)


def _harvest_forbidden(value: Any, found: list[bytes]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in _SECRET_KEYS or str(key).lower() == "credential_ref":
                _harvest(item, found)
            else:
                _harvest_forbidden(item, found)
    elif isinstance(value, list):
        for item in value:
            _harvest_forbidden(item, found)


def _file_ns(ns: str) -> str:
    safe = ns.replace(":", "-")
    if not _NS_FILE_RE.fullmatch(safe):
        raise ExportError("NS_INVALID", 400)
    return safe


def _public_memory(record: dict[str, Any], secrets: list[bytes]) -> dict[str, Any]:
    _harvest_forbidden(record, secrets)
    kept = {
        "id": record.get("id"),
        "ns": record.get("ns"),
        "lineage_id": record.get("lineage_id"),
        "version": record.get("version"),
        "supersedes": record.get("supersedes"),
    }
    for key in (
        "kind",
        "authority",
        "status",
        "statement",
        "structured",
        "scope",
        "privacy_class",
        "sensitivity",
        "confidence",
        "evidence_count",
        "superseded_by",
        "supersession_reason",
        "subject_refs",
    ):
        if key in record:
            kept[key] = record[key]
    if isinstance(kept.get("structured"), dict):
        kept["structured"] = _without_secrets(kept["structured"])
    return kept


def _without_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _without_secrets(item) for key, item in value.items() if str(key).lower() not in _SECRET_KEYS and str(key).lower() != "credential_ref"}
    if isinstance(value, list):
        return [_without_secrets(item) for item in value]
    return value


def _persona_line(record: dict[str, Any], secrets: list[bytes]) -> dict[str, Any]:
    _harvest_forbidden(record, secrets)
    line: dict[str, Any] = {}
    for key in ("id", "principal", "lineage_id"):
        if isinstance(record.get(key), str):
            line[key] = record[key]
    if record.get("relation") in _RELATIONS:
        line["relation"] = record["relation"]
    if isinstance(record.get("version"), int):
        line["version"] = record["version"]
    register = record.get("register")
    if isinstance(register, dict):
        cleaned = {
            key: value
            for key, value in register.items()
            if isinstance(value, (int, float)) and not isinstance(value, bool) and re.fullmatch(r"[a-z0-9_]{1,32}", str(key))
        }
        if cleaned:
            line["register"] = cleaned
    voice = record.get("voice")
    if isinstance(voice, dict):
        _harvest_forbidden(voice, secrets)
        meta: dict[str, Any] = {}
        if isinstance(voice.get("opted_in"), bool):
            meta["opted_in"] = voice["opted_in"]
        if isinstance(voice.get("sample_count"), int):
            meta["sample_count"] = voice["sample_count"]
        profile = voice.get("profile_id")
        if isinstance(profile, str) and re.fullmatch(r"[A-Za-z0-9_.:/-]{1,128}", profile):
            meta["profile_id"] = profile
        if meta:
            line["voice"] = meta
    return line


def _graph_line(record: dict[str, Any], secrets: list[bytes]) -> dict[str, Any]:
    _harvest_forbidden(record, secrets)
    line: dict[str, Any] = {}
    for key in ("id", "ns", "lineage_id", "from_principal", "to_principal", "status", "supersedes", "superseded_by"):
        if key in record:
            line[key] = record[key]
    if isinstance(record.get("version"), int):
        line["version"] = record["version"]
    if record.get("relation") in _RELATIONS:
        line["relation"] = record["relation"]
    if isinstance(record.get("strength"), (int, float)) and not isinstance(record.get("strength"), bool):
        line["strength"] = record["strength"]
    return line


def _connector_line(record: dict[str, Any], secrets: list[bytes]) -> dict[str, Any]:
    _harvest_forbidden(record, secrets)
    auth = record.get("auth") if isinstance(record.get("auth"), dict) else {}
    _harvest_forbidden(auth, secrets)
    if isinstance(auth.get("credential_ref"), str):
        _harvest(auth["credential_ref"], secrets)
    line: dict[str, Any] = {
        "id": record.get("id"),
        "template": record.get("template"),
        "tier": record.get("tier"),
        "default_class": record.get("default_class") or "personal",
        "needs_reauth": True,
        "status": "disabled",
        "auth": {"credential_ref": None, "needs_reauth": True},
    }
    if auth.get("kind") in _AUTH_KINDS:
        line["auth"]["kind"] = auth["kind"]
    version = record.get("template_version")
    if isinstance(version, str) and _VERSION_RE.fullmatch(version):
        line["template_version"] = version
    hosts = [host for host in record.get("egress_hosts") or [] if isinstance(host, str) and _HOST_RE.fullmatch(host)]
    if hosts:
        line["egress_hosts"] = hosts
    schedule = record.get("schedule") if isinstance(record.get("schedule"), dict) else {}
    poll = schedule.get("poll")
    if isinstance(poll, str) and _POLL_RE.fullmatch(poll):
        line["schedule"] = {"poll": poll}
    if record.get("created_via") in {"conversation", "pr"}:
        line["created_via"] = record["created_via"]
    created = record.get("created_at")
    if isinstance(created, str):
        line["created_at"] = created
    confirmed = record.get("confirmed_by")
    if isinstance(confirmed, str) and _CONFIRMED_RE.fullmatch(confirmed):
        line["confirmed_by"] = confirmed
    onboarding = record.get("onboarding_id")
    if isinstance(onboarding, str) and _ONBOARD_RE.fullmatch(onboarding):
        line["onboarding_id"] = onboarding
    learned = record.get("learned") if isinstance(record.get("learned"), dict) else {}
    _harvest_forbidden(learned, secrets)
    if isinstance(learned.get("field_map"), (dict, list, str)):
        _harvest(learned.get("field_map"), secrets)
    cleaned_learned: dict[str, Any] = {}
    selectors = learned.get("selectors_hash")
    field_ref = learned.get("field_map_ref")
    if isinstance(selectors, str) and _HASH_RE.fullmatch(selectors):
        cleaned_learned["selectors_hash"] = selectors
    if isinstance(field_ref, str) and _REF_RE.fullmatch(field_ref):
        cleaned_learned["field_map_ref"] = field_ref
    if cleaned_learned:
        line["learned"] = cleaned_learned
    if line["id"] is None or not isinstance(line["id"], str) or not _ID_RE.fullmatch(line["id"]):
        raise ExportError("INPUT_INVALID", 400)
    if not isinstance(line["template"], str) or not _TEMPLATE_RE.fullmatch(line["template"]):
        raise ExportError("INPUT_INVALID", 400)
    if line["tier"] not in _TIERS or line["default_class"] not in _CLASSES:
        raise ExportError("INPUT_INVALID", 400)
    _validate_connector(line)
    return line


def _count_lines(payload: bytes) -> int:
    if not payload:
        return 0
    return payload.count(b"\n")


def assemble(bundle: Bundle, *, created_at: str, lar_version: str) -> tuple[dict[str, Any], dict[str, bytes], list[bytes]]:
    secrets: list[bytes] = []
    _harvest(bundle.activity_payloads, secrets)
    _harvest(bundle.captures, secrets)
    erased = {str(item) for item in bundle.erasures}
    memory_rows: list[dict[str, Any]] = []
    for record in bundle.memory:
        if str(record.get("id")) in erased:
            if isinstance(record.get("statement"), str):
                _harvest(record["statement"], secrets)
            _harvest_forbidden(record, secrets)
            continue
        memory_rows.append(_public_memory(record, secrets))
    memory_rows.sort(key=lambda row: (str(row.get("lineage_id")), int(row.get("version") or 0), str(row.get("id"))))
    persona_rows = [_persona_line(record, secrets) for record in bundle.persona]
    persona_rows.sort(key=lambda row: str(row.get("id")))
    graph_rows = [_graph_line(record, secrets) for record in bundle.graph]
    graph_rows.sort(key=lambda row: (str(row.get("lineage_id")), int(row.get("version") or 0), str(row.get("id"))))
    connector_rows = [_connector_line(record, secrets) for record in bundle.connectors]
    connector_rows.sort(key=lambda row: row["id"])
    erasure_rows = [{"id": item} for item in sorted(erased)]
    files: dict[str, bytes] = {
        "memory/records.jsonl": _jsonl(memory_rows),
        "persona/deltas.jsonl": _jsonl(persona_rows),
        "graph/edges.jsonl": _jsonl(graph_rows),
        "connectors/manifests.jsonl": _jsonl(connector_rows),
        f"values/{bundle.ns}.md": bundle.values_md.encode("utf-8"),
        "erasures.jsonl": _jsonl(erasure_rows),
    }
    if bundle.qdrant_snapshot is not None:
        files["memory/qdrant_snapshot.bin"] = bundle.qdrant_snapshot
    if bundle.road_not_taken is not None:
        files["road_not_taken.jsonl"] = _jsonl(bundle.road_not_taken)
    if bundle.witness_index is not None:
        files["witness_index.jsonl"] = _jsonl(bundle.witness_index)
    sections: dict[str, Any] = {
        "memory": {"records": _count_lines(files["memory/records.jsonl"]), "sha256": _sha256(files["memory/records.jsonl"])},
        "persona": {"count": _count_lines(files["persona/deltas.jsonl"]), "sha256": _sha256(files["persona/deltas.jsonl"])},
        "graph": {"count": _count_lines(files["graph/edges.jsonl"]), "sha256": _sha256(files["graph/edges.jsonl"])},
        "connectors": {"count": _count_lines(files["connectors/manifests.jsonl"]), "sha256": _sha256(files["connectors/manifests.jsonl"])},
        "values": {"count": 1 if bundle.values_md else 0, "sha256": _sha256(files[f"values/{bundle.ns}.md"])},
        "erasures": {"count": _count_lines(files["erasures.jsonl"]), "sha256": _sha256(files["erasures.jsonl"])},
    }
    if "memory/qdrant_snapshot.bin" in files:
        sections["qdrant"] = {"count": 1, "sha256": _sha256(files["memory/qdrant_snapshot.bin"])}
    manifest = {
        "format": FORMAT,
        "ns": bundle.ns,
        "created_at": created_at,
        "lar_version": lar_version,
        "schema_versions": dict(SCHEMA_VERSIONS),
        "sections": sections,
        "excluded": list(EXCLUDED),
    }
    return manifest, files, secrets


def _members(manifest: dict[str, Any], files: dict[str, bytes]) -> list[tuple[str, bytes]]:
    ordered = ["manifest.json"]
    ordered.extend(
        name
        for name in (
            "memory/records.jsonl",
            "memory/qdrant_snapshot.bin",
            "persona/deltas.jsonl",
            "graph/edges.jsonl",
            "connectors/manifests.jsonl",
            f"values/{manifest['ns']}.md",
            "erasures.jsonl",
            "road_not_taken.jsonl",
            "witness_index.jsonl",
        )
        if name in files or name == "manifest.json"
    )
    payload = {"manifest.json": _json_bytes(manifest) + b"\n", **files}
    missing = [name for name in ordered if name not in payload]
    if missing:
        raise ExportError("ARCHIVE_INVALID", 400)
    return [(name, payload[name]) for name in ordered]


def _reject_secrets(blob: bytes, secrets: list[bytes]) -> None:
    for secret in secrets:
        if secret and secret in blob:
            raise ExportError("SECRET_LEAK", 500)


def _sign_payload(ns: str, payload: bytes, signer: Callable[..., Any]) -> dict[str, str]:
    try:
        result = signer(ns, payload)
    except Exception as exc:
        raise ExportError("WITNESS_UNAVAILABLE", 503) from exc
    if not isinstance(result, dict) or "sig" not in result or "key_id" not in result:
        raise ExportError("WITNESS_UNAVAILABLE", 503)
    sig = result["sig"]
    key_id = result["key_id"]
    if isinstance(sig, bytes):
        sig = _b64(sig)
    if not isinstance(sig, str) or not isinstance(key_id, str):
        raise ExportError("WITNESS_UNAVAILABLE", 503)
    if "\n" in sig or "\n" in key_id or not sig or not key_id:
        raise ExportError("WITNESS_UNAVAILABLE", 503)
    return {"sig": sig, "key_id": key_id}


def _frame(payload: bytes, signed: dict[str, str]) -> bytes:
    return (
        b"lar-witness/1\n"
        + signed["key_id"].encode("utf-8")
        + b"\n"
        + signed["sig"].encode("utf-8")
        + b"\n\n"
        + payload
    )


def _unframe(data: bytes) -> tuple[bytes, str, str]:
    prefix = b"lar-witness/1\n"
    if not data.startswith(prefix):
        raise ExportError("ARCHIVE_INVALID", 400)
    try:
        key_id, sig, rest = data[len(prefix) :].split(b"\n", 2)
    except ValueError as exc:
        raise ExportError("ARCHIVE_INVALID", 400) from exc
    if not rest.startswith(b"\n"):
        raise ExportError("ARCHIVE_INVALID", 400)
    return rest[1:], key_id.decode("utf-8"), sig.decode("utf-8")


def seal(
    ns: str,
    manifest: dict[str, Any],
    files: dict[str, bytes],
    *,
    signer: Callable[..., Any],
    recipient: str,
    secrets: list[bytes] | None = None,
) -> bytes:
    plaintext = _tar(_members(manifest, files))
    _reject_secrets(plaintext, secrets or [])
    compressed = zstd_compress(plaintext)
    signed = _sign_payload(ns, compressed, signer)
    framed = _frame(compressed, signed)
    encrypted = age_encrypt(framed, recipient)
    _reject_secrets(encrypted, secrets or [])
    return encrypted


def _default_signer() -> Callable[..., Any]:
    from stages import get

    return get("witness_sign")


def _default_verifier(signer: Callable[..., Any]) -> Callable[..., Any] | None:
    verify = getattr(signer, "verify", None)
    if callable(verify):
        return verify
    module = __import__(signer.__module__, fromlist=["witness_verify"]) if getattr(signer, "__module__", None) else None
    candidate = getattr(module, "witness_verify", None) if module is not None else None
    return candidate if callable(candidate) else None


def _verify_payload(ns: str, payload: bytes, sig: str, key_id: str, verifier: Callable[..., Any] | None) -> None:
    if verifier is None:
        raise ExportError("WITNESS_UNAVAILABLE", 503)
    try:
        ok = verifier(ns, payload, sig, key_id)
    except Exception as exc:
        raise ExportError("WITNESS_UNAVAILABLE", 503) from exc
    if ok is not True:
        raise ExportError("SIGNATURE_INVALID", 400)


def read_archive(
    blob: bytes,
    *,
    identity: str,
    verifier: Callable[..., Any] | None,
) -> tuple[dict[str, Any], dict[str, bytes]]:
    framed = age_decrypt(blob, identity)
    compressed, key_id, sig = _unframe(framed)
    files = _untar(zstd_decompress(compressed))
    if "manifest.json" not in files:
        raise ExportError("ARCHIVE_INVALID", 400)
    try:
        manifest = json.loads(files.pop("manifest.json").decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExportError("ARCHIVE_INVALID", 400) from exc
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise ExportError("ARCHIVE_INVALID", 400)
    _verify_payload(str(manifest.get("ns") or ""), compressed, sig, key_id, verifier)
    _check_hashes(manifest, files)
    allowed = {
        "memory/records.jsonl",
        "memory/qdrant_snapshot.bin",
        "persona/deltas.jsonl",
        "graph/edges.jsonl",
        "connectors/manifests.jsonl",
        f"values/{manifest.get('ns')}.md",
        "erasures.jsonl",
        "road_not_taken.jsonl",
        "witness_index.jsonl",
    }
    if set(files) - allowed or "memory/records.jsonl" not in files or "connectors/manifests.jsonl" not in files:
        raise ExportError("ARCHIVE_INVALID", 400)
    return manifest, files


def _check_hashes(manifest: dict[str, Any], files: dict[str, bytes]) -> None:
    sections = manifest.get("sections")
    if not isinstance(sections, dict):
        raise ExportError("HASH_MISMATCH", 400)
    mapping = {
        "memory": "memory/records.jsonl",
        "persona": "persona/deltas.jsonl",
        "graph": "graph/edges.jsonl",
        "connectors": "connectors/manifests.jsonl",
        "values": f"values/{manifest.get('ns')}.md",
        "erasures": "erasures.jsonl",
        "qdrant": "memory/qdrant_snapshot.bin",
    }
    for name, path in mapping.items():
        section = sections.get(name)
        if path not in files:
            if section is not None:
                raise ExportError("HASH_MISMATCH", 400)
            continue
        if not isinstance(section, dict) or section.get("sha256") != _sha256(files[path]):
            raise ExportError("HASH_MISMATCH", 400)


def _lines(payload: bytes) -> list[Any]:
    rows = []
    for line in payload.splitlines():
        if not line.strip():
            continue
        rows.append(json.loads(line.decode("utf-8")))
    return rows


def restore_bundle(manifest: dict[str, Any], files: dict[str, bytes], destination_ns: str) -> Bundle:
    erased = {str(row.get("id")) for row in _lines(files.get("erasures.jsonl", b"")) if isinstance(row, dict)}
    memory = []
    for row in _lines(files["memory/records.jsonl"]):
        if not isinstance(row, dict) or str(row.get("id")) in erased:
            continue
        row = dict(row)
        row["ns"] = destination_ns
        memory.append(row)
    persona = []
    for row in _lines(files.get("persona/deltas.jsonl", b"")):
        if isinstance(row, dict):
            row = dict(row)
            row["ns"] = destination_ns
            persona.append(row)
    graph = []
    for row in _lines(files.get("graph/edges.jsonl", b"")):
        if isinstance(row, dict):
            row = dict(row)
            row["ns"] = destination_ns
            graph.append(row)
    connectors = []
    for row in _lines(files["connectors/manifests.jsonl"]):
        if not isinstance(row, dict):
            raise ExportError("ARCHIVE_INVALID", 400)
        _validate_connector(row)
        auth = dict(row.get("auth") or {})
        if auth.get("credential_ref") is not None:
            raise ExportError("SECRET_IN_ARCHIVE", 400)
        auth["credential_ref"] = None
        auth["needs_reauth"] = True
        restored = dict(row)
        restored["ns"] = destination_ns
        restored["auth"] = auth
        restored["status"] = "disabled"
        restored["needs_reauth"] = True
        restored["sync_started"] = False
        connectors.append(restored)
    values_name = f"values/{manifest.get('ns')}.md"
    values_md = files.get(values_name, b"").decode("utf-8")
    bundle = Bundle(
        ns=destination_ns,
        memory=memory,
        persona=persona,
        graph=graph,
        connectors=connectors,
        values_md=values_md,
        erasures=sorted(erased),
    )
    if "road_not_taken.jsonl" in files:
        bundle.road_not_taken = [row for row in _lines(files["road_not_taken.jsonl"]) if isinstance(row, dict)]
    if "witness_index.jsonl" in files:
        bundle.witness_index = [row for row in _lines(files["witness_index.jsonl"]) if isinstance(row, dict)]
    if "memory/qdrant_snapshot.bin" in files:
        bundle.qdrant_snapshot = files["memory/qdrant_snapshot.bin"]
    return bundle


def _occupied(bundle: Bundle) -> bool:
    return bool(bundle.memory or bundle.persona or bundle.graph or bundle.connectors or bundle.values_md)


class MemoryCatalog:
    def __init__(self) -> None:
        self.rows: dict[str, Bundle] = {}
        self.secrets: list[Any] = []
        self.syncs: list[Any] = []

    def load(self, ns: str) -> Bundle:
        found = self.rows.get(ns)
        if found is None:
            return Bundle(ns=ns)
        return copy.deepcopy(found)

    def empty(self, ns: str) -> bool:
        found = self.rows.get(ns)
        return found is None or not _occupied(found)

    def save(self, bundle: Bundle) -> None:
        if not self.empty(bundle.ns):
            raise ExportError("NAMESPACE_NONEMPTY", 409)
        existing = self.rows.get(bundle.ns)
        stored = copy.deepcopy(bundle)
        if existing is not None:
            stored.cards = list(existing.cards) + list(bundle.cards)
        self.rows[bundle.ns] = stored

    def add_card(self, ns: str, card: dict[str, Any]) -> None:
        bundle = self.rows.setdefault(ns, Bundle(ns=ns))
        bundle.cards.append(card)


class PostgresCatalog:
    """Rows in lar.export_rows. Secrets are never inserted."""

    def __init__(self, conn: Any) -> None:
        self.conn = conn
        self.secrets: list[Any] = []
        self.syncs: list[Any] = []

    def _role(self, ns: str) -> None:
        self.conn.execute("SET LOCAL ROLE lar_app")
        self.conn.execute("SELECT set_config('lar.ns', %s, true)", (ns,))

    def empty(self, ns: str) -> bool:
        with self.conn.transaction():
            self._role(ns)
            row = self.conn.execute(
                """
                SELECT count(*) FROM lar.export_rows
                WHERE kind = ANY(%s)
                """,
                (list(_OCCUPIED),),
            ).fetchone()
        return int(row[0]) == 0

    def load(self, ns: str) -> Bundle:
        with self.conn.transaction():
            self._role(ns)
            found = self.conn.execute(
                """
                SELECT kind, row_id, body
                FROM lar.export_rows
                ORDER BY kind, row_id
                """
            ).fetchall()
        bundle = Bundle(ns=ns)
        road: list[dict[str, Any]] = []
        witness: list[dict[str, Any]] = []
        for kind, _row_id, body in found:
            if isinstance(body, str):
                body = json.loads(body)
            if kind == "memory":
                bundle.memory.append(body)
            elif kind == "persona":
                bundle.persona.append(body)
            elif kind == "graph":
                bundle.graph.append(body)
            elif kind == "connector":
                bundle.connectors.append(body)
            elif kind == "erasure":
                bundle.erasures.append(str(body.get("id")))
            elif kind == "values":
                bundle.values_md = str(body.get("markdown") or "")
            elif kind == "card":
                bundle.cards.append(body)
            elif kind == "road":
                road.append(body)
            elif kind == "witness":
                witness.append(body)
        if road:
            bundle.road_not_taken = road
        if witness:
            bundle.witness_index = witness
        return bundle

    def save(self, bundle: Bundle) -> None:
        with self.conn.transaction():
            self._role(bundle.ns)
            row = self.conn.execute(
                "SELECT count(*) FROM lar.export_rows WHERE kind = ANY(%s)",
                (list(_OCCUPIED),),
            ).fetchone()
            if int(row[0]) != 0:
                raise ExportError("NAMESPACE_NONEMPTY", 409)
            erased = {str(item) for item in bundle.erasures}
            memory = [item for item in bundle.memory if str(item.get("id")) not in erased]
            self._insert(bundle.ns, "memory", memory, lambda item, index: str(item.get("id") or index))
            self._insert(bundle.ns, "persona", bundle.persona, lambda item, index: str(item.get("id") or index))
            self._insert(bundle.ns, "graph", bundle.graph, lambda item, index: str(item.get("id") or index))
            for connector in bundle.connectors:
                body = _connector_line(connector, [])
                body["ns"] = bundle.ns
                body["sync_started"] = False
                self._put(bundle.ns, "connector", str(body["id"]), body)
            for erased in bundle.erasures:
                self._put(bundle.ns, "erasure", str(erased), {"id": str(erased)})
            if bundle.values_md:
                self._put(bundle.ns, "values", "values", {"markdown": bundle.values_md})
            for card in bundle.cards:
                self._put(bundle.ns, "card", str(card["card_id"]), card)
            for index, item in enumerate(bundle.road_not_taken or []):
                self._put(bundle.ns, "road", str(item.get("id") or index), item)
            for index, item in enumerate(bundle.witness_index or []):
                self._put(bundle.ns, "witness", str(item.get("id") or index), item)

    def add_card(self, ns: str, card: dict[str, Any]) -> None:
        with self.conn.transaction():
            self._role(ns)
            self._put(ns, "card", str(card["card_id"]), card)

    def _insert(self, ns: str, kind: str, rows: list[dict[str, Any]], ident: Callable[[dict[str, Any], int], str]) -> None:
        for index, item in enumerate(rows):
            self._put(ns, kind, ident(item, index), item)

    def _put(self, ns: str, kind: str, row_id: str, body: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO lar.export_rows (ns, kind, row_id, body)
            VALUES (%s, %s, %s, %s::jsonb)
            """,
            (ns, kind, row_id, json.dumps(body, sort_keys=True, default=str)),
        )


def _card(ns: str, moment: datetime, title_code: str, connector_ids: list[str]) -> dict[str, Any]:
    card: dict[str, Any] = {
        "card_id": str(ULID()),
        "ns": ns,
        "kind": "notice",
        "state": "needs_you",
        "motion": "attention_once",
        "title_code": title_code,
        "updated_seq": 1,
        "updated_at": _stamp(moment),
        "actions": [{"id": "reauth", "kind": "confirm", "label_code": title_code}],
    }
    if connector_ids:
        card["sources"] = [{"uri_ref": item, "trust": "untrusted"} for item in connector_ids]
    return card


def _card_event(ns: str, card: dict[str, Any]) -> dict[str, Any]:
    return new_envelope(
        type="lar.ui.card.needs_you",
        source="lar://lar_core/export",
        namespace=ns,
        actor={"kind": "system", "principal": "svc:lar_core", "surface": "api"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data={"card_id": card["card_id"], "kind": "notice", "state": "needs_you"},
        subject=card["card_id"],
        idempotency_key=f"{card['card_id']}.needs_you",
    )


def _restored_event(ns: str, principal: str, connector: dict[str, Any]) -> dict[str, Any]:
    data: dict[str, Any] = {"connector_id": connector["id"]}
    onboarding = connector.get("onboarding_id")
    if isinstance(onboarding, str):
        data["onboarding_id"] = onboarding
    return new_envelope(
        type="lar.export.connector.restored",
        source="lar://lar_core/export",
        namespace=ns,
        actor={"kind": "user", "principal": principal, "surface": "api"},
        privacy={"class": "local_only", "sensitivity": "personal", "content_trust": "trusted"},
        data=data,
        subject=connector["id"],
        idempotency_key=f"export.restore.{connector['id']}",
    )


class ExportService:
    def __init__(
        self,
        catalog: Any,
        directory: Path,
        recipient: str,
        identity: str,
        *,
        signer: Callable[..., Any] | None = None,
        verifier: Callable[..., Any] | None = None,
        clock: Any = None,
        version: str | None = None,
        publish: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self.catalog = catalog
        self.directory = Path(directory)
        self.recipient = recipient
        self.identity = identity
        self.signer = signer
        self.verifier = verifier
        self.clock = clock
        self.version = version
        self.publish = publish
        self.events: list[dict[str, Any]] = []

    def _signer(self) -> Callable[..., Any]:
        return self.signer or _default_signer()

    def _verifier(self) -> Callable[..., Any] | None:
        if self.verifier is not None:
            return self.verifier
        return _default_verifier(self._signer())

    def _emit(self, envelope: dict[str, Any]) -> None:
        validate_envelope(envelope)
        self.events.append(envelope)
        if self.publish is not None:
            self.publish(envelope)

    def export(self, ns: str, principal: str = "owner") -> dict[str, Any]:
        del principal
        self.events = []
        moment = _moment(self.clock)
        bundle = self.catalog.load(ns)
        manifest, files, secrets = assemble(bundle, created_at=_stamp(moment), lar_version=_version(self.version))
        try:
            blob = seal(ns, manifest, files, signer=self._signer(), recipient=self.recipient, secrets=secrets)
        except ExportError as exc:
            if exc.code == "WITNESS_UNAVAILABLE":
                card = _card(ns, moment, "export.witness_unavailable", [])
                self.catalog.add_card(ns, card)
                self._emit(_card_event(ns, card))
                exc.card = card
            raise
        self.directory.mkdir(parents=True, exist_ok=True)
        name = f"lar-export-{_file_ns(ns)}-{_file_stamp(moment)}.tar.zst.age"
        target = self.directory / name
        if target.exists():
            raise ExportError("EXPORT_EXISTS", 409)
        target.write_bytes(blob)
        return {"name": name, "bytes": len(blob), "sha256": _sha256(blob), "ns": ns}

    def import_bytes(self, ns: str, blob: bytes, principal: str = "owner") -> dict[str, Any]:
        self.events = []
        manifest, files = read_archive(blob, identity=self.identity, verifier=self._verifier())
        if manifest.get("excluded") != EXCLUDED:
            raise ExportError("ARCHIVE_INVALID", 400)
        bundle = restore_bundle(manifest, files, ns)
        if not self.catalog.empty(ns):
            raise ExportError("NAMESPACE_NONEMPTY", 409)
        moment = _moment(self.clock)
        connector_ids = [item["id"] for item in bundle.connectors]
        card = _card(ns, moment, "export.connectors_need_reauth", connector_ids) if connector_ids else None
        events = [_restored_event(ns, principal, item) for item in bundle.connectors]
        if card is not None:
            events.append(_card_event(ns, card))
        for envelope in events:
            validate_envelope(envelope)
        self.catalog.save(bundle)
        if card is not None:
            self.catalog.add_card(ns, card)
        for envelope in events:
            self._emit(envelope)
        return {
            "ns": ns,
            "memory": len(bundle.memory),
            "connectors": [
                {"id": item["id"], "status": "disabled", "needs_reauth": True, "sync_started": False}
                for item in bundle.connectors
            ],
            "card": card,
            "events": list(self.events),
            "erasures": list(bundle.erasures),
        }
