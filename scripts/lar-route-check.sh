#!/usr/bin/env bash
# Live tailnet check for the Lar LiteLLM routes. Not part of static smoke.
# BASE_URL=https://lar.<tailnet>.ts.net:8443 KEY=sk-... ./scripts/lar-route-check.sh
set -euo pipefail

BASE_URL="${BASE_URL:-}"
KEY="${KEY:-}"
if [[ -z "$BASE_URL" || -z "$KEY" ]]; then
  echo "lar-route-check: set BASE_URL and KEY" >&2
  exit 2
fi
BASE_URL="${BASE_URL%/}"

tmpdir="$(mktemp -d)"
trap 'rm -rf "$tmpdir"' EXIT

fail() {
  echo "lar-route-check: $*" >&2
  exit 1
}

auth=(-H "Authorization: Bearer ${KEY}" -H "Accept: application/json")

curl -sS "${auth[@]}" -o "$tmpdir/models.json" -w "%{http_code}" "$BASE_URL/v1/models" >"$tmpdir/models.code" || fail "GET /v1/models failed"
[[ "$(cat "$tmpdir/models.code")" == "200" ]] || fail "GET /v1/models returned $(cat "$tmpdir/models.code")"
python3 - "$tmpdir/models.json" <<'PY' || fail "models response missing lar-local or lar-default"
import json, sys
doc = json.load(open(sys.argv[1], encoding="utf-8"))
names = set()
for item in doc.get("data") or []:
    if isinstance(item, dict) and item.get("id"):
        names.add(item["id"])
missing = [name for name in ("lar-local", "lar-default") if name not in names]
if missing:
    print("missing " + ",".join(missing))
    sys.exit(1)
PY

for model in lar-local lar-default; do
  body="$(python3 -c 'import json,sys; print(json.dumps({"model": sys.argv[1], "messages": [{"role": "user", "content": "Reply with the single word: pong"}]}))' "$model")"
  code="$(curl -sS -D "$tmpdir/${model}.headers" -o "$tmpdir/${model}.json" -w "%{http_code}" \
    "${auth[@]}" -H "Content-Type: application/json" \
    -d "$body" "$BASE_URL/v1/chat/completions" || true)"
  [[ "$code" == "200" ]] || fail "POST /v1/chat/completions model=$model returned $code"
  python3 - "$model" "$tmpdir/${model}.json" "$tmpdir/${model}.headers" <<'PY' || fail "completion parse failed for $model"
import json, sys
model, body_path, header_path = sys.argv[1:]
doc = json.load(open(body_path, encoding="utf-8"))
got = doc.get("model")
print(f"model={got}")
litellm_id = ""
for line in open(header_path, encoding="utf-8", errors="replace"):
    if line.lower().startswith("x-litellm-model-id:"):
        litellm_id = line.split(":", 1)[1].strip()
print(f"x-litellm-model-id={litellm_id}")
if got != model:
    sys.exit(1)
PY
done

for path in /key/list /ui; do
  code="$(curl -sS -o /dev/null -w "%{http_code}" "${auth[@]}" "$BASE_URL$path" || true)"
  [[ "$code" != "200" ]] || fail "$path returned 200"
  echo "$path -> $code"
done

echo "lar-route-check: ok"
