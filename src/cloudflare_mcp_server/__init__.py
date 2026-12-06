"""Cloudflare MCP Server: the Cloudflare API as MCP tools."""

from __future__ import annotations

import asyncio
import sys

from .config import Config
from .server import VERSION, CloudflareMCPServer

__all__ = ["CloudflareMCPServer", "Config", "VERSION", "main"]


async def _serve(config: Config) -> None:
    try:
        server = CloudflareMCPServer(config=config)
    except ValueError as e:
        print(f"cloudflare-mcp-server: {e}", file=sys.stderr)
        sys.exit(1)
    try:
        await server.run()
    finally:
        # Close the HTTP client in the same event loop that opened its connections.
        await server.cleanup()


def main() -> None:
    try:
        config = Config.from_env()
    except ValueError as e:
        print(f"cloudflare-mcp-server: {e}", file=sys.stderr)
        sys.exit(1)
    mode = (
        "read-only"
        if config.read_only
        else ("writes on, deletes on" if config.allow_destructive else "writes on, deletes off")
    )
    print(f"cloudflare-mcp-server {VERSION} ({mode})", file=sys.stderr)
    try:
        asyncio.run(_serve(config))
    except KeyboardInterrupt:
        pass
