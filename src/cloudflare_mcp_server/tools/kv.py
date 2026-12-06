"""Workers KV."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

from ..context import Context
from ..registry import ACCOUNT, ALL_PAGES, PAGE, ToolSpec, per_page

NAMESPACE = {"type": "string", "description": "KV namespace ID (from list_kv_namespaces)"}
KEY = {"type": "string", "description": "Key name (any characters; it is URL-encoded for you)"}

# Values longer than this are cut, so one large value can't flood the conversation.
MAX_VALUE_CHARS = 50_000


def _key_path(account_id: str, namespace_id: str, kind: str, key: str) -> str:
    # safe="" encodes "/" too: keys like "a/b" or "x?y" must stay one path segment.
    return f"/accounts/{account_id}/storage/kv/namespaces/{namespace_id}/{kind}/{quote(key, safe='')}"


async def list_kv_namespaces(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    return await ctx.client.list_pages(
        f"/accounts/{account_id}/storage/kv/namespaces",
        ctx.pick(args, "page", "per_page"),
        all_pages=bool(args.get("all_pages")),
        max_items=ctx.config.max_items,
    )


async def list_kv_keys(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    return await ctx.client.list_cursor(
        f"/accounts/{account_id}/storage/kv/namespaces/{args['namespace_id']}/keys",
        ctx.pick(args, "prefix", "limit", "cursor"),
        all_pages=bool(args.get("all_pages")),
        max_items=ctx.config.max_items,
    )


async def read_kv_value(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    ns, key = args["namespace_id"], args["key"]
    response = await ctx.client.send("GET", _key_path(account_id, ns, "values", key))
    raw = response.content
    try:
        text = raw.decode("utf-8")
        out: dict[str, Any] = {"key": key, "encoding": "utf-8"}
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
        out = {"key": key, "encoding": "binary (shown with replacement characters)"}
    out["bytes"] = len(raw)
    if len(text) > MAX_VALUE_CHARS:
        out["value"] = text[:MAX_VALUE_CHARS]
        out["truncated"] = f"showing the first {MAX_VALUE_CHARS} of {len(text)} characters"
    else:
        out["value"] = text
    if args.get("include_metadata"):
        out["metadata"] = await ctx.client.get_result(_key_path(account_id, ns, "metadata", key))
    return out


async def write_kv_value(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    path = _key_path(account_id, args["namespace_id"], "values", args["key"])
    params = ctx.pick(args, "expiration_ttl", "expiration")
    value = args["value"]
    if args.get("metadata") is not None:
        # Metadata only travels in a multipart body, next to the value.
        files = {
            "value": (None, value),
            "metadata": (None, json.dumps(args["metadata"]), "application/json"),
        }
        await ctx.client.request("PUT", path, params=params, files=files)
    else:
        await ctx.client.request(
            "PUT",
            path,
            params=params,
            content=value.encode("utf-8"),
            headers={"Content-Type": "application/octet-stream"},
        )
    return {"written": True, "key": args["key"], "bytes": len(value.encode("utf-8"))}


async def delete_kv_value(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    ctx.require_destructive("delete_kv_value")
    account_id = await ctx.account_id(args.get("account_id"))
    await ctx.client.request("DELETE", _key_path(account_id, args["namespace_id"], "values", args["key"]))
    return {"deleted": True, "key": args["key"]}


SPECS = [
    ToolSpec(
        name="list_kv_namespaces",
        endpoints=(("GET", "/accounts/{account_id}/storage/kv/namespaces"),),
        title="List KV namespaces",
        group="kv",
        description="List the account's Workers KV namespaces (ID and title).",
        properties={
            "account_id": ACCOUNT,
            "page": PAGE,
            "per_page": per_page(1000, 20),
            "all_pages": ALL_PAGES,
        },
        handler=list_kv_namespaces,
    ),
    ToolSpec(
        name="list_kv_keys",
        endpoints=(("GET", "/accounts/{account_id}/storage/kv/namespaces/{namespace_id}/keys"),),
        title="List KV keys",
        group="kv",
        description="List keys in a KV namespace, with expiration and metadata. Filter by prefix.",
        properties={
            "account_id": ACCOUNT,
            "namespace_id": NAMESPACE,
            "prefix": {"type": "string", "description": "Only keys starting with this"},
            "limit": {
                "type": "integer",
                "minimum": 10,
                "maximum": 1000,
                "description": "Keys per page (default 1000)",
            },
            "cursor": {"type": "string", "description": "next_cursor from the previous call"},
            "all_pages": ALL_PAGES,
        },
        required=("namespace_id",),
        handler=list_kv_keys,
    ),
    ToolSpec(
        name="read_kv_value",
        endpoints=(
            ("GET", "/accounts/{account_id}/storage/kv/namespaces/{namespace_id}/values/{key_name}"),
            ("GET", "/accounts/{account_id}/storage/kv/namespaces/{namespace_id}/metadata/{key_name}"),
        ),
        title="Read KV value",
        group="kv",
        description=(
            f"Read one value from a KV namespace. Values over {MAX_VALUE_CHARS:,} characters are cut. "
            "include_metadata also returns the key's metadata."
        ),
        properties={
            "account_id": ACCOUNT,
            "namespace_id": NAMESPACE,
            "key": KEY,
            "include_metadata": {"type": "boolean", "description": "Also read the key's metadata"},
        },
        required=("namespace_id", "key"),
        handler=read_kv_value,
    ),
    ToolSpec(
        name="write_kv_value",
        endpoints=(("PUT", "/accounts/{account_id}/storage/kv/namespaces/{namespace_id}/values/{key_name}"),),
        title="Write KV value",
        group="kv",
        description=(
            "Write a value to a KV namespace, replacing any existing value. Optionally set an "
            "expiry (expiration_ttl in seconds, at least 60, or expiration as a Unix time) and "
            "JSON metadata."
        ),
        properties={
            "account_id": ACCOUNT,
            "namespace_id": NAMESPACE,
            "key": KEY,
            "value": {"type": "string", "description": "The value to store"},
            "expiration_ttl": {
                "type": "integer",
                "minimum": 60,
                "description": "Seconds until the key expires",
            },
            "expiration": {"type": "integer", "description": "Unix time (seconds) when the key expires"},
            "metadata": {
                "type": "object",
                "description": "JSON metadata to store with the key (up to 1024 bytes)",
            },
        },
        required=("namespace_id", "key", "value"),
        handler=write_kv_value,
        read_only=False,
        destructive=True,
        idempotent=True,
    ),
    ToolSpec(
        name="delete_kv_value",
        endpoints=(
            ("DELETE", "/accounts/{account_id}/storage/kv/namespaces/{namespace_id}/values/{key_name}"),
        ),
        title="Delete KV value",
        group="kv",
        description="Delete a key from a KV namespace. It can't be undone.",
        properties={"account_id": ACCOUNT, "namespace_id": NAMESPACE, "key": KEY},
        required=("namespace_id", "key"),
        handler=delete_kv_value,
        read_only=False,
        destructive=True,
        gated=True,
        idempotent=True,
    ),
]
