#!/usr/bin/env bash
# Create the lar-delivery bucket, a 30-day expiry rule, and the lar-delivery-svc user.
# Prints a generated secret once when the user is created. This script does not write .env.
# Refuses the MinIO root user. The owner runs it; this repo does not.
set -euo pipefail

key="${LAR_DELIVERY_ACCESS_KEY:-}"
root="${MINIO_ROOT_USER:-}"
if [ -z "$key" ] || [ "$key" = "admin" ] || { [ -n "$root" ] && [ "$key" = "$root" ]; }; then
  printf '%s\n' "refusing root or missing delivery credentials" >&2
  exit 2
fi

alias_name="${LAR_DELIVERY_ALIAS:-lar-delivery}"
mc_bin="${LAR_MC:-mc}"
user="lar-delivery-svc"

"$mc_bin" mb --ignore-existing "${alias_name}/lar-delivery"
"$mc_bin" ilm rule add "${alias_name}/lar-delivery" --expire-days 30 || true

if "$mc_bin" admin user info "${alias_name}" "$user" >/dev/null 2>&1; then
  printf '%s\n' "unchanged"
  exit 0
fi

secret="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
"$mc_bin" admin user add "${alias_name}" "$user" "$secret"
policy="$(mktemp)"
trap 'rm -f "$policy"' EXIT
cat > "$policy" <<'EOF'
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"],
      "Resource": ["arn:aws:s3:::lar-delivery/*"]
    },
    {
      "Effect": "Allow",
      "Action": ["s3:ListBucket"],
      "Resource": ["arn:aws:s3:::lar-delivery"]
    }
  ]
}
EOF
"$mc_bin" admin policy create "${alias_name}" lar-delivery-svc "$policy"
"$mc_bin" admin policy attach "${alias_name}" lar-delivery-svc --user "$user"
printf 'LAR_DELIVERY_SECRET=%s\n' "$secret"
