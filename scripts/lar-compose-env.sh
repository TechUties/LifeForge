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
unset _lar_here _lar_env_root _lar_files _lar_compose _lar_line
