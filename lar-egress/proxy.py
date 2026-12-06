"""CONNECT-only egress proxy. No TLS interception and no route on deny or hold."""
from __future__ import annotations

import asyncio
import base64
import os
from urllib.parse import urlsplit

from detect import Detector
from events import Audit, build_typed_event, post_event
from policy import Decision, Policy


def parse_basic(value: str | None) -> tuple[str | None, str | None]:
    if not value or not value.lower().startswith("basic "):
        return None, None
    try:
        raw = base64.b64decode(value.split(None, 1)[1].strip(), validate=True)
        user, password = raw.decode("utf-8").split(":", 1)
    except Exception:
        return None, None
    return user, password


def parse_request(header: bytes) -> tuple[str, str, int, str, str | None]:
    text = header.decode("iso-8859-1", errors="replace")
    lines = text.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) < 2:
        raise ValueError("request")
    method = parts[0].upper()
    target = parts[1]
    proxy_auth = None
    for line in lines[1:]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        if key.lower() == "proxy-authorization":
            proxy_auth = value.strip()
    if method == "CONNECT":
        host, port = _split_connect(target)
        scheme = "http" if port == 80 else "https"
        return method, host, port, scheme, proxy_auth
    parsed = urlsplit(target)
    host = parsed.hostname or ""
    if parsed.scheme == "https":
        port = parsed.port or 443
        scheme = "https"
    else:
        port = parsed.port or 80
        scheme = "http"
    return method, host, port, scheme, proxy_auth


def _split_connect(target: str) -> tuple[str, int]:
    if target.startswith("["):
        host, _, rest = target[1:].partition("]")
        if not rest.startswith(":"):
            raise ValueError("port")
        return host, int(rest[1:])
    host, sep, port = target.rpartition(":")
    if not sep or not host:
        raise ValueError("port")
    return host, int(port)


def _response(status: int, text: str) -> bytes:
    reason = {200: "Connection Established", 403: "Forbidden", 407: "Proxy Authentication Required"}.get(status, "Error")
    lines = [f"HTTP/1.1 {status} {reason}", "Connection: close", "Content-Length: " + str(len(text))]
    if status == 407:
        lines.append('Proxy-Authenticate: Basic realm="lar_egress"')
    return ("\r\n".join(lines) + "\r\n\r\n" + text).encode("ascii")


async def _pump(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await src.read(16384)
            if not chunk:
                break
            dst.write(chunk)
            await dst.drain()
    except Exception:
        return
    finally:
        try:
            dst.close()
        except Exception:
            return


async def handle_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    policy: Policy,
    audit: Audit,
    dialer,
    detector: Detector | None = None,
) -> None:
    peer = writer.get_extra_info("peername")
    peer_ip = peer[0] if peer else ""
    try:
        header = await reader.readuntil(b"\r\n\r\n")
    except Exception:
        writer.close()
        return
    if len(header) > 8192:
        writer.close()
        return
    try:
        _method, host, port, scheme, proxy_auth = parse_request(header)
        username, password = parse_basic(proxy_auth)
        decision = policy.decide(
            peer_ip=peer_ip,
            username=username,
            password=password,
            host=host,
            port=port,
            scheme=scheme,
            initiator=None,
        )
    except Exception:
        decision = Decision(403, "deny", "request", None, "", 0, policy.egress_path(), False, None)
    audit.record(decision)
    body = {200: "", 407: "auth\n", 403: "held\n" if decision.decision == "hold" else "denied\n"}.get(decision.status, "denied\n")
    writer.write(_response(decision.status, body))
    try:
        await writer.drain()
    except Exception:
        writer.close()
        return
    if not decision.open_route or not decision.pin_ip:
        writer.close()
        return
    try:
        upstream_reader, upstream_writer = await dialer(decision.pin_ip, decision.port)
    except Exception:
        _note_connect_failure(decision, audit, detector)
        writer.close()
        return
    await asyncio.gather(
        _pump(reader, upstream_writer),
        _pump(upstream_reader, writer),
    )


def _note_connect_failure(decision: Decision, audit: Audit, detector: Detector | None) -> None:
    if detector is None or decision.egress_path != "vpn_tunnel":
        return
    provider = decision.vendor_id or "connect"
    if not detector.observe(provider=provider, egress_path=decision.egress_path, connect_failed=True):
        return
    event = build_typed_event("lar.net.provider.unprotected", audit.namespace, f"unprotected.{provider}")
    if event is None:
        return
    audit.events.append(event)
    if audit.poster is None:
        return
    try:
        audit.poster(event)
    except Exception:
        return


async def serve(policy: Policy, audit: Audit, host: str = "0.0.0.0", port: int = 3128, dialer=None) -> None:
    if dialer is None:
        async def dialer(ip: str, dest_port: int):
            return await asyncio.open_connection(ip, dest_port)

    detector = Detector()

    async def _client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await handle_client(reader, writer, policy, audit, dialer, detector)

    server = await asyncio.start_server(_client, host, port)
    async with server:
        await server.serve_forever()


def main() -> None:
    path = os.environ.get("LAR_NETWORK_POLICY", "/policy/network_policy.yaml")
    policy = Policy.load(path)
    log_path = os.environ.get("LAR_EGRESS_LOG", "/var/log/lar-egress/connections.log")
    namespace = os.environ.get("LAR_EGRESS_NAMESPACE", "")
    audit = Audit(__import__("pathlib").Path(log_path), namespace, poster=post_event)
    asyncio.run(serve(policy, audit))


if __name__ == "__main__":
    main()
