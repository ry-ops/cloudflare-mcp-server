<p align="center">
  <img src="docs/hero.svg" width="100%" alt="You ask to point staging at 203.0.113.10 and purge the cache; list_zones, create_dns_record and purge_cache run, a new proxied A record appears in the DNS table and a purge wave sweeps across.">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/tools-14-f6821f" alt="14 tools">
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/python-3.10+-3ec7ff" alt="Python 3.10+"></a>
  <a href="https://modelcontextprotocol.io/"><img src="https://img.shields.io/badge/MCP-stdio-b58cff" alt="MCP"></a>
  <img src="https://img.shields.io/badge/A2A-agent%20card-ffb02e" alt="A2A agent card">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-8b96ad" alt="MIT"></a>
</p>

<p align="center"><b>Run Cloudflare from a conversation.</b> An MCP server that lets Claude, or any MCP client, manage your zones, DNS records, cache, Workers KV and traffic analytics through the Cloudflare API, in plain English. See the <a href="ROADMAP.md">roadmap</a> for where it is going: the whole API, the docs, and reviews of your account.</p>

---

## ✨ Ask things like

> *"List my zones."*
> *"Point staging.example.com at 203.0.113.10, proxied, then purge the cache."*
> *"Which DNS records point at the old server?"*
> *"Purge just /assets/app.css."*
> *"How much traffic and how many threats did example.com see this week?"*
> *"Store `maintenance=true` in the `flags` KV namespace."*

## 🧰 14 tools, and the permissions they need

| Group | Tools | Token permission |
|---|---|---|
| **Token** | `verify_token` (status, expiry, the accounts it reaches, and this server's safety settings) | none |
| **Zones** | `list_zones`, `get_zone` | Zone · Zone · Read |
| **DNS** | `list_dns_records` (filter by type, name, content, part of a name or content, proxied, or free text), `create_dns_record`, `update_dns_record`, `delete_dns_record`* | Zone · DNS · Edit |
| **Workers KV** | `list_kv_namespaces`, `list_kv_keys`, `read_kv_value`, `write_kv_value`, `delete_kv_value`* | Account · Workers KV Storage · Edit |
| **Cache** | `purge_cache` (files, tags, hosts or prefixes; everything*) | Zone · Cache Purge · Purge |
| **Analytics** | `get_zone_analytics` (requests, cache hit ratio, bandwidth, threats, page views, 4xx/5xx rates, status codes, top countries, by day) | Zone · Analytics · Read |

\* **Off until you turn them on.** Deletes and purge-everything can't be undone, so they need `CLOUDFLARE_ALLOW_DESTRUCTIVE=true`. Until then, the delete tools aren't offered to the model at all.

Nine tools only read. Five change things: creating and updating DNS records, writing KV values, and purging the cache, plus the two deletes when you allow them. Every tool carries MCP annotations (`readOnlyHint`, `destructiveHint`), so your client can auto-approve reads and ask before writes.

**Good to know**

- `zone_id` takes a zone ID **or a domain name** (`example.com`).
- Account tools use `CLOUDFLARE_ACCOUNT_ID`, or the token's only account when it reaches just one.
- Lists return `{count, items, more_available}`. Pass `all_pages: true` to read every page, up to `CLOUDFLARE_MAX_ITEMS`.
- `update_dns_record` changes only the fields you pass. Everything else, including `proxied`, stays as it is.
- Failed calls come back as MCP errors with Cloudflare's own error codes and a hint.

## 🚀 Setup

**1. Create an API token.** In the Cloudflare dashboard, go to **My Profile → API Tokens → Create Token**. Start from the **Edit zone DNS** template, or build a custom token from the table above. Limit it to the zones you want the server to touch.

**2. Find your Account ID** (Workers KV only). It's on any zone's **Overview** page, in the right-hand column.

**3. Install.** You need **Python 3.10+** and [`uv`](https://github.com/astral-sh/uv).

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
| `CLOUDFLARE_ACCOUNT_ID` | the token's only account | Account for the KV tools |
| `CLOUDFLARE_READ_ONLY` | `false` | Offer only tools that read. Any value other than `false`, `0`, `no` or `off` turns it on, so a typo can't turn writes on. |
| `CLOUDFLARE_ALLOW_DESTRUCTIVE` | `false` | Allow deletes and purge-everything. Only `true`, `1`, `yes` or `on` turns it on. |
| `CLOUDFLARE_MAX_ITEMS` | `1000` | Most items a list returns with `all_pages: true` | There are more examples in [EXAMPLES.md](EXAMPLES.md), and a short walkthrough in [QUICKSTART.md](QUICKSTART.md).

## 🔒 Security

- **Scope the token** to specific zones and only the permissions you need. The **Edit zone DNS** template plus Zone Read is enough for most DNS work.
- **Start read-only** (`CLOUDFLARE_READ_ONLY=true`) with a read-only token, and turn writes on when you need them.
- **Leave deletes off** unless you need them. With `CLOUDFLARE_ALLOW_DESTRUCTIVE` unset, nothing can delete records or keys or empty the whole cache.
- **Keep your MCP client's tool approval on.** DNS changes and purges take effect immediately.
- **Keep the token out of git.** Put it in your client's `env` block, or in a secrets manager.

## 🤝 Agent-to-agent (A2A)

[`agent-card.json`](agent-card.json) describes the server to other agents. It has five skills (zone management, DNS management, KV storage, cache management and analytics), and the **minimum** and **recommended** token permissions for each.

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

The code is in [`src/cloudflare_mcp_server/`](src/cloudflare_mcp_server/): `client.py` (HTTP, errors, paging), `config.py` (settings), `server.py` (MCP handlers) and one module per group in `tools/`. See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

## License

MIT. See [LICENSE](LICENSE).

<!-- org-footer -->
---

<p align="center"><sub>Part of <a href="https://github.com/ry-ops">ry-ops</a> · building the pipes between infrastructure, automation, and observability · built by <a href="https://github.com/ry-ops">ry-ops</a></sub></p>
