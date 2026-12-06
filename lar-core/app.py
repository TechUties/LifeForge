"""lar_core process. Platform routes live here; sections add s<N>_*.py routers."""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict

from identity import (
    IdentityVerifier,
    binding_namespace,
    load_bindings,
    load_private_key,
    load_public_keys,
)
from route_check import LarBusy, check
from routers import discover
from stages import install, load_stages, stage_loaded_envelopes

_ALLOWED = ("/lar/v1/", "/lar/health", "/health", "/bus/v1/", "/d/")


class RouteBody(BaseModel):
    model_config = ConfigDict(extra="allow")
    owui_user: str | None = None
    model: str | None = None
    messages_digest: str | None = None
    spans: list[dict[str, Any]] = []


def _build_verifier(bindings: dict[str, Any] | None, redis: Any, conn_factory: Any) -> IdentityVerifier:
    pub = Path(os.environ.get("LAR_IDENTITY_PUB_DIR", "secrets/identity/pub"))
    keys = load_public_keys(pub)
    verifier = IdentityVerifier(keys, bindings if bindings is not None else load_bindings(_services_path()), redis=redis, conn_factory=conn_factory)
    private = load_private_key(Path(os.environ.get("LAR_IDENTITY_KEY_FILE", "/run/secrets/lar_identity_lar_core")))
    if private is not None:
        verifier.bind_signer(private)
    return verifier


def _services_path() -> Path:
    env = os.environ.get("LAR_SERVICES_FILE")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "personal-assistant/lar/services.yaml"
        if candidate.is_file():
            return candidate
    return Path("personal-assistant/lar/services.yaml")


def _health_task(app: FastAPI) -> asyncio.Task[None] | None:
    """Same switch as the scheduler so tests do not start the 30s sampler."""
    if os.environ.get("LAR_SCHEDULER_DISABLE") == "1":
        return None
    running = getattr(app.state, "health_task", None)
    if running is not None and not running.done():
        return running
    from health import HealthSampler

    sampler = HealthSampler()
    task = asyncio.create_task(sampler.serve(), name="lar-health")
    app.state.health = sampler
    app.state.health_task = task
    return task


async def _stop_health(app: FastAPI, task: asyncio.Task[None] | None) -> None:
    if task is None:
        return
    sampler = getattr(app.state, "health", None)
    if sampler is not None:
        sampler.stop()
    if not task.done():
        task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        return


def _loadshed_task(app: FastAPI) -> asyncio.Task[None] | None:
    """Same switch as the scheduler. Tests leave the 15 s evaluator off."""
    if os.environ.get("LAR_SCHEDULER_DISABLE") == "1":
        return None
    running = getattr(app.state, "loadshed_task", None)
    if running is not None and not running.done():
        return running
    from loadshed import current

    shed = current()
    task = asyncio.create_task(shed.serve(), name="lar-loadshed")
    app.state.loadshed = shed
    app.state.loadshed_task = task
    return task


async def _stop_loadshed(app: FastAPI, task: asyncio.Task[None] | None) -> None:
    if task is None:
        return
    shed = getattr(app.state, "loadshed", None)
    if shed is not None:
        shed.stop()
    if not task.done():
        task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        return


def _scheduler_task(app: FastAPI) -> asyncio.Task[None] | None:
    """One loop per app. Stage modules are callables and are not a start path.

    Reloading a stage file does not come through here, so it cannot start a
    second loop. LAR_SCHEDULER_DISABLE=1 leaves the loop off for tests.
    """
    if os.environ.get("LAR_SCHEDULER_DISABLE") == "1":
        return None
    running = getattr(app.state, "scheduler_task", None)
    if running is not None and not running.done():
        return running
    from scheduler import TICK_S, Scheduler

    raw = os.environ.get("LAR_SCHED_TICK_S", "").strip()
    try:
        tick_s = float(raw) if raw else float(TICK_S)
    except ValueError:
        tick_s = float(TICK_S)
    if tick_s <= 0:
        tick_s = float(TICK_S)
    scheduler = Scheduler(tick_s=tick_s, topic=os.environ.get("LAR_NTFY_TOPIC") or None)
    from watch import attach_scheduler

    attach_scheduler(scheduler)
    from road import attach_scheduler as attach_road

    attach_road(scheduler)
    task = asyncio.create_task(scheduler.serve(), name="lar-scheduler")
    app.state.scheduler = scheduler
    app.state.scheduler_task = task
    return task


async def _stop_scheduler(app: FastAPI, task: asyncio.Task[None] | None) -> None:
    if task is None:
        return
    scheduler = getattr(app.state, "scheduler", None)
    if scheduler is not None:
        scheduler.stop()
    if not task.done():
        task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        return


def create_app(
    *,
    registry: Any = None,
    verifier: IdentityVerifier | None = None,
    bindings: dict[str, Any] | None = None,
    redis: Any = None,
    conn_factory: Any = None,
    publish: Any = None,
    start_relay: bool = False,
) -> FastAPI:
    from ritual import reset

    reset()
    from loadshed import reset as reset_loadshed

    reset_loadshed()
    loaded = registry or load_stages()
    install(loaded)
    identity = verifier or _build_verifier(bindings, redis, conn_factory)
    if bindings is not None:
        identity.bindings = bindings

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.stage_events = stage_loaded_envelopes(loaded)
        if start_relay or os.environ.get("LAR_RELAY") == "1":
            import threading

            from lar_bus import relay_loop

            thread = threading.Thread(target=relay_loop, name="lar-relay", daemon=True)
            thread.start()
            app.state.relay = thread
        scheduler_task = _scheduler_task(app)
        health_task = _health_task(app)
        loadshed_task = _loadshed_task(app)
        if os.environ.get("LAR_SCHEDULER_DISABLE") != "1":
            from ritual import boot

            boot()
        try:
            from values import attach

            attach(app)
            yield
        finally:
            if os.environ.get("LAR_SCHEDULER_DISABLE") != "1":
                from ritual import shutdown

                try:
                    shutdown(reason="SIGTERM")
                except Exception:
                    pass
            await _stop_scheduler(app, scheduler_task)
            await _stop_health(app, health_task)
            await _stop_loadshed(app, loadshed_task)

    app = FastAPI(lifespan=lifespan)
    app.state.registry = loaded
    app.state.verifier = identity
    app.state.bindings = bindings if bindings is not None else identity.bindings
    app.state.publish = publish

    def _auth(token: str | None, ns_header: str | None, *, audience: str, confirm: bool = False) -> dict[str, Any]:
        result = identity.verify(token, ns_header=ns_header, audience=audience, confirm=confirm)
        if not result.get("ok"):
            raise HTTPException(status_code=int(result.get("status") or 401), detail=result.get("code"))
        return result

    @app.get("/health")
    @app.get("/lar/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/lar/v1/health/stages")
    def health_stages() -> dict[str, Any]:
        return {
            "slots": [
                {
                    "slot": slot,
                    "impl_module": loaded.meta[slot]["impl_module"],
                    "sha256": loaded.meta[slot]["sha256"],
                    "placeholder": loaded.meta[slot]["placeholder"],
                }
                for slot in loaded.meta
            ]
        }

    @app.post("/lar/v1/route/check")
    def route_check(
        body: RouteBody,
        x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
        x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
    ) -> dict[str, Any]:
        result = identity.verify(x_lar_identity, ns_header=x_lar_ns, audience="lar_core")
        if not result.get("ok") or result.get("iss") != "svc:litellm":
            raise HTTPException(status_code=401, detail=result.get("code") or "WRONG_ISSUER")
        try:
            return check(str(result["ns"]), body.model_dump(), loaded)
        except LarBusy as exc:
            raise HTTPException(status_code=429, detail="Lar is busy") from exc

    @app.post("/bus/v1/events")
    def post_event(
        envelope: dict[str, Any],
        x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
        x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
    ) -> dict[str, Any]:
        result = _auth(x_lar_identity, x_lar_ns, audience="lar_core")
        iss = str(result.get("iss") or "")
        if not iss.startswith("svc:"):
            raise HTTPException(status_code=401, detail="WRONG_ISSUER")
        bound = binding_namespace(app.state.bindings, iss)
        if not bound:
            raise HTTPException(status_code=403, detail="UNBOUND_SERVICE")
        if envelope.get("namespace") != bound or envelope.get("namespace") != result.get("ns"):
            raise HTTPException(status_code=403, detail="NS_MISMATCH")
        privacy = dict(envelope.get("privacy") or {})
        privacy["content_trust"] = "untrusted"
        envelope = dict(envelope)
        envelope["privacy"] = privacy
        try:
            from canary import on_run_finished

            on_run_finished(envelope)
        except Exception:
            pass
        sender = app.state.publish
        if sender is None:
            from lar_bus import publish as sender
        return sender(envelope)

    discover(app)
    _assert_prefixes(app)
    return app


def _assert_prefixes(app: FastAPI) -> None:
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path or path.startswith("/openapi") or path in {"/docs", "/docs/oauth2-redirect", "/redoc"}:
            continue
        if not any(path == item or path.startswith(item) for item in _ALLOWED):
            raise RuntimeError(f"route prefix refused: {path}")


app = create_app()
