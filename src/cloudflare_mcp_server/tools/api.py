"""The universal API layer: search the spec, describe an operation, call any endpoint."""

from __future__ import annotations

import base64
import json
import re
from typing import Any
from urllib.parse import quote

from .. import spec as spec_mod
from ..client import CloudflareAPIError
from ..context import Context
from ..registry import ACCOUNT, ToolSpec

PLACEHOLDER = re.compile(r"{([^}]+)}")
MAX_TEXT = 60_000
ACCOUNT_KEYS = ("account_id", "account_identifier")
ZONE_KEYS = ("zone_id", "zone_identifier")


def _product_hint() -> str:
    top = ", ".join(p for p, _ in spec_mod.load().products().most_common(40))
    return f"Common products: {top}"


async def cf_api_search(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    spec = spec_mod.load()
    limit = int(args.get("limit") or 10)
    found = spec.search(
        args["query"],
        method=args.get("method"),
        product=args.get("product"),
        scope=args.get("scope"),
        include_deprecated=bool(args.get("include_deprecated")),
        limit=limit,
    )
    out: dict[str, Any] = {"count": len(found), "operations": [op.brief() for op in found]}
    if not found:
        out["hint"] = (
            "No match. Try fewer or different words, drop the filters, or check product. " + _product_hint()
        )
    else:
        out["next"] = (
            "cf_api_describe(method, path) shows parameters and the body schema; cf_api_request calls it."
        )
    return out


def _operation(args: dict[str, Any]) -> spec_mod.Operation:
    spec = spec_mod.load()
    if args.get("operation_id"):
        op = spec.by_id.get(args["operation_id"])
        if not op:
            raise ValueError(f"No operation with operation_id {args['operation_id']!r}; use cf_api_search")
        return op
    if not (args.get("method") and args.get("path")):
        raise ValueError("Pass operation_id, or method and path")
    op = spec.find(args["method"], _normalize_path(args["path"]))
    if not op:
        raise ValueError(f"{args['method'].upper()} {args['path']} isn't in the API spec; use cf_api_search")
    return op


async def cf_api_describe(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    op = _operation(args)
    budget = int(args.get("max_schema_chars") or 12000)
    return spec_mod.load().describe(op, budget=budget)


def _normalize_path(path: str) -> str:
    path = (path or "").strip()
    for prefix in ("https://api.cloudflare.com", "/client/v4"):
        if path.startswith(prefix):
            path = path[len(prefix) :]
    if not path.startswith("/"):
        path = "/" + path
    return path.split("?", 1)[0]


async def _fill(ctx: Context, path: str, args: dict[str, Any]) -> str:
    """Fill {account_id} and {zone_id} from arguments and defaults; refuse other placeholders."""
    names = PLACEHOLDER.findall(path)
    for name in names:
        if name in ACCOUNT_KEYS:
            value = await ctx.account_id(args.get("account_id"))
        elif name in ZONE_KEYS:
            if not args.get("zone_id"):
                raise ValueError(f"The path has {{{name}}}: pass zone_id (an ID or a domain name)")
            value = await ctx.zone_id(args["zone_id"])
        else:
            continue
        path = path.replace("{" + name + "}", quote(value, safe=""))
    left = PLACEHOLDER.findall(path)
    if left:
        raise ValueError(
            "Replace these placeholders in the path with real values: "
            + ", ".join("{" + n + "}" for n in left)
        )
    return path


def _destructive(method: str, path: str, body: Any) -> str | None:
    if method == "DELETE":
        return f"DELETE {path}"
    if path.endswith("/purge_cache") and isinstance(body, dict) and body.get("purge_everything"):
        return "purge_everything"
    return None


def _shape(response: Any, content_type: str) -> Any:
    """What a response turns into: the envelope's result, raw JSON, text, or a note for binary."""
    if "json" in content_type:
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict) and "success" in payload and "result" in payload:
            out: dict[str, Any] = {"result": payload.get("result")}
            if payload.get("result_info"):
                out["result_info"] = payload["result_info"]
            if payload.get("messages"):
                out["messages"] = payload["messages"]
            return out
        if payload is not None:
            return {"result": payload}
    if (
        content_type.startswith("text/")
        or "xml" in content_type
        or "javascript" in content_type
        or not content_type
    ):
        text = response.text
        out = {"content_type": content_type or "unknown", "text": text[:MAX_TEXT]}
        if len(text) > MAX_TEXT:
            out["truncated"] = f"showing {MAX_TEXT} of {len(text)} characters"
        return out
    raw = response.content
    out = {"content_type": content_type, "bytes": len(raw)}
    if len(raw) <= 4096:
        out["base64"] = base64.b64encode(raw).decode("ascii")
    else:
        out["note"] = "Binary content, not shown."
    return out


async def cf_api_request(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    method = args["method"].upper()
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        raise ValueError("method must be GET, POST, PUT, PATCH or DELETE")
    template = _normalize_path(args["path"])
    spec = spec_mod.load()
    op = spec.find(method, template)
    if op is None and not args.get("allow_unlisted"):
        raise ValueError(
            f"{method} {template} isn't in the Cloudflare API spec. Find the right endpoint with "
            "cf_api_search, or pass allow_unlisted: true if you're sure it exists."
        )
    path = await _fill(ctx, template, args)
    body = args.get("body")
    body_type = args.get("body_type") or "json"

    if method != "GET" and ctx.config.read_only:
        raise PermissionError(
            f"{method} is blocked: the server is read-only (CLOUDFLARE_READ_ONLY). Only GET requests run; "
            "for analytics, use cf_graphql."
        )
    danger = _destructive(method, path, body)
    if danger:
        ctx.require_destructive(danger)

    warnings = []
    if op and op.deprecated:
        warnings.append("This operation is deprecated; cf_api_search may find its replacement.")
    if op and op.plans and op.plans != "all plans":
        warnings.append(f"Plans: {op.plans}.")

    kwargs: dict[str, Any] = {"params": args.get("query")}
    if body is not None and method != "GET":
        if body_type == "json":
            kwargs["json"] = body
        elif body_type == "text":
            kwargs["content"] = body if isinstance(body, str) else json.dumps(body)
            kwargs["headers"] = {"Content-Type": args.get("content_type") or "text/plain"}
        elif body_type == "form":
            if not isinstance(body, dict):
                raise ValueError("body_type form needs body as an object of field names to values")
            kwargs["files"] = {
                k: (
                    None,
                    v if isinstance(v, str) else json.dumps(v),
                    None if isinstance(v, str) else "application/json",
                )
                for k, v in body.items()
            }
        else:
            raise ValueError("body_type must be json, text or form")

    if args.get("dry_run"):
        plan: dict[str, Any] = {"dry_run": True, "would_send": {"method": method, "path": path}}
        if kwargs.get("params"):
            plan["would_send"]["query"] = kwargs["params"]
        if body is not None and method != "GET":
            plan["would_send"]["body"] = body
            plan["would_send"]["body_type"] = body_type
        if op:
            plan["operation"] = op.brief(max_permissions=20)
        if danger:
            plan["destructive"] = danger
        if warnings:
            plan["warnings"] = warnings
        return plan

    try:
        if method == "GET" and args.get("all_pages"):
            listed = await _all_pages(ctx, path, args.get("query"))
            if listed is not None:
                return {**listed, **({"warnings": warnings} if warnings else {})}
        response = await ctx.client.send(method, path, **kwargs)
    except CloudflareAPIError as e:
        if op and e.status in (401, 403):
            e.needed_permissions = op.permissions
        raise
    out = _shape(response, response.headers.get("content-type", ""))
    out["request"] = f"{method} {path}"
    if warnings:
        out["warnings"] = warnings
    return out


async def _all_pages(ctx: Context, path: str, query: dict[str, Any] | None) -> dict[str, Any] | None:
    """Every page of a list, by page numbers or by cursor, whichever the first page shows."""
    first = await ctx.client.request("GET", path, params=query)
    info = first.get("result_info") or {}
    if not isinstance(first.get("result"), list):
        return {
            "result": first.get("result"),
            "request": f"GET {path}",
            "note": "Not a list; all_pages ignored.",
        }
    if info.get("cursor") or info.get("cursors"):
        listed = await ctx.client.list_cursor(path, query, all_pages=True, max_items=ctx.config.max_items)
    else:
        listed = await ctx.client.list_pages(path, query, all_pages=True, max_items=ctx.config.max_items)
    listed["request"] = f"GET {path}"
    return listed


SPECS = [
    ToolSpec(
        name="cf_api_search",
        title="Search the Cloudflare API",
        group="api",
        description=(
            "Find Cloudflare API endpoints for any product (more than 4,100 operations): Workers, Pages, R2, D1, "
            "KV, Queues, Vectorize, Workers AI, AI Gateway, DNS, SSL/TLS, rulesets/WAF, cache, Zero Trust "
            "(Access, Tunnel, Gateway), email, load balancing, logs, Radar, accounts, tokens and more. "
            "Returns method, path, summary, the token permissions it needs and plan limits."
        ),
        properties={
            "query": {
                "type": "string",
                "description": "What you want to do, e.g. 'list worker routes' or 'r2 bucket cors'",
            },
            "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
            "product": {
                "type": "string",
                "description": "Path product segment, e.g. workers, r2, d1, access, dns_records",
            },
            "scope": {"type": "string", "enum": ["account", "zone", "user", "radar", "account_or_zone"]},
            "include_deprecated": {"type": "boolean", "description": "Include deprecated operations"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "Results (default 10)"},
        },
        required=("query",),
        handler=cf_api_search,
    ),
    ToolSpec(
        name="cf_api_describe",
        title="Describe an API endpoint",
        group="api",
        description=(
            "Everything needed to call one Cloudflare API endpoint: parameters, the request body schema, "
            "what the result looks like, the token permissions that can call it, plan availability and a "
            "ready cf_api_request call. Give method + path (a template or a real path) or operation_id."
        ),
        properties={
            "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
            "path": {"type": "string", "description": "e.g. /accounts/{account_id}/workers/scripts"},
            "operation_id": {"type": "string", "description": "operation_id from cf_api_search"},
            "max_schema_chars": {
                "type": "integer",
                "minimum": 1000,
                "maximum": 60000,
                "description": "Schema size budget (default 12000)",
            },
        },
        handler=cf_api_describe,
    ),
    ToolSpec(
        name="cf_api_request",
        title="Call the Cloudflare API",
        group="api",
        description=(
            "Call any Cloudflare API endpoint directly. {account_id} and {zone_id} in the path are filled "
            "from account_id / zone_id (a zone may be a domain name) or the defaults; put other IDs in the "
            "path yourself. The path must be in the API spec (find it with cf_api_search). GETs always "
            "run; other methods are blocked in read-only mode; DELETE and purge_everything need "
            "CLOUDFLARE_ALLOW_DESTRUCTIVE. dry_run: true shows the exact request without sending it. "
            "Confirm with the user before any write."
        ),
        properties={
            "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
            "path": {"type": "string", "description": "API path, e.g. /accounts/{account_id}/d1/database"},
            "query": {"type": "object", "description": "Query string parameters"},
            "body": {"description": "Request body: JSON (object or array), or a string with body_type text"},
            "body_type": {
                "type": "string",
                "enum": ["json", "text", "form"],
                "description": "How to send body (default json); form = multipart fields",
            },
            "content_type": {
                "type": "string",
                "description": "Content-Type for body_type text (default text/plain)",
            },
            "account_id": ACCOUNT,
            "zone_id": {"type": "string", "description": "Fills {zone_id}: a zone ID or domain name"},
            "all_pages": {
                "type": "boolean",
                "description": "GET lists: read every page (up to CLOUDFLARE_MAX_ITEMS)",
            },
            "dry_run": {"type": "boolean", "description": "Show the request without sending it"},
            "allow_unlisted": {
                "type": "boolean",
                "description": "Allow a path that isn't in the bundled spec",
            },
        },
        required=("method", "path"),
        handler=cf_api_request,
        read_only=False,
        destructive=True,
        available_read_only=True,
    ),
]
