"""cloudflare-mcp-server's words and art for site/build.py. Run it with uv: the tools come from the server."""

import gzip
import json
import re
from pathlib import Path

from kit import asks, bubble, g, p, r, read, section, svg, t, tag, tick

from cloudflare_mcp_server.tools import ALL_SPECS

SLUG = "ry-ops/cloudflare-mcp-server"
NAME = "cloudflare-mcp-server"
TITLE = "cloudflare-mcp-server: run Cloudflare from a conversation"
TAGLINE = "Run Cloudflare from a conversation."
SOURCES = ["README.md"]
README = read("README.md")
VERSION = re.search(r'^version = "(.+?)"', read("pyproject.toml"), re.M).group(1)

_LABELS = {
    "api": "Whole API", "docs": "Docs", "core": "Token", "zones": "Zones", "dns": "DNS", "security": "Security",
    "cache": "Cache", "analytics": "Analytics", "workers": "Workers", "pages": "Pages", "kv": "KV", "storage": "Storage",
    "ai": "AI", "zerotrust": "Zero Trust", "email": "Email", "network": "Network", "logs": "Logs", "account": "Account",
    "radar": "Radar", "review": "Reviews", "project": "Project help",
}  # fmt: skip
TOOLS = sorted(
    (
        {
            "name": s.name,
            "group": _LABELS[s.group],
            "kind": "read" if s.read_only else "destructive" if s.destructive else "write",
            "description": re.sub(r"\s+", " ", s.description),
        }
        for s in ALL_SPECS
    ),
    key=lambda x: list(_LABELS.values()).index(x["group"]),
)
_READS = sum(x["kind"] == "read" for x in TOOLS)
# Counted from the bundled spec, so a spec refresh can't leave the site behind.
_SPEC = Path(__file__).resolve().parent.parent / "src/cloudflare_mcp_server/data/openapi.json.gz"
_METHODS = ("get", "post", "put", "patch", "delete")
_OPS = f"{sum(m in item for item in json.loads(gzip.decompress(_SPEC.read_bytes()))['paths'].values() for m in _METHODS):,}"
assert f"Of the {len(TOOLS)} tools, {_READS} only read" in README
TOOLS_LEDE = (
    "Generated from the server's own list. **Destructive** marks the ones that can delete or overwrite something; the "
    "delete tools aren't offered at all until you turn them on."
)

DESC = (
    f"Open-source MCP server that lets Claude and other AI assistants use the whole Cloudflare API: {_OPS} operations "
    f"through {len(TOOLS)} tools, {_READS} of them read-only, with account reviews, dry runs and deletes off by default."
)
H1 = "Run Cloudflare <em>from a conversation.</em>"
LEDE = (
    f"An MCP server that lets Claude, or any MCP client, work with the whole Cloudflare API in plain English: all {_OPS} "
    "operations, from DNS and Workers to R2, D1, Zero Trust and Radar."
)
FACTS = [
    (str(len(TOOLS)), "tools in all"),
    (str(_READS), "tools that only read"),
    ("7", "reviews of your account"),
    (_OPS, "API operations they reach"),
    ("0", "deletes until you allow them"),
]
NAV_ASK, NAV_SAFETY = "Ask it", "Safety"
ASK_RUN, ASK_H = "What you can ask", "What can you ask it?"
ASK_INTRO = (
    "Anything the Cloudflare API can answer or do. The assistant picks the tools, and each one is marked as reading or "
    "changing things, so your client can ask you first."
)
CHAT_LABEL = "Four questions and the tools that answer them"
CHAT = [
    (
        "Point staging.example.com at 203.0.113.10, proxied, then purge the cache.",
        ["create_dns_record", "purge_cache"],
        "Creates the record, then clears the cache.",
    ),
    (
        "Which DNS records point at the old server?",
        ["find_dns_records"],
        "Looks across every zone your token can reach.",
    ),
    (
        "Which of my Workers had the most errors yesterday?",
        ["cf_graphql"],
        "Asks Cloudflare's own analytics, down to CPU time.",
    ),
    (
        "What token permission do I need to manage Access applications?",
        ["cf_api_search"],
        "Each endpoint it finds comes with the permissions that can call it.",
    ),
]
ASKS = asks(section(README, "Ask things like"))
PIPE_H = f"How do five tools reach {_OPS} operations?"
PIPE_INTRO = (
    "A tool for each one would fill any assistant's memory. So the server carries Cloudflare's own API description and "
    "lets the assistant look things up in it. Everyday jobs also have their own, friendlier tools."
)
PIPE = [
    ("You ask", "In plain English, in Claude or any other MCP client.", False),
    (
        "Search",
        "`cf_api_search` finds the right endpoint in the API description that ships with the server.",
        False,
    ),
    ("Describe", "`cf_api_describe` shows its inputs, its result and the permission it needs.", False),
    (
        "Check",
        "Read-only mode, protected names and the delete switch all apply before anything is sent.",
        True,
    ),
    ("Request", "`cf_api_request` makes the call, or with `dry_run` shows it without sending it.", False),
]
CARDS_H = "What can it do beyond API calls?"
CARDS_INTRO = "It reads the docs, reviews your setup and compares your project with what's live."
CARDS = [
    (
        "Reviews with a score",
        "Seven review tools look for dangling DNS records, weak TLS, public buckets, members without 2FA and more. Each finding comes with its fix.",
    ),
    (
        "The docs, up to date",
        "Search and read developers.cloudflare.com, check a product's current limits, or list recent changes.",
    ),
    (
        "Your project, compared",
        "`project_inspect` checks a local Wrangler project against the deployed Worker: missing bindings, routes and secrets.",
    ),
    (
        "DNS changes you can preview",
        "`dns_plan` shows what would be created, changed or deleted, then hands over one call that does it all or not at all.",
    ),
    (
        "Analytics in plain words",
        "Traffic, cache hit rate, firewall events and Worker errors, through Cloudflare's GraphQL Analytics.",
    ),
    (
        "Load only what you need",
        "Tools come in sets. Name the ones you want with `CLOUDFLARE_TOOLSETS` and the rest stay out of the way.",
    ),
]
GROUPS = section(README, "Reviews").split("```")[-1].split("- **Nothing is changed")[0].strip()
GROUPS_RUN, GROUPS_H = "Reviews", "What does a review check?"
GROUPS_INTRO = "Each review only reads, so a read-only token is enough. You get findings sorted by severity and a score out of 100."
SAFETY_H = "Is it safe to connect to my account?"
SAFETY_INTRO = "Your API token sets the outer limit. These switches narrow it further, and they apply to every tool, including direct API calls."
SAFETY = [
    (
        "Deletes start off",
        "Deleting and purging everything need `CLOUDFLARE_ALLOW_DESTRUCTIVE=true`. Until then the delete tools aren't offered.",
    ),
    (
        "Read-only mode",
        "With `CLOUDFLARE_READ_ONLY=true` only reading works, and direct API calls are limited to GET.",
    ),
    (
        "Protected names",
        "List zones, records, Workers or buckets in `CLOUDFLARE_PROTECTED` and writes refuse to touch them.",
    ),
    (
        "A record of every write",
        "`CLOUDFLARE_AUDIT_LOG` keeps one line per write request, never the contents.",
    ),
    (
        "Secrets stay secret",
        "Hyperdrive passwords and API token values are never returned, and Worker secrets show only their names.",
    ),
    ("Roles for a team", "Over HTTP, each person's token can be read, operator or admin."),
]
WARN = "**Changes are live at once.** DNS edits and purges take effect immediately, so keep your client's approval step on for tools that write."
SETUP_H = "How do I set it up?"
SETUP_INTRO = "Create a Cloudflare token, then add the server to your client. The examples run from a copy of the code; to skip that, use `uvx cloudflare-mcp-server` as the command instead."
_SETUP = section(README, "Setup")


def _para(start: str) -> str:
    return next(x for x in _SETUP.strip().split("\n\n") if x.startswith(start))


_TOKEN = re.search(
    r"(In the Cloudflare dashboard, go to .+?Create Token\*\*)\..+?Limit it(.+)", _para("**1.")
).groups()
STEPS = [
    ("Create an API token", [_TOKEN[0] + ".", "Limit it" + _TOKEN[1]]),
    (
        "Install it",
        [
            re.search(
                r"You need \*\*Python 3\.10\+\*\*.+?`ghcr\.io/ry-ops/cloudflare-mcp-server`\.", _SETUP
            ).group(0)
        ],
    ),
    (
        "Connect Claude Desktop",
        [
            _para("**4.").split("**4. Connect Claude Desktop.** ")[1],
            re.search(r"^```json\n.*?^```$", _SETUP, re.M | re.S).group(0),
        ],
    ),
    (
        "Or Claude Code",
        [next(b for b in re.findall(r"^```bash\n.*?^```$", _SETUP, re.M | re.S) if "claude mcp add" in b)],
    ),
]
_SEC = section(README, "Security")


def _bullet(start: str) -> str:
    return re.search(rf"^- (\*\*{re.escape(start)}.+)$", _SEC, re.M).group(1)


def _trouble(summary: str) -> str:
    m = re.search(rf"<summary>(?:<b>)?{re.escape(summary)}.*?</summary>\s*(.+?)\s*</details>", README, re.S)
    assert m, f"no troubleshooting entry {summary!r}"
    return m.group(1).strip()


FAQ = [
    ("Which token permissions should I give it?", _bullet("Scope the token")),
    ("Can I try it without risking changes?", _bullet("Start read-only")),
    ("Can it delete my DNS records?", _bullet("Leave deletes off")),
    ("Can I protect a production site?", _bullet("Protect what must not change")),
    ("Does a review change anything?", re.search(r"\*\*Nothing is changed\.\*\*.+", README).group(0)),
    (
        "Is my token sent when it reads the docs?",
        re.search(r"^Docs are fetched without your token.+?\)\.", README, re.M).group(0),
    ),
    ("Why do I get 401 or 403?", _trouble("401 or 403")),
    ("Why doesn't it show up in Claude?", _trouble('"cloudflare" doesn')),
]
ABOUT = (
    "Cloudflare looks after websites: their addresses, their speed and their protection. This tool lets an AI assistant "
    "like Claude check on and change your Cloudflare settings when you ask, within limits you set. I don't make "
    "Cloudflare or Claude; this connects the two."
)
LEGAL = (
    "Cloudflare is a trademark of Cloudflare, Inc. This project is independent and not affiliated with them."
)
DOC_LINKS = [
    ("Quick start", "QUICKSTART.md"),
    ("Examples", "EXAMPLES.md"),
    ("Contributing", "CONTRIBUTING.md"),
]
PROJECT_LINKS = [
    ("Changelog", "CHANGELOG.md"),
    ("Roadmap", "ROADMAP.md"),
    ("On PyPI", "https://pypi.org/project/cloudflare-mcp-server/"),
]
KEYWORDS = "Cloudflare, MCP, Model Context Protocol, Claude, AI assistant, DNS, Workers, R2, D1, Zero Trust"
OS, REQUIRES, LANGUAGE, BASED_ON = (
    "macOS, Linux, Windows",
    "Python 3.10+ with uv, or Docker; a Cloudflare API token",
    "Python",
    "",
)
LOST = "Error 404: <em>origin not found.</em>"

ALT = (
    f"You ask Claude to point staging at a new address. Five tools search {_OPS} API operations, find the DNS records "
    "endpoint and create the record. A request to delete the production zone stops, because deletes are off."
)
_AREAS = [
    "DNS",
    "Workers",
    "R2",
    "D1",
    "KV",
    "Pages",
    "Zero Trust",
    "Radar",
    "Queues",
    "Cache",
    "WAF",
    "Images",
]


def _grid(x, y, cols, w, h, gap):
    out = ""
    for i, name in enumerate(_AREAS):
        bx, by = x + i % cols * (w + gap), y + i // cols * (h + gap)
        out += r(bx, by, w, h, "slab", 8) + t(bx + w / 2, by + h / 2 + 5, name, "", 13, "middle")
    return out + g("s4", r(x, y, w, h, "good", 8), t(x + w / 2, y + h / 2 + 5, "DNS", "b", 13, "middle"))


def hero_wide():
    b = (
        t(36, 52, "YOU, TO CLAUDE", "mono dim", 12)
        + t(368, 52, "FIVE TOOLS", "mono dim", 12)
        + t(616, 52, "THE WHOLE API", "mono dim", 12)
    )
    b += g("s1", bubble(36, 80, 268, ["Point staging.example.com", "at 203.0.113.10."])) + g(
        "s6", bubble(36, 282, 268, ["Now delete the example.com", "zone."])
    )
    b += r(368, 72, 188, 336, "card", 16)
    for i, name in enumerate(
        ["cf_api_search", "cf_api_describe", "cf_api_request", "cf_graphql", "cf_graphql_schema"]
    ):
        b += r(382, 90 + i * 46, 160, 34, "slab", 8) + t(394, 112 + i * 46, name, "mono", 12.5)
    b += g("s2", r(382, 90, 160, 34, "inkf", 8), t(394, 112, "cf_api_search", "mono inv", 12.5)) + g(
        "s3", r(382, 182, 160, 34, "inkf", 8), t(394, 204, "cf_api_request", "mono inv", 12.5)
    )
    b += p("M306 112h60", "wire") + p("M558 199h40v-90h16", "wire") + _grid(616, 72, 4, 72, 48, 8)
    b += g(
        "s5",
        r(616, 262, 312, 70, "card", 12),
        tick(638, 288),
        t(654, 292, "A  staging  203.0.113.10", "mono", 13),
        t(654, 315, "created, proxied", "mono okf", 12),
    )
    b += g(
        "s7",
        p("M306 314h60", "awire"),
        r(382, 340, 160, 52, "bad", 8),
        t(394, 362, "deletes are off", "b", 13),
        t(394, 381, "nothing was sent", "mono acc", 11.5),
    )
    b += t(616, 372, "Your token and these switches set", "dim", 13) + t(
        616, 391, "the limit, not the conversation.", "dim", 13
    )
    return svg(960, 440, "wide", "A request goes through five tools to the Cloudflare API", ALT, b)


def hero_narrow():
    b = g("s1", bubble(16, 16, 308, ["Point staging.example.com", "at 203.0.113.10."])) + p(
        "M170 82v24", "wire"
    )
    b += (
        g("s2", tag(16, 122, "cf_api_search"))
        + g("s3", tag(158, 122, "cf_api_request"))
        + p("M170 138v24", "wire")
    )
    b += t(16, 180, f"{_OPS} OPERATIONS", "mono dim", 12) + _grid(16, 192, 3, 97, 34, 8.5)
    b += g(
        "s5",
        r(16, 372, 308, 62, "card", 12),
        tick(36, 396),
        t(52, 400, "A  staging  203.0.113.10", "mono", 13),
        t(52, 421, "created, proxied", "mono okf", 12),
    )
    b += g("s6", bubble(16, 450, 308, ["Now delete the example.com zone."], 14)) + g(
        "s7", r(16, 504, 308, 36, "bad", 8), t(30, 527, "deletes are off, nothing was sent", "b", 13.5)
    )
    return svg(340, 556, "narrow", "A request goes through five tools to the Cloudflare API", ALT, b)
