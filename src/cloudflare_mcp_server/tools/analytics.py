"""Zone traffic analytics, from the GraphQL Analytics API.

The REST Zone Analytics endpoint (/zones/{id}/analytics/dashboard) is deprecated; this uses the
httpRequests1dGroups dataset instead, which every plan has.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ..context import Context
from ..registry import ZONE, ToolSpec

QUERY = """
query ZoneTraffic($zoneTag: string, $since: Date, $until: Date) {
  viewer {
    zones(filter: { zoneTag: $zoneTag }) {
      httpRequests1dGroups(
        limit: 400
        filter: { date_geq: $since, date_leq: $until }
        orderBy: [date_ASC]
      ) {
        dimensions { date }
        sum {
          requests
          cachedRequests
          bytes
          cachedBytes
          threats
          pageViews
          responseStatusMap { edgeResponseStatus requests }
          countryMap { clientCountryName requests threats }
        }
        uniq { uniques }
      }
    }
  }
}
"""

RELATIVE = re.compile(r"^(\d+)\s*([dhw])$", re.IGNORECASE)
DEFAULT_DAYS = 7


def parse_day(value: str | None, *, now: datetime, default: date) -> date:
    """A date from YYYY-MM-DD, an ISO time, a relative span (7d, 24h, 2w) or legacy minutes (-1440)."""
    if value is None or str(value).strip() in ("", "0", "-0", "now"):
        return default
    text = str(value).strip()
    if re.fullmatch(r"-?\d+", text):  # the old REST API's minutes-from-now
        return (now + timedelta(minutes=int(text) if text.startswith("-") else -int(text))).date()
    m = RELATIVE.match(text)
    if m:
        n, unit = int(m.group(1)), m.group(2).lower()
        delta = {"d": timedelta(days=n), "h": timedelta(hours=n), "w": timedelta(weeks=n)}[unit]
        return (now - delta).date()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        raise ValueError(
            f"Can't read the date {value!r}. Use YYYY-MM-DD, an ISO time, or a span like 7d or 24h."
        ) from None


def summarize(groups: list[dict[str, Any]], top: int = 10) -> dict[str, Any]:
    totals = {k: 0 for k in ("requests", "cached_requests", "bytes", "cached_bytes", "threats", "page_views")}
    statuses: dict[str, int] = {}
    countries: dict[str, dict[str, int]] = {}
    daily = []
    for g in groups:
        s = g.get("sum") or {}
        day = {
            "date": (g.get("dimensions") or {}).get("date"),
            "requests": s.get("requests", 0),
            "cached_requests": s.get("cachedRequests", 0),
            "bytes": s.get("bytes", 0),
            "threats": s.get("threats", 0),
            "page_views": s.get("pageViews", 0),
            "uniques": (g.get("uniq") or {}).get("uniques", 0),
        }
        daily.append(day)
        totals["requests"] += day["requests"]
        totals["cached_requests"] += day["cached_requests"]
        totals["bytes"] += day["bytes"]
        totals["cached_bytes"] += s.get("cachedBytes", 0)
        totals["threats"] += day["threats"]
        totals["page_views"] += day["page_views"]
        for r in s.get("responseStatusMap") or []:
            code = str(r.get("edgeResponseStatus"))
            statuses[code] = statuses.get(code, 0) + r.get("requests", 0)
        for c in s.get("countryMap") or []:
            name = c.get("clientCountryName") or "unknown"
            entry = countries.setdefault(name, {"requests": 0, "threats": 0})
            entry["requests"] += c.get("requests", 0)
            entry["threats"] += c.get("threats", 0)
    req = totals["requests"]
    totals["cache_hit_ratio"] = round(totals["cached_requests"] / req, 4) if req else None
    errors_5xx = sum(n for code, n in statuses.items() if code.startswith("5"))
    errors_4xx = sum(n for code, n in statuses.items() if code.startswith("4"))
    totals["error_rate_5xx"] = round(errors_5xx / req, 4) if req else None
    totals["error_rate_4xx"] = round(errors_4xx / req, 4) if req else None
    return {
        "totals": totals,
        "status_codes": dict(sorted(statuses.items(), key=lambda kv: -kv[1])),
        "top_countries": [
            {"country": name, **v}
            for name, v in sorted(countries.items(), key=lambda kv: -kv[1]["requests"])[:top]
        ],
        "daily": daily,
        "note": "Uniques are counted per day; they can't be added up across days.",
    }


async def get_zone_analytics(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    zone_id = await ctx.zone_id(args["zone_id"])
    now = datetime.now(timezone.utc)
    until = parse_day(args.get("until"), now=now, default=now.date())
    since = parse_day(args.get("since"), now=now, default=until - timedelta(days=DEFAULT_DAYS - 1))
    if since > until:
        raise ValueError(f"since ({since}) is after until ({until})")
    data = await ctx.client.graphql(
        QUERY, {"zoneTag": zone_id, "since": since.isoformat(), "until": until.isoformat()}
    )
    zones = ((data or {}).get("viewer") or {}).get("zones") or []
    groups = zones[0].get("httpRequests1dGroups") if zones else []
    return {
        "zone_id": zone_id,
        "since": since.isoformat(),
        "until": until.isoformat(),
        **summarize(groups or []),
    }


SPECS = [
    ToolSpec(
        name="get_zone_analytics",
        title="Zone traffic analytics",
        group="analytics",
        description=(
            "Traffic for a zone over a date range (default: the last 7 days, by UTC day): requests, "
            "cache hit ratio, bandwidth, threats, page views, 4xx/5xx error rates, status codes, top "
            "countries and a daily breakdown. Uses the GraphQL Analytics API; how far back you can "
            "go depends on the plan."
        ),
        properties={
            "zone_id": ZONE,
            "since": {
                "type": "string",
                "description": "Start: YYYY-MM-DD, an ISO time, or a span like 7d, 24h, 2w",
            },
            "until": {"type": "string", "description": "End (default today): same formats as since"},
        },
        required=("zone_id",),
        handler=get_zone_analytics,
    ),
]
