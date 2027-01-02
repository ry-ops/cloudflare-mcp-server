"""Review engine: checks, ignore rules and skipped checks, with the API mocked."""

import json
import re

import httpx
import pytest
from mcp import Client

from cloudflare_mcp_server import review as engine
from cloudflare_mcp_server.review import ignored

from .conftest import ACCOUNT_ID, ZONE_ID, ok

A = f"/accounts/{ACCOUNT_ID}"
PAGE = {"page": 1, "total_pages": 1}
DENIED = {
    "success": False,
    "errors": [{"code": 9109, "message": "Unauthorized to access requested resource"}],
}


async def call(server, name, args=None):
    async with Client(server.server) as client:
        result = await client.call_tool(name, args or {})
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


def ids(report):
    return {f["id"] for f in report["findings"]}


def settings_responder(values):
    def respond(request):
        key = request.url.path.rsplit("/", 1)[-1]
        if key in values:
            return httpx.Response(
                200, json={"success": True, "errors": [], "result": {"id": key, "value": values[key]}}
            )
        return httpx.Response(
            404, json={"success": False, "errors": [{"code": 1003, "message": "no such setting"}]}
        )

    return respond


def mock_zone(api, records, settings=None, dnssec="disabled", traffic=None):
    api.get(f"/zones/{ZONE_ID}").mock(
        return_value=ok({"id": ZONE_ID, "name": "example.com", "paused": False})
    )
    api.get("/zones").mock(
        return_value=ok(
            [{"id": ZONE_ID, "name": "example.com", "account": {"id": ACCOUNT_ID}}], result_info=PAGE
        )
    )
    api.route(method="GET", url__regex=rf".*/zones/{ZONE_ID}/settings/\w+$").mock(
        side_effect=settings_responder(settings or {})
    )
    api.get(f"/zones/{ZONE_ID}/dnssec").mock(return_value=ok({"status": dnssec}))
    api.get(f"/zones/{ZONE_ID}/ssl/certificate_packs").mock(return_value=ok([], result_info=PAGE))
    api.get(f"/zones/{ZONE_ID}/dns_records").mock(return_value=ok(records, result_info=PAGE))
    groups = traffic or []
    api.post("/graphql").mock(
        return_value=httpx.Response(
            200, json={"data": {"viewer": {"zones": [{"httpRequests1dGroups": groups}]}}}
        )
    )


@pytest.fixture
def no_dns(monkeypatch):
    seen = []

    async def fake(host, http=None, timeout=5.0):
        seen.append(host)
        return host != "gone.herokudns.com"

    monkeypatch.setattr(engine, "resolves", fake)
    monkeypatch.setattr("cloudflare_mcp_server.tools.review.resolves", fake)
    return seen


RECORDS = [
    {
        "id": "r1",
        "type": "CNAME",
        "name": "old.example.com",
        "content": "gone.herokudns.com",
        "proxied": False,
    },
    {"id": "r2", "type": "CNAME", "name": "www.example.com", "content": "example.com", "proxied": True},
    {"id": "r3", "type": "A", "name": "example.com", "content": "93.184.215.14", "proxied": True},
    {"id": "r4", "type": "A", "name": "direct.example.com", "content": "93.184.215.14", "proxied": False},
    {"id": "r5", "type": "MX", "name": "example.com", "content": "mx.example.net", "priority": 10},
    {"id": "r6", "type": "TXT", "name": "_dmarc.example.com", "content": '"v=DMARC1; p=none"'},
]


async def test_review_zone(make_server, api, no_dns):
    mock_zone(
        api,
        RECORDS,
        {
            "ssl": "flexible",
            "min_tls_version": "1.0",
            "always_use_https": "off",
            "security_header": {"strict_transport_security": {"enabled": False}},
            "brotli": "on",
        },
    )
    report = await call(make_server(), "review_zone", {"zone_id": ZONE_ID, "include_traffic": False})
    found = ids(report)
    assert {
        "tls.ssl_flexible",
        "tls.min_version",
        "tls.always_https_off",
        "tls.hsts_off",
        "dns.dnssec_off",
    } <= found
    assert {
        "dns.dangling_cname",
        "dns.origin_ip_exposed",
        "dns.spf_missing",
        "dns.dmarc_none",
        "dns.caa_missing",
    } <= found
    # Only the outside name was looked up; names inside your own zones aren't.
    assert no_dns == ["gone.herokudns.com"]
    dangling = next(f for f in report["findings"] if f["id"] == "dns.dangling_cname")
    assert (
        dangling["severity"] == "high"
        and dangling["fix"]["method"] == "DELETE"
        and dangling["fix"]["path"].endswith("/r1")
    )
    assert dangling["docs"].startswith("https://developers.cloudflare.com/")
    assert report["findings"][0]["severity"] == "high"
    assert report["scope"] == "zone:example.com" and report["score"] < 100


async def test_review_zone_clean_settings(make_server, api, no_dns):
    records = [
        {"id": "a", "type": "A", "name": "example.com", "content": "93.184.215.14", "proxied": True},
        {"id": "t", "type": "TXT", "name": "example.com", "content": "v=spf1 -all"},
        {"id": "d", "type": "TXT", "name": "_dmarc.example.com", "content": "v=DMARC1; p=reject"},
        {"id": "c", "type": "CAA", "name": "example.com", "content": '0 issue "letsencrypt.org"'},
    ]
    settings = {
        "ssl": "strict",
        "min_tls_version": "1.2",
        "always_use_https": "on",
        "security_header": {"strict_transport_security": {"enabled": True}},
        "tls_1_3": "on",
        "security_level": "medium",
        "brotli": "on",
        "http3": "on",
        "early_hints": "on",
    }
    mock_zone(api, records, settings, dnssec="active")
    report = await call(make_server(), "review_zone", {"zone_id": ZONE_ID, "include_traffic": False})
    assert report["findings"] == [] and report["score"] == 100


async def test_traffic_findings(make_server, api, no_dns):
    groups = [
        {
            "dimensions": {"date": "2026-12-01"},
            "sum": {
                "requests": 2000,
                "cachedRequests": 100,
                "responseStatusMap": [{"edgeResponseStatus": 502, "requests": 200}],
            },
        }
    ]
    mock_zone(api, [], traffic=groups)
    report = await call(make_server(), "review_traffic", {"zone_id": ZONE_ID})
    assert {"traffic.5xx_rate", "traffic.low_cache_ratio"} == ids(report)
    assert report["traffic"]["totals"]["requests"] == 2000
    assert next(f for f in report["findings"] if f["id"] == "traffic.5xx_rate")["severity"] == "high"


async def test_ignore_rules(make_server, api, no_dns):
    mock_zone(api, RECORDS, {"ssl": "flexible"})
    server = make_server(review_ignore=frozenset({"dns.*", "tls.ssl_flexible@example.com"}))
    report = await call(server, "review_zone", {"zone_id": ZONE_ID, "include_traffic": False})
    assert not any(f["id"].startswith("dns.") or f["id"] == "tls.ssl_flexible" for f in report["findings"])
    assert report["ignored_by_CLOUDFLARE_REVIEW_IGNORE"] >= 5


def test_ignored():
    assert ignored(frozenset({"dns.caa_missing"}), "dns.caa_missing", "zone:a.com")
    assert ignored(frozenset({"dns.*"}), "dns.spf_missing", "zone:a.com")
    assert ignored(frozenset({"dns.caa_missing@b.com"}), "dns.caa_missing", "zone:b.com")
    assert not ignored(frozenset({"dns.caa_missing@b.com"}), "dns.caa_missing", "zone:a.com")
    assert not ignored(frozenset(), "dns.caa_missing", "zone:a.com")


async def test_review_account_skips_without_permission(make_server, api):
    api.get(f"{A}/members").mock(
        return_value=ok(
            [
                {
                    "id": "m1",
                    "status": "accepted",
                    "user": {"email": "a@example.com", "two_factor_authentication_enabled": False},
                    "roles": [{"name": "Super Administrator - All Privileges"}],
                },
                {
                    "id": "m2",
                    "status": "accepted",
                    "user": {"email": "b@example.com", "two_factor_authentication_enabled": True},
                    "roles": [{"name": "Administrator"}],
                },
            ],
            result_info=PAGE,
        )
    )
    api.get("/user/tokens").respond(403, json=DENIED)
    api.get(f"{A}/tokens").respond(403, json=DENIED)
    api.get(f"{A}/registrar/registrations").mock(
        return_value=ok(
            [
                {
                    "domain_name": "example.com",
                    "expires_at": "2000-01-01T00:00:00Z",
                    "auto_renew": False,
                    "locked": False,
                }
            ],
            result_info={"cursor": ""},
        )
    )
    report = await call(make_server(), "review_account")
    assert {"account.member_no_2fa", "registrar.expiring", "registrar.unlocked"} == ids(report)
    assert (
        report["skipped"][0]["check"] == "api tokens"
        and "API Tokens Read" in report["skipped"][0]["token_needs_one_of"]
    )


async def test_review_tokens(make_server, api):
    api.get(f"{A}/members").mock(return_value=ok([], result_info=PAGE))
    api.get(f"{A}/registrar/registrations").respond(403, json=DENIED)
    api.get("/user/tokens").mock(
        return_value=ok(
            [
                {
                    "name": "ci",
                    "status": "active",
                    "last_used_on": None,
                    "condition": {},
                    "policies": [{"permission_groups": [{"name": "DNS Write"}]}],
                }
            ],
            result_info=PAGE,
        )
    )
    api.get(f"{A}/tokens").respond(403, json=DENIED)
    report = await call(make_server(), "review_account")
    assert {"token.no_expiry", "token.unused", "token.no_ip_restriction"} == ids(report)
    assert [s["check"] for s in report["skipped"]] == ["registrar"]


async def test_review_zero_trust(make_server, api):
    api.get(f"{A}/access/apps").mock(
        return_value=ok(
            [
                {
                    "name": "open",
                    "type": "self_hosted",
                    "domain": "x.example.com",
                    "policies": [{"name": "all", "decision": "allow", "include": [{"everyone": {}}]}],
                },
                {"name": "bare", "type": "self_hosted", "domain": "y.example.com", "policies": []},
                {
                    "name": "ok",
                    "type": "self_hosted",
                    "policies": [{"decision": "allow", "include": [{"email": {"email": "a@example.com"}}]}],
                },
                {"name": "launcher", "type": "app_launcher", "policies": []},
            ],
            result_info=PAGE,
        )
    )
    api.get(f"{A}/access/service_tokens").mock(
        return_value=ok([{"id": "s", "name": "bot", "expires_at": "2000-01-01T00:00:00Z"}], result_info=PAGE)
    )
    api.get(f"{A}/cfd_tunnel").mock(
        return_value=ok(
            [{"name": "home", "status": "down"}, {"name": "fine", "status": "healthy"}], result_info=PAGE
        )
    )
    report = await call(make_server(), "review_zero_trust")
    assert {"zt.allow_everyone", "zt.app_no_policy", "zt.service_token_expired", "zt.tunnel_down"} == ids(
        report
    )
    assert sum(f["id"] == "zt.app_no_policy" for f in report["findings"]) == 1


async def test_review_storage(make_server, api):
    api.get(f"{A}/r2/buckets").mock(return_value=ok({"buckets": [{"name": "pub"}, {"name": "priv"}]}))
    api.get(f"{A}/r2/buckets/pub/domains/managed").mock(
        return_value=ok({"enabled": True, "domain": "pub-x.r2.dev"})
    )
    api.get(f"{A}/r2/buckets/priv/domains/managed").mock(return_value=ok({"enabled": False}))
    api.get(f"{A}/d1/database").mock(
        return_value=ok(
            [
                {"uuid": "d-empty", "name": "empty", "num_tables": 0},
                {"uuid": "d-stale", "name": "stale", "num_tables": 0},
                {"uuid": "d-used", "name": "used", "num_tables": 3},
            ],
            result_info=PAGE,
        )
    )
    api.get(f"{A}/d1/database/d-empty").mock(return_value=ok({"name": "empty", "num_tables": 0}))
    # The list reports 0 tables for databases that have some; the detail call is right.
    api.get(f"{A}/d1/database/d-stale").mock(return_value=ok({"name": "stale", "num_tables": 31}))
    api.get(f"{A}/queues").mock(return_value=ok([{"queue_name": "jobs", "consumers": []}], result_info=PAGE))
    api.get(f"{A}/storage/kv/namespaces").respond(403, json=DENIED)
    report = await call(make_server(), "review_storage")
    assert {"storage.r2_public_dev_url", "storage.d1_empty", "storage.queue_no_consumer"} == ids(report)
    assert [f["resource"] for f in report["findings"] if f["id"] == "storage.d1_empty"] == ["d1:empty"]
    assert report["skipped"][0]["check"] == "kv namespaces"
    assert next(f for f in report["findings"] if f["id"] == "storage.r2_public_dev_url")["fix"]["body"] == {
        "enabled": False
    }


async def test_review_workers(make_server, api):
    api.get(f"{A}/workers/scripts").mock(
        return_value=ok(
            [
                {"id": "api", "compatibility_date": "2021-01-01", "observability": {"enabled": False}},
                {"id": "web", "compatibility_date": "2099-01-01", "observability": {"enabled": True}},
            ]
        )
    )
    api.get("/zones").mock(return_value=ok([{"id": ZONE_ID, "name": "example.com"}], result_info=PAGE))
    api.get(f"/zones/{ZONE_ID}/workers/routes").mock(
        return_value=ok([{"pattern": "example.com/old/*", "script": "deleted"}])
    )
    api.post("/graphql").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "viewer": {
                        "accounts": [
                            {
                                "workersInvocationsAdaptive": [
                                    {
                                        "dimensions": {"scriptName": "api"},
                                        "sum": {"requests": 1000, "errors": 100},
                                    }
                                ]
                            }
                        ]
                    }
                }
            },
        )
    )
    api.get(f"{A}/workers/domains").mock(return_value=ok([{"service": "api", "hostname": "api.example.com"}]))
    api.get(f"{A}/workers/scripts/api/subdomain").mock(return_value=ok({"enabled": True}))
    report = await call(make_server(), "review_workers")
    assert {
        "workers.old_compat_date",
        "workers.observability_off",
        "workers.route_missing_script",
        "workers.error_rate",
        "workers.idle",
        "workers.workers_dev_on",
    } == ids(report)
    idle = next(f for f in report["findings"] if f["id"] == "workers.idle")
    assert idle["resource"] == "worker:web"


async def test_review_all_scorecard(make_server, api, no_dns):
    mock_zone(api, RECORDS, {"ssl": "flexible"})
    for path in (
        "/members",
        "/access/apps",
        "/access/service_tokens",
        "/cfd_tunnel",
        "/d1/database",
        "/queues",
        "/storage/kv/namespaces",
    ):
        api.get(f"{A}{path}").mock(return_value=ok([], result_info=PAGE))
    api.get(re.compile(r".*/(user|accounts/[^/]+)/tokens$")).respond(403, json=DENIED)
    api.get(f"{A}/registrar/registrations").mock(return_value=ok([], result_info={"cursor": ""}))
    api.get(f"{A}/workers/scripts").mock(return_value=ok([]))
    api.get(f"/zones/{ZONE_ID}/workers/routes").mock(return_value=ok([]))
    api.get(f"{A}/workers/domains").mock(return_value=ok([]))
    api.get(f"{A}/r2/buckets").mock(return_value=ok({"buckets": []}))
    report = await call(make_server(), "review_all", {"include_traffic": False, "top": 3})
    assert set(report["scorecard"]) == {"account", "workers", "storage", "zero_trust", "zone:example.com"}
    assert len(report["findings"]) == 3 and report["more_findings"] > 0
    assert report["findings"][0]["severity"] == "high"
    assert report["scorecard"]["zone:example.com"]["score"] < 100
    assert all(f["severity"] != "info" for f in report["findings"])


async def test_resolves_only_nxdomain_is_gone(api):
    from cloudflare_mcp_server.review import DOH_URL, resolves

    def answer(request):
        status = {"gone.example": 3, "txt-only.example": 0}.get(request.url.params["name"], 2)
        return httpx.Response(200, json={"Status": status})

    api.get(DOH_URL).mock(side_effect=answer)
    async with httpx.AsyncClient() as http:
        assert await resolves("gone.example", http=http) is False
        assert await resolves("txt-only.example", http=http) is True  # exists, just no A record
        assert await resolves("servfail.example", http=http) is None


async def test_backup_cert_is_normal(make_server, api, no_dns):
    mock_zone(api, [], {"ssl": "strict"})
    api.get(f"/zones/{ZONE_ID}/ssl/certificate_packs").mock(
        return_value=ok(
            [
                {"type": "universal", "status": "backup_issued", "hosts": ["example.com"]},
                {"type": "advanced", "status": "validation_timed_out", "hosts": ["a.example.com"]},
            ],
            result_info=PAGE,
        )
    )
    report = await call(make_server(), "review_zone", {"zone_id": ZONE_ID, "include_traffic": False})
    certs = [f for f in report["findings"] if f["id"] == "tls.cert_not_active"]
    assert (
        len(certs) == 1 and "validation_timed_out" in certs[0]["evidence"] and certs[0]["severity"] == "high"
    )


async def test_early_hints_5xx_is_info(make_server, api, no_dns):
    mock_zone(api, [])
    groups = [
        {
            "dimensions": {"date": "2026-12-01"},
            "sum": {
                "requests": 2000,
                "cachedRequests": 1000,
                "responseStatusMap": [{"edgeResponseStatus": 504, "requests": 200}],
            },
        }
    ]

    def answer(request):
        if b"early hints" in request.content:
            return httpx.Response(
                200,
                json={"data": {"viewer": {"zones": [{"all": [{"count": 100}], "hints": [{"count": 97}]}]}}},
            )
        return httpx.Response(200, json={"data": {"viewer": {"zones": [{"httpRequests1dGroups": groups}]}}})

    api.post("/graphql").mock(side_effect=answer)
    report = await call(make_server(), "review_traffic", {"zone_id": ZONE_ID})
    assert ids(report) == {"traffic.5xx_early_hints"}
    finding = report["findings"][0]
    assert finding["severity"] == "info" and finding["fix"]["path"].endswith("/settings/early_hints")


async def test_low_cache_on_pages_zone_is_info(make_server, api, no_dns):
    groups = [
        {
            "dimensions": {"date": "2026-12-01"},
            "sum": {"requests": 5000, "cachedRequests": 50, "responseStatusMap": []},
        }
    ]
    records = [
        {"id": "r1", "type": "CNAME", "name": "example.com", "content": "site.pages.dev", "proxied": True},
        {"id": "r2", "type": "AAAA", "name": "api.example.com", "content": "100::", "proxied": True},
        {"id": "r3", "type": "TXT", "name": "example.com", "content": "v=spf1 -all", "proxied": False},
    ]
    mock_zone(api, records, traffic=groups)
    report = await call(make_server(), "review_traffic", {"zone_id": ZONE_ID})
    assert ids(report) == {"traffic.low_cache_ratio_platform"}
    assert report["findings"][0]["evidence"].endswith("served by Pages and Workers")


def test_platform_needs_every_proxied_record():
    from cloudflare_mcp_server.tools.review import _platform

    pages = {"type": "CNAME", "content": "site.pages.dev", "proxied": True}
    origin = {"type": "A", "content": "203.0.113.9", "proxied": True}
    unproxied = {"type": "A", "content": "203.0.113.9", "proxied": False}
    assert _platform([pages, unproxied]) == "Pages"
    assert _platform([pages, origin]) == ""
    assert _platform([]) == ""
    wildcard = {"type": "CNAME", "content": "example.com", "proxied": True}
    assert _platform([pages, wildcard], "example.com") == "Pages"
