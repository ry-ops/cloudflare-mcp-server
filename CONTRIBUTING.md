# Contributing

Thanks for helping. The work list is [ROADMAP.md](ROADMAP.md): pick an item, open an issue or a draft PR, and say which item it is.

## Setup

You need Python 3.10+ and [uv](https://github.com/astral-sh/uv).

```bash
git clone https://github.com/ry-ops/cloudflare-mcp-server
cd cloudflare-mcp-server
uv sync --extra dev
```

## Checks

CI runs all of these on Python 3.10 and 3.13. Run them before you push:

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
```

The tests mock the Cloudflare API with [respx](https://lundberg.github.io/respx/) and drive the MCP protocol in-process with `mcp.Client`. They need no token and make no network calls.

## Layout

| Path | What it holds |
|---|---|
| `src/cloudflare_mcp_server/client.py` | HTTP client: the v4 envelope, `CloudflareAPIError`, retries, page and cursor pagination, GraphQL |
| `src/cloudflare_mcp_server/config.py` | Environment settings (the safety switches fail closed) |
| `src/cloudflare_mcp_server/registry.py` | `ToolSpec`: schema, annotations, safety flags, argument checks |
| `src/cloudflare_mcp_server/context.py` | What handlers get: the client, the config, zone-name and account lookups |
| `src/cloudflare_mcp_server/server.py` | MCP handlers (mcp 2.x `Server`), tool filtering, error results |
| `src/cloudflare_mcp_server/tools/` | One module per tool group, each exporting `SPECS` |
| `src/cloudflare_mcp_server/agent_card.py` | Builds `agent-card.json` from the registry |

## Adding a tool

1. Write an async handler `(ctx, args) -> result` in the right `tools/` module, and add a `ToolSpec` to its `SPECS`. Set `read_only=False` for anything that changes state, `destructive=True` when it can't be undone, and `gated=True` when it should need `CLOUDFLARE_ALLOW_DESTRUCTIVE`.
2. Use `ctx.zone_id(...)` and `ctx.account_id(...)` so names and defaults work, and `ctx.client.list_pages` / `list_cursor` for lists.
3. Add tests in `tests/` with the API mocked.
4. Regenerate the agent card: `uv run python -m cloudflare_mcp_server.agent_card` (a test fails if it's stale).
5. Update the README tool table and CHANGELOG.

## Pull requests

- One topic per PR, with a [Keep a Changelog](https://keepachangelog.com/) entry.
- Commits to `main` must be signed (repository ruleset).
- Never commit a real token; tests use dummy values.

## License

By contributing, you agree that your contributions are licensed under the MIT License.
