"""Tools driven through the MCP protocol, in-process, with the Cloudflare API mocked."""

import json

import httpx
import pytest
from mcp import Client

from .conftest import ACCOUNT_ID, ZONE_ID, ok

KV = f"/accounts/{ACCOUNT_ID}/storage/kv/namespaces/ns1"


async def call(server, name, args=None):
    async with Client(server.server) as client:
        result = await client.call_tool(name, args or {})
    return result.is_error, json.loads(result.content[0].text)


async def test_list_tools_and_annotations(make_server):
    server = make_server()
    async with Client(server.server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert "list_zones" in tools and "verify_token" in tools
    assert tools["list_zones"].annotations.read_only_hint is True
    assert tools["create_dns_record"].annotations.read_only_hint is False
    assert tools["purge_cache"].annotations.destructive_hint is True
    # Deletes are off by default.
    assert "delete_dns_record" not in tools and "delete_kv_value" not in tools
    assert tools["list_dns_records"].input_schema["properties"]["page"]["type"] == "integer"


async def test_read_only_hides_writes(make_server):
    server = make_server(read_only=True, allow_destructive=True)
    names = {t.name for t in server.list_tools()}
    assert "create_dns_record" not in names and "delete_dns_record" not in names
    assert "list_dns_records" in names
    is_error, body = await call(server, "create_dns_record", {"zone_id": ZONE_ID, "type": "A", "name": "x"})
    assert is_error and "read-only" in body["error"]


async def test_destructive_on_lists_deletes(make_server):
    names = {t.name for t in make_server(allow_destructive=True).list_tools()}
    assert {"delete_dns_record", "delete_kv_value"} <= names


async def test_api_error_sets_is_error_and_hint(make_server, api):
    api.get("/zones").respond(
        403, json={"success": False, "errors": [{"code": 9109, "message": "Invalid access token"}]}
    )
    is_error, body = await call(make_server(), "list_zones")
    assert is_error
    assert body["errors"] == [{"code": 9109, "message": "Invalid access token"}]
    assert "verify_token" in body["hint"] and body["tool"] == "list_zones"


async def test_bad_arguments(make_server):
    is_error, body = await call(make_server(), "get_zone", {})
    assert is_error and "zone_id" in body["error"]
    is_error, body = await call(make_server(), "get_zone", {"zone_id": ZONE_ID, "zone": "x"})
    assert is_error and "doesn't take: zone" in body["error"]
    is_error, body = await call(make_server(), "nope")
    assert is_error and "Unknown tool" in body["error"]


async def test_list_zones_summary(make_server, api):
    route = api.get("/zones").mock(
        return_value=ok(
            [{"id": ZONE_ID, "name": "example.com", "status": "active", "plan": {"name": "Free"}}],
            result_info={"page": 1, "total_pages": 1, "total_count": 1},
        )
    )
    is_error, body = await call(make_server(), "list_zones", {"account_id": "acc"})
    assert not is_error
    assert body["items"][0]["plan"] == "Free" and body["more_available"] is False
    assert route.calls[0].request.url.params["account.id"] == "acc"


async def test_zone_name_is_resolved(make_server, api):
    api.get("/zones", params={"name": "example.com"}).mock(return_value=ok([{"id": ZONE_ID}]))
    route = api.get(f"/zones/{ZONE_ID}/dns_records").mock(return_value=ok([], result_info={"total_count": 0}))
    is_error, _ = await call(
        make_server(), "list_dns_records", {"zone_id": "Example.com.", "name_contains": "www"}
    )
    assert not is_error
    assert route.calls[0].request.url.params["name.contains"] == "www"


async def test_unknown_zone_name(make_server, api):
    api.get("/zones").mock(return_value=ok([]))
    is_error, body = await call(make_server(), "get_zone", {"zone_id": "nope.example"})
    assert is_error and "No zone named" in body["error"]


async def test_update_dns_record_patches_only_given_fields(make_server, api):
    # v1.0.0 used PUT, which reset proxied/ttl/comment when they weren't sent.
    route = api.patch(f"/zones/{ZONE_ID}/dns_records/r1").mock(return_value=ok({"id": "r1"}))
    is_error, _ = await call(
        make_server(), "update_dns_record", {"zone_id": ZONE_ID, "record_id": "r1", "ttl": 300}
    )
    assert not is_error
    assert json.loads(route.calls[0].request.content) == {"ttl": 300}


async def test_create_dns_record(make_server, api):
    route = api.post(f"/zones/{ZONE_ID}/dns_records").mock(return_value=ok({"id": "r2"}))
    args = {"zone_id": ZONE_ID, "type": "A", "name": "www", "content": "203.0.113.10", "proxied": True}
    is_error, body = await call(make_server(), "create_dns_record", args)
    assert not is_error and body == {"id": "r2"}
    assert json.loads(route.calls[0].request.content) == {
        "type": "A",
        "name": "www",
        "content": "203.0.113.10",
        "proxied": True,
        "ttl": 1,
    }
    is_error, body = await call(
        make_server(), "create_dns_record", {"zone_id": ZONE_ID, "type": "SRV", "name": "x"}
    )
    assert is_error and "content, or data" in body["error"]


async def test_delete_dns_record_when_allowed(make_server, api):
    route = api.delete(f"/zones/{ZONE_ID}/dns_records/r1").mock(return_value=ok({"id": "r1"}))
    is_error, body = await call(
        make_server(allow_destructive=True), "delete_dns_record", {"zone_id": ZONE_ID, "record_id": "r1"}
    )
    assert not is_error and body["deleted"] and route.called


async def test_delete_refused_by_default(make_server, api):
    is_error, body = await call(make_server(), "delete_dns_record", {"zone_id": ZONE_ID, "record_id": "r1"})
    assert is_error and "CLOUDFLARE_ALLOW_DESTRUCTIVE" in body["error"]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({}, "Say what to purge"),
        ({"files": ["a"], "tags": ["b"]}, "one kind per call"),
        ({"purge_everything": True}, "CLOUDFLARE_ALLOW_DESTRUCTIVE"),
        ({"purge_everything": True, "hosts": ["h"]}, "can't be combined"),
    ],
)
async def test_purge_refusals(make_server, args, message):
    is_error, body = await call(make_server(), "purge_cache", {"zone_id": ZONE_ID, **args})
    assert is_error and message in body["error"]


async def test_purge_files(make_server, api):
    route = api.post(f"/zones/{ZONE_ID}/purge_cache").mock(return_value=ok({"id": ZONE_ID}))
    is_error, _ = await call(
        make_server(), "purge_cache", {"zone_id": ZONE_ID, "prefixes": ["example.com/a/"]}
    )
    assert not is_error and json.loads(route.calls[0].request.content) == {"prefixes": ["example.com/a/"]}


async def test_purge_everything_when_allowed(make_server, api):
    route = api.post(f"/zones/{ZONE_ID}/purge_cache").mock(return_value=ok({"id": ZONE_ID}))
    is_error, _ = await call(
        make_server(allow_destructive=True), "purge_cache", {"zone_id": ZONE_ID, "purge_everything": True}
    )
    assert not is_error and json.loads(route.calls[0].request.content) == {"purge_everything": True}


async def test_kv_keys_are_url_encoded(make_server, api):
    # v1.0.0 put the raw key in the path, so "a/b?c" hit the wrong URL.
    route = api.get(url__regex=r".*/values/a%2Fb%3Fc%20d$").mock(
        return_value=httpx.Response(200, content=b"hello")
    )
    is_error, body = await call(make_server(), "read_kv_value", {"namespace_id": "ns1", "key": "a/b?c d"})
    assert not is_error and body["value"] == "hello" and body["bytes"] == 5
    assert route.called


async def test_kv_read_truncates(make_server, api):
    api.get(url__regex=r".*/values/big$").mock(return_value=httpx.Response(200, content=b"x" * 100_050))
    _, body = await call(make_server(), "read_kv_value", {"namespace_id": "ns1", "key": "big"})
    assert len(body["value"]) == 100_000 and "truncated" in body


async def test_kv_write_plain(make_server, api):
    route = api.put(f"{KV}/values/k").mock(return_value=ok(None))
    is_error, _ = await call(
        make_server(),
        "write_kv_value",
        {"namespace_id": "ns1", "key": "k", "value": "v", "expiration_ttl": 120},
    )
    assert not is_error
    request = route.calls[0].request
    assert request.content == b"v" and request.url.params["expiration_ttl"] == "120"


async def test_kv_write_with_metadata_is_multipart(make_server, api):
    # v1.0.0 sent metadata as a query parameter, which the API ignores.
    route = api.put(f"{KV}/values/k").mock(return_value=ok(None))
    is_error, _ = await call(
        make_server(),
        "write_kv_value",
        {"namespace_id": "ns1", "key": "k", "value": "v", "metadata": {"a": 1}},
    )
    assert not is_error
    request = route.calls[0].request
    assert request.headers["content-type"].startswith("multipart/form-data")
    assert b'name="metadata"' in request.content and b'{"a": 1}' in request.content
    assert "metadata" not in request.url.params


async def test_account_defaults_to_the_only_account(make_server, api):
    api.get("/accounts").mock(return_value=ok([{"id": "only", "name": "Mine"}]))
    route = api.get("/accounts/only/storage/kv/namespaces").mock(return_value=ok([]))
    is_error, _ = await call(make_server(account_id=None), "list_kv_namespaces")
    assert not is_error and route.called


async def test_account_needed_when_several(make_server, api):
    api.get("/accounts").mock(return_value=ok([{"id": "a1", "name": "A"}, {"id": "a2", "name": "B"}]))
    is_error, body = await call(make_server(account_id=None), "list_kv_namespaces")
    assert is_error and "reaches 2 accounts" in body["error"]


async def test_verify_token(make_server, api):
    api.get("/user/tokens/verify").mock(return_value=ok({"id": "t", "status": "active"}))
    api.get("/accounts").mock(return_value=ok([{"id": "a1", "name": "A", "type": "standard"}]))
    is_error, body = await call(make_server(), "verify_token")
    assert not is_error
    assert body["token"]["status"] == "active" and body["token_kind"] == "user"
    assert body["accounts"] == [{"id": "a1", "name": "A", "type": "standard"}]
    assert body["server"]["allow_destructive"] is False


async def test_verify_account_token(make_server, api):
    api.get("/user/tokens/verify").respond(
        401, json={"success": False, "errors": [{"code": 1000, "message": "Invalid API Token"}]}
    )
    api.get(f"/accounts/{ACCOUNT_ID}/tokens/verify").mock(return_value=ok({"id": "t", "status": "active"}))
    api.get("/accounts").mock(return_value=ok([]))
    is_error, body = await call(make_server(), "verify_token")
    assert not is_error and body["token_kind"] == "account"
