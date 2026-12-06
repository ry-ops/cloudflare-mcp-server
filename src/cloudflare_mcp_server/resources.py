"""MCP resources: read-only views of the account the client can attach as context."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from .client import CloudflareAPIError
from .context import Context
from .tools.security import read_settings

STATIC = [
    ("cloudflare://accounts", "accounts", "Accounts this token can reach"),
    ("cloudflare://zones", "zones", "Every zone: name, status, plan, name servers"),
    ("cloudflare://inventory", "inventory", "Everything in the account, one line per resource"),
]
TEMPLATES = [
    (
        "cloudflare://zone/{name}/summary",
        "zone summary",
        "One zone: settings that matter, DNS record counts, DNSSEC",
    ),
]


async def _try(coro: Any) -> Any:
    try:
        return await coro
    except CloudflareAPIError as e:
        return {"error": str(e)}


async def accounts(ctx: Context) -> Any:
    items = await ctx.all_items("/accounts")
    return [{"id": a.get("id"), "name": a.get("name"), "type": a.get("type")} for a in items]


async def zones(ctx: Context) -> Any:
    return [
        {
            "name": z.get("name"),
            "id": z.get("id"),
            "status": z.get("status"),
            "paused": z.get("paused"),
            "plan": (z.get("plan") or {}).get("name"),
            "name_servers": z.get("name_servers"),
            "account": (z.get("account") or {}).get("name"),
        }
        for z in await ctx.all_zones()
    ]


async def inventory(ctx: Context) -> Any:
    account_id = await ctx.account_id(None)
    base = f"/accounts/{account_id}"

    async def names(path: str, key: str, cursor: bool = False, unwrap: str | None = None) -> Any:
        if unwrap:
            result = await ctx.client.get_result(path, {"per_page": 1000}) or {}
            return [x.get(key) for x in result.get(unwrap) or []]
        if cursor:
            return [x.get(key) for x in await ctx.client.get_result(path) or []]
        return [x.get(key) for x in await ctx.all_items(path)]

    parts = {
        "zones": names("/zones", "name"),
        "workers": names(f"{base}/workers/scripts", "id", cursor=True),
        "pages_projects": names(f"{base}/pages/projects", "name"),
        "kv_namespaces": names(f"{base}/storage/kv/namespaces", "title"),
        "d1_databases": names(f"{base}/d1/database", "name"),
        "r2_buckets": names(f"{base}/r2/buckets", "name", unwrap="buckets"),
        "queues": names(f"{base}/queues", "queue_name"),
        "vectorize_indexes": names(f"{base}/vectorize/v2/indexes", "name", cursor=True),
        "hyperdrive_configs": names(f"{base}/hyperdrive/configs", "name"),
        "ai_gateways": names(f"{base}/ai-gateway/gateways", "id"),
        "access_apps": names(f"{base}/access/apps", "name"),
        "tunnels": names(f"{base}/cfd_tunnel", "name"),
        "turnstile_widgets": names(f"{base}/challenges/widgets", "name"),
    }
    results = await asyncio.gather(*(_try(p) for p in parts.values()))
    out: dict[str, Any] = {"account_id": account_id}
    for key, value in zip(parts, results, strict=True):
        out[key] = (
            value
            if isinstance(value, dict)
            else {"count": len(value), "names": sorted(str(v) for v in value)}
        )
    return out


async def zone_summary(ctx: Context, name: str) -> Any:
    zone_id = await ctx.zone_id(name)
    zone, settings, dnssec, records = await asyncio.gather(
        ctx.client.get_result(f"/zones/{zone_id}"),
        read_settings(
            ctx,
            zone_id,
            (
                "ssl",
                "min_tls_version",
                "always_use_https",
                "security_level",
                "http3",
                "brotli",
                "development_mode",
            ),
        ),
        _try(ctx.client.get_result(f"/zones/{zone_id}/dnssec")),
        _try(ctx.all_items(f"/zones/{zone_id}/dns_records", {"per_page": 5000})),
    )
    counts: dict[str, int] = {}
    proxied = 0
    if isinstance(records, list):
        for r in records:
            counts[r.get("type")] = counts.get(r.get("type"), 0) + 1
            proxied += bool(r.get("proxied"))
    return {
        "name": zone.get("name"),
        "id": zone_id,
        "status": zone.get("status"),
        "plan": (zone.get("plan") or {}).get("name"),
        "name_servers": zone.get("name_servers"),
        "settings": settings[0],
        "dnssec": (dnssec or {}).get("status")
        if not (isinstance(dnssec, dict) and "error" in dnssec)
        else dnssec,
        "dns_records": {"by_type": counts, "proxied": proxied} if isinstance(records, list) else records,
    }


async def read(ctx: Context, uri: str) -> str:
    if uri == "cloudflare://accounts":
        data = await accounts(ctx)
    elif uri == "cloudflare://zones":
        data = await zones(ctx)
    elif uri == "cloudflare://inventory":
        data = await inventory(ctx)
    elif uri.startswith("cloudflare://zone/") and uri.endswith("/summary"):
        data = await zone_summary(ctx, uri[len("cloudflare://zone/") : -len("/summary")])
    else:
        raise ValueError(f"Unknown resource: {uri}")
    return json.dumps(data, indent=2, default=str)
