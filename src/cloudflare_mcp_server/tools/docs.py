"""Cloudflare documentation: search, read, limits and the changelog."""

from __future__ import annotations

from typing import Any

from ..context import Context
from ..docs import BASE, LIMITS
from ..registry import ToolSpec


async def cf_docs_search(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    return await ctx.docs.search(
        args["query"], product=args.get("product"), limit=int(args.get("limit") or 8)
    )


async def cf_docs_read(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    return await ctx.docs.read(
        args["url"], section=args.get("section"), max_chars=int(args.get("max_chars") or 30000)
    )


async def cf_limits(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    product = (args.get("product") or "").strip("/").lower()
    if product not in LIMITS:
        found = await ctx.docs.search(f"{product} limits", limit=5)
        return {
            "product": product,
            "note": f"No platform limits page is mapped for {product!r}. Docs pages that may list them follow. "
            f"Mapped products: {', '.join(LIMITS)}",
            "results": found.get("results", []),
        }
    page = await ctx.docs.read(BASE + LIMITS[product], section=args.get("section"), max_chars=40000)
    page["source"] = "Live from developers.cloudflare.com (cached up to a day). Quote limits from this page."
    return page


async def cf_changelog(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    return await ctx.docs.changelog(
        product=args.get("product"), limit=int(args.get("limit") or 10), search=args.get("search")
    )


SPECS = [
    ToolSpec(
        name="cf_docs_search",
        title="Search Cloudflare docs",
        group="docs",
        description=(
            "Search developers.cloudflare.com for how a product or feature works: setup guides, "
            "configuration, concepts, wrangler, pricing models and limits. Without product, the three "
            "best-matching products are searched. Use cf_docs_read on a result to read it."
        ),
        properties={
            "query": {
                "type": "string",
                "description": "What you want to know, e.g. 'durable objects alarms'",
            },
            "product": {
                "type": "string",
                "description": "Docs product slug, e.g. workers, dns, r2, cloudflare-one, waf",
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 30, "description": "Results (default 8)"},
        },
        required=("query",),
        handler=cf_docs_search,
    ),
    ToolSpec(
        name="cf_docs_read",
        title="Read a Cloudflare docs page",
        group="docs",
        description=(
            "Read a developers.cloudflare.com page as Markdown, with its headings. Pass section to read "
            "only the part under one heading. Only developers.cloudflare.com URLs are allowed."
        ),
        properties={
            "url": {
                "type": "string",
                "description": "Page URL or path, e.g. /workers/configuration/cron-triggers/",
            },
            "section": {"type": "string", "description": "Text of a heading to read just that part"},
            "max_chars": {
                "type": "integer",
                "minimum": 1000,
                "maximum": 70000,
                "description": "Default 30000",
            },
        },
        required=("url",),
        handler=cf_docs_read,
    ),
    ToolSpec(
        name="cf_limits",
        title="Product limits",
        group="docs",
        description=(
            "The current limits of a Cloudflare product from its docs page (CPU time, memory, sizes, "
            f"request rates, counts per plan). Products with a limits page: {', '.join(LIMITS)}; others "
            "return matching docs pages."
        ),
        properties={
            "product": {"type": "string", "description": "e.g. workers, kv, d1, r2, vectorize, queues"},
            "section": {"type": "string", "description": "Only the part under this heading"},
        },
        required=("product",),
        handler=cf_limits,
    ),
    ToolSpec(
        name="cf_changelog",
        title="Cloudflare changelog",
        group="docs",
        description="Recent Cloudflare product changes from the developer changelog, optionally for one product or matching words.",
        properties={
            "product": {"type": "string", "description": "Product slug, e.g. workers, d1, ai-gateway"},
            "search": {"type": "string", "description": "Only entries mentioning these words"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "Entries (default 10)"},
        },
        handler=cf_changelog,
    ),
]
