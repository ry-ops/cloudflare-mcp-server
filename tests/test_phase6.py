"""Protected names, the audit log, the rate limiter, account names and the HTTP entry point."""

import asyncio
import json

import pytest
from mcp import Client
from starlette.testclient import TestClient

from cloudflare_mcp_server.client import RateLimiter
from cloudflare_mcp_server.config import Config
from cloudflare_mcp_server.guard import parse_protected
from cloudflare_mcp_server.http_server import build_app, parse_tokens

from .conftest import ACCOUNT_ID, ZONE_ID, ok

RECORD_ID = "f" * 32
READ_TOKEN = "r" * 20
OP_TOKEN = "o" * 20
ADMIN_TOKEN = "a" * 20


async def call(server, name, args=None):
    async with Client(server.server) as client:
        result = await client.call_tool(name, args or {})
    return result.is_error, json.loads(result.content[0].text)


@pytest.fixture
def zone(api):
    api.get(f"/zones/{ZONE_ID}").mock(return_value=ok({"id": ZONE_ID, "name": "example.com"}))
    api.get(f"/zones/{ZONE_ID}/dns_records/{RECORD_ID}").mock(
        return_value=ok({"id": RECORD_ID, "name": "api.example.com"})
    )


async def test_protected_zone_blocks_writes_not_reads(make_server, api, zone, tmp_path):
    log = tmp_path / "audit.jsonl"
    server = make_server(protected=parse_protected("example.com"), audit_log=str(log))
    create = api.post(f"/zones/{ZONE_ID}/dns_records").mock(return_value=ok({"id": "new"}))
    is_error, body = await call(
        server, "create_dns_record", {"zone_id": ZONE_ID, "type": "A", "name": "x", "content": "192.0.2.1"}
    )
    assert is_error and "protected" in body["error"] and not create.called
    api.get(f"/zones/{ZONE_ID}/dns_records").mock(
        return_value=ok([], result_info={"page": 1, "total_pages": 1})
    )
    is_error, _ = await call(server, "list_dns_records", {"zone_id": ZONE_ID})
    assert not is_error
    lines = [json.loads(x) for x in log.read_text().splitlines()]
    assert (
        lines == [lines[0]] and lines[0]["outcome"] == "refused" and lines[0]["tool"] == "create_dns_record"
    )
    assert "192.0.2.1" not in log.read_text()


async def test_protected_record_by_id_and_by_name(make_server, api, zone):
    server = make_server(protected=parse_protected("api.example.com"))
    patch = api.patch(f"/zones/{ZONE_ID}/dns_records/{RECORD_ID}").mock(return_value=ok({}))
    is_error, body = await call(
        server, "update_dns_record", {"zone_id": ZONE_ID, "record_id": RECORD_ID, "content": "192.0.2.2"}
    )
    assert is_error and "'api.example.com'" in body["error"] and not patch.called
    is_error, _ = await call(
        server, "create_dns_record", {"zone_id": ZONE_ID, "type": "A", "name": "api", "content": "192.0.2.1"}
    )
    assert is_error
    other = api.post(f"/zones/{ZONE_ID}/dns_records").mock(return_value=ok({"id": "n"}))
    is_error, _ = await call(
        server, "create_dns_record", {"zone_id": ZONE_ID, "type": "A", "name": "www", "content": "192.0.2.1"}
    )
    assert not is_error and other.called


async def test_protected_via_raw_api_and_wildcard(make_server, api, zone):
    server = make_server(protected=parse_protected("billing-worker,*.example.com"), allow_destructive=True)
    is_error, body = await call(
        server,
        "cf_api_request",
        {"method": "DELETE", "path": f"/accounts/{ACCOUNT_ID}/workers/scripts/billing-worker"},
    )
    assert is_error and "billing-worker" in body["error"]
    is_error, body = await call(
        server, "batch_dns_records", {"zone_id": ZONE_ID, "deletes": [{"id": RECORD_ID}]}
    )
    assert is_error and "*.example.com" in body["error"]


async def test_audit_log_records_writes(make_server, api, zone, tmp_path):
    log = tmp_path / "logs" / "audit.jsonl"
    api.post(f"/zones/{ZONE_ID}/purge_cache").mock(return_value=ok({"id": "p"}))
    is_error, _ = await call(
        make_server(audit_log=str(log)),
        "purge_cache",
        {"zone_id": ZONE_ID, "files": ["https://example.com/a"]},
    )
    assert not is_error
    (line,) = [json.loads(x) for x in log.read_text().splitlines()]
    assert (
        line["tool"] == "purge_cache"
        and line["method"] == "POST"
        and line["status"] == 200
        and line["outcome"] == "ok"
    )
    assert "example.com/a" not in log.read_text()
    assert oct(log.stat().st_mode)[-3:] == "600"


async def test_rate_limiter_waits():
    limiter = RateLimiter(2, window=0.2)
    loop = asyncio.get_running_loop()
    start = loop.time()
    for _ in range(3):
        await limiter.acquire()
    assert loop.time() - start >= 0.18
    off = RateLimiter(0)
    await off.acquire()


def test_rate_limit_setting():
    assert Config.from_env({"CLOUDFLARE_API_TOKEN": "t"}).rate_limit == 1100
    assert Config.from_env({"CLOUDFLARE_API_TOKEN": "t", "CLOUDFLARE_RATE_LIMIT": "0"}).rate_limit == 0
    cfg = Config.from_env(
        {"CLOUDFLARE_API_TOKEN": "t", "CLOUDFLARE_PROTECTED": " Example.com. , api.example.com"}
    )
    assert cfg.protected == frozenset({"example.com", "api.example.com"})


async def test_account_by_name(make_server, api):
    api.get("/accounts").mock(
        return_value=ok(
            [{"id": ACCOUNT_ID, "name": "Acme"}, {"id": "b" * 32, "name": "Other"}],
            result_info={"page": 1, "total_pages": 1},
        )
    )
    route = api.get(f"/accounts/{ACCOUNT_ID}/workers/scripts").mock(return_value=ok([]))
    is_error, _ = await call(make_server(account_id=None), "list_workers", {"account_id": "acme"})
    assert not is_error and route.called
    is_error, body = await call(make_server(account_id=None), "list_workers", {"account_id": "nope"})
    assert is_error and "No account is named 'nope'" in body["error"]


async def test_token_never_in_errors(make_server, api):
    api.get("/zones").respond(
        403, json={"success": False, "errors": [{"code": 9109, "message": "Unauthorized"}]}
    )
    is_error, body = await call(make_server(), "list_zones")
    assert is_error and "test-token" not in json.dumps(body)


def test_parse_tokens():
    assert parse_tokens(f"{READ_TOKEN}:read, {ADMIN_TOKEN}:admin") == {
        READ_TOKEN: "read",
        ADMIN_TOKEN: "admin",
    }
    with pytest.raises(ValueError, match="at least 16"):
        parse_tokens("short:read")
    with pytest.raises(ValueError, match="<token>:<read|operator|admin>"):
        parse_tokens(f"{READ_TOKEN}:root")
    with pytest.raises(ValueError, match="empty"):
        parse_tokens("")


def _tools(client, token):
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}
    response = client.post(
        "/mcp/", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    )
    assert response.status_code == 200, response.text
    return {t["name"] for t in response.json()["result"]["tools"]}


def test_http_roles():
    config = Config(api_token="test-token", account_id=ACCOUNT_ID, allow_destructive=True)
    app = build_app(config, {READ_TOKEN: "read", OP_TOKEN: "operator", ADMIN_TOKEN: "admin"})
    with TestClient(app) as client:
        assert client.get("/healthz").json() == {"ok": True}
        denied = client.post("/mcp/", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert denied.status_code == 401 and "Bearer" in denied.headers["www-authenticate"]
        assert (
            client.post(
                "/mcp/", headers={"Authorization": "Bearer wrong-token-xxxxxxxx"}, json={}
            ).status_code
            == 401
        )
        read, operator, admin = (_tools(client, t) for t in (READ_TOKEN, OP_TOKEN, ADMIN_TOKEN))
    assert "list_zones" in read and "create_dns_record" not in read and "cf_api_request" in read
    assert "create_dns_record" in operator and "delete_dns_record" not in operator
    assert "delete_dns_record" in admin
