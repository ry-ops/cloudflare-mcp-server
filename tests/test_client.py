import httpx
import pytest

from cloudflare_mcp_server import client as client_mod
from cloudflare_mcp_server.client import CloudflareAPIError, CloudflareClient

from .conftest import API, ok


@pytest.fixture
def cf(api):
    return CloudflareClient("tok", http=httpx.AsyncClient())


async def test_error_body_is_kept_on_4xx(api, cf):
    # v1.0.0 raised before reading the body, so Cloudflare's codes were lost.
    api.get("/zones").respond(
        403, json={"success": False, "errors": [{"code": 10000, "message": "Authentication error"}]}
    )
    with pytest.raises(CloudflareAPIError) as info:
        await cf.request("GET", "/zones")
    assert info.value.status == 403
    assert info.value.codes == [10000]
    assert "[10000] Authentication error" in str(info.value)
    assert "tok" not in str(info.value)


async def test_success_false_on_200_raises(api, cf):
    api.get("/x").respond(200, json={"success": False, "errors": [{"code": 1, "message": "nope"}]})
    with pytest.raises(CloudflareAPIError, match="nope"):
        await cf.request("GET", "/x")


async def test_non_json_error(api, cf):
    api.get("/x").respond(502, text="<html>bad gateway</html>")
    cf.max_retries = 0
    with pytest.raises(CloudflareAPIError, match="bad gateway"):
        await cf.request("GET", "/x")


async def test_retries_429(api, cf, monkeypatch):
    waits = []

    async def fake_sleep(s):
        waits.append(s)

    monkeypatch.setattr(client_mod.asyncio, "sleep", fake_sleep)
    route = api.get("/x").mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "2"}), ok({"fine": True})]
    )
    assert (await cf.request("GET", "/x"))["result"] == {"fine": True}
    assert route.call_count == 2 and waits == [2.0]


async def test_bearer_header(api, cf):
    route = api.get("/x").mock(return_value=ok([]))
    await cf.request("GET", "/x")
    assert route.calls[0].request.headers["authorization"] == "Bearer tok"


async def test_list_pages_all(api, cf):
    def page(request):
        n = int(request.url.params.get("page", 1))
        return ok([{"n": n}], result_info={"page": n, "total_pages": 3, "total_count": 3})

    api.get("/zones").mock(side_effect=page)
    one = await cf.list_pages("/zones")
    assert one["count"] == 1 and one["more_available"] is True and "all_pages" in one["note"]
    every = await cf.list_pages("/zones", all_pages=True)
    assert [i["n"] for i in every["items"]] == [1, 2, 3]
    assert every["more_available"] is False and every["pages_read"] == 3


async def test_list_pages_cap(api, cf):
    api.get("/zones").mock(
        side_effect=lambda r: ok([{}] * 2, result_info={"page": 1, "total_pages": 9, "total_count": 18})
    )
    out = await cf.list_pages("/zones", all_pages=True, max_items=3)
    assert out["count"] == 3 and out["more_available"] is True and "CLOUDFLARE_MAX_ITEMS" in out["note"]


async def test_list_cursor(api, cf):
    def keys(request):
        if request.url.params.get("cursor") == "c1":
            return ok([{"name": "b"}], result_info={"count": 1, "cursor": ""})
        return ok([{"name": "a"}], result_info={"count": 1, "cursor": "c1"})

    api.get("/k").mock(side_effect=keys)
    first = await cf.list_cursor("/k")
    assert first["next_cursor"] == "c1" and first["more_available"]
    every = await cf.list_cursor("/k", all_pages=True)
    assert [i["name"] for i in every["items"]] == ["a", "b"] and not every["more_available"]


async def test_graphql_errors_raise(api, cf):
    api.post("/graphql").respond(200, json={"data": None, "errors": [{"message": "bad field"}]})
    with pytest.raises(CloudflareAPIError, match="bad field"):
        await cf.graphql("{ x }")


def test_api_base():
    assert client_mod.API_BASE == API
