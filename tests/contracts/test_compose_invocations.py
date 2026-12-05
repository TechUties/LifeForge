"""Scripts that call compose source lar-compose-env.sh and do not pass -f (§19)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WIRED = {
    "lifeforge.sh",
    "scripts/doctor.sh",
    "scripts/check-config.sh",
    "scripts/smoke-test.sh",
    "scripts/switch-pdf-loader.sh",
}
DEFERRED = {"scripts/safe-update.sh": "MIG.1"}


def _scripts():
    yield ROOT / "lifeforge.sh"
    yield from sorted((ROOT / "scripts").rglob("*.sh"))


def _invokes(line: str) -> bool:
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return False
    if "echo " in stripped:
        return False
    return any(token in stripped for token in ("docker compose", "docker-compose", "$COMPOSE", "compose_cmd"))


def _passes_compose_file_flag(line: str) -> bool:
    """Compose's own -f/--file. Subcommand flags such as `rm -f` and `logs -f` are not it."""
    if not _invokes(line):
        return False
    return bool(re.search(r"(docker compose|docker-compose|\$COMPOSE)\s+(-f|--file)\b", line))


def test_wired_scripts_source_the_helper():
    for rel in WIRED:
        body = (ROOT / rel).read_text(encoding="utf-8")
        assert "scripts/lar-compose-env.sh" in body


def test_no_unexpected_compose_file_flag():
    for path in _scripts():
        rel = str(path.relative_to(ROOT))
        if rel.startswith("workshop/"):
            continue
        body = path.read_text(encoding="utf-8", errors="replace")
        flagged = [line.strip() for line in body.splitlines() if _passes_compose_file_flag(line)]
        if rel in DEFERRED:
            continue
        assert flagged == [], f"{rel} still passes -f: {flagged}"
