"""The universal API layer: spec search, describe, and direct requests."""

import json

import httpx
import pytest
from mcp import Client

from cloudflare_mcp_server import spec as spec_mod
from cloudflare_mcp_server.tools import ALL_SPECS

from .conftest import ACCOUNT_ID, ZONE_ID, ok


async def call(server, name, args=None):
    async with Client(server.server) as client:
        result = await client.call_tool(name, args or {})
    return result.is_error, json.loads(result.content[0].text)


@pytest.fixture(scope="module")
def spec():
    return spec_mod.load()


def test_bundled_spec_loads(spec):
    assert len(spec.operations) > 3000
    assert spec.find("GET", "/zones") is not None


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("list workers scripts", "GET /accounts/{account_id}/workers/scripts"),
        ("create dns record", "POST /zones/{zone_id}/dns_records"),
        ("vectorize query", "POST /accounts/{account_id}/vectorize/v2/indexes/{index_name}/query"),
        ("d1 query database", "POST /accounts/{account_id}/d1/database/{database_id}/query"),
        ("purge cache", "POST /zones/{zone_id}/purge_cache"),
        ("r2 buckets", "GET /accounts/{account_id}/r2/buckets"),
        ("tunnel connections", "GET /accounts/{account_id}/cfd_tunnel/{tunnel_id}/connections"),
    ],
)
def test_search_ranks_the_obvious_endpoint_first(spec, query, expected):
    assert spec.search(query, limit=3)[0].key == expected


def test_search_filters(spec):
    results = spec.search("dns records", method="GET", scope="zone", limit=20)
    assert results and all(op.method == "GET" and op.scope == "zone" for op in results)
    assert not any(op.deprecated for op in spec.search("analytics dashboard", limit=50))


def test_find_prefers_literal_segments(spec):
    assert (
        spec.find("GET", f"/zones/{ZONE_ID}/dns_records/export").path == "/zones/{zone_id}/dns_records/export"
    )
    assert (
        spec.find("GET", f"/zones/{ZONE_ID}/dns_records/abc").path
        == "/zones/{zone_id}/dns_records/{dns_record_id}"
    )
    assert spec.find("GET", "/nope/nothing") is None


def test_describe(spec):
    op = spec.find("POST", "/accounts/{account_id}/vectorize/v2/indexes/{index_name}/query")
    d = spec.describe(op)
    assert d["request_body"]["schema"]["required"] == ["vector"]
    assert "Vectorize Read" in d["permissions"]
    assert {p["name"] for p in d["parameters"]} >= {"account_id", "index_name"}
    assert "{index_name}" in d["call_with"]["note"]


def test_describe_stays_within_budget(spec):
    op = spec.find("PUT", "/accounts/{account_id}/workers/scripts/{script_name}")
    assert len(json.dumps(spec.describe(op, budget=4000))) < 20000


def test_every_curated_tool_maps_to_a_live_operation(spec):
    # Each curated tool's endpoint must exist in the spec and not be deprecated.
    endpoints = {
        "list_zones": ("GET", "/zones"),
        "get_zone": ("GET", "/zones/{zone_id}"),
        "list_dns_records": ("GET", "/zones/{zone_id}/dns_records"),
        "create_dns_record": ("POST", "/zones/{zone_id}/dns_records"),
        "update_dns_record": ("PATCH", "/zones/{zone_id}/dns_records/{dns_record_id}"),
        "delete_dns_record": ("DELETE", "/zones/{zone_id}/dns_records/{dns_record_id}"),
        "purge_cache": ("POST", "/zones/{zone_id}/purge_cache"),
        "list_kv_namespaces": ("GET", "/accounts/{account_id}/storage/kv/namespaces"),
        "list_kv_keys": ("GET", "/accounts/{account_id}/storage/kv/namespaces/{namespace_id}/keys"),
        "read_kv_value": (
            "GET",
            "/accounts/{account_id}/storage/kv/namespaces/{namespace_id}/values/{key_name}",
        ),
        "write_kv_value": (
            "PUT",
            "/accounts/{account_id}/storage/kv/namespaces/{namespace_id}/values/{key_name}",
        ),
        "delete_kv_value": (
            "DELETE",
            "/accounts/{account_id}/storage/kv/namespaces/{namespace_id}/values/{key_name}",
        ),
        "verify_token": ("GET", "/user/tokens/verify"),
    }
    for name, (method, path) in endpoints.items():
        op = spec.find(method, path)
        assert op is not None, name
        assert not op.deprecated, name
    curated = {s.name for s in ALL_SPECS if s.group not in ("api", "analytics")}
    assert curated <= set(endpoints), curated - set(endpoints)


async def test_search_tool(make_server):
    is_error, body = await call(make_server(), "cf_api_search", {"query": "worker routes", "limit": 3})
    assert not is_error and body["count"] == 3
    assert all("method" in op and "path" in op for op in body["operations"])
    is_error, body = await call(make_server(), "cf_api_search", {"query": "zzzqqq"})
    assert not is_error and body["count"] == 0 and "workers" in body["hint"]


async def test_describe_tool(make_server):
    is_error, body = await call(
        make_server(), "cf_api_describe", {"method": "GET", "path": "/accounts/{account_id}/d1/database"}
    )
    assert not is_error and body["summary"]
    is_error, body = await call(make_server(), "cf_api_describe", {"operation_id": "nope"})
    assert is_error


async def test_request_get_fills_account(make_server, api):
    route = api.get(f"/accounts/{ACCOUNT_ID}/d1/database").mock(
        return_value=ok([{"uuid": "d1"}], result_info={"count": 1})
    )
    is_error, body = await call(
        make_server(),
        "cf_api_request",
        {"method": "GET", "path": "/accounts/{account_id}/d1/database", "query": {"name": "x"}},
    )
    assert not is_error and body["result"] == [{"uuid": "d1"}]
    assert body["request"] == f"GET /accounts/{ACCOUNT_ID}/d1/database"
    assert route.calls[0].request.url.params["name"] == "x"


async def test_request_zone_name_and_client_v4_prefix(make_server, api):
    api.get("/zones", params={"name": "example.com"}).mock(return_value=ok([{"id": ZONE_ID}]))
    route = api.get(f"/zones/{ZONE_ID}/settings/min_tls_version").mock(return_value=ok({"value": "1.2"}))
    is_error, body = await call(
        make_server(),
        "cf_api_request",
        {
            "method": "GET",
            "path": "/client/v4/zones/{zone_id}/settings/min_tls_version",
            "zone_id": "example.com",
        },
    )
    assert not is_error and body["result"] == {"value": "1.2"} and route.called


async def test_request_unlisted_and_placeholders(make_server):
    is_error, body = await call(make_server(), "cf_api_request", {"method": "GET", "path": "/made/up"})
    assert is_error and "cf_api_search" in body["error"]
    is_error, body = await call(
        make_server(),
        "cf_api_request",
        {"method": "GET", "path": "/accounts/{account_id}/d1/database/{database_id}"},
    )
    assert is_error and "{database_id}" in body["error"]


async def test_request_post_json(make_server, api):
    route = api.post(f"/accounts/{ACCOUNT_ID}/d1/database").mock(return_value=ok({"uuid": "new"}))
    is_error, _ = await call(
        make_server(),
        "cf_api_request",
        {"method": "POST", "path": "/accounts/{account_id}/d1/database", "body": {"name": "db"}},
    )
    assert not is_error and json.loads(route.calls[0].request.content) == {"name": "db"}


async def test_request_text_body(make_server, api):
    route = api.put(url__regex=r".*/values/k$").mock(return_value=ok(None))
    path = "/accounts/{account_id}/storage/kv/namespaces/ns/values/k"
    is_error, _ = await call(
        make_server(), "cf_api_request", {"method": "PUT", "path": path, "body": "hi", "body_type": "text"}
    )
    assert not is_error
    assert (
        route.calls[0].request.content == b"hi"
        and route.calls[0].request.headers["content-type"] == "text/plain"
    )


async def test_request_read_only_blocks_writes_but_not_gets(make_server, api):
    server = make_server(read_only=True)
    assert "cf_api_request" in {t.name for t in server.list_tools()}
    is_error, body = await call(
        server, "cf_api_request", {"method": "POST", "path": "/accounts/{account_id}/d1/database", "body": {}}
    )
    assert is_error and "read-only" in body["error"]
    api.get(f"/accounts/{ACCOUNT_ID}/d1/database").mock(return_value=ok([]))
    is_error, _ = await call(
        server, "cf_api_request", {"method": "GET", "path": "/accounts/{account_id}/d1/database"}
    )
    assert not is_error


async def test_request_delete_needs_allow_destructive(make_server, api):
    args = {"method": "DELETE", "path": f"/zones/{ZONE_ID}/dns_records/abc"}
    is_error, body = await call(make_server(), "cf_api_request", args)
    assert is_error and "CLOUDFLARE_ALLOW_DESTRUCTIVE" in body["error"]
    route = api.delete(f"/zones/{ZONE_ID}/dns_records/abc").mock(return_value=ok({"id": "abc"}))
    is_error, _ = await call(make_server(allow_destructive=True), "cf_api_request", args)
    assert not is_error and route.called


async def test_request_purge_everything_is_destructive(make_server):
    is_error, body = await call(
        make_server(),
        "cf_api_request",
        {"method": "POST", "path": f"/zones/{ZONE_ID}/purge_cache", "body": {"purge_everything": True}},
    )
    assert is_error and "purge_everything" in body["error"]


async def test_request_dry_run_sends_nothing(make_server, api):
    route = api.post(f"/zones/{ZONE_ID}/dns_records").mock(return_value=ok({}))
    is_error, body = await call(
        make_server(),
        "cf_api_request",
        {
            "method": "POST",
            "path": "/zones/{zone_id}/dns_records",
            "zone_id": ZONE_ID,
            "body": {"type": "A"},
            "dry_run": True,
        },
    )
    assert not is_error and body["dry_run"] and body["would_send"]["body"] == {"type": "A"}
    assert body["operation"]["summary"] and not route.called


async def test_request_403_names_permissions(make_server, api):
    api.get(f"/accounts/{ACCOUNT_ID}/workers/scripts").respond(
        403, json={"success": False, "errors": [{"code": 10000, "message": "Authentication error"}]}
    )
    is_error, body = await call(
        make_server(), "cf_api_request", {"method": "GET", "path": "/accounts/{account_id}/workers/scripts"}
    )
    assert is_error and any("Workers" in p for p in body["token_needs_one_of"])


async def test_request_all_pages(make_server, api):
    def page(request):
        n = int(request.url.params.get("page", 1))
        return ok([{"n": n}], result_info={"page": n, "total_pages": 2, "total_count": 2})

    api.get(f"/accounts/{ACCOUNT_ID}/d1/database").mock(side_effect=page)
    is_error, body = await call(
        make_server(),
        "cf_api_request",
        {"method": "GET", "path": "/accounts/{account_id}/d1/database", "all_pages": True},
    )
    assert not is_error and [i["n"] for i in body["items"]] == [1, 2]


async def test_request_text_response(make_server, api):
    api.get(f"/zones/{ZONE_ID}/dns_records/export").mock(
        return_value=httpx.Response(
            200, text="example.com. 300 IN A 192.0.2.1", headers={"content-type": "text/plain"}
        )
    )
    is_error, body = await call(
        make_server(), "cf_api_request", {"method": "GET", "path": f"/zones/{ZONE_ID}/dns_records/export"}
    )
    assert not is_error and body["text"].startswith("example.com.")


async def test_output_cap(make_server, api):
    api.get(f"/accounts/{ACCOUNT_ID}/d1/database").mock(return_value=ok(["x" * 500] * 50))
    is_error, body = await call(
        make_server(max_output_chars=2000),
        "cf_api_request",
        {"method": "GET", "path": "/accounts/{account_id}/d1/database"},
    )
    assert not is_error and body["truncated"] is True and len(body["partial_json"]) == 2000
