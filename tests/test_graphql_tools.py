import json

from mcp import Client

from cloudflare_mcp_server.tools.graphql import _type_name


async def call(server, name, args=None):
    async with Client(server.server) as client:
        result = await client.call_tool(name, args or {})
    return result.is_error, json.loads(result.content[0].text)


def nn(ref):
    return {"kind": "NON_NULL", "name": "", "ofType": ref}


def obj(name, kind="OBJECT"):
    return {"kind": kind, "name": name, "ofType": None}


TYPES = {
    "zone": {
        "name": "zone",
        "kind": "OBJECT",
        "fields": [
            {
                "name": "httpRequestsAdaptiveGroups",
                "description": "HTTP requests, adaptive sampling",
                "args": [
                    {"name": "filter", "type": nn(obj("ZoneHttpFilter", "INPUT_OBJECT"))},
                    {"name": "limit", "type": nn(obj("uint64", "SCALAR"))},
                    {
                        "name": "orderBy",
                        "type": {"kind": "LIST", "name": "", "ofType": nn(obj("ZoneHttpOrderBy", "ENUM"))},
                    },
                ],
                "type": nn({"kind": "LIST", "name": "", "ofType": nn(obj("ZoneHttpGroups"))}),
            },
            {
                "name": "firewallEventsAdaptive",
                "description": "Firewall events",
                "args": [],
                "type": obj("X"),
            },
        ],
    },
    "account": {
        "name": "account",
        "kind": "OBJECT",
        "fields": [
            {"name": "workersInvocationsAdaptive", "description": "Workers", "args": [], "type": obj("Y")}
        ],
    },
    "ZoneHttpFilter": {
        "name": "ZoneHttpFilter",
        "kind": "INPUT_OBJECT",
        "inputFields": [{"name": "datetime_geq"}, {"name": "clientCountryName"}],
    },
    "ZoneHttpOrderBy": {"name": "ZoneHttpOrderBy", "kind": "ENUM", "enumValues": [{"name": "count_DESC"}]},
    "ZoneHttpGroups": {
        "name": "ZoneHttpGroups",
        "kind": "OBJECT",
        "fields": [
            {"name": "count", "type": nn(obj("uint64", "SCALAR"))},
            {"name": "dimensions", "type": obj("ZoneHttpDims")},
        ],
    },
    "ZoneHttpDims": {
        "name": "ZoneHttpDims",
        "kind": "OBJECT",
        "fields": [{"name": "clientRequestPath"}, {"name": "edgeResponseStatus"}],
    },
}


def graphql_backend(api):
    def handler(request):
        payload = json.loads(request.content)
        if "__type" in payload["query"]:
            return __import__("httpx").Response(
                200, json={"data": {"__type": TYPES.get(payload["variables"]["name"])}}
            )
        return __import__("httpx").Response(200, json={"data": {"viewer": {"ok": True}}, "errors": None})

    return api.post("/graphql").mock(side_effect=handler)


def test_type_name():
    assert _type_name(nn({"kind": "LIST", "name": "", "ofType": nn(obj("A"))})) == "[A!]!"


async def test_list_datasets(make_server, api):
    graphql_backend(api)
    is_error, body = await call(make_server(), "cf_graphql_schema", {"search": "http"})
    assert not is_error
    assert [d["name"] for d in body["zone_datasets"]] == ["httpRequestsAdaptiveGroups"]
    assert body["account_datasets"] == []


async def test_describe_dataset(make_server, api):
    graphql_backend(api)
    is_error, body = await call(make_server(), "cf_graphql_schema", {"dataset": "httpRequestsAdaptiveGroups"})
    assert not is_error
    assert body["arguments"]["orderBy"] == "[ZoneHttpOrderBy!]"
    assert body["filter_fields"] == ["datetime_geq", "clientCountryName"]
    assert body["order_by"] == ["count_DESC"]
    assert body["fields"]["dimensions"] == ["clientRequestPath", "edgeResponseStatus"]
    assert "zoneTag" in body["example"]


async def test_unknown_dataset(make_server, api):
    graphql_backend(api)
    is_error, body = await call(make_server(), "cf_graphql_schema", {"dataset": "nope"})
    assert is_error and "No dataset" in body["error"]


async def test_schema_is_cached(make_server, api):
    route = graphql_backend(api)
    server = make_server()
    await call(server, "cf_graphql_schema", {"scope": "zone"})
    calls = route.call_count
    await call(server, "cf_graphql_schema", {"scope": "zone"})
    assert route.call_count == calls


async def test_cf_graphql(make_server, api):
    route = graphql_backend(api)
    is_error, body = await call(
        make_server(), "cf_graphql", {"query": "{ viewer { ok } }", "variables": {"a": 1}}
    )
    assert not is_error and body == {"viewer": {"ok": True}}
    assert json.loads(route.calls[0].request.content)["variables"] == {"a": 1}
    is_error, body = await call(make_server(), "cf_graphql", {"query": "mutation { x }"})
    assert is_error and "read-only" in body["error"]
