"""Streamable HTTP entry point with bearer-token roles.

MCP_AUTH_TOKENS maps bearer tokens to roles, e.g. "s3cret-a:read,s3cret-b:operator,s3cret-c:admin":

- read:     only tools that read (cf_api_request limited to GET), as with CLOUDFLARE_READ_ONLY
- operator: reads and writes, but never the destructive tools
- admin:    whatever the server's own settings allow

Each role gets its own MCP server, so a client only ever sees the tools its role may use.
"""

from __future__ import annotations

import contextlib
import hmac
import os
import sys
from collections.abc import AsyncIterator
from dataclasses import replace

from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.types import Receive, Scope, Send

from .config import Config
from .server import CloudflareMCPServer

ROLES = ("read", "operator", "admin")


def parse_tokens(raw: str | None) -> dict[str, str]:
    """token → role. Tokens must be at least 16 characters."""
    tokens: dict[str, str] = {}
    for item in (raw or "").split(","):
        item = item.strip()
        if not item:
            continue
        token, sep, role = item.rpartition(":")
        if not sep or role not in ROLES:
            raise ValueError(
                f"MCP_AUTH_TOKENS entries look like <token>:<{'|'.join(ROLES)}>; got one ending in {role!r}"
            )
        if len(token) < 16:
            raise ValueError("Each MCP_AUTH_TOKENS token must be at least 16 characters")
        tokens[token] = role
    if not tokens:
        raise ValueError("MCP_AUTH_TOKENS is empty: set at least one <token>:<role> to serve over HTTP")
    return tokens


def role_config(config: Config, role: str) -> Config:
    if role == "read":
        return replace(config, read_only=True, allow_destructive=False)
    if role == "operator":
        return replace(config, allow_destructive=False)
    return config


class RoleRouter:
    """ASGI app: checks the bearer token and hands the request to that role's MCP session manager."""

    def __init__(self, tokens: dict[str, str], managers: dict[str, StreamableHTTPSessionManager]) -> None:
        self.tokens = [(t.encode(), r) for t, r in tokens.items()]
        self.managers = managers

    def role_for(self, header: str | None) -> str | None:
        if not header or not header.lower().startswith("bearer "):
            return None
        given = header[7:].strip().encode()
        role = None
        for token, r in self.tokens:
            if hmac.compare_digest(given, token):  # check every token: no early exit timing
                role = r
        return role

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers") or []}
        role = self.role_for(headers.get("authorization"))
        if role is None:
            response = JSONResponse(
                {"error": "unauthorized"},
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer realm="cloudflare-mcp-server"'},
            )
            await response(scope, receive, send)
            return
        await self.managers[role].handle_request(scope, receive, send)


def build_app(config: Config, tokens: dict[str, str], **server_kwargs: object) -> Starlette:
    roles = sorted(set(tokens.values()))
    servers = {role: CloudflareMCPServer(config=role_config(config, role), **server_kwargs) for role in roles}
    managers = {
        role: StreamableHTTPSessionManager(app=s.server, stateless=True, json_response=True)
        for role, s in servers.items()
    }
    router = RoleRouter(tokens, managers)

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        async with contextlib.AsyncExitStack() as stack:
            for manager in managers.values():
                await stack.enter_async_context(manager.run())
            try:
                yield
            finally:
                for s in servers.values():
                    await s.cleanup()

    async def health(_: Request) -> Response:
        return JSONResponse({"ok": True})

    app = Starlette(routes=[Route("/healthz", health), Mount("/mcp", app=router)], lifespan=lifespan)
    app.state.servers = servers
    return app


def main() -> None:
    try:
        config = Config.from_env()
        tokens = parse_tokens(os.environ.get("MCP_AUTH_TOKENS"))
        app = build_app(config, tokens)
    except ValueError as e:
        print(f"cloudflare-mcp-server-http: {e}", file=sys.stderr)
        sys.exit(1)
    import uvicorn

    host = os.environ.get("MCP_HOST", "127.0.0.1")
    port = int(os.environ.get("MCP_PORT", "8000"))
    roles = ", ".join(sorted(set(tokens.values())))
    print(f"cloudflare-mcp-server-http on http://{host}:{port}/mcp (roles: {roles})", file=sys.stderr)
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
