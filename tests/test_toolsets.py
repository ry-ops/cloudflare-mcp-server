"""Dedicated tools from the product toolsets, with the Cloudflare API mocked."""

import json

import pytest
from mcp import Client

from cloudflare_mcp_server import CloudflareMCPServer, Config
from cloudflare_mcp_server.tools import TOOLSETS
from cloudflare_mcp_server.tools.storage import is_read_only_sql

from .conftest import ACCOUNT_ID, ZONE_ID, ok

A = f"/accounts/{ACCOUNT_ID}"


async def call(server, name, args=None):
    async with Client(server.server) as client:
        result = await client.call_tool(name, args or {})
    return result.is_error, json.loads(result.content[0].text)


def test_toolsets_filter(make_server):
    names = {t.name for t in make_server(toolsets=frozenset({"dns"})).list_tools()}
    assert "list_dns_records" in names and "cf_api_request" in names and "verify_token" in names
    assert "list_workers" not in names and "list_zones" not in names


def test_unknown_toolset():
    with pytest.raises(ValueError, match="Unknown CLOUDFLARE_TOOLSETS: nope"):
        CloudflareMCPServer(config=Config(api_token="t", toolsets=frozenset({"nope"})))


def test_toolsets_from_env():
    assert Config.from_env({"CLOUDFLARE_API_TOKEN": "t"}).toolsets is None
    assert Config.from_env({"CLOUDFLARE_API_TOKEN": "t", "CLOUDFLARE_TOOLSETS": "all"}).toolsets is None
    cfg = Config.from_env({"CLOUDFLARE_API_TOKEN": "t", "CLOUDFLARE_TOOLSETS": "DNS, workers"})
    assert cfg.toolsets == frozenset({"dns", "workers"})
    assert {"dns", "workers", "storage", "zerotrust"} <= TOOLSETS


@pytest.mark.parametrize(
    ("sql", "ok_"),
    [
        ("SELECT * FROM t", True),
        ("select 1; select 2;", True),
        ("WITH x AS (SELECT 1) SELECT * FROM x", True),
        ("EXPLAIN QUERY PLAN SELECT 1", True),
        ("PRAGMA table_info(users)", True),
        ("SELECT 'delete from t'", True),
        ("-- note\nSELECT 1", True),
        ("PRAGMA foreign_keys = ON", False),
        ("DELETE FROM t", False),
        ("SELECT 1; DROP TABLE t", False),
        ("WITH x AS (SELECT 1) INSERT INTO t SELECT * FROM x", False),
        ("", False),
    ],
)
def test_read_only_sql(sql, ok_):
    assert is_read_only_sql(sql) is ok_


async def test_d1_query_and_execute(make_server, api):
    route = api.post(f"{A}/d1/database/db1/query").mock(
        return_value=ok([{"results": [{"n": 1}], "meta": {"rows_read": 1}, "success": True}])
    )
    is_error, body = await call(
        make_server(), "d1_query", {"database_id": "db1", "sql": "SELECT ?", "params": [1]}
    )
    assert not is_error and body["rows"] == [{"n": 1}]
    assert json.loads(route.calls[0].request.content) == {"sql": "SELECT ?", "params": ["1"]}
    is_error, body = await call(make_server(), "d1_query", {"database_id": "db1", "sql": "UPDATE t SET a=1"})
    assert is_error and "d1_execute" in body["error"]
    is_error, body = await call(make_server(), "d1_execute", {"database_id": "db1", "sql": "DELETE FROM t"})
    assert is_error and "CLOUDFLARE_ALLOW_DESTRUCTIVE" in body["error"]
    is_error, _ = await call(
        make_server(), "d1_execute", {"database_id": "db1", "sql": "INSERT INTO t VALUES (1)"}
    )
    assert not is_error


async def test_batch_deletes_need_destructive(make_server, api):
    is_error, body = await call(
        make_server(), "batch_dns_records", {"zone_id": ZONE_ID, "deletes": [{"id": "r"}]}
    )
    assert is_error and "CLOUDFLARE_ALLOW_DESTRUCTIVE" in body["error"]
    route = api.post(f"/zones/{ZONE_ID}/dns_records/batch").mock(return_value=ok({"posts": [{"id": "n"}]}))
    is_error, _ = await call(
        make_server(),
        "batch_dns_records",
        {"zone_id": ZONE_ID, "posts": [{"type": "A", "name": "x", "content": "192.0.2.1"}]},
    )
    assert not is_error and "posts" in json.loads(route.calls[0].request.content)


async def test_find_dns_records(make_server, api):
    api.get("/zones").mock(
        return_value=ok(
            [{"id": "z1", "name": "a.com"}, {"id": "z2", "name": "b.com"}],
            result_info={"page": 1, "total_pages": 1},
        )
    )
    api.get("/zones/z1/dns_records").mock(
        return_value=ok(
            [{"id": "r1", "type": "A", "name": "a.com", "content": "192.0.2.9"}],
            result_info={"page": 1, "total_pages": 1},
        )
    )
    route = api.get("/zones/z2/dns_records").mock(
        return_value=ok([], result_info={"page": 1, "total_pages": 1})
    )
    is_error, body = await call(make_server(), "find_dns_records", {"content": "192.0.2.9"})
    assert not is_error and body["count"] == 1 and body["records"][0]["zone"] == "a.com"
    assert route.calls[0].request.url.params["content"] == "192.0.2.9"


async def test_zone_settings_read_individually(make_server, api):
    api.get(f"/zones/{ZONE_ID}/settings/ssl").mock(return_value=ok({"id": "ssl", "value": "flexible"}))
    api.get(f"/zones/{ZONE_ID}/settings/nope").respond(
        404, json={"success": False, "errors": [{"code": 1003, "message": "Invalid or missing zone setting"}]}
    )
    is_error, body = await call(
        make_server(), "get_zone_settings", {"zone_id": ZONE_ID, "settings": ["ssl", "nope"]}
    )
    assert not is_error and body["settings"] == {"ssl": "flexible"} and body["not_found"] == ["nope"]


async def test_update_zone_setting(make_server, api):
    route = api.patch(f"/zones/{ZONE_ID}/settings/min_tls_version").mock(return_value=ok({"value": "1.2"}))
    is_error, _ = await call(
        make_server(),
        "update_zone_setting",
        {"zone_id": ZONE_ID, "setting": "min_tls_version", "value": "1.2"},
    )
    assert not is_error and json.loads(route.calls[0].request.content) == {"value": "1.2"}


async def test_explain_rules(make_server, api):
    api.get(f"/zones/{ZONE_ID}/rulesets").mock(
        return_value=ok(
            [
                {
                    "id": "m1",
                    "kind": "managed",
                    "name": "Cloudflare Managed Ruleset",
                    "phase": "http_request_firewall_managed",
                },
                {"id": "z1", "kind": "zone", "name": "default", "phase": "http_request_firewall_custom"},
            ]
        )
    )
    api.get(f"/zones/{ZONE_ID}/rulesets/z1").mock(
        return_value=ok(
            {
                "rules": [
                    {"description": "block bad", "action": "block", "expression": "ip.src eq 192.0.2.1"},
                    {
                        "action": "execute",
                        "action_parameters": {"id": "m1"},
                        "expression": "true",
                        "enabled": False,
                    },
                ]
            }
        )
    )
    is_error, body = await call(make_server(), "explain_rules", {"zone_id": ZONE_ID})
    assert not is_error and body["rule_count"] == 2
    rules = body["phases"]["http_request_firewall_custom"]
    assert (
        rules[0]["action"] == "block"
        and rules[1]["runs"] == "Cloudflare Managed Ruleset"
        and rules[1]["enabled"] is False
    )


async def test_list_workers_and_logs(make_server, api):
    api.get(f"{A}/workers/scripts").mock(
        return_value=ok(
            [{"id": "w1", "compatibility_date": "2024-01-01", "observability": {"enabled": False}}]
        )
    )
    is_error, body = await call(make_server(), "list_workers")
    assert not is_error and body["workers"][0] == {
        "name": "w1",
        "modified_on": None,
        "compatibility_date": "2024-01-01",
        "usage_model": None,
        "handlers": None,
        "has_assets": None,
        "observability": False,
        "logpush": None,
        "last_deployed_from": None,
    }
    route = api.post(f"{A}/workers/observability/telemetry/query").mock(
        return_value=ok({"events": {"events": [{"$metadata": {"message": "boom"}}]}})
    )
    is_error, body = await call(
        make_server(),
        "query_worker_logs",
        {"script_name": "w1", "errors_only": True, "search": "boom", "hours": 2},
    )
    assert not is_error and body["count"] == 1
    sent = json.loads(route.calls[0].request.content)
    assert (
        sent["view"] == "events" and sent["dry"] is True and sent["parameters"]["needle"] == {"value": "boom"}
    )
    assert {f["key"] for f in sent["parameters"]["filters"]} == {"$workers.scriptName", "$metadata.level"}
    assert sent["timeframe"]["to"] - sent["timeframe"]["from"] == 2 * 3600 * 1000


async def test_get_worker_hides_plain_text_values(make_server, api):
    base = f"{A}/workers/scripts/w1"
    api.get(f"{base}/settings").mock(
        return_value=ok(
            {
                "bindings": [
                    {"name": "API_URL", "type": "plain_text", "text": "https://x"},
                    {"name": "DB", "type": "d1", "id": "d1id"},
                ]
            }
        )
    )
    api.get(f"{base}/subdomain").mock(return_value=ok({"enabled": True}))
    api.get(f"{base}/secrets").mock(return_value=ok([{"name": "TOKEN", "type": "secret_text"}]))
    api.get(f"{A}/workers/domains").mock(return_value=ok([{"hostname": "api.example.com"}]))
    api.get(f"{base}/deployments").mock(return_value=ok({"deployments": [{"id": "dep"}]}))
    is_error, body = await call(make_server(), "get_worker", {"script_name": "w1"})
    assert not is_error
    assert body["bindings"] == [
        {"name": "API_URL", "type": "plain_text"},
        {"name": "DB", "type": "d1", "id": "d1id"},
    ]
    assert body["secrets"] == ["TOKEN"] and body["custom_domains"] == ["api.example.com"]
    _, body = await call(make_server(), "get_worker", {"script_name": "w1", "include_values": True})
    assert body["bindings"][0]["text"] == "https://x"


async def test_r2_buckets_unwrap(make_server, api):
    api.get(f"{A}/r2/buckets").mock(return_value=ok({"buckets": [{"name": "b1"}]}))
    is_error, body = await call(make_server(), "list_r2_buckets")
    assert not is_error and body == [{"name": "b1"}]


async def test_vectorize_query_with_text(make_server, api):
    api.get(f"{A}/vectorize/v2/indexes/docs").mock(return_value=ok({"config": {"dimensions": 3}}))
    is_error, body = await call(make_server(), "vectorize_query", {"index_name": "docs", "text": "hi"})
    assert is_error and "No default embedding model for 3" in body["error"]
    api.get(f"{A}/vectorize/v2/indexes/docs").mock(return_value=ok({"config": {"dimensions": 768}}))
    emb = api.post(f"{A}/ai/run/@cf/baai/bge-base-en-v1.5").mock(return_value=ok({"data": [[0.1] * 768]}))
    q = api.post(f"{A}/vectorize/v2/indexes/docs/query").mock(
        return_value=ok({"count": 1, "matches": [{"id": "a", "score": 0.9}]})
    )
    is_error, body = await call(
        make_server(), "vectorize_query", {"index_name": "docs", "text": "hi", "top_k": 3}
    )
    assert (
        not is_error
        and body["matches"][0]["id"] == "a"
        and body["embedding_model"] == "@cf/baai/bge-base-en-v1.5"
    )
    assert json.loads(emb.calls[0].request.content) == {"text": ["hi"]}
    assert json.loads(q.calls[0].request.content)["topK"] == 3


async def test_api_tokens_permission_errors_are_reported(make_server, api):
    api.get("/user/tokens").respond(
        403, json={"success": False, "errors": [{"code": 9109, "message": "Unauthorized"}]}
    )
    api.get(f"{A}/tokens").mock(
        return_value=ok(
            [
                {
                    "name": "ci",
                    "status": "active",
                    "policies": [{"permission_groups": [{"name": "DNS Write"}]}],
                    "condition": {},
                }
            ],
            result_info={"page": 1, "total_pages": 1},
        )
    )
    is_error, body = await call(make_server(), "list_api_tokens")
    assert not is_error and "API Tokens Read" in body["user_tokens_error"]
    assert (
        body["tokens"][0]["permission_groups"] == ["DNS Write"]
        and body["tokens"][0]["ip_restricted"] is False
    )


async def test_audit_logs_hide_views(make_server, api):
    route = api.get(f"{A}/logs/audit").mock(
        return_value=ok(
            [
                {
                    "action": {"type": "update", "time": "t"},
                    "actor": {"email": "a@example.com", "type": "user"},
                    "resource": {"product": "dns"},
                    "raw": {"method": "PATCH", "uri": "/x"},
                }
            ]
        )
    )
    is_error, body = await call(make_server(), "get_audit_logs", {"hours": 2})
    assert (
        not is_error
        and body["events"][0]["action"] == "update"
        and body["events"][0]["request"] == "PATCH /x"
    )
    assert route.calls[0].request.url.params["action_type.not"] == "view"


async def test_access_apps_rule_kinds(make_server, api):
    api.get(f"{A}/access/apps").mock(
        return_value=ok(
            [
                {
                    "name": "app",
                    "policies": [
                        {
                            "name": "p",
                            "decision": "allow",
                            "include": [{"everyone": {}}],
                            "require": [],
                            "exclude": [],
                        }
                    ],
                }
            ],
            result_info={"page": 1, "total_pages": 1},
        )
    )
    is_error, body = await call(make_server(), "list_access_apps")
    assert not is_error and body[0]["policies"][0]["include"] == ["everyone"]


async def test_hyperdrive_hides_passwords(make_server, api):
    api.get(f"{A}/hyperdrive/configs").mock(
        return_value=ok(
            [{"name": "h", "origin": {"host": "db", "password": "secret"}}],
            result_info={"page": 1, "total_pages": 1},
        )
    )
    is_error, body = await call(make_server(), "list_hyperdrive_configs")
    assert not is_error and "password" not in body[0]["origin"]
