"""HTTP transport security: bearer token and Host allow-list (security.py)."""

import pytest
from mcp.server.fastmcp import FastMCP
from starlette.testclient import TestClient

import security

TOKEN = "a" * 64

INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def test_load_mcp_token():
    assert security.load_mcp_token({}) is None
    assert security.load_mcp_token({"WHATSAPP_MCP_TOKEN": "  "}) is None
    assert security.load_mcp_token({"WHATSAPP_MCP_TOKEN": f" {TOKEN} "}) == TOKEN
    with pytest.raises(ValueError, match="too short"):
        security.load_mcp_token({"WHATSAPP_MCP_TOKEN": "short"})


def test_load_mcp_token_from_file(tmp_path):
    f = tmp_path / "mcp_token"
    f.write_text(TOKEN + "\n")
    assert security.load_mcp_token({"WHATSAPP_MCP_TOKEN_FILE": str(f)}) == TOKEN


def test_token_file_errors_fail_closed(tmp_path):
    with pytest.raises(ValueError, match="cannot be read"):
        security.load_mcp_token({"WHATSAPP_MCP_TOKEN_FILE": str(tmp_path / "missing")})
    empty = tmp_path / "empty"
    empty.write_text("  \n")
    with pytest.raises(ValueError, match="is empty"):
        security.load_mcp_token({"WHATSAPP_MCP_TOKEN_FILE": str(empty)})
    short = tmp_path / "short"
    short.write_text("short")
    with pytest.raises(ValueError, match="too short"):
        security.load_mcp_token({"WHATSAPP_MCP_TOKEN_FILE": str(short)})


def test_token_and_token_file_are_exclusive(tmp_path):
    f = tmp_path / "mcp_token"
    f.write_text(TOKEN)
    with pytest.raises(ValueError, match="not both"):
        security.load_mcp_token({"WHATSAPP_MCP_TOKEN": TOKEN, "WHATSAPP_MCP_TOKEN_FILE": str(f)})


@pytest.mark.parametrize("host", ["0.0.0.0", "192.0.2.10", "::"])
def test_non_loopback_bind_requires_token(host):
    with pytest.raises(ValueError, match="WHATSAPP_MCP_TOKEN"):
        security.check_bind_is_safe(host, None)
    security.check_bind_is_safe(host, TOKEN)


def test_loopback_bind_without_token_is_allowed():
    security.check_bind_is_safe("127.0.0.1", None)


@pytest.mark.parametrize(
    ("header", "ok"),
    [
        (f"Bearer {TOKEN}", True),
        (f"bearer {TOKEN}", True),
        (f"Bearer  {TOKEN} ", True),
        (f"Bearer {TOKEN}x", False),
        (f"Basic {TOKEN}", False),
        (TOKEN, False),
        ("", False),
        (None, False),
    ],
)
def test_token_matches(header, ok):
    assert security.token_matches(header, TOKEN) is ok


def test_build_transport_security():
    settings = security.build_transport_security(
        {"WHATSAPP_MCP_ALLOWED_HOSTS": "WA.Example.com, lan:8765", "WHATSAPP_MCP_ALLOWED_ORIGINS": "https://claude.ai"}
    )
    assert settings.enable_dns_rebinding_protection
    assert "wa.example.com" in settings.allowed_hosts
    assert "wa.example.com:*" in settings.allowed_hosts
    assert "lan:8765" in settings.allowed_hosts
    assert "lan:8765:*" not in settings.allowed_hosts
    assert "127.0.0.1:*" in settings.allowed_hosts
    assert "https://claude.ai" in settings.allowed_origins


@pytest.fixture
def client():
    server = FastMCP("test")

    @server.tool()
    def ping() -> str:
        return "pong"

    server.settings.transport_security = security.build_transport_security(
        {"WHATSAPP_MCP_ALLOWED_HOSTS": "wa.example.com"}
    )
    app = security.BearerTokenMiddleware(server.streamable_http_app(), TOKEN)
    with TestClient(app, base_url="https://wa.example.com") as c:
        yield c


def test_http_without_token_is_401(client):
    r = client.post("/mcp", json=INIT, headers=HEADERS)
    assert r.status_code == 401
    assert r.headers["www-authenticate"].startswith("Bearer")


def test_http_with_wrong_token_is_401(client):
    r = client.post("/mcp", json=INIT, headers={**HEADERS, "Authorization": "Bearer " + "b" * 64})
    assert r.status_code == 401


def test_http_with_token_and_allowed_host_initializes(client):
    r = client.post("/mcp", json=INIT, headers={**HEADERS, "Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200, r.text
    assert "serverInfo" in r.text


def test_http_with_token_but_unknown_host_is_rejected(client):
    r = client.post(
        "/mcp", json=INIT, headers={**HEADERS, "Authorization": f"Bearer {TOKEN}", "Host": "evil.example.com"}
    )
    assert r.status_code == 421


def test_middleware_requires_token():
    with pytest.raises(ValueError):
        security.BearerTokenMiddleware(lambda *a: None, "")


def test_main_refuses_public_bind_without_token(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    env = {k: v for k, v in os.environ.items() if not k.startswith("WHATSAPP_")}
    env.update({"WHATSAPP_MCP_TRANSPORT": "http", "WHATSAPP_MCP_HOST": "0.0.0.0", "WHATSAPP_MCP_PORT": "18999"})
    main_py = Path(__file__).resolve().parent.parent / "main.py"
    proc = subprocess.run([sys.executable, str(main_py)], env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode != 0
    assert "WHATSAPP_MCP_TOKEN" in proc.stderr
