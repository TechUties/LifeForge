#!/bin/sh
# Idempotent dummy interface for host Qdrant. Human-run via lar-floor-lar0.service.
# Does not start Docker and does not move an existing Qdrant.
set -eu
if ! ip link show lar0 >/dev/null 2>&1; then
    ip link add lar0 type dummy
fi
if ! ip addr show dev lar0 | grep -q '10\.255\.0\.1/32'; then
    ip addr add 10.255.0.1/32 dev lar0
fi
ip link set lar0 up
