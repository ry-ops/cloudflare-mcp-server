<p align="center">
  <img src="https://raw.githubusercontent.com/ry-ops/cloudflare-mcp-server/main/docs/hero.svg" width="100%" alt="You ask to point staging at 203.0.113.10 and purge the cache; list_zones, create_dns_record and purge_cache run, a new proxied A record appears in the DNS table and a purge wave sweeps across.">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/tools-73-f6821f" alt="73 tools">
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/python-3.10+-3ec7ff" alt="Python 3.10+"></a>
  <a href="https://modelcontextprotocol.io/"><img src="https://img.shields.io/badge/MCP-stdio-b58cff" alt="MCP"></a>
  <img src="https://img.shields.io/badge/A2A-agent%20card-ffb02e" alt="A2A agent card">
  <a href="https://github.com/ry-ops/cloudflare-mcp-server/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-8b96ad" alt="MIT"></a>
</p>

<p align="center"><b>Run Cloudflare from a conversation.</b> An MCP server that lets Claude, or any MCP client, work with **the whole Cloudflare API** in plain English: more than 4,100 operations, from DNS and Workers to R2, D1, Vectorize, Zero Trust and Radar, plus GraphQL Analytics. See the <a href="https://github.com/ry-ops/cloudflare-mcp-server/blob/main/ROADMAP.md">roadmap</a> for where it is going: the whole API, the docs, and reviews of your account.</p>

<p align="center"><a href="https://ry-ops.github.io/cloudflare-mcp-server/"><b>See the website</b></a></p>

---

## ✨ Ask things like

> *"List my zones."*
> *"Point staging.example.com at 203.0.113.10, proxied, then purge the cache."*
> *"Which DNS records point at the old server?"*
> *"Purge just /assets/app.css."*
> *"How much traffic and how many threats did example.com see this week?"*
> *"Store `maintenance=true` in the `flags` KV namespace."*
> *"Which of my Workers had the most errors yesterday?"*
> *"List my D1 databases and R2 buckets."*
> *"Is min TLS 1.2 set on every zone?"*
> *"What token permission do I need to manage Access applications?"*

## 🌐 The whole API, in five tools

Writing a tool for each of the API's 4,100+ operations would fill any client's context. Five tools reach all of them instead:

| Tool | What it does |
|---|---|
| `cf_api_search` | Finds endpoints for any product from the Cloudflare OpenAPI spec bundled with the server. Each result has the method, path, summary, the token permissions that can call it, and any plan limits. |
| `cf_api_describe` | Shows one endpoint in full: its parameters, request body schema, result shape and permissions, plus a ready-to-run call. |
| `cf_api_request` | **Calls any endpoint directly.** `{account_id}` and `{zone_id}` fill in for you (a zone can be a domain name). Paths are checked against the spec. `dry_run` shows the request without sending it, and `all_pages` reads every page. A 403 lists the permissions the token needs. |
| `cf_graphql` | Queries GraphQL Analytics: HTTP traffic, firewall events, Workers invocations and CPU time, R2/D1/KV/Queues usage, and more. |
| `cf_graphql_schema` | Lists the GraphQL datasets, with each one's filters, sort orders and fields. |

The same safety switches apply. In read-only mode `cf_api_request` runs only GETs, and DELETE or `purge_everything` needs `CLOUDFLARE_ALLOW_DESTRUCTIVE`. A [weekly workflow](https://github.com/ry-ops/cloudflare-mcp-server/blob/main/.github/workflows/spec-update.yml) opens a pull request when Cloudflare's spec changes, after running the tests against it.

## 📚 Ask anything: the docs

| Tool | What it does |
|---|---|
| `cf_docs_search` | Searches all of developers.cloudflare.com (about 6,500 pages in 112 products), using the docs' own `llms.txt` indexes |
| `cf_docs_read` | Reads a docs page as Markdown, either the whole page or the part under one heading |
| `cf_limits` | Shows a product's current limits from its live docs page (Workers, KV, D1, R2, Vectorize, Queues, Durable Objects, Pages, Workers AI, Hyperdrive) |
| `cf_changelog` | Lists recent Cloudflare changes, for all products or one |

Docs are fetched without your token and cached for a day in `~/.cache/cloudflare-mcp-server` (change it with `CLOUDFLARE_CACHE_DIR`). The model uses the docs to explain how something works, and your account to show what is actually deployed.

## 🧰 Dedicated tools, and the permissions they need

These cover everyday jobs with friendlier inputs and outputs: they join several calls, page through results, and hide awkward request shapes. Anything they don't cover goes through `cf_api_request`. Each group is a **toolset**; `CLOUDFLARE_TOOLSETS` loads only the ones you name (the token and universal API tools are always on).

| Toolset | Tools | Token permission |
|---|---|---|
| `core` | `verify_token` (status, expiry, the accounts it reaches, and this server's safety settings) | none |
| `zones` | `list_zones`, `get_zone` | Zone · Zone · Read |
| `dns` | `list_dns_records`, `create_dns_record`, `update_dns_record`, `delete_dns_record`*, `batch_dns_records` (atomic; deletes need *), `export_dns_records` / `import_dns_records` (BIND), `find_dns_records` (across every zone), `get_dnssec` | Zone · DNS · Edit |
| `security` | `get_zone_settings`, `update_zone_setting` (SSL mode, min TLS, HSTS, ...), `list_certificate_packs`, `explain_rules` (every ruleset phase, readable), `list_turnstile_widgets` | Zone Settings, SSL and Certificates, Zone WAF / Account Turnstile · Read |
| `cache` | `purge_cache` (files, tags, hosts or prefixes; everything*) | Zone · Cache Purge · Purge |
| `analytics` | `get_zone_analytics` (requests, cache hit ratio, bandwidth, threats, page views, 4xx/5xx rates, status codes, top countries, by day) | Zone · Analytics · Read |
| `workers` | `list_workers`, `get_worker` (bindings, secret names, compatibility, observability, workers.dev, custom domains, deployments, routes), `list_worker_routes`, `query_worker_logs` (Workers Logs: events, errors, text search, counts) | Account · Workers Scripts · Read, Workers Observability · Read |
| `pages` | `list_pages_projects`, `list_pages_deployments` | Account · Cloudflare Pages · Read |
| `kv` | `list_kv_namespaces`, `list_kv_keys`, `read_kv_value`, `write_kv_value`, `delete_kv_value`* | Account · Workers KV Storage · Edit |
| `storage` | `list_r2_buckets`, `get_r2_bucket` (r2.dev access, custom domains, CORS, lifecycle), `list_d1_databases`, `d1_query` (read-only SQL only), `d1_execute` (DELETE/DROP need *), `list_queues`, `list_vectorize_indexes`, `vectorize_query` (by vector, or by text embedded with Workers AI), `list_hyperdrive_configs` | Account · Workers R2 Storage, D1, Queues, Vectorize, Hyperdrive · Read (Edit to write) |
| `ai` | `search_ai_models`, `run_ai_model`, `list_ai_gateways`, `list_ai_gateway_logs` | Account · Workers AI, AI Gateway · Read (Workers AI · Edit to run) |
| `zerotrust` | `list_access_apps` (with policies), `list_access_service_tokens`, `list_tunnels`, `list_gateway_rules` | Account · Access: Apps and Policies, Service Tokens, Cloudflare Tunnel, Zero Trust · Read |
| `email` | `get_email_routing` (status, rules, required DNS) | Zone · Email Routing Rules · Read |
| `network` | `list_load_balancers` (pools and origin health), `list_registrar_domains` (expiry, auto-renew, lock) | Load Balancing, Registrar: Domains · Read |
| `logs` | `get_audit_logs` (who changed what; views hidden by default) | Account · Access: Audit Logs · Read |
| `account` | `list_account_members` (2FA, roles), `list_api_tokens` (expiry, last use, IP limits; never values) | Account Settings · Read, API Tokens · Read |
| `radar` | `radar_domain` (popularity rank) | Account · Radar · Read |
| `review` | `review_zone`, `review_account`, `review_workers`, `review_storage`, `review_zero_trust`, `review_traffic`, `review_all` (see [Reviews](#-reviews)) | Read permissions for whatever they check; missing ones are reported as skipped |
| `project` | `project_inspect`, `dns_plan`, `project_plan` (see [Project help](#-project-help)) | Read permissions for what they compare |

The universal tools (`api`: `cf_api_search`, `cf_api_describe`, `cf_api_request`, `cf_graphql`, `cf_graphql_schema`) and the docs tools (`docs`) are listed above.

\* **Off until you turn them on.** Deletes and purge-everything can't be undone, so they need `CLOUDFLARE_ALLOW_DESTRUCTIVE=true`. Until then, the delete tools aren't offered to the model at all.

Of the 73 tools, 61 only read. Twelve can write: `cf_api_request`, the DNS create/update/batch/import tools, `update_zone_setting`, `purge_cache`, `write_kv_value`, `d1_execute`, `run_ai_model` and the two gated deletes. In read-only mode none of them are offered (`cf_api_request` stays, limited to GET). The universal tools need whatever permission the endpoint you call needs; `cf_api_search` tells you which. Every tool carries MCP annotations (`readOnlyHint`, `destructiveHint`), so your client can auto-approve reads and ask before writes.

**Good to know**

- `zone_id` takes a zone ID **or a domain name** (`example.com`).
- Account tools use `CLOUDFLARE_ACCOUNT_ID`, or the token's only account when it reaches just one.
- Lists return `{count, items, more_available}`. Pass `all_pages: true` to read every page, up to `CLOUDFLARE_MAX_ITEMS`.
- `update_dns_record` changes only the fields you pass. Everything else, including `proxied`, stays as it is.
- `get_worker` lists secret *names* and hides plain-text variable values unless you pass `include_values`. Hyperdrive passwords and token values are never returned.
- A tool that reads several things reports a part it couldn't read (for example a missing permission) as an `error` field instead of failing as a whole.
- Failed calls come back as MCP errors with Cloudflare's own error codes and a hint.

## 🔎 Reviews

Seven review tools read the account and return **findings**, sorted by severity, with a score out of 100. They only read, so they work with a read-only token.

```json
{ "id": "dns.dangling_cname", "severity": "high", "resource": "zone:example.com / CNAME old.example.com",
  "evidence": "CNAME → myapp.herokudns.com, which doesn't resolve (NXDOMAIN)",
  "why": "Subdomain takeover: whoever claims that name at the provider can serve content on your domain.",
  "fix": { "tool": "cf_api_request", "method": "DELETE", "path": "/zones/…/dns_records/…" },
  "docs": "https://developers.cloudflare.com/dns/manage-dns-records/" }
```

| Tool | Checks |
|---|---|
| `review_zone` | Dangling CNAMEs (subdomain takeover), origin IPs exposed by DNS-only records, SPF (missing, several, `+all`), DMARC (missing, `p=none`), CAA, DNS-only wildcards, DNSSEC off or pending, SSL mode Off/Flexible/Full, minimum TLS, Always Use HTTPS, HSTS, TLS 1.3, certificates failing or expiring, security level, Development Mode, Brotli/HTTP/3/Early Hints, paused zone, and 7 days of 5xx rate and cache ratio |
| `review_account` | Members without 2FA, more than 3 Super Administrators, stale invitations, API tokens with no expiry, unused for 90 days or writing from any IP, Registrar domains expiring without auto-renew or without transfer lock |
| `review_workers` | Old compatibility dates, observability off, routes pointing at deleted scripts, 7-day error rate and idle scripts (GraphQL), `workers.dev` left on for scripts that have a custom domain |
| `review_storage` | Public `r2.dev` buckets, empty D1 databases and KV namespaces, Queues without a consumer |
| `review_zero_trust` | Access apps with no policy or an Everyone allow/bypass, service tokens expired or expiring within 30 days, tunnels down, degraded or never connected |
| `review_traffic` | 5xx rate and cache hit ratio over 1 to 30 days, with totals, status codes and top countries |
| `review_all` | All of the above for the account and up to `max_zones` zones: a score per area and the top findings |

- **Nothing is changed.** `fix` is the call that would fix it; the model should ask you before running it.
- A check the token can't run is listed under `skipped` with the permission it needs, instead of failing the review.
- Silence findings with `CLOUDFLARE_REVIEW_IGNORE`: check IDs (`dns.caa_missing`), prefixes (`perf.*`), or an ID for one resource (`dns.dmarc_none@example.com`).
- The dangling-CNAME check asks Cloudflare's public resolver (1.1.1.1, over HTTPS) whether each CNAME target exists, and reports only names that don't (NXDOMAIN). Names inside your own zones aren't looked up.

## 🧭 Project help

| Tool | What it does |
|---|---|
| `project_inspect` | Reads a local Wrangler project (`wrangler.jsonc`, `.json` or `.toml`, optionally one `env`) and compares it with the deployed Worker: bindings pointing at KV, D1, R2, Queues, Vectorize, Hyperdrive or services that don't exist; bindings, routes and custom domains in only one place; `.dev.vars` names that aren't secrets in production; compatibility date and observability drift. |
| `dns_plan` | Diffs the records you want (relative names like `@` and `www` work) against a zone: what would be created, changed, and with `prune` deleted. Returns the `batch_dns_records` arguments that apply it in one atomic call. |
| `project_plan` | For a list of resources (KV, D1, R2, queue, Vectorize, custom domain, DNS record, zone): which already exist, the create calls for the rest, the token permissions they need, and the Wrangler config bindings to add. |

All three only read. `project_inspect` reads files only inside `CLOUDFLARE_PROJECT_ROOTS` (default: your home folder), only the Wrangler config and `.dev.vars`, and from `.dev.vars` only the key names; values never leave your machine.

**Prompts.** Clients that support MCP prompts get one-click workflows: *Audit my account*, *Harden this zone*, *Why is my site returning 5xx?*, *Set up a new domain*, *Move DNS to Cloudflare*, *Ship a Worker*, *Clean up unused resources* and *Explain my rules*. A prompt only appears when the tools it uses are loaded.

**Resources.** `cloudflare://accounts`, `cloudflare://zones`, `cloudflare://inventory` (every Worker, Pages project, KV namespace, D1 database, R2 bucket, queue, index, gateway, Access app, tunnel and widget by name) and `cloudflare://zone/{name}/summary` can be attached as context.

## 🚀 Setup

**1. Create an API token.** In the Cloudflare dashboard, go to **My Profile → API Tokens → Create Token**. Start from the **Edit zone DNS** template, or build a custom token from the table above. Limit it to the zones you want the server to touch.

**2. Find your Account ID** (optional: account tools use the token's only account when there is one, and also accept an account name). It's on any zone's **Overview** page, in the right-hand column.

**3. Install.** You need **Python 3.10+** and [`uv`](https://github.com/astral-sh/uv). The quickest way is from PyPI, with nothing to clone: use `uvx cloudflare-mcp-server` as the command in the client configs below (or `uvx --from cloudflare-mcp-server cloudflare-mcp-server-http` for HTTP). The container image is `ghcr.io/ry-ops/cloudflare-mcp-server`. To run from source instead:

```bash
git clone https://github.com/ry-ops/cloudflare-mcp-server
cd cloudflare-mcp-server
uv sync
```

**4. Connect Claude Desktop.** Add this to `claude_desktop_config.json`: `~/Library/Application Support/Claude/` on macOS, or `%APPDATA%\Claude\` on Windows.

```json
{
  "mcpServers": {
    "cloudflare": {
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/cloudflare-mcp-server", "run", "cloudflare-mcp-server"],
      "env": {
        "CLOUDFLARE_API_TOKEN": "your_api_token",
        "CLOUDFLARE_ACCOUNT_ID": "your_account_id"
      }
    }
  }
}
```

Quit and reopen Claude Desktop to load it.

**Claude Code:**

```bash
claude mcp add cloudflare -e CLOUDFLARE_API_TOKEN=your_api_token -- uv --directory /absolute/path/to/cloudflare-mcp-server run cloudflare-mcp-server
```

**Docker:** `docker build -t cloudflare-mcp-server .`, then use `docker run -i --rm -e CLOUDFLARE_API_TOKEN cloudflare-mcp-server` as the command.

### Settings

The server reads only environment variables.

| Variable | Default | What it does |
|---|---|---|
| `CLOUDFLARE_API_TOKEN` | (required) | The API token |
| `CLOUDFLARE_ACCOUNT_ID` | the token's only account | Default account for account-scoped tools |
| `CLOUDFLARE_READ_ONLY` | `false` | Offer only tools that read. Any value other than `false`, `0`, `no` or `off` turns it on, so a typo can't turn writes on. |
| `CLOUDFLARE_ALLOW_DESTRUCTIVE` | `false` | Allow deletes and purge-everything. Only `true`, `1`, `yes` or `on` turns it on. |
| `CLOUDFLARE_MAX_ITEMS` | `1000` | Most items a list returns with `all_pages: true` |
| `CLOUDFLARE_TOOLSETS` | `all` | Comma-separated toolsets to load, e.g. `dns,workers,storage`. Fewer tools means less context for the model. `core` and `api` are always on. |
| `CLOUDFLARE_REVIEW_IGNORE` | (none) | Comma-separated review checks to silence: `dns.caa_missing`, `perf.*`, `dns.dmarc_none@example.com` |
| `CLOUDFLARE_PROJECT_ROOTS` | your home folder | Folders `project_inspect` may read, separated by commas or colons |
| `CLOUDFLARE_MAX_OUTPUT_CHARS` | `80000` | Longest tool result. Longer results are cut, with a note. |
| `CLOUDFLARE_CACHE_DIR` | `~/.cache/cloudflare-mcp-server` | Where docs pages are cached (one day) |
| `CLOUDFLARE_SPEC_PATH` | bundled spec | Use another copy of the Cloudflare OpenAPI spec (`.json` or `.json.gz`) |
| `CLOUDFLARE_PROTECTED` | (none) | Comma-separated names and IDs that writes refuse to touch: zones (`example.com`), records (`api.example.com`), wildcards (`*.prod.example.com`), Worker scripts, buckets, namespace or database IDs |
| `CLOUDFLARE_AUDIT_LOG` | (off) | File that gets one JSON line per write request: time, tool, method, path, status. Never bodies or headers. |
| `CLOUDFLARE_RATE_LIMIT` | `1100` | Most API requests per 5 minutes, to stay under Cloudflare's 1,200. `0` turns the limiter off. |

There are more examples in [EXAMPLES.md](https://github.com/ry-ops/cloudflare-mcp-server/blob/main/EXAMPLES.md), and a short walkthrough in [QUICKSTART.md](https://github.com/ry-ops/cloudflare-mcp-server/blob/main/QUICKSTART.md).

### Over HTTP, with roles

`cloudflare-mcp-server-http` serves MCP over streamable HTTP at `/mcp`, for clients that can't start a local process or for a team sharing one server. Every request needs a bearer token from `MCP_AUTH_TOKENS`, and each token has a role:

| Role | Gets |
|---|---|
| `read` | Only tools that read, as with `CLOUDFLARE_READ_ONLY` (`cf_api_request` limited to GET) |
| `operator` | Reads and writes, never the destructive tools |
| `admin` | Whatever the server's own settings allow |

```bash
CLOUDFLARE_API_TOKEN=... \
  MCP_AUTH_TOKENS="$(openssl rand -hex 24):read,$(openssl rand -hex 24):operator" \
  uv run cloudflare-mcp-server-http   # http://127.0.0.1:8000/mcp
```

Tokens must be at least 16 characters. `MCP_HOST` (default `127.0.0.1`) and `MCP_PORT` (default `8000`) set the address; `/healthz` answers without a token. Put it behind TLS (for example a Cloudflare Tunnel with Access in front) before exposing it beyond your machine. In Docker: `--entrypoint /app/.venv/bin/cloudflare-mcp-server-http -e MCP_HOST=0.0.0.0 -p 8000:8000`.

## 🔒 Security

- **Scope the token** to specific zones and only the permissions you need. The **Edit zone DNS** template plus Zone Read is enough for most DNS work.
- **Start read-only** (`CLOUDFLARE_READ_ONLY=true`) with a read-only token, and turn writes on when you need them.
- **Leave deletes off** unless you need them. With `CLOUDFLARE_ALLOW_DESTRUCTIVE` unset, nothing can delete records or keys or empty the whole cache.
- **Keep your MCP client's tool approval on.** DNS changes and purges take effect immediately.
- **Protect what must not change** with `CLOUDFLARE_PROTECTED`, and keep a record of every write with `CLOUDFLARE_AUDIT_LOG`. Both apply to the dedicated tools and to `cf_api_request`.
- **Keep the token out of git.** Put it in your client's `env` block, or in a secrets manager.

## 🤝 Agent-to-agent (A2A)

[`agent-card.json`](https://github.com/ry-ops/cloudflare-mcp-server/blob/main/agent-card.json) describes the server to other agents. It has five skills (zone management, DNS management, KV storage, cache management and analytics), and the **minimum** and **recommended** token permissions for each.

## 🩺 Troubleshooting

<details>
<summary><b>401 or 403 from Cloudflare</b></summary>

The token is wrong or is missing a permission for that tool. Check it against the table above, and that its zone resources include the zone you asked about.
</details>

<details>
<summary><b>KV tools fail but DNS works</b></summary>

Give the token **Account · Workers KV Storage · Edit**. If the token reaches more than one account, set `CLOUDFLARE_ACCOUNT_ID` or pass `account_id`.
</details>

<details>
<summary><b>The model says it can't delete a record</b></summary>

Deletes are off by default. Set `CLOUDFLARE_ALLOW_DESTRUCTIVE=true` in the server's `env` and restart your client.
</details>

<details>
<summary><b>It worked in 1.0.0 and now crashes or fails to start</b></summary>

1.0.0 didn't pin the MCP SDK, and fresh installs crashed on mcp 2.x. Pull 1.1.0 and run `uv sync` again: the lock file now pins every dependency.
</details>

<details>
<summary><b>"cloudflare" doesn't show up in Claude</b></summary>

Use an absolute path in `--directory`, run `uv sync` once in the project, check the JSON is valid, and quit Claude Desktop completely before reopening it.
</details>

## 🛠️ Development

```bash
uv sync --extra dev
uv run pytest            # tests mock the Cloudflare API; no token needed
uv run ruff check . && uv run ruff format --check .
uv run cloudflare-mcp-server   # stdio server
```

The code is in [`src/cloudflare_mcp_server/`](https://github.com/ry-ops/cloudflare-mcp-server/tree/main/src/cloudflare_mcp_server/): `client.py` (HTTP, errors, paging), `config.py` (settings), `spec.py` (spec search and schemas), `server.py` (MCP handlers) and one module per group in `tools/`. Refresh the bundled spec with `uv run python scripts/build_spec.py`. See [CONTRIBUTING.md](https://github.com/ry-ops/cloudflare-mcp-server/blob/main/CONTRIBUTING.md) and [CHANGELOG.md](https://github.com/ry-ops/cloudflare-mcp-server/blob/main/CHANGELOG.md).

## License

MIT. See [LICENSE](https://github.com/ry-ops/cloudflare-mcp-server/blob/main/LICENSE).

<!-- org-footer -->
---

<p align="center"><sub>Part of <a href="https://github.com/ry-ops">ry-ops</a> · building the pipes between infrastructure, automation, and observability · built by <a href="https://github.com/ry-ops">ry-ops</a></sub></p>
