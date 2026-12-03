#!/usr/bin/env bash
# Permanently delete Open WebUI chats unused (not updated and not opened) for N days.
# Runs Open WebUI's own delete path inside openwebui (same cleanup as deleting in
# the UI: messages, shares, orphan tags, child chats, automation-run links).
# Kept: pinned chats, chats in a folder, archived chats.
#
# Usage: scripts/prune-openwebui-chats.sh [--dry-run]
#   CHAT_RETENTION_DAYS (default 30)
set -euo pipefail

DAYS="${CHAT_RETENTION_DAYS:-30}"
DRY_RUN=0
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN=1

if ! [[ "$DAYS" =~ ^[0-9]+$ ]] || (( DAYS < 1 )); then
  echo "[prune-chats] invalid CHAT_RETENTION_DAYS='$DAYS'" >&2
  exit 1
fi

if ! docker ps --format '{{.Names}}' | grep -q '^openwebui$'; then
  echo "[prune-chats] openwebui is not running; skipping."
  exit 0
fi

docker exec -i -w /app/backend -e DAYS="$DAYS" -e DRY_RUN="$DRY_RUN" openwebui python3 - <<'PY'
import asyncio, os, time, logging
logging.disable(logging.WARNING)

from sqlalchemy import select, func, or_
from open_webui.internal.db import get_async_db_context
from open_webui.models.chats import Chats, Chat

DAYS = int(os.environ["DAYS"])
DRY = os.environ["DRY_RUN"] == "1"
cutoff = int(time.time()) - DAYS * 86400

async def main():
    async with get_async_db_context() as db:
        rows = (await db.execute(
            select(Chat.id, Chat.user_id, Chat.title, Chat.meta).where(
                func.greatest(Chat.updated_at, func.coalesce(Chat.last_read_at, 0)) < cutoff,
                or_(Chat.pinned.is_(None), Chat.pinned.is_(False)),
                or_(Chat.archived.is_(None), Chat.archived.is_(False)),
                Chat.folder_id.is_(None),
            )
        )).all()

    print(f"[prune-chats] {len(rows)} chat(s) unused for >{DAYS} days"
          f"{' (dry run, nothing deleted)' if DRY else ''}")
    deleted = failed = 0
    for chat_id, user_id, title, meta in rows:
        if DRY:
            print(f"  would delete: {title!r}")
            continue
        await Chats.delete_orphan_tags_for_user((meta or {}).get("tags", []), user_id, threshold=1)
        for child_id in await Chats.get_internal_chat_ids_by_parent_id(chat_id, user_id):
            await Chats.delete_chat_by_id_and_user_id(child_id, user_id)
        if await Chats.delete_chat_by_id(chat_id):
            deleted += 1
        else:
            failed += 1
    if not DRY:
        print(f"[prune-chats] deleted={deleted} failed={failed}")
    if failed:
        raise SystemExit(1)

asyncio.run(main())
PY
