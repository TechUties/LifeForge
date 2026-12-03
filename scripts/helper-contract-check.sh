#!/usr/bin/env bash
# Validate helper_index JSON contracts (requires helper_index running).
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if ! docker info >/dev/null 2>&1; then
  echo "[contract] SKIP: Docker not available"
  exit 0
fi

if ! docker ps --format '{{.Names}}' 2>/dev/null | grep -qx helper_index; then
  echo "[contract] SKIP: helper_index not running"
  exit 0
fi

py_validate() {
  local url="$1"
  local expr="$2"
  docker exec helper_index wget -qO- "$url" | python3 -c "$expr"
}

echo "[contract] GET /status"
py_validate "http://127.0.0.1:9001/status" '
import sys, json
d = json.load(sys.stdin)
assert "vm_ip" in d, "missing vm_ip"
assert "services" in d and isinstance(d["services"], dict), "missing services"
assert "landing" in d["services"], "missing services.landing"
assert "postgres" in d, "missing postgres flag"
'

echo "[contract] GET /announcements"
py_validate "http://127.0.0.1:9001/announcements" '
import sys, json
d = json.load(sys.stdin)
assert "announcements" in d, "missing announcements"
assert "total" in d, "missing total"
'

echo "[contract] POST /control without token -> 401"
code="$(docker exec helper_index curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:9001/control/nginx/stop" || echo 000)"
if [[ "$code" != "401" ]]; then
  echo "[contract] ERROR: expected HTTP 401 without token, got: ${code:-unknown}"
  exit 1
fi

echo "[contract] GET /status/knowledge"
py_validate "http://127.0.0.1:9001/status/knowledge" '
import sys, json
d = json.load(sys.stdin)
assert "ok" in d, "missing ok"
assert "path" in d, "missing path"
assert "documents" in d and isinstance(d["documents"], list), "missing documents"
assert "doc_count" in d, "missing doc_count"
'

echo "[contract] GET /status/today"
py_validate "http://127.0.0.1:9001/status/today" '
import sys, json
d = json.load(sys.stdin)
assert "ok" in d, "missing ok"
assert "due_count" in d, "missing due_count"
assert "topic" in d, "missing topic"
assert "links" in d and isinstance(d["links"], dict), "missing links"
assert isinstance(d.get("items"), list), "missing items"
assert "can_complete" in d, "missing can_complete"
for it in d["items"]:
    assert "id" in it and "title" in it and "due" in it, "item missing fields"
    assert it.get("state") in ("overdue", "today", "upcoming"), "bad item state"
    assert it.get("suggested_action") in ("email", "ask"), "bad suggested_action"
'

echo "[contract] GET /status includes personal-os fields"
py_validate "http://127.0.0.1:9001/status" '
import sys, json
d = json.load(sys.stdin)
assert "vikunja" in d["services"], "missing services.vikunja"
assert "ntfy" in d["services"], "missing services.ntfy"
assert "vikunja" in d and isinstance(d["vikunja"], bool), "missing vikunja bool"
assert "ntfy" in d and isinstance(d["ntfy"], bool), "missing ntfy bool"
assert "personal" in d and isinstance(d["personal"], dict), "missing personal"
'

echo "[contract] POST /personal/notify-test without token -> 401"
code="$(docker exec helper_index curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:9001/personal/notify-test" || echo 000)"
if [[ "$code" != "401" ]]; then
  echo "[contract] ERROR: expected HTTP 401 without token, got: ${code:-unknown}"
  exit 1
fi

echo "[contract] OK"
