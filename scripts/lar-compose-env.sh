#!/bin/bash
# Source this. It cds to the project root and exports COMPOSE_FILE.
# No -f flags. No secrets.
_lar_here="${BASH_SOURCE[0]:-$0}"
_lar_env_root=$(CDPATH= cd -- "$(dirname -- "$_lar_here")/.." && pwd)
cd "$_lar_env_root" || return 1
_lar_files="$_lar_env_root/compose/lar/FILES"
_lar_compose=""
while IFS= read -r _lar_line || [ -n "$_lar_line" ]; do
  case "$_lar_line" in
    ''|\#*) continue ;;
  esac
  if [ -z "$_lar_compose" ]; then
    _lar_compose="$_lar_env_root/$_lar_line"
  else
    _lar_compose="${_lar_compose}:${_lar_env_root}/$_lar_line"
  fi
done < "$_lar_files"
COMPOSE_FILE="$_lar_compose"
COMPOSE_PATH_SEPARATOR=:
export COMPOSE_FILE COMPOSE_PATH_SEPARATOR
# S9.1 holdback, same rule as the lar:S9 region of lifeforge.sh.
# s9.yml puts qdrant behind legacy-qdrant. Compose treats a CLI --profile
# as the whole profile set and drops COMPOSE_PROFILES, which then makes
# open-webui's depends_on invalid. Until the human snapshot move, append a
# last override that clears that profile so qdrant stays in the project.
if [ "${LAR_QDRANT_OUTSIDE:-0}" != "1" ]; then
  COMPOSE_FILE="${COMPOSE_FILE}:${_lar_env_root}/compose/lar/s9-holdback.yml"
  export COMPOSE_FILE
  case ":${COMPOSE_PROFILES:-}:" in
    *:legacy-qdrant:*) ;;
    *) COMPOSE_PROFILES="${COMPOSE_PROFILES:+$COMPOSE_PROFILES,}legacy-qdrant" ;;
  esac
  export COMPOSE_PROFILES
  if [ -z "${LAR_QDRANT_URI:-}" ]; then
    LAR_QDRANT_URI="http://qdrant:6333"
    export LAR_QDRANT_URI
  fi
fi
unset _lar_here _lar_env_root _lar_files _lar_compose _lar_line
