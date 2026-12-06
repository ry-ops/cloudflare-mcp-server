"""Zones (domains)."""

from __future__ import annotations

from typing import Any

from ..context import Context
from ..registry import ALL_PAGES, PAGE, ZONE, ToolSpec, per_page


async def list_zones(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    params = ctx.pick(args, "name", "status", "page", "per_page")
    if args.get("account_id"):
        params["account.id"] = args["account_id"]
    result = await ctx.client.list_pages(
        "/zones", params, all_pages=bool(args.get("all_pages")), max_items=ctx.config.max_items
    )
    result["items"] = [_zone_summary(z) for z in result["items"]]
    return result


def _zone_summary(z: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": z.get("id"),
        "name": z.get("name"),
        "status": z.get("status"),
        "paused": z.get("paused"),
        "type": z.get("type"),
        "plan": (z.get("plan") or {}).get("name"),
        "account": (z.get("account") or {}).get("name"),
        "name_servers": z.get("name_servers"),
    }


async def get_zone(ctx: Context, args: dict[str, Any]) -> Any:
    zone_id = await ctx.zone_id(args["zone_id"])
    return await ctx.client.get_result(f"/zones/{zone_id}")


SPECS = [
    ToolSpec(
        name="list_zones",
        endpoints=(("GET", "/zones"),),
        title="List zones",
        group="zones",
        description=(
            "List zones (domains) the token can see: ID, name, status, plan and name servers. "
            "Filter by name, status or account."
        ),
        properties={
            "name": {"type": "string", "description": "Exact zone name, e.g. example.com"},
            "status": {
                "type": "string",
                "description": "Zone status: initializing, pending, active or moved",
            },
            "account_id": {"type": "string", "description": "Only zones in this account"},
            "page": PAGE,
            "per_page": per_page(50, 20),
            "all_pages": ALL_PAGES,
        },
        handler=list_zones,
    ),
    ToolSpec(
        name="get_zone",
        endpoints=(("GET", "/zones/{zone_id}"),),
        title="Get zone",
        group="zones",
        description="Full details of one zone, by ID or by domain name.",
        properties={"zone_id": ZONE},
        required=("zone_id",),
        handler=get_zone,
    ),
]
