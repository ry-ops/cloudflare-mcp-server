"""Searching and reading developers.cloudflare.com through its llms.txt indexes."""

from __future__ import annotations

import asyncio
import html
import math
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from .spec import tokens
from .web import WebClient

ROOT = "https://developers.cloudflare.com/llms.txt"
BASE = "https://developers.cloudflare.com"
CHANGELOG_ALL = f"{BASE}/changelog/rss/index.xml"
_ENTRY = re.compile(r"^- \[(?P<title>[^\]]+)\]\((?P<url>[^)]+)\)(?::\s*(?P<desc>.*))?$")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")

# Limits pages that exist (checked 2026-12-06). Other products: search the docs for "limits".
LIMITS = {
    "workers": "/workers/platform/limits/",
    "kv": "/kv/platform/limits/",
    "d1": "/d1/platform/limits/",
    "r2": "/r2/platform/limits/",
    "vectorize": "/vectorize/platform/limits/",
    "queues": "/queues/platform/limits/",
    "durable-objects": "/durable-objects/platform/limits/",
    "pages": "/pages/platform/limits/",
    "workers-ai": "/workers-ai/platform/limits/",
    "hyperdrive": "/hyperdrive/platform/limits/",
}


@dataclass
class Entry:
    title: str
    url: str
    description: str
    section: str
    product: str


def parse_index(text: str, product: str = "") -> list[Entry]:
    entries = []
    section = ""
    for line in text.splitlines():
        line = line.strip()
        h = _HEADING.match(line)
        if h:
            section = h.group(2).strip()
            continue
        m = _ENTRY.match(line)
        if m:
            entries.append(
                Entry(
                    m.group("title").strip(),
                    m.group("url").strip(),
                    (m.group("desc") or "").strip(),
                    section,
                    product,
                )
            )
    return entries


def slug_of(url: str) -> str:
    path = url.replace(BASE, "").strip("/")
    return path.split("/")[0] if path else ""


def rank(
    query: str, entries: list[Entry], weights: tuple[int, int, int, int] = (3, 2, 1, 1)
) -> list[tuple[float, Entry]]:
    q = tokens(query)
    if not q or not entries:
        return []
    docs = []
    df: Counter[str] = Counter()
    for e in entries:
        words: Counter[str] = Counter()
        for text, w in zip(
            (e.title, e.url.replace(BASE, ""), e.description, e.section), weights, strict=True
        ):
            for t in tokens(text):
                words[t] += w
        docs.append(words)
        df.update(words.keys())
    n = len(entries)
    avg = sum(sum(d.values()) for d in docs) / n
    scored = []
    for e, words in zip(entries, docs, strict=True):
        length = sum(words.values())
        score = 0.0
        for t in q:
            tf = words.get(t, 0)
            if tf:
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length / avg))
        if score > 0:
            if all(words.get(t) for t in q):
                score *= 1.5
            scored.append((score, e))
    scored.sort(key=lambda s: -s[0])
    return scored


class Docs:
    def __init__(self, web: WebClient) -> None:
        self.web = web

    async def products(self) -> list[Entry]:
        return [
            Entry(e.title, e.url, e.description, e.section, slug_of(e.url))
            for e in parse_index(await self.web.get_text(ROOT))
        ]

    async def product_index(self, slug: str) -> list[Entry]:
        return parse_index(await self.web.get_text(f"{BASE}/{slug}/llms.txt"), slug)

    async def all_pages(self) -> list[Entry]:
        """Every page of every product's index (about 6,500; fetched in parallel, cached a day)."""
        products = await self.products()
        gate = asyncio.Semaphore(16)

        async def one(slug: str) -> list[Entry]:
            async with gate:
                try:
                    return await self.product_index(slug)
                except (LookupError, httpx.HTTPError):
                    return []

        names = {p.product: p.title for p in products}
        out: list[Entry] = []
        for entries in await asyncio.gather(*(one(p.product) for p in products)):
            for e in entries:
                # The product's name counts as part of each page's section, so "workers cron" finds
                # Workers pages.
                e.section = f"{names.get(e.product, e.product)} {e.section}"
                out.append(e)
        return out

    async def search(self, query: str, *, product: str | None = None, limit: int = 8) -> dict[str, Any]:
        pages = await self.all_pages()
        if product:
            slug = product.strip("/").lower()
            pages = [e for e in pages if e.product == slug]
            if not pages:
                names = ", ".join(sorted({p.product for p in await self.products()}))
                raise ValueError(f"Unknown docs product {product!r}. Products: {names}")
        seen: set[str] = set()
        results = []
        for score, e in rank(query, pages):
            if e.url not in seen:
                seen.add(e.url)
                results.append((score, e))
            if len(results) >= limit:
                break
        out: dict[str, Any] = {
            "count": len(results),
            "results": [
                {"title": e.title, "url": e.url, "description": e.description, "product": e.product}
                for _, e in results
            ],
        }
        if results:
            out["next"] = "cf_docs_read(url) reads a page as Markdown."
        else:
            out["hint"] = (
                "No match. Try other words, or pass product (e.g. workers, dns, r2, cloudflare-one)."
            )
        return out

    async def read(self, url: str, *, section: str | None = None, max_chars: int = 30000) -> dict[str, Any]:
        url = page_url(url)
        text = await self.web.get_text(url)
        headings = [m.group(2).strip() for m in (_HEADING.match(line) for line in text.splitlines()) if m]
        title = headings[0] if headings else ""
        if section:
            text = cut_section(text, section)
        out: dict[str, Any] = {"url": url, "title": title, "headings": headings[:80]}
        if len(text) > max_chars:
            out["content"] = text[:max_chars]
            out["truncated"] = f"showing {max_chars} of {len(text)} characters; pass section to read one part"
        else:
            out["content"] = text
        return out

    async def changelog(
        self, *, product: str | None = None, limit: int = 10, search: str | None = None
    ) -> dict[str, Any]:
        url = f"{BASE}/changelog/rss/{product.strip('/').lower()}.xml" if product else CHANGELOG_ALL
        try:
            xml = await self.web.get_text(url, ttl=6 * 3600)
        except LookupError:
            raise ValueError(
                f"No changelog feed for {product!r}; try without product, or a product slug like workers"
            ) from None
        items = parse_rss(xml)
        if search:
            want = set(tokens(search))
            items = [i for i in items if want & set(tokens(i["title"] + " " + i["summary"]))]
        return {"feed": url, "count": min(limit, len(items)), "entries": items[:limit]}


def page_url(url: str) -> str:
    url = url.strip()
    if url.startswith("/"):
        url = BASE + url
    url = url.split("#", 1)[0].split("?", 1)[0]
    WebClient.check_url(url)
    if url.endswith((".md", ".txt", ".xml")):
        return url
    return url.rstrip("/") + "/index.md"


def cut_section(text: str, section: str) -> str:
    lines = text.splitlines()
    want = section.lower().strip("# ")
    start = level = None
    for i, line in enumerate(lines):
        m = _HEADING.match(line)
        if not m:
            continue
        if start is None and want in m.group(2).lower():
            start, level = i, len(m.group(1))
        elif start is not None and len(m.group(1)) <= level:
            return "\n".join(lines[start:i])
    if start is None:
        raise ValueError(f"No heading containing {section!r} on this page; see headings")
    return "\n".join(lines[start:])


_TAG = re.compile(r"<[^>]+>")


def parse_rss(xml: str, max_items: int = 300) -> list[dict[str, Any]]:
    if "<!DOCTYPE" in xml[:2000] or "<!ENTITY" in xml[:2000]:
        raise ValueError("The feed declares a DTD or entities; not parsing it")
    root = ET.fromstring(xml)  # noqa: S314 (fixed host, no DTD allowed above)
    out = []
    for item in root.iter("item"):
        if len(out) >= max_items:
            break
        desc = html.unescape(_TAG.sub(" ", item.findtext("description") or ""))
        desc = " ".join(desc.split())
        date = item.findtext("pubDate") or ""
        try:
            date = parsedate_to_datetime(date).date().isoformat()
        except (TypeError, ValueError):
            pass
        out.append(
            {
                "title": (item.findtext("title") or "").strip(),
                "date": date,
                "url": (item.findtext("link") or "").strip(),
                "summary": desc[:400] + ("…" if len(desc) > 400 else ""),
            }
        )
    return out
