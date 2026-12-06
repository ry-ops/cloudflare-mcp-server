"""DNS records."""

from __future__ import annotations

from typing import Any

from ..context import Context
from ..registry import ALL_PAGES, PAGE, ZONE, ToolSpec, per_page

RECORD_ID = {"type": "string", "description": "DNS record ID (from list_dns_records)"}
TYPE = {
    "type": "string",
    "description": "Record type: A, AAAA, CNAME, MX, TXT, NS, SRV, CAA, HTTPS, SVCB, PTR, DS, ...",
}
TTL = {
    "type": "integer",
    "description": "Time to live in seconds: 1 means automatic, otherwise 30-86400",
}
PROXIED = {
    "type": "boolean",
    "description": "Send traffic through Cloudflare (A, AAAA and CNAME only)",
}
PRIORITY = {"type": "integer", "minimum": 0, "maximum": 65535, "description": "Priority (MX, URI)"}
COMMENT = {"type": "string", "description": "A note on the record"}
TAGS = {
    "type": "array",
    "items": {"type": "string"},
    "description": "Tags as name:value strings (paid plans)",
}
DATA = {
    "type": "object",
    "description": (
        "Structured content for SRV, CAA, CERT, DNSKEY, DS, HTTPS, LOC, NAPTR, SMIMEA, SSHFP, "
        "SVCB, TLSA and URI records, instead of content"
    ),
}
SETTINGS = {
    "type": "object",
    "description": 'Record settings, e.g. {"flatten_cname": true} or {"ipv4_only": true}',
}

RECORD_FIELDS = (
    "type",
    "name",
    "content",
    "ttl",
    "proxied",
    "priority",
    "comment",
    "tags",
    "data",
    "settings",
)


async def list_dns_records(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    zone_id = await ctx.zone_id(args["zone_id"])
    params = ctx.pick(args, "type", "name", "content", "proxied", "search", "page", "per_page")
    if "name_contains" in args:
        params["name.contains"] = args["name_contains"]
    if "content_contains" in args:
        params["content.contains"] = args["content_contains"]
    return await ctx.client.list_pages(
        f"/zones/{zone_id}/dns_records",
        params,
        all_pages=bool(args.get("all_pages")),
        max_items=ctx.config.max_items,
    )


async def create_dns_record(ctx: Context, args: dict[str, Any]) -> Any:
    zone_id = await ctx.zone_id(args["zone_id"])
    if args.get("content") is None and args.get("data") is None:
        raise ValueError("create_dns_record needs content, or data for structured record types")
    body = ctx.pick(args, *RECORD_FIELDS)
    body.setdefault("ttl", 1)
    envelope = await ctx.client.request("POST", f"/zones/{zone_id}/dns_records", json=body)
    return envelope.get("result")


async def update_dns_record(ctx: Context, args: dict[str, Any]) -> Any:
    zone_id = await ctx.zone_id(args["zone_id"])
    body = ctx.pick(args, *RECORD_FIELDS)
    if not body:
        raise ValueError("update_dns_record needs at least one field to change: " + ", ".join(RECORD_FIELDS))
    # PATCH changes only the fields sent. PUT would reset everything else (proxied, ttl, comment).
    envelope = await ctx.client.request(
        "PATCH", f"/zones/{zone_id}/dns_records/{args['record_id']}", json=body
    )
    return envelope.get("result")


async def delete_dns_record(ctx: Context, args: dict[str, Any]) -> Any:
    ctx.require_destructive("delete_dns_record")
    zone_id = await ctx.zone_id(args["zone_id"])
    envelope = await ctx.client.request("DELETE", f"/zones/{zone_id}/dns_records/{args['record_id']}")
    return {"deleted": True, "result": envelope.get("result")}


SPECS = [
    ToolSpec(
        name="list_dns_records",
        endpoints=(("GET", "/zones/{zone_id}/dns_records"),),
        title="List DNS records",
        group="dns",
        description=(
            "List a zone's DNS records. Filter by exact type, name or content, by part of a name or "
            "content (name_contains, content_contains), by proxied, or with a free-text search."
        ),
        properties={
            "zone_id": ZONE,
            "type": TYPE,
            "name": {"type": "string", "description": "Exact full record name, e.g. www.example.com"},
            "name_contains": {"type": "string", "description": "Part of the record name"},
            "content": {"type": "string", "description": "Exact content, e.g. an IP address"},
            "content_contains": {"type": "string", "description": "Part of the content"},
            "proxied": {"type": "boolean", "description": "Only proxied (true) or DNS-only (false)"},
            "search": {"type": "string", "description": "Free text across name, content and comment"},
            "page": PAGE,
            "per_page": per_page(5000, 100),
            "all_pages": ALL_PAGES,
        },
        required=("zone_id",),
        handler=list_dns_records,
    ),
    ToolSpec(
        name="create_dns_record",
        endpoints=(("POST", "/zones/{zone_id}/dns_records"),),
        title="Create DNS record",
        group="dns",
        description=(
            "Create a DNS record. Give content for simple types (A, AAAA, CNAME, TXT, MX, NS, PTR) or "
            "data for structured ones (SRV, CAA, HTTPS, ...). TTL defaults to automatic."
        ),
        properties={
            "zone_id": ZONE,
            "type": TYPE,
            "name": {"type": "string", "description": "Record name: www, @ for the apex, or the full name"},
            "content": {"type": "string", "description": "Record content, e.g. 203.0.113.10"},
            "ttl": TTL,
            "proxied": PROXIED,
            "priority": PRIORITY,
            "comment": COMMENT,
            "tags": TAGS,
            "data": DATA,
            "settings": SETTINGS,
        },
        required=("zone_id", "type", "name"),
        handler=create_dns_record,
        read_only=False,
    ),
    ToolSpec(
        name="update_dns_record",
        endpoints=(("PATCH", "/zones/{zone_id}/dns_records/{dns_record_id}"),),
        title="Update DNS record",
        group="dns",
        description=(
            "Change a DNS record. Only the fields you pass change; everything else (proxied, TTL, "
            "comment, tags) stays as it is."
        ),
        properties={
            "zone_id": ZONE,
            "record_id": RECORD_ID,
            "type": TYPE,
            "name": {"type": "string", "description": "New record name"},
            "content": {"type": "string", "description": "New content"},
            "ttl": TTL,
            "proxied": PROXIED,
            "priority": PRIORITY,
            "comment": COMMENT,
            "tags": TAGS,
            "data": DATA,
            "settings": SETTINGS,
        },
        required=("zone_id", "record_id"),
        handler=update_dns_record,
        read_only=False,
        idempotent=True,
    ),
    ToolSpec(
        name="delete_dns_record",
        endpoints=(("DELETE", "/zones/{zone_id}/dns_records/{dns_record_id}"),),
        title="Delete DNS record",
        group="dns",
        description="Delete a DNS record. It takes effect at once and can't be undone.",
        properties={"zone_id": ZONE, "record_id": RECORD_ID},
        required=("zone_id", "record_id"),
        handler=delete_dns_record,
        read_only=False,
        destructive=True,
        gated=True,
        idempotent=True,
    ),
]
