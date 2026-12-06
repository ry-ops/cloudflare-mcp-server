"""Zone settings, SSL/TLS certificates, rules and Turnstile."""

from __future__ import annotations

import asyncio
from typing import Any

from ..client import CloudflareAPIError
from ..context import Context
from ..registry import ACCOUNT, ZONE, ToolSpec

SETTING_HINT = (
    "Common: ssl (off/flexible/full/strict), min_tls_version (1.0-1.3), tls_1_3, always_use_https, "
    "automatic_https_rewrites, security_header (HSTS), security_level, browser_check, http3, 0rtt, "
    "early_hints, brotli, opportunistic_encryption, development_mode, ipv6, websockets"
)


# Read one by one: the "all settings" endpoint is deprecated.
DEFAULT_SETTINGS = (
    "ssl",
    "min_tls_version",
    "tls_1_3",
    "always_use_https",
    "automatic_https_rewrites",
    "security_header",
    "security_level",
    "browser_check",
    "challenge_ttl",
    "http3",
    "0rtt",
    "early_hints",
    "brotli",
    "opportunistic_encryption",
    "ipv6",
    "websockets",
    "development_mode",
    "always_online",
    "cache_level",
    "browser_cache_ttl",
    "email_obfuscation",
    "hotlink_protection",
)


async def read_settings(
    ctx: Context, zone_id: str, ids: list[str] | tuple[str, ...]
) -> tuple[dict[str, Any], list[str]]:
    gate = asyncio.Semaphore(8)

    async def one(setting: str) -> tuple[str, Any]:
        async with gate:
            try:
                result = await ctx.client.get_result(f"/zones/{zone_id}/settings/{setting}")
                return setting, (result or {}).get("value")
            except CloudflareAPIError as e:
                return setting, MISSING if e.status in (400, 404) else {"error": str(e)}

    values = dict(await asyncio.gather(*(one(s) for s in ids)))
    missing = sorted(k for k, v in values.items() if v is MISSING)
    return {k: v for k, v in values.items() if v is not MISSING}, missing


MISSING = object()


async def get_zone_settings(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    zone_id = await ctx.zone_id(args["zone_id"])
    ids = args.get("settings") or DEFAULT_SETTINGS
    values, missing = await read_settings(ctx, zone_id, ids)
    result: dict[str, Any] = {"zone_id": zone_id, "settings": values}
    if missing:
        result["not_found"] = missing
    return result


async def update_zone_setting(ctx: Context, args: dict[str, Any]) -> Any:
    zone_id = await ctx.zone_id(args["zone_id"])
    envelope = await ctx.client.request(
        "PATCH", f"/zones/{zone_id}/settings/{args['setting']}", json={"value": args["value"]}
    )
    return envelope.get("result")


async def list_certificate_packs(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    zone_id = await ctx.zone_id(args["zone_id"])
    packs = await ctx.all_items(f"/zones/{zone_id}/ssl/certificate_packs", {"status": "all"})
    out = []
    for p in packs:
        certs = p.get("certificates") or []
        out.append(
            {
                "id": p.get("id"),
                "type": p.get("type"),
                "status": p.get("status"),
                "hosts": p.get("hosts"),
                "certificate_authority": p.get("certificate_authority"),
                "validity_days": p.get("validity_days"),
                "expires_on": min((c.get("expires_on") for c in certs if c.get("expires_on")), default=None),
            }
        )
    return out


def _rule_summary(rule: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "description": rule.get("description") or "",
        "action": rule.get("action"),
        "enabled": rule.get("enabled", True),
    }
    expression = rule.get("expression") or ""
    out["expression"] = expression if len(expression) <= 300 else expression[:299] + "…"
    params = rule.get("action_parameters") or {}
    if rule.get("action") == "execute" and params.get("id"):
        out["runs"] = names.get(params["id"], params["id"])
    elif params:
        out["action_parameters"] = sorted(params)
    return out


async def explain_rules(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    zone_id = await ctx.zone_id(args["zone_id"])
    rulesets = await ctx.client.get_result(f"/zones/{zone_id}/rulesets") or []
    names = {r["id"]: r.get("name") for r in rulesets}
    phases: dict[str, list[dict[str, Any]]] = {}
    for rs in rulesets:
        if rs.get("kind") != "zone":
            continue
        full = await ctx.client.get_result(f"/zones/{zone_id}/rulesets/{rs['id']}")
        rules = [_rule_summary(r, names) for r in (full or {}).get("rules") or []]
        phases.setdefault(rs.get("phase", "?"), []).extend(rules)
    managed = sorted({r.get("name") for r in rulesets if r.get("kind") == "managed"})
    return {
        "zone_id": zone_id,
        "phases": phases,
        "rule_count": sum(len(v) for v in phases.values()),
        "managed_rulesets_available": managed,
        "note": "Phases run in order: http_request_* (redirects, transforms, WAF custom, rate limits, "
        "managed WAF, cache settings) before the origin, http_response_* after.",
    }


async def list_turnstile_widgets(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    widgets = await ctx.all_items(f"/accounts/{account_id}/challenges/widgets")
    return [
        {
            k: w.get(k)
            for k in (
                "sitekey",
                "name",
                "mode",
                "domains",
                "bot_fight_mode",
                "clearance_level",
                "modified_on",
            )
        }
        for w in widgets
    ]


SPECS = [
    ToolSpec(
        name="get_zone_settings",
        title="Zone settings",
        group="security",
        description=f"A zone's settings as {{id: value}}: the security and performance basics, or the ones you name. {SETTING_HINT}.",
        properties={
            "zone_id": ZONE,
            "settings": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Only these setting IDs",
            },
        },
        required=("zone_id",),
        handler=get_zone_settings,
        endpoints=(("GET", "/zones/{zone_id}/settings/{setting_id}"),),
    ),
    ToolSpec(
        name="update_zone_setting",
        title="Change a zone setting",
        group="security",
        description=f"Change one zone setting, e.g. min_tls_version to 1.2 or ssl to strict. {SETTING_HINT}.",
        properties={
            "zone_id": ZONE,
            "setting": {"type": "string", "description": "Setting ID, e.g. min_tls_version"},
            "value": {
                "description": "New value: usually a string like 'on' or '1.2'; some settings take an object"
            },
        },
        required=("zone_id", "setting", "value"),
        handler=update_zone_setting,
        read_only=False,
        idempotent=True,
        endpoints=(("PATCH", "/zones/{zone_id}/settings/{setting_id}"),),
    ),
    ToolSpec(
        name="list_certificate_packs",
        title="Certificate packs",
        group="security",
        description="A zone's edge certificate packs: type, status, hosts, issuer and the earliest expiry.",
        properties={"zone_id": ZONE},
        required=("zone_id",),
        handler=list_certificate_packs,
        endpoints=(("GET", "/zones/{zone_id}/ssl/certificate_packs"),),
    ),
    ToolSpec(
        name="explain_rules",
        title="Explain a zone's rules",
        group="security",
        description=(
            "Every rule a zone runs, grouped by phase (redirects, URL rewrites, header transforms, WAF "
            "custom rules, rate limiting, cache rules, origin rules, config rules, ...): description, "
            "action, expression and whether it's on."
        ),
        properties={"zone_id": ZONE},
        required=("zone_id",),
        handler=explain_rules,
        endpoints=(("GET", "/zones/{zone_id}/rulesets"), ("GET", "/zones/{zone_id}/rulesets/{ruleset_id}")),
    ),
    ToolSpec(
        name="list_turnstile_widgets",
        title="Turnstile widgets",
        group="security",
        description="The account's Turnstile widgets: sitekey, name, mode and domains.",
        properties={"account_id": ACCOUNT},
        handler=list_turnstile_widgets,
        endpoints=(("GET", "/accounts/{account_id}/challenges/widgets"),),
    ),
]
