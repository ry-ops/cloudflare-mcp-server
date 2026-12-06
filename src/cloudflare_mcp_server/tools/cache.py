"""Cache purge."""

from __future__ import annotations

from typing import Any

from ..context import Context
from ..registry import ZONE, ToolSpec

URLS = {"type": "array", "items": {"type": "string"}}
KINDS = ("files", "tags", "hosts", "prefixes")


async def purge_cache(ctx: Context, args: dict[str, Any]) -> Any:
    zone_id = await ctx.zone_id(args["zone_id"])
    chosen = [k for k in KINDS if args.get(k)]
    if args.get("purge_everything"):
        if chosen:
            raise ValueError("purge_everything can't be combined with files, tags, hosts or prefixes")
        ctx.require_destructive("purge_everything")
        body: dict[str, Any] = {"purge_everything": True}
    elif not chosen:
        raise ValueError("Say what to purge: files, tags, hosts, prefixes, or purge_everything")
    elif len(chosen) > 1:
        raise ValueError(f"Purge one kind per call; got {', '.join(chosen)}")
    else:
        body = {chosen[0]: args[chosen[0]]}
    envelope = await ctx.client.request("POST", f"/zones/{zone_id}/purge_cache", json=body)
    return {"purged": body, "result": envelope.get("result")}


SPECS = [
    ToolSpec(
        name="purge_cache",
        endpoints=(("POST", "/zones/{zone_id}/purge_cache"),),
        title="Purge cache",
        group="cache",
        description=(
            "Purge cached content for a zone: specific URLs (files), cache tags, hosts or URL "
            "prefixes, one kind per call. purge_everything empties the whole zone's cache and needs "
            "CLOUDFLARE_ALLOW_DESTRUCTIVE=true."
        ),
        properties={
            "zone_id": ZONE,
            "files": {**URLS, "description": "Full URLs to purge, e.g. https://example.com/app.css"},
            "tags": {**URLS, "description": "Cache tags (Cache-Tag header values)"},
            "hosts": {**URLS, "description": "Hostnames, e.g. www.example.com"},
            "prefixes": {**URLS, "description": "URL prefixes without scheme, e.g. example.com/assets/"},
            "purge_everything": {"type": "boolean", "description": "Purge the whole zone's cache"},
        },
        required=("zone_id",),
        handler=purge_cache,
        read_only=False,
        destructive=True,
        idempotent=True,
    ),
]
