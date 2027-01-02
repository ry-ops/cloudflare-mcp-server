"""Review tools: read the account and report findings with evidence and fixes."""

from __future__ import annotations

import asyncio
import ipaddress
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx

from ..context import Context
from ..registry import ACCOUNT, ZONE, ToolSpec
from ..review import SEVERITIES, Review, _fix, _txt, resolves
from . import analytics, platform
from .security import read_settings

MIN_SEVERITY = {
    "type": "string",
    "enum": list(SEVERITIES),
    "description": "Leave out findings below this (default info)",
}
MAX_CNAME_LOOKUPS = 60
OLD_COMPAT_DAYS = 365
SERVICE_TOKEN_WARN_DAYS = 30
CERT_WARN_DAYS = 14
# Certificate pack statuses worth reporting; everything else (active, backup_issued, staging, pending_*
# while Cloudflare works on it, deleted, ...) is normal.
CERT_PROBLEM = {
    "expired": "high",
    "initializing_timed_out": "high",
    "validation_timed_out": "high",
    "issuance_timed_out": "high",
    "deployment_timed_out": "high",
    "deletion_timed_out": "low",
    "pending_validation": "medium",
    "pending_expiration": "medium",
}
PROTECTED_APP_TYPES = {"self_hosted", "saas", "ssh", "vnc", "rdp", "infrastructure"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _when(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        text = str(value).replace("Z", "+00:00")
        moment = datetime.fromisoformat(text)
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _days_until(value: Any) -> float | None:
    moment = _when(value)
    return None if moment is None else (moment - _now()).total_seconds() / 86400


# ======================= zone =======================

ZONE_SETTINGS = (
    "ssl",
    "min_tls_version",
    "always_use_https",
    "security_header",
    "tls_1_3",
    "security_level",
    "development_mode",
    "brotli",
    "http3",
    "early_hints",
)


async def _zone_settings(r: Review, zone: dict[str, Any]) -> None:
    zid, name = zone["id"], zone["name"]
    values, _ = await read_settings(r.ctx, zid, ZONE_SETTINGS)
    res = f"zone:{name}"
    errors = [k for k, v in values.items() if isinstance(v, dict) and "error" in v]
    if errors and len(errors) == len(values):
        raise PermissionError(values[errors[0]]["error"])

    def setting(key: str) -> Any:
        v = values.get(key)
        return None if isinstance(v, dict) and "error" in v else v

    def patch(key: str, value: Any) -> dict[str, Any]:
        return _fix("PATCH", f"/zones/{zid}/settings/{key}", {"value": value})

    ssl = setting("ssl")
    if ssl == "off":
        r.add(
            "tls.ssl_off",
            "high",
            res,
            "SSL/TLS encryption mode is Off",
            "Visitors can't use HTTPS at all; everything is sent in the clear.",
            patch("ssl", "strict"),
            "/ssl/origin-configuration/ssl-modes/",
        )
    elif ssl == "flexible":
        r.add(
            "tls.ssl_flexible",
            "high",
            res,
            "SSL/TLS encryption mode is Flexible",
            "Traffic from Cloudflare to your origin is plain HTTP, so it can be read or changed on the way, and redirect loops are common.",
            patch("ssl", "strict"),
            "/ssl/origin-configuration/ssl-modes/",
        )
    elif ssl == "full":
        r.add(
            "tls.ssl_not_strict",
            "medium",
            res,
            "SSL/TLS encryption mode is Full, not Full (strict)",
            "Cloudflare encrypts to the origin but doesn't check its certificate, so anyone in the path can impersonate the origin. Use an Origin CA or public certificate and switch to strict.",
            patch("ssl", "strict"),
            "/ssl/origin-configuration/ssl-modes/full-strict/",
        )
    tls = setting("min_tls_version")
    if tls in ("1.0", "1.1"):
        r.add(
            "tls.min_version",
            "medium",
            res,
            f"Minimum TLS version is {tls}",
            "TLS 1.0 and 1.1 are deprecated and weak; current browsers don't need them.",
            patch("min_tls_version", "1.2"),
            "/ssl/edge-certificates/additional-options/minimum-tls/",
        )
    if setting("always_use_https") == "off" and ssl != "off":
        r.add(
            "tls.always_https_off",
            "medium",
            res,
            "Always Use HTTPS is off",
            "Visitors who type http:// stay on an unencrypted connection.",
            patch("always_use_https", "on"),
            "/ssl/edge-certificates/additional-options/always-use-https/",
        )
    hsts = (
        ((setting("security_header") or {}).get("strict_transport_security") or {})
        if isinstance(setting("security_header"), dict)
        else {}
    )
    if ssl not in (None, "off") and not hsts.get("enabled"):
        r.add(
            "tls.hsts_off",
            "low",
            res,
            "HSTS is off",
            "Without HSTS a browser can be downgraded to HTTP on the first visit. Turn it on once every subdomain serves HTTPS.",
            "Enable HSTS under SSL/TLS > Edge Certificates (start with a short max-age).",
            "/ssl/edge-certificates/additional-options/http-strict-transport-security/",
        )
    if setting("tls_1_3") == "off":
        r.add(
            "tls.tls13_off",
            "low",
            res,
            "TLS 1.3 is off",
            "TLS 1.3 is faster to connect and drops old ciphers.",
            patch("tls_1_3", "on"),
            "/ssl/edge-certificates/additional-options/tls-13/",
        )
    if setting("security_level") in ("essentially_off", "off"):
        r.add(
            "security.level_off",
            "medium",
            res,
            f"Security level is {setting('security_level')}",
            "Visitors with a bad IP reputation are never challenged.",
            patch("security_level", "medium"),
            "/waf/tools/security-level/",
        )
    if setting("development_mode") == "on":
        r.add(
            "cache.development_mode",
            "low",
            res,
            "Development Mode is on",
            "The cache is bypassed, so every request goes to the origin. It turns itself off after 3 hours.",
            patch("development_mode", "off"),
            "/cache/reference/development-mode/",
        )
    for key, label in (("brotli", "Brotli compression"), ("http3", "HTTP/3"), ("early_hints", "Early Hints")):
        if setting(key) == "off":
            r.add(
                f"perf.{key}_off",
                "info",
                res,
                f"{label} is off",
                f"{label} makes pages load faster and costs nothing to turn on.",
                patch(key, "on"),
                "/speed/",
            )


async def _zone_dnssec(r: Review, zone: dict[str, Any]) -> None:
    result = await r.ctx.client.get_result(f"/zones/{zone['id']}/dnssec") or {}
    status = result.get("status")
    if status in ("disabled", None):
        r.add(
            "dns.dnssec_off",
            "low",
            f"zone:{zone['name']}",
            "DNSSEC is disabled",
            "Without DNSSEC, resolvers can be fed forged answers for your domain (cache poisoning).",
            _fix("PATCH", f"/zones/{zone['id']}/dnssec", {"status": "active"}),
            "/dns/dnssec/",
        )
    elif status == "pending":
        r.add(
            "dns.dnssec_pending",
            "medium",
            f"zone:{zone['name']}",
            "DNSSEC is pending: the DS record isn't at the registrar yet",
            "DNSSEC does nothing until the registrar publishes the DS record.",
            "Add the DS record from get_dnssec at your registrar.",
            "/dns/dnssec/",
        )


async def _zone_certs(r: Review, zone: dict[str, Any]) -> None:
    packs = await r.ctx.all_items(f"/zones/{zone['id']}/ssl/certificate_packs", {"status": "all"})
    for p in packs:
        res = f"zone:{zone['name']} / certificate_pack:{p.get('type')} {','.join(p.get('hosts') or [])}"
        status = p.get("status")
        if status in CERT_PROBLEM:
            r.add(
                "tls.cert_not_active",
                CERT_PROBLEM[status],
                res,
                f"Certificate pack status is {status}",
                "Hostnames on this pack may not be served over HTTPS.",
                "Check the validation records for this pack in SSL/TLS > Edge Certificates.",
                "/ssl/edge-certificates/",
            )
        expiries = [
            d
            for d in (_days_until(c.get("expires_on")) for c in p.get("certificates") or [])
            if d is not None
        ]
        if status == "active" and expiries and min(expiries) < CERT_WARN_DAYS:
            days = min(expiries)
            r.add(
                "tls.cert_expiring",
                "high" if days < 5 else "medium",
                res,
                f"A certificate expires in {days:.0f} days",
                "Cloudflare renews managed certificates well before expiry; one this close usually means renewal is failing.",
                "Check the pack's validation status, or order a new certificate.",
                "/ssl/edge-certificates/",
            )


async def _zone_dns(r: Review, zone: dict[str, Any], all_zone_names: set[str]) -> None:
    zid, name = zone["id"], zone["name"]
    records = await r.ctx.all_items(f"/zones/{zid}/dns_records", {"per_page": 5000})

    def res(rec: dict[str, Any]) -> str:
        return f"zone:{name} / {rec.get('type')} {rec.get('name')}"

    # Subdomain takeover: CNAMEs to names that no longer exist.
    cnames = [x for x in records if x.get("type") == "CNAME"][:MAX_CNAME_LOOKUPS]
    gate = asyncio.Semaphore(10)

    async def look(rec: dict[str, Any], http: httpx.AsyncClient) -> tuple[dict[str, Any], bool | None]:
        target = (rec.get("content") or "").rstrip(".").lower()
        if any(target == z or target.endswith("." + z) for z in all_zone_names):
            return rec, True  # inside one of your zones; not a takeover risk
        async with gate:
            return rec, await resolves(target, http=http)

    async with httpx.AsyncClient(timeout=5.0) as http:
        looked = await asyncio.gather(*(look(c, http) for c in cnames))
    for rec, ok in looked:
        if ok is False:
            r.add(
                "dns.dangling_cname",
                "high",
                res(rec),
                f"CNAME → {rec.get('content')}, which doesn't resolve (NXDOMAIN)",
                "Subdomain takeover: whoever claims that name at the provider can serve content on your domain.",
                _fix("DELETE", f"/zones/{zid}/dns_records/{rec.get('id')}"),
                "/dns/manage-dns-records/",
            )

    # Origin IPs leaked by DNS-only records.
    proxied_ips = {x.get("content") for x in records if x.get("type") in ("A", "AAAA") and x.get("proxied")}
    for rec in records:
        if rec.get("type") in ("A", "AAAA") and not rec.get("proxied") and rec.get("content") in proxied_ips:
            try:
                private = ipaddress.ip_address(rec["content"]).is_private
            except ValueError:
                private = False
            if not private:
                r.add(
                    "dns.origin_ip_exposed",
                    "medium",
                    res(rec),
                    f"DNS-only record points at {rec['content']}, the same IP as a proxied record",
                    "Anyone can look up this name and attack the origin directly, around Cloudflare's protection.",
                    _fix("PATCH", f"/zones/{zid}/dns_records/{rec.get('id')}", {"proxied": True}),
                    "/dns/proxy-status/",
                )

    # Mail: SPF, DMARC, CAA.
    apex = [x for x in records if x.get("name") == name]
    mx = [x for x in apex if x.get("type") == "MX"]
    spf = [_txt(x) for x in apex if x.get("type") == "TXT" and _txt(x).lower().startswith("v=spf1")]
    dmarc = [
        _txt(x)
        for x in records
        if x.get("type") == "TXT"
        and x.get("name") == f"_dmarc.{name}"
        and _txt(x).lower().startswith("v=dmarc1")
    ]
    caa = [x for x in apex if x.get("type") == "CAA"]
    add_txt = f"/zones/{zid}/dns_records"
    if not spf:
        if mx:
            r.add(
                "dns.spf_missing",
                "medium",
                f"zone:{name}",
                "The domain receives mail (MX) but has no SPF record",
                "Without SPF, receivers can't tell your real mail from forged mail.",
                "Add a TXT record at the apex listing your senders, e.g. v=spf1 include:<your provider> -all",
                "/dns/manage-dns-records/how-to/email-records/",
            )
        else:
            r.add(
                "dns.no_mail_spf",
                "low",
                f"zone:{name}",
                "The domain sends no mail but has no SPF record saying so",
                "Spammers can forge mail from domains that don't publish 'no senders'.",
                _fix("POST", add_txt, {"type": "TXT", "name": "@", "content": '"v=spf1 -all"'}),
                "/dns/manage-dns-records/how-to/email-records/",
            )
    elif len(spf) > 1:
        r.add(
            "dns.spf_multiple",
            "medium",
            f"zone:{name}",
            f"{len(spf)} SPF records at the apex",
            "More than one SPF record makes SPF fail (permerror) everywhere.",
            "Merge them into one TXT record.",
            "/dns/manage-dns-records/how-to/email-records/",
        )
    else:
        policy = spf[0].split()[-1].lower()
        if policy in ("+all", "all"):
            r.add(
                "dns.spf_permissive",
                "high",
                f"zone:{name}",
                f"SPF ends in {policy}: {spf[0][:120]}",
                "+all lets every server on the internet send mail as you.",
                "End the SPF record with -all or ~all.",
                "/dns/manage-dns-records/how-to/email-records/",
            )
    if not dmarc:
        r.add(
            "dns.dmarc_missing",
            "medium" if mx or spf else "low",
            f"zone:{name}",
            f"No DMARC record at _dmarc.{name}",
            "DMARC tells receivers to reject mail that fails SPF/DKIM and sends you reports.",
            _fix(
                "POST",
                add_txt,
                {
                    "type": "TXT",
                    "name": "_dmarc",
                    "content": '"v=DMARC1; p=quarantine"' if mx else '"v=DMARC1; p=reject"',
                },
            ),
            "/dmarc-management/",
        )
    elif "p=none" in dmarc[0].replace(" ", "").lower():
        r.add(
            "dns.dmarc_none",
            "low",
            f"zone:{name}",
            f"DMARC policy is p=none: {dmarc[0][:120]}",
            "p=none only monitors; forged mail is still delivered. Move to quarantine or reject once reports look clean.",
            "Change p=none to p=quarantine, then p=reject.",
            "/dmarc-management/",
        )
    if not caa:
        r.add(
            "dns.caa_missing",
            "info",
            f"zone:{name}",
            "No CAA records",
            "CAA limits which certificate authorities may issue for your domain. Cloudflare adds what it needs for its own certificates.",
            "Add CAA records for the CAs you use.",
            "/ssl/edge-certificates/caa-records/",
        )
    for rec in records:
        if (
            (rec.get("name") or "").startswith("*.")
            and not rec.get("proxied")
            and rec.get("type") in ("A", "AAAA", "CNAME")
        ):
            r.add(
                "dns.wildcard_dns_only",
                "info",
                res(rec),
                f"DNS-only wildcard → {rec.get('content')}",
                "Every name under the zone resolves to this target, including ones you never meant to publish.",
                None,
                "/dns/manage-dns-records/reference/wildcard-dns-records/",
            )


EARLY_HINTS_5XX = """query($zone: String!, $since: Time!) { viewer { zones(filter: {zoneTag: $zone}) {
  all: httpRequestsAdaptiveGroups(limit: 1, filter: {datetime_geq: $since, edgeResponseStatus_geq: 500}) { count }
  hints: httpRequestsAdaptiveGroups(limit: 1, filter: {datetime_geq: $since, edgeResponseStatus_geq: 500, userAgent_like: "%early hints"}) { count }
} } }"""


async def _early_hints_share(r: Review, zone_id: str) -> float | None:
    """Share of the last day's 5xx responses that were Cloudflare's own Early Hints fetches.

    With Early Hints on, Cloudflare's edge fetches pages itself (user agent "nginx-ssl early hints" or
    "fl2 early hints") to learn their Link headers. Those fetches can time out (504) against Pages and
    count as 5xx in analytics, though no visitor saw an error. None when the numbers aren't available.
    """
    since = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        data = await r.ctx.client.graphql(EARLY_HINTS_5XX, {"zone": zone_id, "since": since})
    except Exception:  # noqa: BLE001 - optional detail; the 5xx finding stands without it
        return None
    zones = ((data or {}).get("viewer") or {}).get("zones") or [{}]
    total = sum(g.get("count") or 0 for g in zones[0].get("all") or [])
    hints = sum(g.get("count") or 0 for g in zones[0].get("hints") or [])
    return hints / total if total else None


# Proxied record targets that mean Cloudflare Pages or Workers serves the name.
WORKER_PLACEHOLDERS = {"100::", "192.0.2.1", "192.0.2.0"}


def _platform(records: list[dict[str, Any]], zone_name: str = "") -> str:
    """'Pages', 'Workers' or 'Pages and Workers' when every proxied web record points at them, else ''.

    CNAMEs to names inside the zone itself (a wildcard pointing at the apex, say) follow whatever
    those names point at, so they don't count either way.
    """
    kinds = set()
    zone = zone_name.lower()
    web = [x for x in records if x.get("proxied") and x.get("type") in ("A", "AAAA", "CNAME")]
    for rec in web:
        target = (rec.get("content") or "").rstrip(".").lower()
        if zone and rec.get("type") == "CNAME" and (target == zone or target.endswith("." + zone)):
            continue
        if target.endswith(".pages.dev"):
            kinds.add("Pages")
        elif target.endswith(".workers.dev") or target in WORKER_PLACEHOLDERS:
            kinds.add("Workers")
        else:
            return ""
    return " and ".join(sorted(kinds))


def _traffic_findings(
    r: Review,
    zone_name: str,
    summary: dict[str, Any],
    days: int,
    hints_share: float | None = None,
    zone_id: str = "",
    platform: str = "",
) -> None:
    totals = summary.get("totals") or {}
    req = totals.get("requests") or 0
    res = f"zone:{zone_name}"
    rate = totals.get("error_rate_5xx")
    if req >= 500 and rate is not None and rate >= 0.01 and hints_share is not None and hints_share >= 0.8:
        r.add(
            "traffic.5xx_early_hints",
            "info",
            res,
            f"{rate:.1%} of {req:,} requests over {days} days were 5xx, but {hints_share:.0%} of the last "
            "day's 5xx were Cloudflare's own Early Hints fetches",
            "Visitors aren't seeing these errors: Cloudflare's edge fetches pages to learn their Link headers "
            "and those fetches time out. They still inflate the 5xx rate in analytics.",
            _fix("PATCH", f"/zones/{zone_id}/settings/early_hints", {"value": "off"}) if zone_id else None,
            "/cache/advanced-configuration/early-hints/",
        )
    elif req >= 500 and rate is not None and rate >= 0.01:
        r.add(
            "traffic.5xx_rate",
            "high" if rate >= 0.05 else "medium",
            res,
            f"{rate:.1%} of {req:,} requests over {days} days were 5xx",
            "Visitors are getting server errors. Check the origin (52x codes are Cloudflare failing to reach it) and Worker errors.",
            "Run get_zone_analytics for the status codes, and query_worker_logs if a Worker serves the zone.",
            "/support/troubleshooting/http-status-codes/cloudflare-5xx-errors/",
        )
    ratio = totals.get("cache_hit_ratio")
    if req >= 1000 and ratio is not None and ratio < 0.2 and platform:
        r.add(
            "traffic.low_cache_ratio_platform",
            "info",
            res,
            f"Only {ratio:.0%} of {req:,} requests were served from cache, but the zone is served by {platform}",
            "Pages and Workers answer from their own storage, which zone analytics doesn't count as a cache hit, "
            "so a low ratio here is expected and costs no origin load.",
            None,
            "/pages/configuration/serving-pages/",
        )
    elif req >= 1000 and ratio is not None and ratio < 0.2:
        r.add(
            "traffic.low_cache_ratio",
            "low",
            res,
            f"Only {ratio:.0%} of {req:,} requests were served from cache",
            "Most requests reach the origin. Cache rules for static paths, or Tiered Cache, can cut origin load.",
            "Review cache rules (explain_rules) and Cache-Control headers.",
            "/cache/how-to/cache-rules/",
        )


async def _zone_traffic(r: Review, zone: dict[str, Any], days: int = 7) -> dict[str, Any]:
    summary = await analytics.get_zone_analytics(r.ctx, {"zone_id": zone["id"], "since": f"{days}d"})
    totals = summary.get("totals") or {}
    share = None
    if (totals.get("error_rate_5xx") or 0) >= 0.01:
        share = await _early_hints_share(r, zone["id"])
    platform = ""
    if (totals.get("cache_hit_ratio") or 0) < 0.2:
        try:
            platform = _platform(await r.ctx.all_items(f"/zones/{zone['id']}/dns_records"), zone["name"])
        except Exception:  # noqa: BLE001 - optional detail; the cache finding stands without it
            platform = ""
    _traffic_findings(r, zone["name"], summary, days, share, zone["id"], platform)
    return summary


async def _zone(r: Review, zone_arg: str, include_traffic: bool) -> dict[str, Any]:
    zid = await r.ctx.zone_id(zone_arg)
    zone = await r.ctx.client.get_result(f"/zones/{zid}")
    try:
        names = {z["name"] for z in await r.ctx.all_zones()}
    except Exception:  # noqa: BLE001 - a narrower token may not list zones; fall back to this one
        names = {zone["name"]}
    if zone.get("paused"):
        r.add(
            "zone.paused",
            "medium",
            f"zone:{zone['name']}",
            "The zone is paused",
            "Cloudflare passes traffic straight to the origin: no cache, no WAF, no hidden origin.",
            _fix("PATCH", f"/zones/{zid}", {"paused": False}),
            "/fundamentals/manage-domains/pause-cloudflare/",
        )
    await asyncio.gather(
        r.run("zone settings", lambda: _zone_settings(r, zone), "Zone Settings Read"),
        r.run("dnssec", lambda: _zone_dnssec(r, zone), "DNS Read"),
        r.run("certificates", lambda: _zone_certs(r, zone), "SSL and Certificates Read"),
        r.run("dns records", lambda: _zone_dns(r, zone, names), "DNS Read"),
        *([r.run("traffic", lambda: _zone_traffic(r, zone), "Analytics Read")] if include_traffic else []),
    )
    return zone


async def review_zone(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    r = Review(ctx, f"zone:{args['zone_id']}")
    zone = await _zone(r, args["zone_id"], args.get("include_traffic", True))
    r.scope = f"zone:{zone['name']}"
    return r.report(args.get("min_severity") or "info")


async def review_traffic(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    zid = await ctx.zone_id(args["zone_id"])
    zone = await ctx.client.get_result(f"/zones/{zid}")
    days = int(args.get("days") or 7)
    r = Review(ctx, f"zone:{zone['name']} traffic")
    summary = await r.run("traffic", lambda: _zone_traffic(r, zone, days), "Analytics Read") or {}
    out = r.report(args.get("min_severity") or "info")
    out["traffic"] = {
        k: summary.get(k) for k in ("since", "until", "totals", "status_codes", "top_countries")
    }
    return out


# ======================= account =======================


async def _members(r: Review, account_id: str) -> None:
    members = await r.ctx.all_items(f"/accounts/{account_id}/members")
    supers = []
    for m in members:
        user = m.get("user") or {}
        email = user.get("email") or m.get("email") or m.get("id")
        roles = [x.get("name") or "" for x in m.get("roles") or []]
        if any("Super Administrator" in x for x in roles):
            supers.append(email)
        if m.get("status") == "accepted" and user.get("two_factor_authentication_enabled") is False:
            r.add(
                "account.member_no_2fa",
                "high",
                f"member:{email}",
                f"{email} ({', '.join(roles) or 'member'}) has two-factor authentication off",
                "A stolen password is enough to take over this member, and with it the account.",
                "Ask the member to turn on 2FA, or require it for the account (Manage Account > Members).",
                "/fundamentals/user-profiles/2fa/",
            )
        if m.get("status") == "pending":
            r.add(
                "account.member_pending",
                "info",
                f"member:{email}",
                f"Invitation to {email} was never accepted",
                "Stale invitations can be accepted later by whoever controls that mailbox.",
                _fix("DELETE", f"/accounts/{account_id}/members/{m.get('id')}"),
                "/fundamentals/manage-members/",
            )
    if len(supers) > 3:
        r.add(
            "account.many_super_admins",
            "medium",
            "account",
            f"{len(supers)} Super Administrators: {', '.join(supers[:10])}",
            "Each one can do anything, including deleting the account. Give most people narrower roles.",
            "Change roles in Manage Account > Members.",
            "/fundamentals/manage-members/roles/",
        )


async def _tokens(r: Review, account_id: str) -> None:
    listed = await platform.list_api_tokens(r.ctx, {"account_id": account_id})
    errors = [listed[k] for k in ("user_tokens_error", "account_tokens_error") if k in listed]
    if len(errors) == 2:
        r.skipped.append(
            {
                "check": "api tokens",
                "reason": errors[0],
                "token_needs_one_of": ["API Tokens Read", "Account API Tokens Read"],
            }
        )
        return
    for t in listed["tokens"]:
        res = f"token:{t['owner']}/{t.get('name')}"
        if t.get("status") != "active":
            r.add(
                "token.inactive",
                "info",
                res,
                f"Token is {t.get('status')}",
                "Expired or disabled tokens are clutter; delete them.",
                None,
                "/fundamentals/api/how-to/roll-token/",
            )
            continue
        if not t.get("expires_on"):
            r.add(
                "token.no_expiry",
                "low",
                res,
                "Token never expires",
                "A leaked token that never expires works forever. Set an expiry and roll it.",
                None,
                "/fundamentals/api/get-started/create-token/",
            )
        last = _when(t.get("last_used_on"))
        if last is None or (_now() - last).days > 90:
            r.add(
                "token.unused",
                "low",
                res,
                f"Token not used in 90 days (last used: {t.get('last_used_on') or 'never'})",
                "Unused tokens are risk with no benefit; delete them.",
                None,
                "/fundamentals/api/get-started/create-token/",
            )
        writes = [
            p for p in t.get("permission_groups") or [] if any(w in p for w in ("Write", "Edit", "Admin"))
        ]
        if writes and not t.get("ip_restricted"):
            r.add(
                "token.no_ip_restriction",
                "info",
                res,
                f"Token can write ({', '.join(writes[:4])}) from any IP",
                "Restricting a write token to the IPs that use it limits damage if it leaks.",
                None,
                "/fundamentals/api/reference/limits/",
            )


async def _registrar(r: Review, account_id: str) -> None:
    domains = await platform.list_registrar_domains(r.ctx, {"account_id": account_id})
    for d in domains:
        name = d.get("domain_name") or d.get("name")
        res = f"registrar:{name}"
        days = _days_until(d.get("expires_at"))
        if days is not None and days < 60 and not d.get("auto_renew"):
            r.add(
                "registrar.expiring",
                "high" if days < 30 else "medium",
                res,
                f"Expires in {days:.0f} days and auto-renew is off",
                "An expired domain takes your site and mail down, and can be registered by someone else.",
                _fix("PATCH", f"/accounts/{account_id}/registrar/registrations/{name}", {"auto_renew": True}),
                "/registrar/account-options/renew-domains/",
            )
        if d.get("locked") is False:
            r.add(
                "registrar.unlocked",
                "medium",
                res,
                "Transfer lock is off",
                "An unlocked domain can be transferred away.",
                _fix("PATCH", f"/accounts/{account_id}/registrar/registrations/{name}", {"locked": True}),
                "/registrar/account-options/domain-management/",
            )


async def review_account(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    r = Review(ctx, f"account:{account_id}")
    await _account(r, account_id)
    return r.report(args.get("min_severity") or "info")


async def _account(r: Review, account_id: str) -> None:
    await asyncio.gather(
        r.run("members", lambda: _members(r, account_id), "Account Settings Read"),
        r.run("api tokens", lambda: _tokens(r, account_id), "API Tokens Read"),
        r.run("registrar", lambda: _registrar(r, account_id), "Registrar: Domains Read"),
    )


# ======================= workers =======================

WORKER_TRAFFIC = """
query ($account: String!, $since: Time!) {
  viewer { accounts(filter: {accountTag: $account}) {
    workersInvocationsAdaptive(limit: 1000, filter: {datetime_geq: $since}) {
      sum { requests errors }
      dimensions { scriptName }
    }
  } }
}
"""


async def _workers(r: Review, account_id: str) -> None:
    ctx = r.ctx
    scripts = await ctx.client.get_result(f"/accounts/{account_id}/workers/scripts") or []
    names = {s.get("id") for s in scripts}
    today = date.today()
    for s in scripts:
        res = f"worker:{s.get('id')}"
        compat = s.get("compatibility_date")
        try:
            age = (today - date.fromisoformat(compat)).days if compat else None
        except ValueError:
            age = None
        if age is not None and age > OLD_COMPAT_DAYS:
            r.add(
                "workers.old_compat_date",
                "medium" if age > 2 * OLD_COMPAT_DAYS else "low",
                res,
                f"compatibility_date is {compat} ({age // 30} months old)",
                "The Worker runs with old runtime behaviour and misses fixes. Move the date forward and test.",
                "Update compatibility_date in the Wrangler config and redeploy.",
                "/workers/configuration/compatibility-dates/",
            )
        if not (s.get("observability") or {}).get("enabled"):
            r.add(
                "workers.observability_off",
                "low",
                res,
                "Workers Logs (observability) is off",
                "Without logs, errors and exceptions in production go unseen.",
                "Set observability.enabled = true in the Wrangler config and redeploy.",
                "/workers/observability/logs/workers-logs/",
            )

    async def routes() -> None:
        from .workers import _routes_for

        for route in await _routes_for(ctx, None):
            if route.get("script") and route["script"] not in names:
                r.add(
                    "workers.route_missing_script",
                    "medium",
                    f"zone:{route['zone']} / route:{route['pattern']}",
                    f"Route sends {route['pattern']} to {route['script']}, which doesn't exist",
                    "Requests on this route fail with an error instead of reaching your origin.",
                    "Delete the route or redeploy the Worker.",
                    "/workers/configuration/routing/routes/",
                )

    async def traffic() -> None:
        since = (_now() - timedelta(days=7)).isoformat(timespec="seconds").replace("+00:00", "Z")
        data = await ctx.client.graphql(WORKER_TRAFFIC, {"account": account_id, "since": since})
        rows = (((data or {}).get("viewer") or {}).get("accounts") or [{}])[0].get(
            "workersInvocationsAdaptive"
        ) or []
        seen = set()
        for row in rows:
            name = (row.get("dimensions") or {}).get("scriptName")
            req, err = (row.get("sum") or {}).get("requests", 0), (row.get("sum") or {}).get("errors", 0)
            seen.add(name)
            if req >= 100 and err / req >= 0.01:
                r.add(
                    "workers.error_rate",
                    "high" if err / req >= 0.05 else "medium",
                    f"worker:{name}",
                    f"{err:,} errors in {req:,} invocations over 7 days ({err / req:.1%})",
                    "Invocations are throwing or exceeding limits.",
                    f"query_worker_logs with script_name={name} and errors_only=true",
                    "/workers/observability/errors/",
                )
        for name in sorted(names - seen):
            r.add(
                "workers.idle",
                "info",
                f"worker:{name}",
                "No invocations in the last 7 days",
                "An unused Worker may be safe to delete, which also removes its routes and bindings from the attack surface.",
                None,
                "/workers/",
            )

    async def workers_dev() -> None:
        domains = await ctx.client.get_result(f"/accounts/{account_id}/workers/domains") or []
        with_domains = sorted({d.get("service") for d in domains if d.get("service") in names})
        for name in with_domains[:30]:
            sub = (
                await ctx.client.get_result(f"/accounts/{account_id}/workers/scripts/{name}/subdomain") or {}
            )
            if sub.get("enabled"):
                r.add(
                    "workers.workers_dev_on",
                    "low",
                    f"worker:{name}",
                    "Served on a custom domain and also on workers.dev",
                    "The workers.dev URL skips any WAF, Access or rate-limiting rules on your domain.",
                    _fix(
                        "POST", f"/accounts/{account_id}/workers/scripts/{name}/subdomain", {"enabled": False}
                    ),
                    "/workers/configuration/routing/workers-dev/",
                )

    await asyncio.gather(
        r.run("worker routes", routes, "Workers Routes Read"),
        r.run("worker traffic", traffic, "Account Analytics Read"),
        r.run("workers.dev exposure", workers_dev, "Workers Scripts Read"),
    )


async def review_workers(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    r = Review(ctx, f"workers:{account_id}")
    await r.run("workers", lambda: _workers(r, account_id), "Workers Scripts Read")
    return r.report(args.get("min_severity") or "info")


# ======================= storage =======================


async def _storage(r: Review, account_id: str) -> None:
    ctx = r.ctx
    base = f"/accounts/{account_id}"

    async def r2() -> None:
        buckets = ((await ctx.client.get_result(f"{base}/r2/buckets", {"per_page": 1000})) or {}).get(
            "buckets"
        ) or []
        for b in buckets[:100]:
            managed = await ctx.client.get_result(f"{base}/r2/buckets/{b['name']}/domains/managed") or {}
            if managed.get("enabled"):
                r.add(
                    "storage.r2_public_dev_url",
                    "medium",
                    f"r2:{b['name']}",
                    f"Public access through {managed.get('domain')} is on",
                    "Every object in the bucket can be read by anyone with the URL, and r2.dev has no cache, WAF or Access in front.",
                    _fix("PUT", f"{base}/r2/buckets/{b['name']}/domains/managed", {"enabled": False}),
                    "/r2/buckets/public-buckets/",
                )

    async def d1() -> None:
        for db in await ctx.all_items(f"{base}/d1/database"):
            if db.get("num_tables"):
                continue
            # The list can report 0 tables for a database that has some; only the detail call is reliable.
            detail = await ctx.client.get_result(f"{base}/d1/database/{db['uuid']}") or {}
            if detail.get("num_tables") == 0:
                r.add(
                    "storage.d1_empty",
                    "info",
                    f"d1:{db.get('name')}",
                    "Database has no tables",
                    "Probably left over; delete it if nothing uses it.",
                    None,
                    "/d1/",
                )

    async def queues() -> None:
        for q in await ctx.all_items(f"{base}/queues"):
            if not q.get("consumers"):
                r.add(
                    "storage.queue_no_consumer",
                    "medium",
                    f"queue:{q.get('queue_name')}",
                    "Queue has no consumer",
                    "Messages pile up until they expire and are lost.",
                    "Add a consumer Worker (queues.consumers in its Wrangler config).",
                    "/queues/configuration/configure-queues/",
                )

    async def kv() -> None:
        namespaces = await ctx.all_items(f"{base}/storage/kv/namespaces")
        for ns in namespaces[:100]:
            keys = await ctx.client.get_result(f"{base}/storage/kv/namespaces/{ns['id']}/keys", {"limit": 10})
            if not keys:
                r.add(
                    "storage.kv_empty",
                    "info",
                    f"kv:{ns.get('title')}",
                    "Namespace has no keys",
                    "Probably left over; delete it if no Worker binds it.",
                    None,
                    "/kv/",
                )

    await asyncio.gather(
        r.run("r2 buckets", r2, "Workers R2 Storage Read"),
        r.run("d1 databases", d1, "D1 Read"),
        r.run("queues", queues, "Queues Read"),
        r.run("kv namespaces", kv, "Workers KV Storage Read"),
    )


async def review_storage(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    r = Review(ctx, f"storage:{account_id}")
    await _storage(r, account_id)
    return r.report(args.get("min_severity") or "info")


# ======================= zero trust =======================


def _includes_everyone(rules: list[dict[str, Any]] | None) -> bool:
    return any("everyone" in rule for rule in rules or [])


async def _zero_trust(r: Review, account_id: str) -> None:
    ctx = r.ctx
    base = f"/accounts/{account_id}"

    async def apps() -> None:
        for a in await ctx.all_items(f"{base}/access/apps"):
            res = f"access_app:{a.get('name')} ({a.get('domain') or a.get('type')})"
            policies = a.get("policies") or []
            if a.get("type") in PROTECTED_APP_TYPES and not policies:
                r.add(
                    "zt.app_no_policy",
                    "high",
                    res,
                    "Application has no policies",
                    "With no policy nobody can log in, or the app was meant to be protected and isn't. Check what it should allow.",
                    "Attach an Allow policy for the right people.",
                    "/cloudflare-one/access-controls/policies/",
                )
            for p in policies:
                if (
                    p.get("decision") in ("allow", "bypass")
                    and _includes_everyone(p.get("include"))
                    and not p.get("require")
                ):
                    r.add(
                        "zt.allow_everyone",
                        "high",
                        res,
                        f"Policy {p.get('name')!r} ({p.get('decision')}) includes Everyone",
                        "Anyone who can log in with any identity provider (or anyone at all, for bypass) gets in.",
                        "Narrow the include to emails, a domain or a group, or add a require rule.",
                        "/cloudflare-one/access-controls/policies/",
                    )

    async def service_tokens() -> None:
        for t in await ctx.all_items(f"{base}/access/service_tokens"):
            days = _days_until(t.get("expires_at"))
            if days is None:
                continue
            res = f"service_token:{t.get('name')}"
            if days < 0:
                r.add(
                    "zt.service_token_expired",
                    "low",
                    res,
                    f"Expired {-days:.0f} days ago",
                    "Anything still using it is failing; delete it if unused.",
                    None,
                    "/cloudflare-one/access-controls/service-credentials/service-tokens/",
                )
            elif days < SERVICE_TOKEN_WARN_DAYS:
                r.add(
                    "zt.service_token_expiring",
                    "medium",
                    res,
                    f"Expires in {days:.0f} days",
                    "Automation using this token will start failing.",
                    _fix("POST", f"{base}/access/service_tokens/{t.get('id')}/refresh"),
                    "/cloudflare-one/access-controls/service-credentials/service-tokens/",
                )

    async def tunnels() -> None:
        for t in await ctx.all_items(f"{base}/cfd_tunnel", {"is_deleted": False}):
            status, res = t.get("status"), f"tunnel:{t.get('name')}"
            if status == "down":
                r.add(
                    "zt.tunnel_down",
                    "medium",
                    res,
                    "Tunnel is down (no connectors)",
                    "Everything routed through it is unreachable.",
                    "Check cloudflared on the host.",
                    "/cloudflare-one/networks/connectors/cloudflare-tunnel/",
                )
            elif status == "degraded":
                r.add(
                    "zt.tunnel_degraded",
                    "low",
                    res,
                    "Tunnel is degraded",
                    "At least one connection is unhealthy; there's less redundancy.",
                    "Check cloudflared logs on the connector hosts.",
                    "/cloudflare-one/networks/connectors/cloudflare-tunnel/",
                )
            elif status == "inactive":
                r.add(
                    "zt.tunnel_inactive",
                    "info",
                    res,
                    "Tunnel has never connected",
                    "Probably left over; delete it if unused.",
                    None,
                    "/cloudflare-one/networks/connectors/cloudflare-tunnel/",
                )

    await asyncio.gather(
        r.run("access apps", apps, "Access: Apps and Policies Read"),
        r.run("service tokens", service_tokens, "Access: Service Tokens Read"),
        r.run("tunnels", tunnels, "Cloudflare Tunnel Read"),
    )


async def review_zero_trust(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    r = Review(ctx, f"zero_trust:{account_id}")
    await _zero_trust(r, account_id)
    return r.report(args.get("min_severity") or "info")


# ======================= all =======================


async def review_all(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    max_zones = int(args.get("max_zones") or 10)
    r = Review(ctx, f"account:{account_id} (everything)")
    areas: dict[str, Review] = {}

    async def area(name: str, fn: Any) -> None:
        sub = Review(ctx, name)
        areas[name] = sub
        await fn(sub)

    zones = await r.run("zones", ctx.all_zones, "Zone Read") or []
    zones = [z for z in zones if (z.get("account") or {}).get("id") in (None, account_id)]
    gate = asyncio.Semaphore(3)

    async def one_zone(sub: Review, zone: dict[str, Any]) -> None:
        async with gate:
            await _zone(sub, zone["id"], args.get("include_traffic", True))

    await asyncio.gather(
        area("account", lambda s: _account(s, account_id)),
        area("workers", lambda s: s.run("workers", lambda: _workers(s, account_id), "Workers Scripts Read")),
        area("storage", lambda s: _storage(s, account_id)),
        area("zero_trust", lambda s: _zero_trust(s, account_id)),
        *(area(f"zone:{z['name']}", lambda s, z=z: one_zone(s, z)) for z in zones[:max_zones]),
    )
    for sub in areas.values():
        r.findings += sub.findings
        r.skipped += [{**s, "area": sub.scope} for s in sub.skipped]
        r.checks += sub.checks
        r.ignored_count += sub.ignored_count
    out = r.report(args.get("min_severity") or "low", limit=int(args.get("top") or 25))
    out["scorecard"] = {
        name: {"score": sub.report()["score"], "counts": sub.report()["counts"]}
        for name, sub in sorted(areas.items())
    }
    if len(zones) > max_zones:
        out["zones_not_reviewed"] = [z["name"] for z in zones[max_zones:]]
    out["note"] = (
        "Top findings only; run review_zone, review_account, review_workers, review_storage or review_zero_trust for one area in full. "
        + out["note"]
    )
    return out


COMMON = {"min_severity": MIN_SEVERITY}

SPECS = [
    ToolSpec(
        name="review_zone",
        title="Review a zone",
        group="review",
        description=(
            "Review one zone and report findings: dangling CNAMEs (subdomain takeover), origin IPs "
            "exposed by DNS-only records, SPF/DMARC/CAA, DNSSEC, SSL mode, minimum TLS, Always Use "
            "HTTPS, HSTS, certificates, security level, performance settings, and 5xx rate and cache "
            "ratio over 7 days. Read-only; each finding has evidence, why it matters and a suggested fix."
        ),
        properties={
            "zone_id": ZONE,
            "include_traffic": {
                "type": "boolean",
                "description": "Also check 7 days of traffic (default true)",
            },
            **COMMON,
        },
        required=("zone_id",),
        handler=review_zone,
    ),
    ToolSpec(
        name="review_account",
        title="Review account access",
        group="review",
        description="Review who and what can change the account: members without 2FA, Super Administrator count, pending invites, API tokens (no expiry, unused 90 days, unrestricted writers), and Registrar domains (expiry without auto-renew, transfer lock).",
        properties={"account_id": ACCOUNT, **COMMON},
        handler=review_account,
    ),
    ToolSpec(
        name="review_workers",
        title="Review Workers",
        group="review",
        description="Review Workers: old compatibility dates, observability off, routes to deleted scripts, error rate and idle scripts over 7 days (GraphQL), and workers.dev left on for scripts on custom domains.",
        properties={"account_id": ACCOUNT, **COMMON},
        handler=review_workers,
    ),
    ToolSpec(
        name="review_storage",
        title="Review storage",
        group="review",
        description="Review R2, D1, Queues and KV: public r2.dev buckets, empty databases and namespaces, and queues without consumers.",
        properties={"account_id": ACCOUNT, **COMMON},
        handler=review_storage,
    ),
    ToolSpec(
        name="review_zero_trust",
        title="Review Zero Trust",
        group="review",
        description="Review Zero Trust: Access apps with no policy or an Everyone allow/bypass, service tokens expired or near expiry, and tunnels that are down, degraded or never connected.",
        properties={"account_id": ACCOUNT, **COMMON},
        handler=review_zero_trust,
    ),
    ToolSpec(
        name="review_traffic",
        title="Review zone traffic",
        group="review",
        description="Traffic health for a zone over N days: 5xx rate and cache hit ratio findings, with totals, status codes and top countries.",
        properties={
            "zone_id": ZONE,
            "days": {"type": "integer", "minimum": 1, "maximum": 30, "description": "Default 7"},
            **COMMON,
        },
        required=("zone_id",),
        handler=review_traffic,
    ),
    ToolSpec(
        name="review_all",
        title="Review everything",
        group="review",
        description=(
            "Review the whole account: access, Workers, storage, Zero Trust and up to max_zones zones. "
            "Returns a score per area and the top findings (low and above by default). Can take a "
            "minute on large accounts."
        ),
        properties={
            "account_id": ACCOUNT,
            "max_zones": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Default 10"},
            "top": {
                "type": "integer",
                "minimum": 1,
                "maximum": 200,
                "description": "Findings to return (default 25)",
            },
            "include_traffic": {"type": "boolean", "description": "Check each zone's traffic (default true)"},
            **COMMON,
        },
        handler=review_all,
    ),
]
