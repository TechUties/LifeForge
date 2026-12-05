"""Router discovery. Section routers live in s<N>_*.py and are not edited here."""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from typing import Any

_FILE = re.compile(r"s\d+_.+\.py")


def discover(app: Any, directory: Path | None = None) -> None:
    directory = directory or Path(__file__).resolve().parent
    if not directory.is_dir():
        return
    for path in sorted(directory.glob("s*_*.py")):
        if not _FILE.fullmatch(path.name):
            continue
        spec = importlib.util.spec_from_file_location("routers." + path.stem, path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"cannot load router {path.name}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        router = getattr(module, "router", None)
        if router is None:
            raise RuntimeError(f"{path.name} missing router")
        for route in getattr(router, "routes", []):
            route_path = getattr(route, "path", "")
            if route_path.startswith("/d/") and not path.name.startswith("s8_"):
                raise RuntimeError("only S8 may register /d/")
            if not (
                route_path.startswith("/lar/v1/")
                or route_path in {"/lar/health", "/health"}
                or route_path.startswith("/bus/v1/")
                or route_path.startswith("/d/")
            ):
                raise RuntimeError(f"route prefix refused: {route_path}")
        app.include_router(router)
