from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import config
from .check import run_ns_rls_contract
from .discovery import discover_migrations, manifest_integrity, resolve_order
from .runner import MigrationError, down, plan_report, status_report, up, verify
from .snapshot import snapshot_test, take_snapshot


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lar_migrate")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status")
    sub.add_parser("plan")
    sub.add_parser("verify")
    sub.add_parser("check")

    up_p = sub.add_parser("up")
    up_p.add_argument("--to", dest="to_id", default=None)
    up_p.add_argument("--approval", default=None)

    down_p = sub.add_parser("down")
    down_p.add_argument("--to", dest="to_id", required=True)
    down_p.add_argument("--approval", default=None)

    sub.add_parser("snapshot")

    snap_p = sub.add_parser("snapshot-test")
    snap_p.add_argument("--from", dest="from_snapshot", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    migrations_root = config.migrations_dir()
    errors = manifest_integrity(migrations_root)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 2
    migrations = discover_migrations(migrations_root)
    try:
        if args.command == "status":
            print(json.dumps(status_report(migrations), indent=2))
            return 0
        if args.command == "plan":
            planned = plan_report(migrations)
            print(json.dumps([m.id for m in planned], indent=2))
            return 0
        if args.command == "verify":
            verify(migrations)
            print("verify: ok")
            return 0
        if args.command == "check":
            run_ns_rls_contract()
            print("check: ok")
            return 0
        if args.command == "up":
            up(migrations, args.to_id, args.approval, test_mode=False)
            print("up: ok")
            return 0
        if args.command == "down":
            down(migrations, args.to_id, args.approval)
            print("down: ok")
            return 0
        if args.command == "snapshot":
            path = take_snapshot()
            print(str(path))
            return 0
        if args.command == "snapshot-test":
            run_ns_rls_contract()
            from_path = Path(args.from_snapshot) if args.from_snapshot else None
            record = snapshot_test(from_path)
            print(json.dumps(record, indent=2))
            return 0
    except MigrationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())