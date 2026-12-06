import json

import httpx
import pytest
from mcp import Client

from cloudflare_mcp_server.docs import cut_section, page_url, parse_index, parse_rss

BASE = "https://developers.cloudflare.com"

ROOT = f"""# Cloudflare Developer Documentation

## Developer platform

- [Workers]({BASE}/workers/llms.txt): Build serverless applications
- [R2]({BASE}/r2/llms.txt): Object storage
"""

WORKERS = f"""# Workers

## Configuration

- [Cron Triggers]({BASE}/workers/configuration/cron-triggers/index.md): Run a Worker on a schedule.
- [Environment variables]({BASE}/workers/configuration/environment-variables/index.md): Vars and secrets.
"""

R2 = f"""# R2

## API

- [Presigned URLs]({BASE}/r2/api/s3/presigned-urls/index.md): Temporary access to objects.
"""

PAGE = """# Cron Triggers

Intro.

## Add a cron trigger

Use wrangler.

### Example

crons = ["*/5 * * * *"]

## Limits

Five per Worker.
"""

RSS = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Workers - New thing</title><link>https://developers.cloudflare.com/changelog/post/a/</link>
<pubDate>Wed, 03 Dec 2026 00:00:00 GMT</pubDate><description>&lt;p&gt;Workers now &lt;b&gt;do&lt;/b&gt; X.&lt;/p&gt;</description></item>
<item><title>D1 - Other</title><link>https://developers.cloudflare.com/changelog/post/b/</link>
<pubDate>Tue, 02 Dec 2026 00:00:00 GMT</pubDate><description>D1 change</description></item>
</channel></rss>"""


@pytest.fixture
def site(api):
    api.get(f"{BASE}/llms.txt").respond(200, text=ROOT)
    api.get(f"{BASE}/workers/llms.txt").respond(200, text=WORKERS)
    api.get(f"{BASE}/r2/llms.txt").respond(200, text=R2)
    api.get(f"{BASE}/workers/configuration/cron-triggers/index.md").respond(200, text=PAGE)
    api.get(f"{BASE}/workers/platform/limits/index.md").respond(
        200, text="# Limits\n\n## CPU time\n\n10 ms\n"
    )
    api.get(f"{BASE}/changelog/rss/index.xml").respond(200, text=RSS)
    api.get(f"{BASE}/changelog/rss/nope.xml").respond(404)
    return api


async def call(server, name, args=None):
    async with Client(server.server) as client:
        result = await client.call_tool(name, args or {})
    return result.is_error, json.loads(result.content[0].text)


def test_parse_index():
    entries = parse_index(WORKERS, "workers")
    assert [e.title for e in entries] == ["Cron Triggers", "Environment variables"]
    assert entries[0].section == "Configuration"


def test_page_url():
    assert page_url("/workers/") == f"{BASE}/workers/index.md"
    assert page_url(f"{BASE}/workers/configuration/#x") == f"{BASE}/workers/configuration/index.md"
    assert page_url(f"{BASE}/workers/llms.txt") == f"{BASE}/workers/llms.txt"
    with pytest.raises(ValueError, match="developers.cloudflare.com"):
        page_url("https://evil.example/workers/")
    with pytest.raises(ValueError):
        page_url("http://developers.cloudflare.com/workers/")


def test_cut_section():
    part = cut_section(PAGE, "add a cron")
    assert part.startswith("## Add a cron trigger") and "### Example" in part and "## Limits" not in part
    with pytest.raises(ValueError, match="No heading"):
        cut_section(PAGE, "nothing")


def test_parse_rss():
    items = parse_rss(RSS)
    assert items[0] == {
        "title": "Workers - New thing",
        "date": "2026-12-03",
        "url": "https://developers.cloudflare.com/changelog/post/a/",
        "summary": "Workers now do X.",
    }
    with pytest.raises(ValueError, match="DTD"):
        parse_rss('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><rss/>')


async def test_search(make_server, site):
    is_error, body = await call(make_server(), "cf_docs_search", {"query": "cron schedule"})
    assert not is_error
    assert body["results"][0]["url"].endswith("/cron-triggers/index.md")
    is_error, body = await call(make_server(), "cf_docs_search", {"query": "presigned", "product": "r2"})
    assert [r["product"] for r in body["results"]] == ["r2"]
    is_error, body = await call(make_server(), "cf_docs_search", {"query": "x", "product": "nope"})
    assert is_error and "Unknown docs product" in body["error"]


async def test_read(make_server, site):
    is_error, body = await call(
        make_server(), "cf_docs_read", {"url": "/workers/configuration/cron-triggers/", "section": "Limits"}
    )
    assert not is_error
    assert body["title"] == "Cron Triggers" and body["content"].strip() == "## Limits\n\nFive per Worker."
    is_error, body = await call(make_server(), "cf_docs_read", {"url": "https://example.com/"})
    assert is_error


async def test_limits(make_server, site):
    is_error, body = await call(make_server(), "cf_limits", {"product": "workers", "section": "CPU"})
    assert not is_error and "10 ms" in body["content"]
    is_error, body = await call(make_server(), "cf_limits", {"product": "r2-sql"})
    assert not is_error and "No platform limits page" in body["note"]


async def test_changelog(make_server, site):
    is_error, body = await call(make_server(), "cf_changelog", {"search": "d1"})
    assert not is_error and [e["title"] for e in body["entries"]] == ["D1 - Other"]
    is_error, body = await call(make_server(), "cf_changelog", {"product": "nope"})
    assert is_error and "No changelog feed" in body["error"]


async def test_docs_requests_never_carry_the_token(make_server, site):
    await call(make_server(), "cf_docs_search", {"query": "cron"})
    for call_ in site.calls:
        if call_.request.url.host == "developers.cloudflare.com":
            assert "authorization" not in call_.request.headers


async def test_web_cache_hits_memory():
    from cloudflare_mcp_server.web import WebClient

    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, text="hi")

    web = WebClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), use_disk=False)
    assert await web.get_text(f"{BASE}/a") == "hi"
    assert await web.get_text(f"{BASE}/a") == "hi"
    assert len(calls) == 1
