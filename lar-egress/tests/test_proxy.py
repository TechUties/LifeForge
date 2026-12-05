"""Fake-upstream tests for the egress proxy. A deny or a hold dials nothing."""
from __future__ import annotations

import asyncio
import base64
import json
import sys
from pathlib import Path

import jsonschema
import pytest
from jsonschema.validators import RefResolver

ROOT = Path(__file__).resolve().parents[2]


def _load_egress():
    """Import lar-egress modules without replacing another suite's copies."""
    egress = str(ROOT / "lar-egress")
    names = ("policy", "events", "proxy")
    saved = {name: sys.modules.get(name) for name in names}
    sys.path.insert(0, egress)
    for name in names:
        sys.modules.pop(name, None)
    try:
        import events as egress_events
        import policy as egress_policy
        import proxy as egress_proxy

        return egress_events, egress_policy, egress_proxy
    finally:
        for name in names:
            sys.modules.pop(name, None)
            if saved[name] is not None:
                sys.modules[name] = saved[name]
        sys.path.pop(0)


_events, _policy, _proxy = _load_egress()
Audit, build_event, log_row = _events.Audit, _events.build_event, _events.log_row
Policy, blocked_address = _policy.Policy, _policy.blocked_address
handle_client, parse_request = _proxy.handle_client, _proxy.parse_request

POLICY = ROOT / "personal-assistant/lar/network_policy.yaml"


def _policy(tmp_path: Path, service: str, **kwargs) -> Policy:
    secret = tmp_path / "secrets"
    secret.mkdir(exist_ok=True)
    (secret / service).write_text("s3cret-value\n", encoding="utf-8")
    return Policy.load(
        POLICY,
        secret_dirs=[secret],
        extra_ip_map={"127.0.0.1": service},
        probe=kwargs.get("probe", lambda: "203.0.113.9"),
        baseline=kwargs.get("baseline", "198.51.100.8"),
        resolve=kwargs.get("resolve", lambda host: ["8.8.8.8"]),
    )


def _auth(service: str, password: str = "s3cret-value") -> str:
    token = base64.b64encode(f"{service}:{password}".encode()).decode()
    return f"Proxy-Authorization: Basic {token}"


def test_blocked_ranges_cover_the_roadmap_list():
    for value in (
        "10.1.2.3",
        "172.20.0.9",
        "192.168.1.9",
        "127.0.0.1",
        "169.254.1.1",
        "100.64.1.1",
        "fd7a:115c:a1e0::1",
        "::ffff:172.20.0.15",
    ):
        assert blocked_address(value), value
    assert not blocked_address("8.8.8.8")
    assert not blocked_address("2001:4860:4860::8888")


def test_allowlist_denies_without_a_route(tmp_path: Path):
    policy = _policy(tmp_path, "litellm")
    decision = policy.decide(
        peer_ip="127.0.0.1",
        username="litellm",
        password="s3cret-value",
        host="evil.example",
        port=443,
        scheme="https",
    )
    assert decision.decision == "deny"
    assert decision.open_route is False
    assert decision.pin_ip is None


def test_allowlisted_host_warns_for_non_eu_and_opens(tmp_path: Path):
    policy = _policy(tmp_path, "litellm")
    decision = policy.decide(
        peer_ip="127.0.0.1",
        username="litellm",
        password="s3cret-value",
        host="api.openai.com",
        port=443,
        scheme="https",
    )
    assert decision.decision == "warn"
    assert decision.rule_id == "non-eu-vendor"
    assert decision.open_route is True
    assert decision.pin_ip == "8.8.8.8"


def test_unknown_caller_and_bad_credential_are_407(tmp_path: Path):
    policy = _policy(tmp_path, "litellm")
    unknown = policy.decide(
        peer_ip="172.20.0.99",
        username="litellm",
        password="s3cret-value",
        host="api.openai.com",
        port=443,
        scheme="https",
    )
    wrong = policy.decide(
        peer_ip="127.0.0.1",
        username="litellm",
        password="nope",
        host="api.openai.com",
        port=443,
        scheme="https",
    )
    missing = policy.decide(
        peer_ip="127.0.0.1",
        username=None,
        password=None,
        host="api.openai.com",
        port=443,
        scheme="https",
    )
    placeholder = Policy.load(
        POLICY,
        secret_dirs=[tmp_path],
        extra_ip_map={"127.0.0.1": "litellm"},
        probe=lambda: "203.0.113.9",
        baseline="198.51.100.8",
        resolve=lambda host: ["8.8.8.8"],
    )
    (tmp_path / "egress_litellm").write_text("placeholder\n", encoding="utf-8")
    refused = placeholder.decide(
        peer_ip="127.0.0.1",
        username="litellm",
        password="placeholder",
        host="api.openai.com",
        port=443,
        scheme="https",
    )
    for decision in (unknown, wrong, missing, refused):
        assert decision.status == 407
        assert decision.open_route is False


def test_plain_http_is_refused(tmp_path: Path):
    policy = _policy(tmp_path, "mcp_fetch")
    decision = policy.decide(
        peer_ip="127.0.0.1",
        username="mcp_fetch",
        password="s3cret-value",
        host="example.com",
        port=80,
        scheme="http",
    )
    assert decision.decision == "deny"
    assert decision.rule_id == "no-cleartext"
    assert decision.open_route is False


def test_fetchers_refuse_private_and_rebinding(tmp_path: Path):
    cases = {
        "n8n": ["172.20.0.15"],
        "evil.example": ["172.20.0.9"],
        "rebind.example": ["8.8.8.8", "172.20.0.9"],
        "tailnet.example.ts.net": ["100.64.0.5"],
    }

    def resolve(host: str) -> list[str]:
        return cases[host]

    policy = _policy(tmp_path, "mcp_fetch", resolve=resolve)
    for host, port in (("n8n", 5678), ("evil.example", 443), ("rebind.example", 443), ("tailnet.example.ts.net", 443)):
        decision = policy.decide(
            peer_ip="127.0.0.1",
            username="mcp-fetch",
            password="s3cret-value",
            host=host,
            port=port,
            scheme="https",
        )
        assert decision.open_route is False, host
        assert decision.decision == "deny"


def test_public_fetch_opens_only_when_the_path_is_the_tunnel(tmp_path: Path):
    opened = _policy(tmp_path, "mcp_fetch")
    allow = opened.decide(
        peer_ip="127.0.0.1",
        username="mcp_fetch",
        password="s3cret-value",
        host="example.com",
        port=443,
        scheme="https",
    )
    assert allow.open_route is True
    held = _policy(tmp_path, "mcp_fetch", probe=lambda: None)
    hold = held.decide(
        peer_ip="127.0.0.1",
        username="mcp_fetch",
        password="s3cret-value",
        host="example.com",
        port=443,
        scheme="https",
    )
    assert hold.decision == "hold"
    assert hold.open_route is False
    direct = _policy(tmp_path, "mcp_fetch", probe=lambda: "198.51.100.8", baseline="198.51.100.8")
    isp = direct.decide(
        peer_ip="127.0.0.1",
        username="mcp_fetch",
        password="s3cret-value",
        host="example.com",
        port=443,
        scheme="https",
    )
    assert isp.decision == "hold"
    assert isp.open_route is False


def test_owner_degrade_does_not_apply_without_an_owner_initiator(tmp_path: Path):
    policy = _policy(tmp_path, "litellm", probe=lambda: None)
    anonymous = policy.decide(
        peer_ip="127.0.0.1",
        username="litellm",
        password="s3cret-value",
        host="api.openai.com",
        port=443,
        scheme="https",
        initiator=None,
    )
    owner = policy.decide(
        peer_ip="127.0.0.1",
        username="litellm",
        password="s3cret-value",
        host="api.openai.com",
        port=443,
        scheme="https",
        initiator="owner",
    )
    assert anonymous.open_route is False
    assert owner.open_route is True
    assert owner.decision == "warn"


def test_sandbox_is_a_single_portal_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LAR_SANDBOX_PORTAL_HOST", "portal.example")
    policy = _policy(tmp_path, "lar_sandbox")
    allow = policy.decide(
        peer_ip="127.0.0.1",
        username="lar_sandbox",
        password="s3cret-value",
        host="portal.example",
        port=443,
        scheme="https",
    )
    other = policy.decide(
        peer_ip="127.0.0.1",
        username="lar_sandbox",
        password="s3cret-value",
        host="elsewhere.example",
        port=443,
        scheme="https",
    )
    assert allow.open_route is True
    assert other.open_route is False
    monkeypatch.setenv("LAR_SANDBOX_PORTAL_HOST", "one.example,two.example")
    broad = _policy(tmp_path, "lar_sandbox")
    both = broad.decide(
        peer_ip="127.0.0.1",
        username="lar_sandbox",
        password="s3cret-value",
        host="one.example",
        port=443,
        scheme="https",
    )
    assert both.open_route is False


def test_log_and_event_are_content_free(tmp_path: Path):
    policy = _policy(tmp_path, "mcp_fetch")
    decision = policy.decide(
        peer_ip="127.0.0.1",
        username="mcp_fetch",
        password="s3cret-value",
        host="example.com",
        port=443,
        scheme="https",
    )
    row = log_row(decision)
    assert set(row) == {"host", "port", "caller", "decision", "egress_path"}
    log_path = tmp_path / "connections.log"
    audit = Audit(log_path, "")
    audit.record(decision)
    audit.record(decision)
    text = log_path.read_text(encoding="utf-8")
    assert "/secret" not in text
    assert "s3cret-value" not in text
    assert audit.events == []
    named = Audit(log_path, "sebastian")
    named.record(decision)
    named.record(decision)
    assert len(named.events) == 1
    event = named.events[0]
    assert event["data"] == {}
    assert event["namespace"] == "sebastian"
    assert event["type"] == "lar.net.request.classified"
    store = {}
    schema_root = ROOT / "personal-assistant/lar/schemas"
    for path in schema_root.rglob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if "$id" in data:
            store[data["$id"]] = data
    envelope = store["lar://schemas/envelope/1"]
    data_schema = store["lar://schemas/events/lar.net.request.classified/1"]
    resolver = RefResolver.from_schema(envelope, store=store)
    jsonschema.Draft202012Validator(envelope, resolver=resolver).validate(event)
    jsonschema.Draft202012Validator(data_schema, resolver=resolver).validate(event["data"])
    assert build_event(decision, "") is None
    assert build_event(decision, " ") is None


def test_request_parser_drops_the_path():
    header = (
        "GET http://example.com/secret/body HTTP/1.1\r\n"
        "Host: example.com\r\n"
        f"{_auth('mcp_fetch')}\r\n"
        "\r\n"
    ).encode()
    method, host, port, scheme, _auth_header = parse_request(header)
    assert method == "GET"
    assert host == "example.com"
    assert port == 80
    assert scheme == "http"
    assert "secret" not in host


def test_denied_traffic_does_not_get_an_egress_route(tmp_path: Path):
    policy = _policy(tmp_path, "mcp_fetch", resolve=lambda host: ["172.20.0.15"] if host == "n8n" else ["8.8.8.8"])
    dials: list[tuple[str, int]] = []

    async def dialer(ip: str, port: int):
        dials.append((ip, port))
        raise AssertionError("denied traffic must not be dialed")

    async def scenario(payload: bytes) -> None:
        loop = asyncio.get_running_loop()
        incoming: asyncio.Future = loop.create_future()

        async def on_client(reader, writer):
            if not incoming.done():
                incoming.set_result((reader, writer))

        server = await asyncio.start_server(on_client, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        _reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(payload)
        await writer.drain()
        remote_reader, remote_writer = await incoming
        audit = Audit(tmp_path / "live.log", "sebastian")
        await handle_client(remote_reader, remote_writer, policy, audit, dialer)
        writer.close()
        server.close()
        await server.wait_closed()
        text = (tmp_path / "live.log").read_text(encoding="utf-8")
        assert "/secret" not in text

    denied = (
        "CONNECT n8n:5678 HTTP/1.1\r\n"
        f"{_auth('mcp_fetch')}\r\n"
        "\r\n"
    ).encode()
    clear = (
        "GET http://example.com/secret HTTP/1.1\r\n"
        f"{_auth('mcp_fetch')}\r\n"
        "\r\n"
    ).encode()
    asyncio.run(scenario(denied))
    asyncio.run(scenario(clear))
    assert dials == []


def test_allowed_traffic_dials_the_pinned_address(tmp_path: Path):
    policy = _policy(tmp_path, "mcp_fetch")
    dials: list[tuple[str, int]] = []

    async def once() -> None:
        import socket

        loop = asyncio.get_running_loop()
        incoming: asyncio.Future = loop.create_future()
        dialed = loop.create_future()

        async def dialer(ip: str, port: int):
            dials.append((ip, port))
            if not dialed.done():
                dialed.set_result((ip, port))
            left, right = socket.socketpair()
            left.setblocking(False)
            right.close()
            reader = asyncio.StreamReader()
            protocol = asyncio.StreamReaderProtocol(reader)
            transport, _ = await loop.create_connection(lambda: protocol, sock=left)
            writer = asyncio.StreamWriter(transport, protocol, reader, loop)
            return reader, writer

        async def on_client(reader, writer):
            incoming.set_result((reader, writer))

        server = await asyncio.start_server(on_client, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        client_reader, writer = await asyncio.open_connection("127.0.0.1", port)
        payload = (
            "CONNECT example.com:443 HTTP/1.1\r\n"
            f"{_auth('mcp_fetch')}\r\n"
            "\r\n"
        ).encode()
        writer.write(payload)
        await writer.drain()
        remote_reader, remote_writer = await incoming
        audit = Audit(tmp_path / "allow.log", "sebastian")
        task = asyncio.create_task(handle_client(remote_reader, remote_writer, policy, audit, dialer))
        data = await asyncio.wait_for(client_reader.read(256), timeout=2)
        await asyncio.wait_for(dialed, timeout=2)
        assert b"200" in data
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        writer.close()
        remote_writer.close()
        server.close()

    import contextlib

    asyncio.run(once())
    assert dials == [("8.8.8.8", 443)]
