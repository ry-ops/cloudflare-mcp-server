"""R2, D1, Queues, Vectorize and Hyperdrive."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from ..client import CloudflareAPIError
from ..context import Context
from ..registry import ACCOUNT, ToolSpec

# Workers AI embedding models by output size, for vectorize_query with text.
EMBEDDING_MODELS = {
    384: "@cf/baai/bge-small-en-v1.5",
    768: "@cf/baai/bge-base-en-v1.5",
    1024: "@cf/baai/bge-large-en-v1.5",
}
READ_SQL = re.compile(r"^\s*(select|with|explain|pragma|values)\b", re.I)
WRITE_WORDS = re.compile(
    r"\b(insert|update|delete|replace|create|drop|alter|attach|detach|vacuum|reindex)\b", re.I
)


def _strip_sql(sql: str) -> str:
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"'(?:[^']|'')*'", "''", sql)  # string literals can't trip the keyword check


def is_read_only_sql(sql: str) -> bool:
    statements = [s for s in _strip_sql(sql).split(";") if s.strip()]
    if not statements:
        return False
    for s in statements:
        if not READ_SQL.match(s) or WRITE_WORDS.search(s):
            return False
        if s.strip().lower().startswith("pragma") and "=" in s:
            return False
    return True


async def list_r2_buckets(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    result = await ctx.client.get_result(f"/accounts/{account_id}/r2/buckets", {"per_page": 1000}) or {}
    return result.get("buckets") or []


async def _maybe(coro: Any) -> Any:
    try:
        return await coro
    except CloudflareAPIError as e:
        return {"error": str(e)} if e.status != 404 else None


async def get_r2_bucket(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    base = f"/accounts/{account_id}/r2/buckets/{args['bucket_name']}"
    info, managed, custom, cors, lifecycle = await asyncio.gather(
        ctx.client.get_result(base),
        _maybe(ctx.client.get_result(f"{base}/domains/managed")),
        _maybe(ctx.client.get_result(f"{base}/domains/custom")),
        _maybe(ctx.client.get_result(f"{base}/cors")),
        _maybe(ctx.client.get_result(f"{base}/lifecycle")),
    )
    return {
        "bucket": info,
        "public_r2_dev": managed,
        "custom_domains": custom,
        "cors": cors,
        "lifecycle": lifecycle,
    }


async def list_d1_databases(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    return await ctx.all_items(f"/accounts/{account_id}/d1/database")


async def _d1(ctx: Context, args: dict[str, Any]) -> Any:
    account_id = await ctx.account_id(args.get("account_id"))
    body: dict[str, Any] = {"sql": args["sql"]}
    if args.get("params"):
        body["params"] = [str(p) for p in args["params"]]
    envelope = await ctx.client.request(
        "POST", f"/accounts/{account_id}/d1/database/{args['database_id']}/query", json=body
    )
    out = []
    for r in envelope.get("result") or []:
        rows = r.get("results") or []
        item: dict[str, Any] = {"rows": rows[:500], "row_count": len(rows), "meta": r.get("meta")}
        if len(rows) > 500:
            item["truncated"] = "showing the first 500 rows; add LIMIT"
        out.append(item)
    return out[0] if len(out) == 1 else out


async def d1_query(ctx: Context, args: dict[str, Any]) -> Any:
    if not is_read_only_sql(args["sql"]):
        raise PermissionError(
            "d1_query runs read-only SQL (SELECT, WITH, EXPLAIN, VALUES, reporting PRAGMAs). Use d1_execute to change data."
        )
    return await _d1(ctx, args)


async def d1_execute(ctx: Context, args: dict[str, Any]) -> Any:
    if re.search(r"\b(drop|delete|truncate)\b", _strip_sql(args["sql"]), re.I):
        ctx.require_destructive("DROP/DELETE in d1_execute")
    return await _d1(ctx, args)


async def list_queues(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    queues = await ctx.all_items(f"/accounts/{account_id}/queues")
    return [
        {
            "queue_name": q.get("queue_name"),
            "queue_id": q.get("queue_id"),
            "producers": [p.get("script") or p.get("service") for p in q.get("producers") or []],
            "consumers": [
                {
                    "script": c.get("script") or c.get("service"),
                    "type": c.get("type"),
                    "dead_letter_queue": (c.get("settings") or {}).get("dead_letter_queue")
                    or c.get("dead_letter_queue"),
                }
                for c in q.get("consumers") or []
            ],
            "settings": q.get("settings"),
        }
        for q in queues
    ]


async def list_vectorize_indexes(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    return await ctx.client.get_result(f"/accounts/{account_id}/vectorize/v2/indexes") or []


async def vectorize_query(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    base = f"/accounts/{account_id}/vectorize/v2/indexes/{args['index_name']}"
    vector = args.get("vector")
    model = None
    if vector is None:
        if not args.get("text"):
            raise ValueError("Pass vector, or text to embed with a Workers AI model")
        index = await ctx.client.get_result(base)
        dims = ((index or {}).get("config") or {}).get("dimensions")
        model = args.get("model") or EMBEDDING_MODELS.get(dims)
        if not model:
            raise ValueError(f"No default embedding model for {dims} dimensions; pass model")
        emb = await ctx.client.request(
            "POST", f"/accounts/{account_id}/ai/run/{model}", json={"text": [args["text"]]}
        )
        data = (emb.get("result") or {}).get("data") or []
        if not data:
            raise ValueError(f"{model} returned no embedding")
        vector = data[0]
        if dims and len(vector) != dims:
            raise ValueError(
                f"{model} makes {len(vector)}-dimension vectors but the index has {dims}; pass model"
            )
    body: dict[str, Any] = {
        "vector": vector,
        "topK": int(args.get("top_k") or 5),
        "returnMetadata": args.get("return_metadata") or "all",
        "returnValues": False,
    }
    if args.get("filter"):
        body["filter"] = args["filter"]
    envelope = await ctx.client.request("POST", f"{base}/query", json=body)
    out = {
        "matches": (envelope.get("result") or {}).get("matches"),
        "count": (envelope.get("result") or {}).get("count"),
    }
    if model:
        out["embedding_model"] = model
    return out


async def list_hyperdrive_configs(ctx: Context, args: dict[str, Any]) -> list[dict[str, Any]]:
    account_id = await ctx.account_id(args.get("account_id"))
    configs = await ctx.all_items(f"/accounts/{account_id}/hyperdrive/configs")
    for c in configs:
        origin = c.get("origin") or {}
        origin.pop("password", None)
        origin.pop("access_client_secret", None)
    return configs


DB = {"type": "string", "description": "D1 database ID (uuid, from list_d1_databases)"}
SQL = {"type": "string", "description": "SQL; several statements may be joined with ;"}
PARAMS = {"type": "array", "items": {}, "description": "Values for ? placeholders"}

SPECS = [
    ToolSpec(
        name="list_r2_buckets",
        title="R2 buckets",
        group="storage",
        description="The account's R2 buckets (name, creation date, location, storage class).",
        properties={"account_id": ACCOUNT},
        handler=list_r2_buckets,
        endpoints=(("GET", "/accounts/{account_id}/r2/buckets"),),
    ),
    ToolSpec(
        name="get_r2_bucket",
        title="R2 bucket details",
        group="storage",
        description="One R2 bucket: settings, public r2.dev access, custom domains, CORS and lifecycle rules.",
        properties={"bucket_name": {"type": "string"}, "account_id": ACCOUNT},
        required=("bucket_name",),
        handler=get_r2_bucket,
        endpoints=(
            ("GET", "/accounts/{account_id}/r2/buckets/{bucket_name}"),
            ("GET", "/accounts/{account_id}/r2/buckets/{bucket_name}/domains/managed"),
            ("GET", "/accounts/{account_id}/r2/buckets/{bucket_name}/domains/custom"),
            ("GET", "/accounts/{account_id}/r2/buckets/{bucket_name}/cors"),
            ("GET", "/accounts/{account_id}/r2/buckets/{bucket_name}/lifecycle"),
        ),
    ),
    ToolSpec(
        name="list_d1_databases",
        title="D1 databases",
        group="storage",
        description="The account's D1 databases: ID, name, tables, size and creation date.",
        properties={"account_id": ACCOUNT},
        handler=list_d1_databases,
        endpoints=(("GET", "/accounts/{account_id}/d1/database"),),
    ),
    ToolSpec(
        name="d1_query",
        title="Query D1 (read-only)",
        group="storage",
        description=(
            "Run read-only SQL against a D1 database (SELECT, WITH, EXPLAIN, VALUES, reporting PRAGMAs; "
            "anything else is refused). Up to 500 rows per statement. List tables with "
            "SELECT name FROM sqlite_master WHERE type='table'."
        ),
        properties={"database_id": DB, "sql": SQL, "params": PARAMS, "account_id": ACCOUNT},
        required=("database_id", "sql"),
        handler=d1_query,
        endpoints=(("POST", "/accounts/{account_id}/d1/database/{database_id}/query"),),
    ),
    ToolSpec(
        name="d1_execute",
        title="Change D1 data",
        group="storage",
        description=(
            "Run SQL that changes a D1 database (INSERT, UPDATE, CREATE, ALTER, ...). DELETE and DROP need "
            "CLOUDFLARE_ALLOW_DESTRUCTIVE. Confirm with the user first."
        ),
        properties={"database_id": DB, "sql": SQL, "params": PARAMS, "account_id": ACCOUNT},
        required=("database_id", "sql"),
        handler=d1_execute,
        read_only=False,
        destructive=True,
        endpoints=(("POST", "/accounts/{account_id}/d1/database/{database_id}/query"),),
    ),
    ToolSpec(
        name="list_queues",
        title="Queues",
        group="storage",
        description="The account's Queues with their producers, consumers and dead-letter queues.",
        properties={"account_id": ACCOUNT},
        handler=list_queues,
        endpoints=(("GET", "/accounts/{account_id}/queues"),),
    ),
    ToolSpec(
        name="list_vectorize_indexes",
        title="Vectorize indexes",
        group="storage",
        description="The account's Vectorize indexes with dimensions and distance metric.",
        properties={"account_id": ACCOUNT},
        handler=list_vectorize_indexes,
        endpoints=(("GET", "/accounts/{account_id}/vectorize/v2/indexes"),),
    ),
    ToolSpec(
        name="vectorize_query",
        title="Query a Vectorize index",
        group="storage",
        description=(
            "Nearest neighbours in a Vectorize index, by vector or by text. Text is embedded with a "
            "Workers AI BGE model that matches the index's dimensions (or the model you name). Returns "
            "IDs, scores and metadata."
        ),
        properties={
            "index_name": {"type": "string"},
            "text": {"type": "string", "description": "Text to embed and search for"},
            "vector": {
                "type": "array",
                "items": {"type": "number"},
                "description": "A query vector instead of text",
            },
            "model": {"type": "string", "description": "Embedding model, e.g. @cf/baai/bge-base-en-v1.5"},
            "top_k": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Default 5"},
            "filter": {"type": "object", "description": 'Metadata filter, e.g. {"lang": "en"}'},
            "return_metadata": {"type": "string", "enum": ["none", "indexed", "all"]},
            "account_id": ACCOUNT,
        },
        required=("index_name",),
        handler=vectorize_query,
        endpoints=(
            ("GET", "/accounts/{account_id}/vectorize/v2/indexes/{index_name}"),
            ("POST", "/accounts/{account_id}/vectorize/v2/indexes/{index_name}/query"),
            ("POST", "/accounts/{account_id}/ai/run/{model_name}"),
        ),
    ),
    ToolSpec(
        name="list_hyperdrive_configs",
        title="Hyperdrive configs",
        group="storage",
        description="Hyperdrive configurations (database host, port, caching), without passwords.",
        properties={"account_id": ACCOUNT},
        handler=list_hyperdrive_configs,
        endpoints=(("GET", "/accounts/{account_id}/hyperdrive/configs"),),
    ),
]
