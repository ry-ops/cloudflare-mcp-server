"""Project help: Wrangler config reading, project_inspect, dns_plan, project_plan, prompts, resources."""

import json

import pytest
from mcp import Client

from cloudflare_mcp_server.project import find_config, for_env, load_config, local_bindings, strip_jsonc

from .conftest import ACCOUNT_ID, ZONE_ID, ok

A = f"/accounts/{ACCOUNT_ID}"
PAGE = {"page": 1, "total_pages": 1}

WRANGLER = """{
  // comment with "quotes"
  "name": "api",
  "main": "src/index.ts",
  "compatibility_date": "2026-01-01",
  "observability": {"enabled": true},
  "routes": [{"pattern": "api.example.com", "custom_domain": true}, "example.com/v1/*"],
  "kv_namespaces": [{"binding": "CACHE", "id": "kv1"}],
  "d1_databases": [{"binding": "DB", "database_name": "main", "database_id": "missing-db"}],
  "vars": {"API_URL": "https://secret.example.com/not-returned"},
  /* block */
  "env": {"staging": {"vars": {"X": "1"}}},
}
"""


async def call(server, name, args=None):
    async with Client(server.server) as client:
        result = await client.call_tool(name, args or {})
    return result.is_error, json.loads(result.content[0].text)


def test_strip_jsonc_keeps_strings():
    text = '{"a": "http://x//y", /* c */ "b": [1,2,], // end\n}'
    assert json.loads(strip_jsonc(text)) == {"a": "http://x//y", "b": [1, 2]}


def test_config_reading(tmp_path):
    (tmp_path / "wrangler.jsonc").write_text(WRANGLER)
    path = find_config(str(tmp_path), [tmp_path])
    cfg = load_config(path)
    assert cfg["name"] == "api"
    names = {b["name"] for b in local_bindings(cfg)}
    assert names == {"CACHE", "DB", "API_URL"}
    staging = for_env(cfg, "staging")
    assert (
        staging["name"] == "api-staging" and "kv_namespaces" not in staging and staging["vars"] == {"X": "1"}
    )
    with pytest.raises(LookupError, match="Environments: staging"):
        for_env(cfg, "prod")


def test_toml(tmp_path):
    (tmp_path / "wrangler.toml").write_text('name = "w"\n[[r2_buckets]]\nbinding = "B"\nbucket_name = "b"\n')
    cfg = load_config(find_config(str(tmp_path / "wrangler.toml"), [tmp_path]))
    assert local_bindings(cfg) == [{"name": "B", "type": "r2_bucket", "ref": "b", "kind": "r2"}]


def test_paths_outside_roots_refused(tmp_path):
    inside = tmp_path / "ok"
    inside.mkdir()
    with pytest.raises(PermissionError, match="outside the allowed project roots"):
        find_config(str(tmp_path), [inside])
    (inside / "notes.txt").write_text("x")
    with pytest.raises(LookupError, match="isn't a Wrangler config"):
        find_config(str(inside / "notes.txt"), [inside])


async def test_project_inspect(make_server, api, tmp_path):
    (tmp_path / "wrangler.jsonc").write_text(WRANGLER)
    (tmp_path / ".dev.vars").write_text("# local\nTOKEN=supersecret\nexport OTHER = x\n")
    api.get(f"{A}/storage/kv/namespaces").mock(
        return_value=ok([{"id": "kv1", "title": "cache"}], result_info=PAGE)
    )
    api.get(f"{A}/d1/database").mock(return_value=ok([{"uuid": "db1", "name": "other"}], result_info=PAGE))
    api.get(f"{A}/workers/scripts").mock(return_value=ok([{"id": "api"}]))
    base = f"{A}/workers/scripts/api"
    api.get(f"{base}/settings").mock(
        return_value=ok(
            {
                "compatibility_date": "2025-01-01",
                "observability": {"enabled": True},
                "bindings": [
                    {"name": "CACHE", "type": "kv_namespace"},
                    {"name": "OLD", "type": "r2_bucket"},
                    {"name": "TOKEN", "type": "secret_text"},
                ],
            }
        )
    )
    api.get(f"{base}/secrets").mock(return_value=ok([{"name": "TOKEN", "type": "secret_text"}]))
    api.get(f"{base}/subdomain").mock(return_value=ok({"enabled": False}))
    api.get(f"{A}/workers/domains").mock(return_value=ok([]))
    api.get("/zones").mock(return_value=ok([{"id": ZONE_ID, "name": "example.com"}], result_info=PAGE))
    api.get(f"/zones/{ZONE_ID}/workers/routes").mock(
        return_value=ok([{"pattern": "example.com/legacy/*", "script": "api"}])
    )
    is_error, body = await call(
        make_server(project_roots=(str(tmp_path),)), "project_inspect", {"path": str(tmp_path)}
    )
    assert not is_error, body
    found = {f["id"] for f in body["findings"]}
    assert {
        "project.binding_target_missing",
        "project.binding_not_deployed",
        "project.binding_only_deployed",
        "project.secret_missing",
        "project.compat_date_drift",
        "project.route_not_deployed",
        "project.route_only_deployed",
        "project.domain_not_deployed",
    } == found
    missing_secret = next(f for f in body["findings"] if f["id"] == "project.secret_missing")
    assert missing_secret["resource"] == "secret:OTHER"
    text = json.dumps(body)
    assert "supersecret" not in text and "not-returned" not in text


async def test_project_inspect_outside_roots(make_server, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    is_error, body = await call(
        make_server(project_roots=(str(tmp_path / "allowed"),)), "project_inspect", {"path": str(other)}
    )
    assert is_error and "CLOUDFLARE_PROJECT_ROOTS" in body["error"]


async def test_dns_plan(make_server, api):
    api.get(f"/zones/{ZONE_ID}").mock(return_value=ok({"id": ZONE_ID, "name": "example.com"}))
    api.get(f"/zones/{ZONE_ID}/dns_records").mock(
        return_value=ok(
            [
                {
                    "id": "a1",
                    "type": "A",
                    "name": "example.com",
                    "content": "192.0.2.1",
                    "proxied": True,
                    "ttl": 1,
                },
                {
                    "id": "w1",
                    "type": "CNAME",
                    "name": "www.example.com",
                    "content": "example.com",
                    "proxied": False,
                    "ttl": 1,
                },
                {"id": "t1", "type": "TXT", "name": "example.com", "content": '"v=spf1 -all"', "ttl": 1},
                {
                    "id": "o1",
                    "type": "A",
                    "name": "old.example.com",
                    "content": "192.0.2.9",
                    "proxied": False,
                    "ttl": 1,
                },
                {"id": "ns", "type": "NS", "name": "example.com", "content": "x.ns.cloudflare.com", "ttl": 1},
            ],
            result_info=PAGE,
        )
    )
    records = [
        {"type": "A", "name": "@", "content": "192.0.2.2", "proxied": True},
        {"type": "CNAME", "name": "www", "content": "example.com.", "proxied": True},
        {"type": "TXT", "name": "@", "content": "v=spf1 -all"},
        {"type": "MX", "name": "@", "content": "mx.example.net", "priority": 10},
    ]
    is_error, plan = await call(make_server(), "dns_plan", {"zone_id": ZONE_ID, "records": records})
    assert not is_error, plan
    assert plan["summary"] == {"create": 1, "change": 2, "delete": 0, "unchanged": 1, "not_in_plan": 1}
    args = plan["apply_with"]["arguments"]
    assert args["posts"] == [
        {"type": "MX", "name": "example.com", "content": "mx.example.net", "priority": 10}
    ]
    assert {"id": "a1", "content": "192.0.2.2"} in args["patches"] and {"id": "w1", "proxied": True} in args[
        "patches"
    ]
    assert "deletes" not in args
    _, pruned = await call(make_server(), "dns_plan", {"zone_id": ZONE_ID, "records": records, "prune": True})
    assert pruned["apply_with"]["arguments"]["deletes"] == [
        {"id": "o1"}
    ]  # the apex NS record is never pruned


async def test_project_plan(make_server, api):
    api.get(f"{A}/storage/kv/namespaces").mock(
        return_value=ok([{"id": "kv1", "title": "cache"}], result_info=PAGE)
    )
    api.get(f"{A}/d1/database").mock(return_value=ok([], result_info=PAGE))
    is_error, plan = await call(
        make_server(),
        "project_plan",
        {"resources": [{"type": "kv", "name": "cache"}, {"type": "d1", "name": "main", "binding": "DB"}]},
    )
    assert not is_error, plan
    kv, d1 = plan["steps"]
    assert kv["status"] == "exists" and kv["id"] == "kv1"
    assert (
        d1["status"] == "create"
        and d1["call"]["path"] == f"{A}/d1/database"
        and d1["call"]["body"] == {"name": "main"}
    )
    assert d1["token_needs_one_of"] and plan["permissions_needed"]
    assert plan["wrangler_config"]["kv_namespaces"] == [{"binding": "CACHE", "id": "kv1"}]
    is_error, body = await call(make_server(), "project_plan", {"resources": [{"type": "lambda"}]})
    assert is_error and "must be one of" in body["error"]


async def test_prompts(make_server):
    server = make_server()
    async with Client(server.server) as client:
        listed = await client.list_prompts()
        names = {p.name for p in listed.prompts}
        assert {"audit_account", "harden_zone", "investigate_5xx", "ship_worker", "clean_up"} <= names
        got = await client.get_prompt("harden_zone", {"zone": "example.com"})
        text = got.messages[0].content.text
        assert text.startswith("Harden the zone example.com.") and "review_zone" in text
    only_dns = make_server(toolsets=frozenset({"dns"}))
    assert not {p.name for p in only_dns.list_prompts()} & {"audit_account", "harden_zone"}


async def test_resources(make_server, api):
    api.get("/zones").mock(
        return_value=ok(
            [{"id": ZONE_ID, "name": "example.com", "status": "active", "plan": {"name": "Free"}}],
            result_info=PAGE,
        )
    )
    server = make_server()
    async with Client(server.server) as client:
        listed = await client.list_resources()
        assert {str(r.uri) for r in listed.resources} == {
            "cloudflare://accounts",
            "cloudflare://zones",
            "cloudflare://inventory",
        }
        templates = await client.list_resource_templates()
        assert templates.resource_templates[0].uri_template == "cloudflare://zone/{name}/summary"
        read = await client.read_resource("cloudflare://zones")
        assert json.loads(read.contents[0].text)[0]["plan"] == "Free"
