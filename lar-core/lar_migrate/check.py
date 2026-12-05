from __future__ import annotations

import subprocess
import sys

from .config import repo_root


def run_ns_rls_contract() -> None:
    tests = repo_root() / "tests" / "contracts" / "test_migration_ns_rls.py"
    if not tests.is_file():
        raise SystemExit(f"missing contract test {tests}")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", str(tests), "-q"],
        cwd=repo_root(),
        check=False,
    )
    if result.returncode != 0:
        raise SystemExit("test_migration_ns_rls.py failed")