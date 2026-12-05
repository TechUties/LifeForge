#!/usr/bin/env bash
# Print a VAPID key pair (RFC 8292) for the owner to copy into .env.
# This script does not write .env. Putting the private key there is a human step.
set -euo pipefail

python3 - <<'PY'
import base64
import sys

def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
except ImportError:
    sys.stderr.write("lar-vapid-keygen: cryptography is not installed\n")
    raise SystemExit(1)

key = ec.generate_private_key(ec.SECP256R1())
private = key.private_numbers().private_value.to_bytes(32, "big")
public = key.public_key().public_bytes(
    serialization.Encoding.X962,
    serialization.PublicFormat.UncompressedPoint,
)
sys.stdout.write("LAR_VAPID_PUBLIC_KEY=" + b64(public) + "\n")
sys.stdout.write("LAR_VAPID_PRIVATE_KEY=" + b64(private) + "\n")
sys.stdout.write("LAR_VAPID_SUBJECT=mailto:owner@example.invalid\n")
PY
