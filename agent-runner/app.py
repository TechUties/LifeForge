"""agent_runner HTTP API (S1.3).

POST /v1/runs, GET /v1/runs/{id}/events, POST /v1/runs/{id}/cancel.
No identity is 401. No namespace is 401. Edit does not start a CLI.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse, StreamingResponse

from identity_token import IdentityVerifier
from policy import RunRecord, default_executor, load_yaml, open_run

PUBLIC_KEYS_ENV = "LAR_IDENTITY_PUB_DIR"


def _load_keys(directory: Path) -> dict[str, Any]:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.hazmat.primitives.serialization import load_pem_public_key

    keys: dict[str, Any] = {}
    if not directory.is_dir():
        return keys
    for path in directory.glob("*.pub"):
        try:
            key = load_pem_public_key(path.read_bytes())
        except Exception:
            continue
        if not isinstance(key, Ed25519PublicKey):
            continue
        name = path.stem
        if name not in ("edge", "owui") and not name.startswith("svc:"):
            name = "svc:" + name
        keys[name] = key
    return keys


def create_app(
    *,
    keys: dict[str, Any] | None = None,
    runners_path: Path | None = None,
    providers_path: Path | None = None,
    executor: Any = None,
) -> FastAPI:
    app = FastAPI(title="agent_runner", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.keys = keys if keys is not None else {}
    app.state.verifier = IdentityVerifier(app.state.keys)
    app.state.runners_path = runners_path or Path(os.environ.get("LAR_RUNNERS_FILE", "/opt/lar/runners.yaml"))
    app.state.providers_path = providers_path or Path(
        os.environ.get("LAR_PROVIDERS_FILE", "/opt/lar/providers.yaml")
    )
    app.state.executor = default_executor if executor is None else executor
    app.state.runs: dict[str, RunRecord] = {}
    app.state.idem: dict[tuple[str, str, str], RunRecord] = {}

    @app.get("/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    def _docs() -> tuple[dict[str, Any], dict[str, Any]] | JSONResponse:
        try:
            runners = load_yaml(app.state.runners_path)
            providers = load_yaml(app.state.providers_path)
        except Exception:
            return JSONResponse({"ok": False, "code": "CONFIG_UNAVAILABLE", "executed": False}, status_code=503)
        return runners, providers

    @app.post("/v1/runs", response_model=None)
    async def post_run(
        request: Request,
        x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
        x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
    ) -> JSONResponse:
        ident = app.state.verifier.verify(x_lar_identity, ns_header=x_lar_ns)
        if not ident.ok or ident.payload is None:
            return JSONResponse({"ok": False, "code": ident.code, "executed": False}, status_code=ident.status)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "code": "BAD_REQUEST", "executed": False}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"ok": False, "code": "BAD_REQUEST", "executed": False}, status_code=400)
        loaded = _docs()
        if isinstance(loaded, JSONResponse):
            return loaded
        runners, providers = loaded
        result = open_run(
            payload=ident.payload,
            body=body,
            runners_doc=runners,
            providers_doc=providers,
            store=app.state.idem,
            runs=app.state.runs,
            executor=app.state.executor,
        )
        return JSONResponse(result["body"], status_code=result["http"])

    def _owned(run_id: str, payload: dict[str, Any]) -> RunRecord | None:
        record = app.state.runs.get(run_id)
        if record is None:
            return None
        if record.ns != payload.get("ns") or record.sub != payload.get("sub"):
            return None
        return record

    @app.get("/v1/runs/{run_id}/events", response_model=None)
    def get_events(
        run_id: str,
        x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
        x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
    ) -> StreamingResponse | JSONResponse:
        ident = app.state.verifier.verify(x_lar_identity, ns_header=x_lar_ns)
        if not ident.ok or ident.payload is None:
            return JSONResponse({"ok": False, "code": ident.code}, status_code=ident.status)
        record = _owned(run_id, ident.payload)
        if record is None:
            return JSONResponse({"ok": False, "code": "NOT_FOUND"}, status_code=404)

        def gen() -> Any:
            import json

            for event in record.sse:
                yield "data: " + json.dumps(event, separators=(",", ":")) + "\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.post("/v1/runs/{run_id}/cancel", response_model=None)
    def cancel(
        run_id: str,
        x_lar_identity: str | None = Header(default=None, alias="X-Lar-Identity"),
        x_lar_ns: str | None = Header(default=None, alias="X-Lar-NS"),
    ) -> JSONResponse:
        ident = app.state.verifier.verify(x_lar_identity, ns_header=x_lar_ns)
        if not ident.ok or ident.payload is None:
            return JSONResponse({"ok": False, "code": ident.code, "executed": False}, status_code=ident.status)
        record = _owned(run_id, ident.payload)
        if record is None:
            return JSONResponse({"ok": False, "code": "NOT_FOUND", "executed": False}, status_code=404)
        record.status = "cancelled"
        record.executed = False
        record.sse.append(
            {
                "type": "error",
                "seq": len(record.sse) + 1,
                "run_id": run_id,
                "payload": {"data_ref": f"lar://call_parts/{run_id}#cancel"},
            }
        )
        return JSONResponse({"ok": True, "run_id": run_id, "status": "cancelled", "executed": False}, status_code=202)

    return app


def _from_env() -> FastAPI:
    pub = Path(os.environ.get(PUBLIC_KEYS_ENV, "/run/secrets/lar_identity_pub"))
    return create_app(keys=_load_keys(pub))


app = _from_env()
