"""Workers and Pages."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from ..client import CloudflareAPIError
from ..context import Context
from ..registry import ACCOUNT, ZONE, ToolSpec

SCRIPT = {"type": "string", "description": "Worker (script) name"}


def _script_summary(s: dict[str, Any]) -> dict[str, Any]:
    obs = s.get("observability") or {}
    return {
        "name": s.get("id"),
        "modified_on": s.get("modified_on"),
        "compatibility_date": s.get("compatibility_date"),
        "usage_model": s.get("usage_model"),
        "handlers": s.get("handlers"),
        "has_assets": s.get("has_assets"),
        "observability": bool(obs.get("enabled")),
        "logpush": s.get("logpush"),
        "last_deployed_from": s.get("last_deployed_from"),
    }


async def list_workers(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    scripts = await ctx.client.get_result(f"/accounts/{account_id}/workers/scripts") or []
    return {"count": len(scripts), "workers": [_script_summary(s) for s in scripts]}


async def _safe(coro: Any) -> Any:
    try:
        return await coro
    except CloudflareAPIError as e:
        return {"error": str(e)}


async def get_worker(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    name = args["script_name"]
    base = f"/accounts/{account_id}/workers/scripts/{name}"
    settings, subdomain, secrets, domains, deployments = await asyncio.gather(
        ctx.client.get_result(f"{base}/settings"),
        _safe(ctx.client.get_result(f"{base}/subdomain")),
        _safe(ctx.client.get_result(f"{base}/secrets")),
        _safe(ctx.client.get_result(f"/accounts/{account_id}/workers/domains", {"service": name})),
        _safe(ctx.client.get_result(f"{base}/deployments")),
    )
    bindings = []
    for b in (settings or {}).get("bindings") or []:
        entry = {"name": b.get("name"), "type": b.get("type")}
        for key in (
            "namespace_id",
            "bucket_name",
            "id",
            "database_id",
            "queue_name",
            "index_name",
            "service",
            "class_name",
            "dataset",
        ):
            if b.get(key):
                entry[key] = b[key]
        if b.get("type") == "plain_text" and args.get("include_values"):
            entry["text"] = b.get("text")
        bindings.append(entry)
    out: dict[str, Any] = {
        "name": name,
        "compatibility_date": (settings or {}).get("compatibility_date"),
        "compatibility_flags": (settings or {}).get("compatibility_flags"),
        "usage_model": (settings or {}).get("usage_model"),
        "placement": (settings or {}).get("placement"),
        "observability": (settings or {}).get("observability"),
        "logpush": (settings or {}).get("logpush"),
        "tail_consumers": (settings or {}).get("tail_consumers"),
        "bindings": bindings,
        "secrets": [s.get("name") for s in secrets] if isinstance(secrets, list) else secrets,
        "workers_dev": subdomain,
        "custom_domains": [d.get("hostname") for d in domains] if isinstance(domains, list) else domains,
    }
    if isinstance(deployments, dict) and "deployments" in deployments:
        out["latest_deployments"] = (deployments.get("deployments") or [])[:3]
    if args.get("include_routes"):
        out["routes"] = await _routes_for(ctx, name)
    return out


async def _routes_for(ctx: Context, script: str | None) -> list[dict[str, Any]]:
    zones = await ctx.all_zones()
    gate = asyncio.Semaphore(8)

    async def one(zone: dict[str, Any]) -> list[dict[str, Any]]:
        async with gate:
            try:
                routes = await ctx.client.get_result(f"/zones/{zone['id']}/workers/routes") or []
            except CloudflareAPIError:
                return []
        return [
            {"zone": zone["name"], "pattern": r.get("pattern"), "script": r.get("script"), "id": r.get("id")}
            for r in routes
            if script is None or r.get("script") == script
        ]

    return [r for rs in await asyncio.gather(*(one(z) for z in zones)) for r in rs]


async def list_worker_routes(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    if args.get("zone_id"):
        zone_id = await ctx.zone_id(args["zone_id"])
        routes = await ctx.client.get_result(f"/zones/{zone_id}/workers/routes") or []
        return [{"pattern": r.get("pattern"), "script": r.get("script"), "id": r.get("id")} for r in routes]
    return await _routes_for(ctx, args.get("script_name"))


def _ms(hours: float) -> tuple[int, int]:
    now = int(time.time() * 1000)
    return now - int(hours * 3600 * 1000), now


async def query_worker_logs(ctx: Context, args: dict[str, Any]) -> Any:
    account_id = await ctx.account_id(args.get("account_id"))
    start, end = _ms(float(args.get("hours") or 1))
    filters = []
    if args.get("script_name"):
        filters.append(
            {"key": "$workers.scriptName", "operation": "eq", "type": "string", "value": args["script_name"]}
        )
    if args.get("errors_only"):
        filters.append({"key": "$metadata.level", "operation": "eq", "type": "string", "value": "error"})
    body: dict[str, Any] = {
        "queryId": "cloudflare-mcp-server",
        "timeframe": {"from": start, "to": end},
        "dry": True,
        "parameters": {"filters": filters},
    }
    if args.get("search"):
        body["parameters"]["needle"] = {"value": args["search"]}
    if args.get("group_by"):
        body["view"] = "calculations"
        body["parameters"]["calculations"] = [{"operator": "count"}]
        body["parameters"]["groupBys"] = [{"type": "string", "value": args["group_by"]}]
        body["ignoreSeries"] = True
    else:
        body["view"] = "events"
        body["limit"] = int(args.get("limit") or 20)
    envelope = await ctx.client.request(
        "POST", f"/accounts/{account_id}/workers/observability/telemetry/query", json=body
    )
    result = envelope.get("result") or {}
    if "events" in result:
        events = (result.get("events") or {}).get("events") or []
        return {"count": len(events), "events": events}
    counts = []
    for calc in result.get("calculations") or []:
        for agg in calc.get("aggregates") or []:
            counts.append({"group": agg.get("groupKey"), "count": agg.get("count", agg.get("value"))})
    counts.sort(key=lambda c: -(c["count"] or 0))
    return {"group_by": args["group_by"], "groups": len(counts), "counts": counts}


async def list_pages_projects(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    projects = await ctx.all_items(f"/accounts/{account_id}/pages/projects")
    out = []
    for p in projects:
        latest = p.get("latest_deployment") or {}
        stage = latest.get("latest_stage") or {}
        out.append(
            {
                "name": p.get("name"),
                "subdomain": p.get("subdomain"),
                "domains": p.get("domains"),
                "production_branch": p.get("production_branch"),
                "latest_deployment": {
                    "environment": latest.get("environment"),
                    "created_on": latest.get("created_on"),
                    "stage": stage.get("name"),
                    "status": stage.get("status"),
                    "branch": ((latest.get("deployment_trigger") or {}).get("metadata") or {}).get("branch"),
                }
                if latest
                else None,
            }
        )
    return out


async def list_pages_deployments(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    params = {"per_page": int(args.get("limit") or 10)}
    if args.get("env"):
        params["env"] = args["env"]
    deployments = (
        await ctx.client.get_result(
            f"/accounts/{account_id}/pages/projects/{args['project_name']}/deployments", params
        )
        or []
    )
    return [
        {
            "id": d.get("id"),
            "url": d.get("url"),
            "environment": d.get("environment"),
            "created_on": d.get("created_on"),
            "stage": (d.get("latest_stage") or {}).get("name"),
            "status": (d.get("latest_stage") or {}).get("status"),
            "branch": ((d.get("deployment_trigger") or {}).get("metadata") or {}).get("branch"),
            "commit": ((d.get("deployment_trigger") or {}).get("metadata") or {}).get("commit_message"),
        }
        for d in deployments
    ]


SPECS = [
    ToolSpec(
        name="list_workers",
        title="List Workers",
        group="workers",
        description="Every Worker in the account: last change, compatibility date, handlers, assets, observability.",
        properties={"account_id": ACCOUNT},
        handler=list_workers,
        endpoints=(("GET", "/accounts/{account_id}/workers/scripts"),),
    ),
    ToolSpec(
        name="get_worker",
        title="Worker details",
        group="workers",
        description=(
            "One Worker in full: bindings (KV, D1, R2, queues, services, ...; plain-text values only with "
            "include_values), secret names, compatibility settings, observability, workers.dev, custom "
            "domains, recent deployments, and with include_routes its routes in every zone."
        ),
        properties={
            "script_name": SCRIPT,
            "account_id": ACCOUNT,
            "include_routes": {"type": "boolean", "description": "Also list routes (reads every zone)"},
            "include_values": {"type": "boolean", "description": "Show plain-text variable values"},
        },
        required=("script_name",),
        handler=get_worker,
        endpoints=(
            ("GET", "/accounts/{account_id}/workers/scripts/{script_name}/settings"),
            ("GET", "/accounts/{account_id}/workers/scripts/{script_name}/subdomain"),
            ("GET", "/accounts/{account_id}/workers/scripts/{script_name}/secrets"),
            ("GET", "/accounts/{account_id}/workers/domains"),
            ("GET", "/accounts/{account_id}/workers/scripts/{script_name}/deployments"),
            ("GET", "/zones/{zone_id}/workers/routes"),
        ),
    ),
    ToolSpec(
        name="list_worker_routes",
        title="Worker routes",
        group="workers",
        description="Worker routes for one zone, or across every zone (optionally only one Worker's).",
        properties={"zone_id": ZONE, "script_name": SCRIPT},
        handler=list_worker_routes,
        endpoints=(("GET", "/zones/{zone_id}/workers/routes"), ("GET", "/zones")),
    ),
    ToolSpec(
        name="query_worker_logs",
        title="Worker logs",
        group="workers",
        description=(
            "Workers Logs (observability) for the last N hours: recent events for a Worker, only errors, "
            "or matching text; or counts grouped by a field such as $workers.scriptName or "
            "$workers.outcome. Needs observability on for the Worker."
        ),
        properties={
            "script_name": SCRIPT,
            "hours": {
                "type": "number",
                "minimum": 0.1,
                "maximum": 168,
                "description": "Look back this far (default 1)",
            },
            "errors_only": {"type": "boolean"},
            "search": {"type": "string", "description": "Only events whose message contains this"},
            "group_by": {
                "type": "string",
                "description": "Count events by this field instead of listing them",
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 200, "description": "Events (default 20)"},
            "account_id": ACCOUNT,
        },
        handler=query_worker_logs,
        endpoints=(("POST", "/accounts/{account_id}/workers/observability/telemetry/query"),),
    ),
    ToolSpec(
        name="list_pages_projects",
        title="Pages projects",
        group="pages",
        description="Pages projects with domains, production branch and the latest deployment's status.",
        properties={"account_id": ACCOUNT},
        handler=list_pages_projects,
        endpoints=(("GET", "/accounts/{account_id}/pages/projects"),),
    ),
    ToolSpec(
        name="list_pages_deployments",
        title="Pages deployments",
        group="pages",
        description="Recent deployments of a Pages project: status, stage, branch and commit message.",
        properties={
            "project_name": {"type": "string"},
            "env": {"type": "string", "enum": ["production", "preview"]},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "Default 10"},
            "account_id": ACCOUNT,
        },
        required=("project_name",),
        handler=list_pages_deployments,
        endpoints=(("GET", "/accounts/{account_id}/pages/projects/{project_name}/deployments"),),
    ),
]
