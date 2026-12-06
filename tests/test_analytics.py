import json
from datetime import date, datetime, timezone

import pytest
from mcp import Client

from cloudflare_mcp_server.tools.analytics import parse_day, summarize

from .conftest import ZONE_ID

NOW = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
TODAY = NOW.date()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, TODAY),
        ("2026-11-01", date(2026, 11, 1)),
        ("2026-11-01T23:00:00Z", date(2026, 11, 1)),
        ("7d", date(2026, 11, 29)),
        ("2w", date(2026, 11, 22)),
        ("24h", date(2026, 12, 5)),
        ("-1440", date(2026, 12, 5)),
        ("-0", TODAY),
    ],
)
def test_parse_day(value, expected):
    assert parse_day(value, now=NOW, default=TODAY) == expected


def test_parse_day_rejects_garbage():
    with pytest.raises(ValueError, match="Can't read the date"):
        parse_day("last tuesday", now=NOW, default=TODAY)


GROUPS = [
    {
        "dimensions": {"date": "2026-12-05"},
        "sum": {
            "requests": 100,
            "cachedRequests": 60,
            "bytes": 1000,
            "cachedBytes": 600,
            "threats": 2,
            "pageViews": 40,
            "responseStatusMap": [
                {"edgeResponseStatus": 200, "requests": 90},
                {"edgeResponseStatus": 502, "requests": 10},
            ],
            "countryMap": [
                {"clientCountryName": "US", "requests": 70, "threats": 1},
                {"clientCountryName": "DE", "requests": 30, "threats": 1},
            ],
        },
        "uniq": {"uniques": 12},
    },
    {
        "dimensions": {"date": "2026-12-06"},
        "sum": {
            "requests": 100,
            "cachedRequests": 20,
            "bytes": 500,
            "cachedBytes": 100,
            "threats": 0,
            "pageViews": 10,
            "responseStatusMap": [
                {"edgeResponseStatus": 200, "requests": 95},
                {"edgeResponseStatus": 404, "requests": 5},
            ],
            "countryMap": [{"clientCountryName": "DE", "requests": 100, "threats": 0}],
        },
        "uniq": {"uniques": 9},
    },
]


def test_summarize():
    out = summarize(GROUPS)
    t = out["totals"]
    assert (t["requests"], t["cached_requests"], t["bytes"], t["threats"]) == (200, 80, 1500, 2)
    assert t["cache_hit_ratio"] == 0.4 and t["error_rate_5xx"] == 0.05 and t["error_rate_4xx"] == 0.025
    assert out["status_codes"] == {"200": 185, "502": 10, "404": 5}
    assert out["top_countries"][0] == {"country": "DE", "requests": 130, "threats": 1}
    assert [d["uniques"] for d in out["daily"]] == [12, 9]


def test_summarize_empty():
    assert summarize([])["totals"]["cache_hit_ratio"] is None


async def test_tool_sends_graphql(make_server, api):
    route = api.post("/graphql").respond(
        200, json={"data": {"viewer": {"zones": [{"httpRequests1dGroups": GROUPS}]}}, "errors": None}
    )
    server = make_server()
    async with Client(server.server) as client:
        result = await client.call_tool(
            "get_zone_analytics", {"zone_id": ZONE_ID, "since": "2026-12-05", "until": "2026-12-06"}
        )
    assert result.is_error is False
    body = json.loads(result.content[0].text)
    assert body["totals"]["requests"] == 200
    sent = json.loads(route.calls[0].request.content)
    assert sent["variables"] == {"zoneTag": ZONE_ID, "since": "2026-12-05", "until": "2026-12-06"}
    assert "httpRequests1dGroups" in sent["query"]


async def test_since_after_until(make_server):
    server = make_server()
    async with Client(server.server) as client:
        result = await client.call_tool(
            "get_zone_analytics", {"zone_id": ZONE_ID, "since": "2026-12-06", "until": "2026-12-01"}
        )
    assert result.is_error
