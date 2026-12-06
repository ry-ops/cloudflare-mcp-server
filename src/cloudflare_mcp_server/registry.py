"""Tool definitions: the MCP schema, safety flags and the function that runs each tool."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from mcp.types import Tool, ToolAnnotations

if TYPE_CHECKING:
    from .context import Context

Handler = Callable[["Context", dict[str, Any]], Awaitable[Any]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    properties: dict[str, Any]
    handler: Handler
    required: tuple[str, ...] = ()
    read_only: bool = True
    destructive: bool = False
    # gated: the whole tool is hidden unless CLOUDFLARE_ALLOW_DESTRUCTIVE is on.
    gated: bool = False
    # available_read_only: a write-capable tool that stays listed in read-only mode because its
    # reads still work (cf_api_request); the handler refuses the writes.
    available_read_only: bool = False
    idempotent: bool = False
    title: str | None = None
    group: str = "core"
    extra_schema: dict[str, Any] = field(default_factory=dict)
    # The REST operations this tool calls, as (METHOD, path template). A test checks each one
    # exists in the bundled spec and isn't deprecated.
    endpoints: tuple[tuple[str, str], ...] = ()

    @property
    def input_schema(self) -> dict[str, Any]:
        schema: dict[str, Any] = {
            "type": "object",
            "properties": self.properties,
            "additionalProperties": False,
        }
        if self.required:
            schema["required"] = list(self.required)
        schema.update(self.extra_schema)
        return schema

    def to_tool(self) -> Tool:
        return Tool(
            name=self.name,
            title=self.title,
            description=self.description,
            input_schema=self.input_schema,
            annotations=ToolAnnotations(
                title=self.title,
                read_only_hint=self.read_only,
                destructive_hint=False if self.read_only else self.destructive,
                idempotent_hint=True if self.read_only else self.idempotent,
                open_world_hint=True,
            ),
        )


# Shared schema fragments.
ZONE = {
    "type": "string",
    "description": "Zone ID (32 hex characters) or the zone's domain name, e.g. example.com",
}
ACCOUNT = {
    "type": "string",
    "description": (
        "Account ID or account name. Defaults to CLOUDFLARE_ACCOUNT_ID, or to the only account the "
        "token can reach"
    ),
}
PAGE = {"type": "integer", "minimum": 1, "description": "Page number (default 1)"}
ALL_PAGES = {
    "type": "boolean",
    "description": "Read every page, up to CLOUDFLARE_MAX_ITEMS items (default 1000)",
}

HEX32 = re.compile(r"^[0-9a-f]{32}$")


def per_page(maximum: int, default: int) -> dict[str, Any]:
    return {
        "type": "integer",
        "minimum": 1,
        "maximum": maximum,
        "description": f"Items per page (default {default}, max {maximum})",
    }


def check_args(spec: ToolSpec, args: dict[str, Any]) -> None:
    """Required arguments and unknown names, checked before any API call."""
    missing = [k for k in spec.required if args.get(k) in (None, "")]
    if missing:
        raise ValueError(f"{spec.name} needs: {', '.join(missing)}")
    unknown = sorted(set(args) - set(spec.properties))
    if unknown:
        raise ValueError(
            f"{spec.name} doesn't take: {', '.join(unknown)}. "
            f"It takes: {', '.join(spec.properties) or 'no arguments'}"
        )
