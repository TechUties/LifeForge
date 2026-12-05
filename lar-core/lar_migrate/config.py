from __future__ import annotations

import os
from pathlib import Path


def repo_root() -> Path:
    env = os.environ.get("LAR_REPO_ROOT")
    if env:
        return Path(env)
    here = Path(__file__).resolve()
    return here.parents[2]


def migrations_dir() -> Path:
    return Path(os.environ.get("LAR_MIGRATIONS_DIR", repo_root() / "personal-assistant/lar/migrations"))


def backups_dir() -> Path:
    return Path(os.environ.get("LAR_BACKUPS_DIR", repo_root() / "backups"))


def lar_tests_dir() -> Path:
    return backups_dir() / "lar" / "tests"


def lar_snapshots_dir() -> Path:
    return backups_dir() / "lar"


def registry_dir() -> Path:
    return Path(os.environ.get("LAR_REGISTRY_DIR", repo_root() / "personal-assistant/lar/registry"))


def manifest_schema_path() -> Path:
    return repo_root() / "personal-assistant/lar/schemas/migration_manifest.json"


def database_url() -> str:
    url = os.environ.get("LAR_DATABASE_URL")
    if url:
        return url
    user = os.environ.get("POSTGRES_USER", "ai_admin")
    password = os.environ.get("POSTGRES_PASSWORD", "ai_password_2024")
    host = os.environ.get("LAR_DB_HOST", "postgres")
    port = os.environ.get("LAR_DB_PORT", "5432")
    name = os.environ.get("LAR_DB_NAME", "lar")
    return f"postgresql://{user}:{password}@{host}:{port}/{name}"


def applied_by() -> str:
    return os.environ.get("LAR_MIGRATE_APPLIED_BY", os.environ.get("USER", "lar_migrate"))


def live_apply_enabled() -> bool:
    return os.environ.get("LAR_MIGRATE_ALLOW_LIVE", "").lower() in {"1", "true", "yes"}


def qdrant_url() -> str:
    return os.environ.get("LAR_QDRANT_URL", os.environ.get("QDRANT_URL", "http://qdrant:6333"))