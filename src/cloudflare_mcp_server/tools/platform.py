"""Workers AI, AI Gateway, Zero Trust, Email Routing, load balancing, registrar, audit logs,
account members and API tokens, and Radar."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

from ..client import CloudflareAPIError
from ..context import Context
from ..registry import ACCOUNT, ZONE, ToolSpec


async def search_ai_models(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    params = {k: args[k] for k in ("search", "task", "author") if args.get(k)}
    params["per_page"] = int(args.get("limit") or 20)
    params["hide_experimental"] = True
    models = await ctx.client.get_result(f"/accounts/{account_id}/ai/models/search", params) or []
    return [
        {
            "name": m.get("name"),
            "task": (m.get("task") or {}).get("name"),
            "description": (m.get("description") or "")[:200],
        }
        for m in models
    ]


async def run_ai_model(ctx: Context, args: dict[str, Any]) -> Any:
    account_id = await ctx.account_id(args.get("account_id"))
    envelope = await ctx.client.request(
        "POST", f"/accounts/{account_id}/ai/run/{args['model']}", json=args["input"]
    )
    return envelope.get("result")


async def list_ai_gateways(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    gateways = await ctx.all_items(f"/accounts/{account_id}/ai-gateway/gateways")
    keep = (
        "id",
        "created_at",
        "collect_logs",
        "cache_ttl",
        "rate_limiting_limit",
        "rate_limiting_interval",
        "authentication",
        "logpush",
    )
    return [{k: g.get(k) for k in keep} for g in gateways]


async def list_ai_gateway_logs(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    params: dict[str, Any] = {
        "per_page": int(args.get("limit") or 20),
        "order_by": "created_at",
        "order_by_direction": "desc",
    }
    for k in ("model", "provider", "success", "cached", "search"):
        if args.get(k) is not None:
            params[k] = args[k]
    return (
        await ctx.client.get_result(
            f"/accounts/{account_id}/ai-gateway/gateways/{args['gateway_id']}/logs", params
        )
        or []
    )


def _rule_kinds(rules: list[dict[str, Any]]) -> list[str]:
    return sorted({k for r in rules or [] for k in r})


async def list_access_apps(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    apps = await ctx.all_items(f"/accounts/{account_id}/access/apps")
    out = []
    for a in apps:
        out.append(
            {
                "id": a.get("id"),
                "name": a.get("name"),
                "type": a.get("type"),
                "domain": a.get("domain"),
                "session_duration": a.get("session_duration"),
                "policies": [
                    {
                        "name": p.get("name"),
                        "decision": p.get("decision"),
                        "include": _rule_kinds(p.get("include")),
                        "require": _rule_kinds(p.get("require")),
                        "exclude": _rule_kinds(p.get("exclude")),
                    }
                    for p in a.get("policies") or []
                ],
            }
        )
    return out


async def list_access_service_tokens(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    tokens = await ctx.all_items(f"/accounts/{account_id}/access/service_tokens")
    keep = ("id", "name", "client_id", "expires_at", "last_seen_at", "duration", "enabled")
    return [{k: t.get(k) for k in keep} for t in tokens]


async def list_tunnels(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    tunnels = await ctx.all_items(f"/accounts/{account_id}/cfd_tunnel", {"is_deleted": False})
    return [
        {
            "id": t.get("id"),
            "name": t.get("name"),
            "status": t.get("status"),
            "connections": len(t.get("connections") or []),
            "conns_active_at": t.get("conns_active_at"),
            "conns_inactive_at": t.get("conns_inactive_at"),
            "config_src": t.get("config_src") or (t.get("remote_config") and "cloudflare"),
        }
        for t in tunnels
    ]


async def list_gateway_rules(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    rules = await ctx.client.get_result(f"/accounts/{account_id}/gateway/rules") or []
    keep = (
        "id",
        "name",
        "action",
        "enabled",
        "filters",
        "precedence",
        "traffic",
        "identity",
        "device_posture",
    )
    return [{k: r.get(k) for k in keep if r.get(k) not in (None, "")} for r in rules]


async def get_email_routing(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    zone_id = await ctx.zone_id(args["zone_id"])
    settings = await ctx.client.get_result(f"/zones/{zone_id}/email/routing")
    try:
        rules = await ctx.client.get_result(f"/zones/{zone_id}/email/routing/rules")
    except CloudflareAPIError as e:
        rules = {"error": str(e)}
    try:
        dns = await ctx.client.get_result(f"/zones/{zone_id}/email/routing/dns")
    except CloudflareAPIError as e:
        dns = {"error": str(e)}
    return {
        "enabled": (settings or {}).get("enabled"),
        "status": (settings or {}).get("status"),
        "rules": rules,
        "required_dns": dns,
    }


async def list_load_balancers(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    out: dict[str, Any] = {}
    if args.get("zone_id"):
        zone_id = await ctx.zone_id(args["zone_id"])
        out["load_balancers"] = await ctx.client.get_result(f"/zones/{zone_id}/load_balancers") or []
    pools = await ctx.all_items(f"/accounts/{account_id}/load_balancers/pools")
    out["pools"] = [
        {
            "id": p.get("id"),
            "name": p.get("name"),
            "enabled": p.get("enabled"),
            "healthy": p.get("healthy"),
            "origins": [
                {
                    "name": o.get("name"),
                    "address": o.get("address"),
                    "enabled": o.get("enabled"),
                    "healthy": o.get("healthy"),
                }
                for o in p.get("origins") or []
            ],
        }
        for p in pools
    ]
    return out


async def list_registrar_domains(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    listed = await ctx.client.list_cursor(
        f"/accounts/{account_id}/registrar/registrations", all_pages=True, max_items=ctx.config.max_items
    )
    return listed["items"]


async def get_audit_logs(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=float(args.get("hours") or 24))
    params: dict[str, Any] = {
        "since": since.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "before": now.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "limit": int(args.get("limit") or 50),
        "direction": "desc",
    }
    for k in ("actor_email", "action_type", "resource_product", "zone_name"):
        if args.get(k):
            params[k] = args[k]
    if not args.get("include_views") and not args.get("action_type"):
        params["action_type.not"] = "view"
    envelope = await ctx.client.request("GET", f"/accounts/{account_id}/logs/audit", params=params)
    events = []
    for e in envelope.get("result") or []:
        action, actor, resource, raw = (e.get(k) or {} for k in ("action", "actor", "resource", "raw"))
        events.append(
            {
                "time": action.get("time"),
                "action": action.get("type"),
                "result": action.get("result"),
                "description": action.get("description"),
                "actor": actor.get("email") or actor.get("type"),
                "actor_type": actor.get("type"),
                "ip": actor.get("ip_address"),
                "product": resource.get("product"),
                "zone": (e.get("zone") or {}).get("name"),
                "request": f"{raw.get('method', '')} {raw.get('uri', '')}".strip(),
            }
        )
    return {"since": params["since"], "count": len(events), "events": events}


async def list_account_members(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    members = await ctx.all_items(f"/accounts/{account_id}/members")
    out = []
    for m in members:
        user = m.get("user") or {}
        roles = [r.get("name") for r in m.get("roles") or []]
        roles += [g.get("name") for p in m.get("policies") or [] for g in p.get("permission_groups") or []]
        out.append(
            {
                "email": user.get("email") or m.get("email"),
                "status": m.get("status"),
                "two_factor": user.get("two_factor_authentication_enabled"),
                "roles": sorted({r for r in roles if r}),
            }
        )
    return out


def _token_summary(t: dict[str, Any], owner: str) -> dict[str, Any]:
    condition = t.get("condition") or {}
    return {
        "owner": owner,
        "name": t.get("name"),
        "id": t.get("id"),
        "status": t.get("status"),
        "issued_on": t.get("issued_on"),
        "expires_on": t.get("expires_on"),
        "last_used_on": t.get("last_used_on"),
        "ip_restricted": bool((condition.get("request_ip") or {}).get("in")),
        "permission_groups": sorted(
            {
                g.get("name")
                for p in t.get("policies") or []
                for g in p.get("permission_groups") or []
                if g.get("name")
            }
        ),
    }


async def list_api_tokens(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"tokens": []}
    try:
        for t in await ctx.all_items("/user/tokens"):
            out["tokens"].append(_token_summary(t, "user"))
    except CloudflareAPIError as e:
        out["user_tokens_error"] = f"{e} (needs the API Tokens Read permission)"
    try:
        account_id = await ctx.account_id(args.get("account_id"))
        for t in await ctx.all_items(f"/accounts/{account_id}/tokens"):
            out["tokens"].append(_token_summary(t, "account"))
    except CloudflareAPIError as e:
        out["account_tokens_error"] = f"{e} (needs the Account API Tokens Read permission)"
    return out


async def radar_domain(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    domain = quote(args["domain"].strip().lower(), safe="")
    result = (
        await ctx.client.get_result(f"/radar/ranking/domain/{domain}", {"includeTopLocations": True}) or {}
    )
    details = result.get("details_0") or {}
    return {
        "domain": args["domain"].strip().lower(),
        "rank": details.get("rank"),
        "bucket": details.get("bucket"),
        "categories": [c.get("name") for c in details.get("categories") or []],
        "top_locations": details.get("top_locations") or [],
        "as_of": ((result.get("meta") or {}).get("dateRange") or [{}])[0].get("endTime"),
    }


SPECS = [
    ToolSpec(
        name="search_ai_models",
        title="Workers AI models",
        group="ai",
        description="Find Workers AI models by words, task (e.g. Text Generation, Text Embeddings) or author.",
        properties={
            "search": {"type": "string"},
            "task": {"type": "string", "description": "e.g. Text Generation, Text Embeddings, Text-to-Image"},
            "author": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            "account_id": ACCOUNT,
        },
        handler=search_ai_models,
        endpoints=(("GET", "/accounts/{account_id}/ai/models/search"),),
    ),
    ToolSpec(
        name="run_ai_model",
        title="Run a Workers AI model",
        group="ai",
        description=(
            'Run a Workers AI model with its input, e.g. {"prompt": "..."} or {"messages": [...]} for '
            'text generation, {"text": ["..."]} for embeddings. Use cf_api_describe on '
            "POST /accounts/{account_id}/ai/run/{model_name} for input shapes. Uses Workers AI usage."
        ),
        properties={
            "model": {"type": "string", "description": "e.g. @cf/meta/llama-3.1-8b-instruct"},
            "input": {"type": "object", "description": "The model's input object"},
            "account_id": ACCOUNT,
        },
        required=("model", "input"),
        handler=run_ai_model,
        read_only=False,
        endpoints=(("POST", "/accounts/{account_id}/ai/run/{model_name}"),),
    ),
    ToolSpec(
        name="list_ai_gateways",
        title="AI Gateways",
        group="ai",
        description="AI Gateways with logging, caching, rate limiting and authentication settings.",
        properties={"account_id": ACCOUNT},
        handler=list_ai_gateways,
        endpoints=(("GET", "/accounts/{account_id}/ai-gateway/gateways"),),
    ),
    ToolSpec(
        name="list_ai_gateway_logs",
        title="AI Gateway logs",
        group="ai",
        description="Recent requests through an AI Gateway: model, provider, tokens, duration, cache and success.",
        properties={
            "gateway_id": {"type": "string"},
            "model": {"type": "string"},
            "provider": {"type": "string"},
            "success": {"type": "boolean"},
            "cached": {"type": "boolean"},
            "search": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            "account_id": ACCOUNT,
        },
        required=("gateway_id",),
        handler=list_ai_gateway_logs,
        endpoints=(("GET", "/accounts/{account_id}/ai-gateway/gateways/{gateway_id}/logs"),),
    ),
    ToolSpec(
        name="list_access_apps",
        title="Access applications",
        group="zerotrust",
        description="Zero Trust Access applications with their domains and policies (decision and rule kinds).",
        properties={"account_id": ACCOUNT},
        handler=list_access_apps,
        endpoints=(("GET", "/accounts/{account_id}/access/apps"),),
    ),
    ToolSpec(
        name="list_access_service_tokens",
        title="Access service tokens",
        group="zerotrust",
        description="Access service tokens with expiry and last use (no secrets).",
        properties={"account_id": ACCOUNT},
        handler=list_access_service_tokens,
        endpoints=(("GET", "/accounts/{account_id}/access/service_tokens"),),
    ),
    ToolSpec(
        name="list_tunnels",
        title="Cloudflare Tunnels",
        group="zerotrust",
        description="Cloudflare Tunnels with status (healthy, degraded, down, inactive) and connection counts.",
        properties={"account_id": ACCOUNT},
        handler=list_tunnels,
        endpoints=(("GET", "/accounts/{account_id}/cfd_tunnel"),),
    ),
    ToolSpec(
        name="list_gateway_rules",
        title="Gateway rules",
        group="zerotrust",
        description="Zero Trust Gateway (DNS, HTTP, network) policies with action, filters and precedence.",
        properties={"account_id": ACCOUNT},
        handler=list_gateway_rules,
        endpoints=(("GET", "/accounts/{account_id}/gateway/rules"),),
    ),
    ToolSpec(
        name="get_email_routing",
        title="Email Routing",
        group="email",
        description="A zone's Email Routing: on or off, routing rules, and the DNS records it needs.",
        properties={"zone_id": ZONE},
        required=("zone_id",),
        handler=get_email_routing,
        endpoints=(
            ("GET", "/zones/{zone_id}/email/routing"),
            ("GET", "/zones/{zone_id}/email/routing/rules"),
            ("GET", "/zones/{zone_id}/email/routing/dns"),
        ),
    ),
    ToolSpec(
        name="list_load_balancers",
        title="Load balancers",
        group="network",
        description="Load balancing pools with origin health, and a zone's load balancers when zone_id is given.",
        properties={"zone_id": ZONE, "account_id": ACCOUNT},
        handler=list_load_balancers,
        endpoints=(
            ("GET", "/zones/{zone_id}/load_balancers"),
            ("GET", "/accounts/{account_id}/load_balancers/pools"),
        ),
    ),
    ToolSpec(
        name="list_registrar_domains",
        title="Registrar domains",
        group="network",
        description="Domains registered with Cloudflare Registrar: status, expiry, auto-renew, lock and privacy.",
        properties={"account_id": ACCOUNT},
        handler=list_registrar_domains,
        endpoints=(("GET", "/accounts/{account_id}/registrar/registrations"),),
    ),
    ToolSpec(
        name="get_audit_logs",
        title="Audit logs",
        group="logs",
        description=(
            "Who changed what in the account over the last N hours (views are left out unless "
            "include_views). Filter by actor email, action type, product or zone."
        ),
        properties={
            "hours": {"type": "number", "minimum": 0.1, "maximum": 2160, "description": "Default 24"},
            "actor_email": {"type": "string"},
            "action_type": {"type": "string", "description": "e.g. create, update, delete, login, view"},
            "resource_product": {"type": "string", "description": "e.g. dns_records, workers, access"},
            "zone_name": {"type": "string"},
            "include_views": {"type": "boolean"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 1000, "description": "Default 50"},
            "account_id": ACCOUNT,
        },
        handler=get_audit_logs,
        endpoints=(("GET", "/accounts/{account_id}/logs/audit"),),
    ),
    ToolSpec(
        name="list_account_members",
        title="Account members",
        group="account",
        description="Account members with status, two-factor authentication and roles.",
        properties={"account_id": ACCOUNT},
        handler=list_account_members,
        endpoints=(("GET", "/accounts/{account_id}/members"),),
    ),
    ToolSpec(
        name="list_api_tokens",
        title="API tokens",
        group="account",
        description=(
            "User and account API tokens: status, expiry, last use, IP restriction and permission groups "
            "(never the token values). Needs API Tokens Read / Account API Tokens Read."
        ),
        properties={"account_id": ACCOUNT},
        handler=list_api_tokens,
        endpoints=(("GET", "/user/tokens"), ("GET", "/accounts/{account_id}/tokens")),
    ),
    ToolSpec(
        name="radar_domain",
        title="Radar domain rank",
        group="radar",
        description="Cloudflare Radar's popularity rank for a domain, with top locations.",
        properties={"domain": {"type": "string", "description": "e.g. example.com"}},
        required=("domain",),
        handler=radar_domain,
        endpoints=(("GET", "/radar/ranking/domain/{domain}"),),
    ),
]
