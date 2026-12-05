"""Personal-table lint (§2.4a). No migrations exist at wave 0; the lint is tested on fixtures."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
EXEMPT = {
    line.strip()
    for line in (ROOT / "docs/lar/contracts/system_tables.txt").read_text(encoding="utf-8").splitlines()
    if line.strip() and not line.startswith("#")
}

GOOD = """
CREATE TABLE lar.events (
  id text PRIMARY KEY,
  ns text NOT NULL,
  type text NOT NULL
);
ALTER TABLE lar.events ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.events USING (lar.ns_visible(ns));
CREATE TABLE lar.events_2026 PARTITION OF lar.events FOR VALUES FROM ('2026-01-01') TO ('2027-01-01');
CREATE TABLE lar.schema_migrations (version text PRIMARY KEY);
"""

BAD = """
CREATE TABLE lar.notes (
  id text PRIMARY KEY
);
"""


def lint(sql: str) -> list[str]:
    errors = []
    tables = re.findall(r"CREATE TABLE\s+lar\.([a-z0-9_]+)", sql, flags=re.I)
    partitions = set(re.findall(r"CREATE TABLE\s+lar\.([a-z0-9_]+)\s+PARTITION OF", sql, flags=re.I))
    for name in tables:
        if name in EXEMPT or name in partitions:
            continue
        block = re.search(rf"CREATE TABLE\s+lar\.{name}\s*\((.*?)\);", sql, flags=re.I | re.S)
        body = block.group(1) if block else ""
        if not re.search(r"\bns\s+text\s+NOT NULL\b", body, flags=re.I):
            errors.append(f"{name} missing ns text NOT NULL")
        if not re.search(rf"ALTER TABLE\s+lar\.{name}\s+ENABLE ROW LEVEL SECURITY", sql, flags=re.I):
            errors.append(f"{name} missing RLS")
        if not re.search(rf"CREATE POLICY\s+\S+\s+ON\s+lar\.{name}\s+USING\s*\(\s*lar\.ns_visible\(ns\)\s*\)", sql, flags=re.I):
            errors.append(f"{name} missing lar.ns_visible policy")
    return errors


def test_fixture_sql_and_migrations_dir():
    assert lint(GOOD) == []
    assert lint(BAD)
    migrations_dir = ROOT / "personal-assistant/lar/migrations"
    if not migrations_dir.exists():
        return
    for path in sorted(migrations_dir.glob("*.sql")):
        if path.name.endswith(".down.sql"):
            continue
        assert lint(path.read_text(encoding="utf-8")) == [], path.name
