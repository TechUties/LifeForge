from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .manifest import MigrationManifest, file_checksum, load_manifest, migration_checksum


@dataclass(frozen=True)
class Migration:
    manifest: MigrationManifest
    up_path: Path
    down_path: Path | None
    checksum: str

    @property
    def id(self) -> str:
        return self.manifest.id


def discover_migrations(migrations_root: Path) -> list[Migration]:
    manifests = sorted(migrations_root.glob("*.manifest.yaml"))
    found: list[Migration] = []
    for manifest_path in manifests:
        manifest = load_manifest(manifest_path)
        stem = manifest_path.name[: -len(".manifest.yaml")]
        if manifest.kind == "sql":
            up_path = migrations_root / f"{stem}.sql"
            down_path = migrations_root / f"{stem}.down.sql"
            if not up_path.is_file():
                raise FileNotFoundError(f"missing up migration {up_path}")
            if manifest.reversible and not down_path.is_file():
                raise FileNotFoundError(f"missing down migration {down_path}")
        elif manifest.kind == "python":
            up_path = migrations_root / f"{stem}.py"
            down_path = None
            if not up_path.is_file():
                raise FileNotFoundError(f"missing python migration {up_path}")
        else:
            raise ValueError(f"unsupported kind {manifest.kind!r} for {manifest.id}")
        checksum = migration_checksum(up_path, down_path if manifest.reversible else None)
        found.append(Migration(manifest=manifest, up_path=up_path, down_path=down_path, checksum=checksum))
    found.sort(key=lambda m: (m.manifest.numeric_prefix, m.id))
    return found


def resolve_order(migrations: list[Migration]) -> list[Migration]:
    by_id = {m.id: m for m in migrations}
    order: list[Migration] = []
    seen: set[str] = set()
    visiting: set[str] = set()

    def visit(mid: str) -> None:
        if mid in seen:
            return
        if mid in visiting:
            raise ValueError(f"cycle in depends_on at {mid}")
        visiting.add(mid)
        mig = by_id[mid]
        for dep in mig.manifest.depends_on:
            if dep not in by_id:
                raise ValueError(f"{mid} depends on missing migration {dep}")
            visit(dep)
        visiting.remove(mid)
        seen.add(mid)
        order.append(mig)

    for mig in migrations:
        visit(mig.id)
    return order


def manifest_integrity(migrations_root: Path) -> list[str]:
    errors: list[str] = []
    for manifest_path in sorted(migrations_root.glob("*.manifest.yaml")):
        stem = manifest_path.name[: -len(".manifest.yaml")]
        try:
            manifest = load_manifest(manifest_path)
        except Exception as exc:  # noqa: BLE001 - aggregate manifest errors
            errors.append(f"{manifest_path.name}: {exc}")
            continue
        if manifest.id != stem:
            errors.append(f"{manifest_path.name}: id {manifest.id!r} != stem {stem!r}")
        sql_up = migrations_root / f"{stem}.sql"
        sql_down = migrations_root / f"{stem}.down.sql"
        py_up = migrations_root / f"{stem}.py"
        if manifest.kind == "sql":
            if not sql_up.is_file():
                errors.append(f"{stem}: missing {sql_up.name}")
            if manifest.reversible and not sql_down.is_file():
                errors.append(f"{stem}: missing {sql_down.name}")
            for orphan in (sql_up, sql_down):
                if orphan.is_file():
                    sidecar = migrations_root / f"{orphan.stem}.manifest.yaml"
                    if orphan.name.endswith(".down.sql"):
                        sidecar = migrations_root / f"{orphan.name[:-len('.down.sql')]}.manifest.yaml"
                    if not sidecar.is_file():
                        errors.append(f"{orphan.name}: missing manifest")
        elif manifest.kind == "python" and not py_up.is_file():
            errors.append(f"{stem}: missing {py_up.name}")
        if sql_up.is_file() and manifest.kind != "sql":
            errors.append(f"{stem}: stray {sql_up.name} for kind {manifest.kind}")
    for sql_path in sorted(migrations_root.glob("*.sql")):
        if sql_path.name.endswith(".down.sql"):
            continue
        sidecar = migrations_root / f"{sql_path.stem}.manifest.yaml"
        if not sidecar.is_file():
            errors.append(f"{sql_path.name}: missing manifest")
    return errors