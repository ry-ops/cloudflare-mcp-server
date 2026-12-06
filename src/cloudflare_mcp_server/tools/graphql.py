"""The GraphQL Analytics API: run queries, and explore its schema."""

from __future__ import annotations

from typing import Any

from ..context import Context
from ..registry import ToolSpec

TYPE_REF = "kind name ofType { kind name ofType { kind name ofType { kind name } } }"
TYPE_QUERY = (
    "query($name: String!) { __type(name: $name) { name kind description "
    f"fields {{ name description args {{ name description type {{ {TYPE_REF} }} }} type {{ {TYPE_REF} }} }} "
    f"inputFields {{ name description type {{ {TYPE_REF} }} }} enumValues {{ name }} }} }}"
)
SCOPES = {"zone": "zone", "account": "account"}
MAX_FIELDS = 200


def _type_name(ref: dict[str, Any] | None) -> str:
    """GraphQL type notation: [Type!]!"""
    if not ref:
        return "?"
    kind = ref.get("kind")
    if kind == "NON_NULL":
        return _type_name(ref.get("ofType")) + "!"
    if kind == "LIST":
        return "[" + _type_name(ref.get("ofType")) + "]"
    return ref.get("name") or "?"


def _base(ref: dict[str, Any] | None) -> dict[str, Any]:
    while ref and ref.get("kind") in ("NON_NULL", "LIST"):
        ref = ref.get("ofType")
    return ref or {}


async def _get_type(ctx: Context, name: str) -> dict[str, Any] | None:
    cache = ctx.cache.setdefault("graphql_types", {})
    if name not in cache:
        data = await ctx.client.graphql(TYPE_QUERY, {"name": name})
        cache[name] = (data or {}).get("__type")
    return cache[name]


def _desc(text: str | None, limit: int = 140) -> str | None:
    if not text:
        return None
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


async def cf_graphql(ctx: Context, args: dict[str, Any]) -> Any:
    query = args["query"]
    if query.lstrip().lower().startswith("mutation"):
        raise ValueError("The GraphQL Analytics API is read-only; mutations aren't supported")
    return await ctx.client.graphql(query, args.get("variables"))


async def cf_graphql_schema(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    name = (args.get("dataset") or args.get("type") or "").strip()
    search = (args.get("search") or "").lower()
    if not name:
        scopes = [args["scope"]] if args.get("scope") else ["zone", "account"]
        out: dict[str, Any] = {}
        for scope in scopes:
            t = await _get_type(ctx, SCOPES[scope])
            datasets = []
            for f in (t or {}).get("fields") or []:
                if (
                    search
                    and search not in f["name"].lower()
                    and search not in (f.get("description") or "").lower()
                ):
                    continue
                datasets.append({"name": f["name"], "description": _desc(f.get("description"), 100)})
            out[f"{scope}_datasets"] = datasets
        out["usage"] = (
            "Query shape: { viewer { zones(filter: {zoneTag: $zoneTag}) { <dataset>(limit: 100, "
            "filter: {...}) { dimensions {...} sum {...} count } } } } (accounts use accountTag). "
            "cf_graphql_schema(dataset: <name>) shows a dataset's filters and fields."
        )
        return out

    # A dataset name on zone or account, or any type name.
    for scope in ("zone", "account"):
        parent = await _get_type(ctx, scope)
        field = next((f for f in (parent or {}).get("fields") or [] if f["name"] == name), None)
        if field:
            return await _describe_dataset(ctx, scope, field)
    t = await _get_type(ctx, name)
    if not t:
        raise ValueError(
            f"No dataset or type named {name!r}. Call cf_graphql_schema with no arguments (or with search) "
            "to list datasets."
        )
    return _describe_type(t)


async def _describe_dataset(ctx: Context, scope: str, field: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "dataset": field["name"],
        "scope": scope,
        "description": _desc(field.get("description"), 400),
    }
    out["arguments"] = {a["name"]: _type_name(a.get("type")) for a in field.get("args") or []}
    filter_arg = next((a for a in field.get("args") or [] if a["name"] == "filter"), None)
    if filter_arg:
        ft = await _get_type(ctx, _base(filter_arg.get("type")).get("name", ""))
        names = [f["name"] for f in (ft or {}).get("inputFields") or []]
        out["filter_fields"] = names[:MAX_FIELDS] + (
            [f"... {len(names) - MAX_FIELDS} more"] if len(names) > MAX_FIELDS else []
        )
    order_arg = next((a for a in field.get("args") or [] if a["name"] == "orderBy"), None)
    if order_arg:
        ot = await _get_type(ctx, _base(order_arg.get("type")).get("name", ""))
        values = [v["name"] for v in (ot or {}).get("enumValues") or []]
        out["order_by"] = values[:60] + ([f"... {len(values) - 60} more"] if len(values) > 60 else [])
    rt = await _get_type(ctx, _base(field.get("type")).get("name", ""))
    fields: dict[str, Any] = {}
    for f in (rt or {}).get("fields") or []:
        base = _base(f.get("type"))
        if base.get("kind") == "OBJECT":
            sub = await _get_type(ctx, base.get("name", ""))
            fields[f["name"]] = [s["name"] for s in (sub or {}).get("fields") or []][:MAX_FIELDS]
        else:
            fields[f["name"]] = _type_name(f.get("type"))
    out["fields"] = fields
    tag = "zoneTag" if scope == "zone" else "accountTag"
    plural = "zones" if scope == "zone" else "accounts"
    out["example"] = (
        f'{{ viewer {{ {plural}(filter: {{{tag}: "<id>"}}) {{ {field["name"]}(limit: 10, filter: {{...}}) '
        "{ ... } } } }"
    )
    return out


def _describe_type(t: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"type": t.get("name"), "kind": t.get("kind")}
    if t.get("description"):
        out["description"] = _desc(t["description"], 400)
    if t.get("fields"):
        out["fields"] = {f["name"]: _type_name(f.get("type")) for f in t["fields"][:MAX_FIELDS]}
    if t.get("inputFields"):
        out["input_fields"] = {f["name"]: _type_name(f.get("type")) for f in t["inputFields"][:MAX_FIELDS]}
    if t.get("enumValues"):
        out["values"] = [v["name"] for v in t["enumValues"][:MAX_FIELDS]]
    return out


SPECS = [
    ToolSpec(
        name="cf_graphql",
        title="Query GraphQL Analytics",
        group="api",
        description=(
            "Run a query against Cloudflare's GraphQL Analytics API: HTTP traffic, firewall events, "
            "Workers invocations and CPU time, R2/D1/KV/Queues/Vectorize usage, AI Gateway, DNS, load "
            "balancing and more. Use cf_graphql_schema to find datasets and fields. Read-only."
        ),
        properties={
            "query": {"type": "string", "description": "A GraphQL query"},
            "variables": {"type": "object", "description": "Query variables"},
        },
        required=("query",),
        handler=cf_graphql,
    ),
    ToolSpec(
        name="cf_graphql_schema",
        title="Explore GraphQL Analytics schema",
        group="api",
        description=(
            "Explore the GraphQL Analytics schema. With no arguments: every zone and account dataset "
            "with a description (filter with search or scope). With dataset: its arguments, filter "
            "fields, orderBy values and the fields you can select. With type: any schema type."
        ),
        properties={
            "dataset": {"type": "string", "description": "Dataset name, e.g. httpRequestsAdaptiveGroups"},
            "type": {"type": "string", "description": "Any GraphQL type name"},
            "search": {
                "type": "string",
                "description": "Only datasets whose name or description contains this",
            },
            "scope": {"type": "string", "enum": ["zone", "account"]},
        },
        handler=cf_graphql_schema,
    ),
]
