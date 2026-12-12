"""HTTP transport security for the MCP server.

Two layers, both required when the server listens beyond loopback:

1. Bearer token. Every HTTP request must carry ``Authorization: Bearer
   <WHATSAPP_MCP_TOKEN>``, compared in constant time. Without a token the
   server refuses to start on a non-loopback address (fail closed).
2. Host / Origin allow-list (DNS-rebinding protection from the MCP SDK).
   FastMCP freezes a loopback-only allow-list when the server object is
   created with the default host, so a reverse-proxied hostname would be
   rejected with 421. ``build_transport_security`` rebuilds it from
   ``WHATSAPP_MCP_ALLOWED_HOSTS`` / ``WHATSAPP_MCP_ALLOWED_ORIGINS``.
"""

from __future__ import annotations

import hmac
import os
from collections.abc import Mapping

from mcp.server.transport_security import TransportSecuritySettings

MIN_TOKEN_LENGTH = 32
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

_LOOPBACK_ALLOWED_HOSTS = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
_LOOPBACK_ALLOWED_ORIGINS = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]


def _split(value: str | None) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def load_mcp_token(env: Mapping[str, str] = os.environ) -> str | None:
    """Return the client token, or None when none is configured. Rejects weak tokens.

    ``WHATSAPP_MCP_TOKEN`` holds the token itself; ``WHATSAPP_MCP_TOKEN_FILE``
    names a file holding it (a mounted secret), which keeps the token out of
    the container environment that ``docker inspect`` shows. Setting both is
    an error. A configured file that cannot be read stops the server: failing
    open would mean serving without authentication.
    """
    token = (env.get("WHATSAPP_MCP_TOKEN") or "").strip()
    token_file = (env.get("WHATSAPP_MCP_TOKEN_FILE") or "").strip()
    if token and token_file:
        raise ValueError("Set WHATSAPP_MCP_TOKEN or WHATSAPP_MCP_TOKEN_FILE, not both")
    if token_file:
        try:
            with open(token_file, encoding="utf-8") as fh:
                token = fh.read().strip()
        except OSError as exc:
            raise ValueError(f"WHATSAPP_MCP_TOKEN_FILE={token_file!r} cannot be read: {exc.strerror}") from None
        if not token:
            raise ValueError(f"WHATSAPP_MCP_TOKEN_FILE={token_file!r} is empty")
    if not token:
        return None
    if len(token) < MIN_TOKEN_LENGTH:
        raise ValueError(
            f"WHATSAPP_MCP_TOKEN is too short ({len(token)} chars); use at least {MIN_TOKEN_LENGTH}, "
            "e.g. `openssl rand -hex 32`"
        )
    return token


def check_bind_is_safe(host: str, token: str | None) -> None:
    """Refuse to expose the server beyond loopback without a token."""
    if host not in LOOPBACK_HOSTS and not token:
        raise ValueError(
            f"WHATSAPP_MCP_HOST={host!r} exposes the server beyond loopback; set WHATSAPP_MCP_TOKEN "
            "(clients then send `Authorization: Bearer <token>`)"
        )


def build_transport_security(env: Mapping[str, str] = os.environ) -> TransportSecuritySettings:
    """Loopback plus the configured public hostnames and origins."""
    hosts = list(_LOOPBACK_ALLOWED_HOSTS)
    for host in _split(env.get("WHATSAPP_MCP_ALLOWED_HOSTS")):
        host = host.lower()
        hosts.append(host)
        # A proxy on the default port sends the bare name; accept any explicit port too.
        if not host.endswith(":*") and not host.rsplit(":", 1)[-1].isdigit():
            hosts.append(f"{host}:*")
    origins = list(_LOOPBACK_ALLOWED_ORIGINS) + _split(env.get("WHATSAPP_MCP_ALLOWED_ORIGINS"))
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=origins,
    )


def token_matches(header_value: str | None, expected: str) -> bool:
    """Constant-time check of an ``Authorization`` header value."""
    if not header_value:
        return False
    scheme, _, presented = header_value.partition(" ")
    if scheme.lower() != "bearer":
        return False
    return hmac.compare_digest(presented.strip().encode(), expected.encode())


class BearerTokenMiddleware:
    """Pure ASGI middleware: 401 for any HTTP request without the token.

    Lifespan and other non-HTTP scopes pass straight through so the MCP
    session manager still starts and stops normally.
    """

    def __init__(self, app, token: str):
        if not token:
            raise ValueError("BearerTokenMiddleware needs a token")
        self.app = app
        self._token = token

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        header = None
        for name, value in scope.get("headers") or []:
            if name == b"authorization":
                header = value.decode("latin-1")
                break
        if token_matches(header, self._token):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        body = b'{"error":"unauthorized"}'
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"www-authenticate", b'Bearer realm="whatsapp-mcp"'),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
