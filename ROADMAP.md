# Roadmap

This file is the work list for cloudflare-mcp-server. Take work from **Do first**, then from the phases in order. Move an item to **Done** when its PR merges.

**Goal:** Cloudflare at full speed from one MCP server. It should:

1. **Reach the whole API.** All of its operations (more than 4,100), through a small set of tools that search the spec and call any endpoint directly, plus GraphQL Analytics.
2. **Answer any Cloudflare question,** using the live docs and your account's own state.
3. **Do anything the API allows,** with guards that make writes deliberate and deletes rare.
4. **Review your account intelligently:** DNS, SSL/TLS, security, Workers, storage (KV, R2, D1, Vectorize, Queues), Zero Trust, analytics and tokens. Each finding has a severity, the evidence, and the API call that fixes it.
5. **Help with your projects:** read a local `wrangler` config and compare it with what is deployed.

## Review (2026-12-06)

The server has 13 hand-written tools in one file (`src/cloudflare_mcp_server/__init__.py`) covering zones, DNS, cache purge, KV and zone analytics. That is about 0.3% of the API. Its CI checks only that the package imports.

### Bugs

| # | Severity | Bug | Evidence |
|---|---|---|---|
| B1 | **Critical** | **The server crashes on startup with any fresh install.** `pyproject.toml` asks for `mcp>=1.1.2` with no upper bound and there is no `uv.lock`, so `uv sync` installs mcp 2.3.0. That version removed the `@server.list_tools()` decorator API, and constructing `CloudflareMCPServer` raises `AttributeError: 'Server' object has no attribute 'list_tools'`. The CI smoke test only imports the module, so it stays green. | Reproduced 2026-12-06 with `uv run --isolated --with .` |
| B2 | High | `get_zone_analytics` calls `GET /zones/{zone_id}/analytics/dashboard`, which the spec marks deprecated (the Zone Analytics API was sunset in favor of GraphQL). Expect errors or empty data. | `deprecated: true` in `cloudflare/api-schemas` openapi.json |
| B3 | High | Cloudflare's error details are lost. `raise_for_status()` runs before the JSON body is read, so a 400/403 becomes a bare "HTTP error occurred: Client error '403 Forbidden'…" with no Cloudflare error code or message (for example 10000 Authentication error, 9109 Invalid access token, 81057 record already exists). | `_make_request` |
| B4 | High | KV key names aren't URL-encoded in `read_kv_value`, `write_kv_value` and `delete_kv_value`. Keys that contain `/`, `?`, `#`, `%` or spaces hit the wrong path or fail. | f-string paths |
| B5 | Medium | Tool failures come back as normal text (`"Error: …"`) instead of an MCP error result (`isError: true`), so clients and agents can't tell that a call failed. | `call_tool` |
| B6 | Medium | `update_dns_record` uses `PUT` (full replace) and requires type, name and content. Fields left out (`proxied`, `ttl`, `comment`, `tags`, `settings`) are reset to their defaults, so changing only a TTL can silently turn a proxied record into DNS-only. Use `PATCH`. | `_update_dns_record` |
| B7 | Medium | No pagination. `list_zones` and `list_dns_records` return only page 1 (20 / 100 items) and drop `result_info`, so the model thinks it has seen everything. | `_make_request` returns only `result` |
| B8 | Low | `main()` calls `asyncio.run()` twice and the `httpx.AsyncClient` is created outside a running loop; cleanup runs on a new loop. Use one `async` lifespan. | `main` |
| B9 | Low | `write_kv_value` sends `metadata` as a query parameter. The API expects multipart `metadata` + `value` fields when metadata is set; as written, metadata is ignored or rejected. | `_write_kv_value` |
| B10 | Low | Numbers are typed `"number"` where the API needs integers (`page`, `per_page`, `ttl`, `priority`), so clients can send `1.0`. | input schemas |
| B11 | Low | There are no tool annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`), so clients can't auto-approve reads or warn on deletes. | `Tool(...)` |

### Other gaps

- **Tests:** no unit tests for any tool, no HTTP mocking, no MCP protocol test. CI never starts the server.
- **Lint:** Ruff is configured but not run in CI.
- **Docs drift:** `agent-card.json`, the README badge (13 tools), `docs/permissions.svg` and `EXAMPLES.md` are written by hand and will go stale.
- **Distribution:** the Dockerfile exists but no image is published, there is no `uvx` one-liner, and only stdio is supported.
- **Safety:** there is no read-only mode, no confirmation for destructive calls, no protected-resource list and no audit log.
- **Accounts:** `CLOUDFLARE_ACCOUNT_ID` is a single value. Tokens often reach several accounts.

## Cloudflare API coverage

Source: [`cloudflare/api-schemas`](https://github.com/cloudflare/api-schemas) `openapi.json` (OpenAPI 3.0.3, pulled 2026-12-06).

| | Count |
|---|---|
| Paths | 2,469 |
| Operations | 3,976 (GET 1,942 · POST 842 · DELETE 511 · PUT 394 · PATCH 287) |
| Deprecated operations | 333 |
| Product areas (path segments) | 191 |
| Account-scoped / zone-scoped / Radar / user | 2,739 / 695 / 279 / 57 |
| **Covered today** | **13 (0.3%)** |

Largest areas: cloudforce-one 301 · radar 279 · access 231 · workers 149 · magic 144 · dlp 108 · ai-gateway 80 · devices 76 · email-security 75 · gateway 57 · firewall 56 · stream 51 · ai-search 49 · load_balancers 48 · rulesets 48 · logpush 46 · r2 39 · images 39 · pages 27 · workflows 27 · vectorize 24 · queues 23 · d1 18.

Two spec extensions make the universal layer much better than a plain HTTP passthrough:

- **`x-api-token-group`** on each operation lists the API token permission groups that can call it. The server can say *before* a call which permission is missing, and explain a 403 afterwards.
- **`x-cfPlanAvailability`** says which plans an operation works on, so the server can explain "this needs Enterprise" instead of returning a bare error.

Writing 3,976 tools by hand is not realistic, and loading them all would fill any client's context. The plan below uses three layers: a **universal layer** (spec search + direct request + GraphQL) that covers everything, **curated tools** for the jobs people do most, and a **review engine** that turns API reads into findings.

## Do first (v1.1.0: make it work again) ✅ done

1. **B1:** move to the mcp 2.x `Server` handler API (`on_list_tools` / `on_call_tool`) and set `mcp>=2.3,<3`. Commit `uv.lock`. Add an in-process protocol test (`mcp.Client(server)`) that lists and calls tools, so CI catches this next time.
2. **B3 + B5:** one request helper that reads the JSON envelope on every status code, raises a typed `CloudflareAPIError(status, errors, messages)`, and returns `isError: true` with the Cloudflare error codes and messages.
3. **B4, B6, B9, B10, B11:** URL-encode KV keys, `PATCH` for DNS updates, multipart KV writes with metadata, integer schemas, annotations on every tool.
4. **B7:** pagination. Return `result_info`, add `all_pages: true` (capped, default cap 1,000 items) to list tools.
5. **B2:** rebuild `get_zone_analytics` on the GraphQL Analytics API (`httpRequests1dGroups` / `httpRequestsAdaptiveGroups`): requests, cached vs uncached, bandwidth, threats, page views, status codes and top countries.
6. **`verify_token`:** `GET /user/tokens/verify` plus `GET /accounts`, showing token status, expiry and the accounts it can reach. This is the first thing to call when anything returns 403.
7. **Safety switches,** fail closed: `CLOUDFLARE_READ_ONLY` (default `false` for compatibility; any value other than `false`/`0`/`no` means read-only, so a typo can't enable writes), and `CLOUDFLARE_ALLOW_DESTRUCTIVE` (default `false`: deletes and purge-everything refuse unless it is set).
8. **CI:** run Ruff, pytest with `respx` HTTP mocks, and a startup test on Python 3.10 and 3.13.

## Phase 1: universal API layer ✅ done in v1.2.0

This layer gives full coverage on day one. It adds five tools:

| Tool | What it does |
|---|---|
| `cf_api_search` | Keyword/BM25 search over operationId, summary, description, path and tags. Filter by product area, method and scope (account/zone/user). Returns the method, path, summary, required permission groups, plan availability and whether it is deprecated. |
| `cf_api_describe` | One operation in full: path and query parameters, the request body schema with `$ref`s resolved and trimmed to a token budget, the response shape, `x-api-token-group` permissions, plan availability, and a ready-to-send `cf_api_request` example. |
| `cf_api_request` | **The direct API tool.** Any `method` + `path` + `query` + `body`. `{account_id}` and `{zone_id}` fill in from defaults, and a zone *name* is resolved to its ID. The path is checked against the spec (unknown paths are refused unless `allow_unlisted: true`; deprecated paths warn). GETs can page automatically. Writes obey read-only mode, DELETE obeys `ALLOW_DESTRUCTIVE`, and `dry_run: true` shows the exact request without sending it. On a 403 it names the permission groups the operation needs. Handles JSON, text, multipart and binary bodies. |
| `cf_graphql` | Runs a query against the GraphQL Analytics API (`/client/v4/graphql`) with variables. Read-only by nature. |
| `cf_graphql_schema` | Explores the GraphQL schema: lists datasets (`httpRequestsAdaptiveGroups`, `workersInvocationsAdaptive`, `r2OperationsAdaptiveGroups`, `d1AnalyticsAdaptiveGroups`, `firewallEventsAdaptive` and others), their fields, filters and limits, from introspection cached per session. |

Spec handling:

- Ship a **compact index** built from openapi.json in the package (operation metadata + trimmed schemas, gzip), so search works offline and starts fast. A separate `cf_api_describe` loads full schemas on demand.
- A **scheduled GitHub Action** (weekly) rebuilds the index from `cloudflare/api-schemas` and, when it changed, opens an issue with a diff summary (new, removed and newly deprecated operations). Since 2026-12-06 (the "Allow GitHub Actions to create pull requests" repo setting is on) it opens a signed PR, `automation/cloudflare-spec`, with the diff summary and the result of running the tests against the new spec.
- `CLOUDFLARE_SPEC_PATH` overrides the bundled spec.
- A test checks that every curated tool maps to a real, non-deprecated operation in the index.

## Phase 2: knowledge (ask any Cloudflare question) ✅ done in v1.3.0

| Tool | What it does |
|---|---|
| `cf_docs_search` | Searches developers.cloudflare.com. It uses the root `llms.txt` (verified 2026-12-06: a product index linking each product's own `llms.txt`) to find pages, then fetches pages as Markdown (`…/index.md`, verified serving `text/markdown`). Results are cached on disk with a TTL. |
| `cf_docs_read` | Reads one docs page as Markdown, trimmed to a token budget, with its headings so the model can ask for a section. |
| `cf_limits` | A curated, sourced table of product limits (Workers CPU and memory, KV value size, D1 database size, R2 object size, Vectorize dimensions, Queues batch sizes and others), each with a docs link and the date it was checked. |
| `cf_changelog` | Recent entries from the Cloudflare changelog feed, filterable by product. |

The server's `instructions` tell the model the order: docs for *how*, `cf_api_search` for *which endpoint*, the account for *what is actually there*.

## Phase 3: curated tools by product ✅ done in v1.4.0

Curated tools exist for jobs where a single raw call isn't enough: they join several calls, page through results, or hide awkward request shapes. Everything else goes through `cf_api_request`. Tools are grouped into **toolsets** that `CLOUDFLARE_TOOLSETS` turns on, to keep context small. The default is `core,dns,workers,review`.

| Toolset | Tools (draft) |
|---|---|
| `core` | `verify_token`, `list_accounts`, `list_zones`, `get_zone`, `resolve` (zone or account name → ID), and the five universal tools. Always on. |
| `dns` | List/create/patch/delete records, **batch** changes (`/dns_records/batch`), BIND import/export, DNSSEC status/enable, `find_records` across all zones (for example "everything pointing at 203.0.113.10") |
| `ssl` | SSL/TLS mode, min TLS, TLS 1.3, Always Use HTTPS, HSTS, edge and origin certificates, certificate packs, custom hostnames (SSL for SaaS) |
| `rules` | Rulesets by phase: WAF custom and managed rules, rate limiting, redirect/bulk redirect, transform, origin, config and cache rules. Includes `explain_rules` (a readable summary of every phase for a zone). |
| `cache` | Purge (files/tags/hosts/prefixes/everything), cache rules, tiered cache, cache reserve, Argo |
| `workers` | Scripts, versions and deployments (with gradual rollouts), routes, custom domains, secrets (names only), cron triggers, bindings, `workers.dev` subdomain, observability query (Workers Logs telemetry), Workers for Platforms namespaces |
| `pages` | Projects, deployments, build logs, domains, rollback |
| `storage` | KV (namespaces, keys, values, bulk), R2 (buckets, CORS, lifecycle, custom domains, event notifications, Super Slurper/Sippy), D1 (databases, `d1_query` with read-only by default, export, time travel), Queues (queues, consumers, purge), Durable Objects namespaces, Hyperdrive configs |
| `ai` | Workers AI (model search, run), AI Gateway (gateways, logs, analytics), Vectorize (indexes, info, metadata indexes, `vectorize_query` by vector or by text through an embedding model), AI Search (AutoRAG) |
| `zerotrust` | Access apps, policies, groups and service tokens; Tunnels (status, config, connections); Gateway rules and lists; devices and posture |
| `email` | Email Routing (rules, addresses, catch-all, DNS check), DMARC reports |
| `security` | Security Center insights, Bot Management, Turnstile widgets, Page Shield, API Shield, IP access rules |
| `network` | Load balancers, pools and monitors (with health), Spectrum, Waiting Rooms, Registrar (domains, expiry, auto-renew) |
| `logs` | Logpush jobs, Instant Logs, audit logs (`/accounts/{id}/logs/audit`) |
| `radar` | Radar (internet trends, domain rank, ASN and IP lookups, outages). Needs no account data. |
| `account` | Members and roles, API token inventory (expiry, last used, IP restrictions), subscriptions and usage |

## Phase 4: review engine ✅ done in v1.5.0

This is the part no plain API wrapper has. Review tools read the account (reads only, and they work with a read-only token) and return **findings**:

```json
{ "id": "dns.dangling_cname", "severity": "high", "resource": "zone:example.com / record:old.example.com",
  "evidence": "CNAME → myapp.herokudns.com, which no longer resolves",
  "why": "Subdomain takeover: anyone who claims that name serves content on your domain.",
  "fix": { "tool": "cf_api_request", "method": "DELETE", "path": "/zones/{zone_id}/dns_records/{id}" },
  "docs": "https://developers.cloudflare.com/…" }
```

Each finding has a severity (critical/high/medium/low/info), the evidence, why it matters, the call that fixes it (never run automatically), and a docs link. Every check is a small, tested function with a stable `id`, so findings can be silenced with `CLOUDFLARE_REVIEW_IGNORE` and compared between runs.

| Tool | Checks (first set) |
|---|---|
| `review_zone` | **DNS:** dangling CNAMEs (`*.workers.dev`, `*.pages.dev`, Heroku, S3, Azure, GitHub Pages targets that no longer resolve: takeover risk), DNS-only A/AAAA records that expose a proxied origin's IP, missing or weak SPF / DMARC (`p=none`) / CAA, DNSSEC off, wildcards, duplicate and orphaned records. **TLS:** SSL mode Off or Flexible, min TLS below 1.2, Always Use HTTPS off, HSTS off, expiring certificates. **Security:** security level, Bot Fight Mode, WAF managed rules off, no rate limiting on login paths. **Performance:** Brotli, HTTP/3, Early Hints, tiered cache, cache hit ratio from analytics. |
| `review_account` | Members without 2FA, number of Super Administrators, API tokens that never expire, haven't been used in 90 days, have no IP restriction, or have more permissions than they use; Global API Key use; audit log for recent risky changes |
| `review_workers` | Old compatibility dates, observability off, routes pointing at deleted scripts, scripts with no traffic in 30 days, error rate and CPU time from GraphQL, secrets with the same name as plain vars, `workers.dev` left on for production scripts |
| `review_storage` | Empty or idle KV namespaces, D1 databases and R2 buckets (from GraphQL usage); public R2 buckets (`r2.dev` access on); R2 buckets without lifecycle rules; Vectorize indexes with no metadata indexes for filters they use; Queues with growing backlogs or dead-letter queues receiving messages |
| `review_zero_trust` | Access apps with no policy or an "Everyone" allow, service tokens near expiry, tunnels that are down or have no active connections, hostnames routed through a tunnel but not covered by Access |
| `review_traffic` | 5xx spikes, top error paths, cache hit ratio, threat trends and top blocked rules over a time window (GraphQL) |
| `review_all` | Runs everything with a concurrency limit and a token budget, and returns a scorecard plus the top 10 findings |

## Phase 5: project help ✅ done in v1.6.0

| Tool | What it does |
|---|---|
| `project_inspect` | Reads a local `wrangler.toml` / `wrangler.json(c)` (paths limited to MCP roots or `CLOUDFLARE_PROJECT_ROOTS`) and compares it with the deployed Worker: bindings that point at KV/D1/R2/Vectorize/Queues that don't exist, missing secrets (by name), compatibility date drift, routes and custom domains, and observability settings. |
| `project_plan` | Given a goal ("a Worker with D1 and a queue behind a custom domain"), lists the resources to create, the token permissions needed, and the exact `cf_api_request` calls, as a dry run. |
| `dns_plan` | Diffs a desired record set (BIND or JSON) against a zone, as a plan you apply with one batch call. |

**MCP prompts** (one-click workflows): *Audit my account*, *Harden this zone*, *Why is my site returning 5xx?*, *Set up a new domain*, *Move DNS to Cloudflare*, *Ship a Worker with D1 + KV*, *Clean up unused resources*, *Explain my rules*.

**MCP resources:** `cloudflare://accounts`, `cloudflare://zones`, `cloudflare://zone/{name}/summary`, `cloudflare://inventory` (everything in the account, one line each), `cloudflare://api/{operationId}`.

## Phase 6: safety, operations and distribution ✅ done in v1.7.0

- **Roles over HTTP:** a streamable-HTTP entry point (`cloudflare-mcp-server-http`) with bearer auth and `MCP_AUTH_TOKENS` mapped to read/operator/admin roles.
- **Protected resources:** `CLOUDFLARE_PROTECTED` (zones, record names, scripts, buckets) that writes refuse to touch.
- **Audit log:** `CLOUDFLARE_AUDIT_LOG` writes one JSON line for each write (time, tool, method, path, status, no secrets).
- **Secret handling:** never return secret values, token values or KV values over a size cap without being asked; redact `Authorization` from every error.
- **Rate limits:** respect the 1,200 requests per 5 minutes limit with a client-side token bucket and `Retry-After` backoff on 429.
- **Multiple accounts:** `account` (name or ID) on account-scoped tools, defaulting to the only account the token can reach.
- **Packaging:** `uvx cloudflare-mcp-server` (PyPI), multi-arch image on ghcr with an SBOM, Claude Code `.mcp.json` snippet, `agent-card.json` generated from the tool registry (a test fails when they drift).
- **Docs:** README tool tables and permission tables generated from the registry and the spec's permission groups. (`docs/permissions.svg` was removed in v1.1.0 because it was stale; a generated version replaces it here.)

## Live testing

Run against a real account before each phase ships, with a read-only token first (Account: read on all; Zone: read on all), then a scoped write token on a test zone only.

1. **Reads:** `verify_token`, zones, DNS, `cf_api_search` → `cf_api_describe` → `cf_api_request` on 10 different product areas, `cf_graphql`.
2. **Reviews:** `review_all` on the real account; check every finding by hand before trusting the rule.
3. **Writes, on a test zone only:** DNS create/patch/delete, batch, KV, one purge by URL; all undone afterwards.
4. **Guards:** read-only blocks every write, DELETE refuses without `ALLOW_DESTRUCTIVE`, protected resources refuse, dry-run sends nothing.

## Live account follow-ups (2026-12-06)

From the first live `review_all`. Done the same day:
- HTTPS, minimum TLS 1.2, Full (strict) and HSTS on the two zones that lacked them.
- 522s on a `www` host and on unused subdomains (redirect rules); Early Hints off on the two Pages-backed zones.
- DNSSEC turned on for the three zones without it (see **Waiting** below).
- A zone that sends no mail: SPF `v=spf1 -all`, DMARC `p=reject`.
- Workers Logs on fabric-social-api (fabric-forge/social#165) and prospect-slack-worker, whose compatibility date also moved to 2026-11-01 (fabric-forge/fabric-prospect#136).
- Review: Early Hints 5xx (v1.7.3) and Pages/Workers cache ratios (v1.8.0) are info, not problems.

**Waiting:**

- **DNSSEC re-check.** Turned on at 22:42Z on 2026-12-06; still pending at 01:04Z on 2026-12-07, with no DS record in public DNS. Cloudflare Registrar should publish the DS record on its own.
  - Check: GET `/zones/{id}/dnssec` for each zone, and a DS lookup (`curl -H 'accept: application/dns-json' 'https://cloudflare-dns.com/dns-query?name=<zone>&type=DS'`).
  - Active with a DS record: move it to the Done list above.
  - Still pending after about 24 hours (22:42Z on 2026-12-07): check the domain's DNSSEC page in Cloudflare Registrar, and turn DNSSEC off and on again if the DS record never went to the registry.

**Blocked: needs a token the owner creates** (the Cloudflare connector session can't read or create API tokens, and dashboard automation isn't used for this):

1. **API tokens review.** Neither the "Read all resources" token nor the connector session can read tokens, so `review_account` skips its token checks (expired, no expiry, unused, too broad).
   - Token: User → API Tokens: Read; Account → Account API Tokens: Read. Expiry 1 day.
   - Run `review_account` and `list_api_tokens`; check each finding by hand.
   - Then delete the token.
2. **Writes and guards** (Live testing steps 3 and 4, never run against a live account).
   - Token: Zone → DNS: Edit and Zone → Cache Purge: Purge on one zone; Account → Workers KV Storage: Edit. Expiry 1 day.
   - Work only on throwaway names (`mcp-live-test-*.` records, a `mcp-live-test` KV namespace).
   - Writes: `create_dns_record`, `update_dns_record`, `delete_dns_record`, `batch_dns_records`, `write_kv_value`, `read_kv_value`, `delete_kv_value`, and `purge_cache` for one URL.
   - Guards: with `CLOUDFLARE_READ_ONLY=true` every write refuses; without `CLOUDFLARE_ALLOW_DESTRUCTIVE` deletes refuse; a name in `CLOUDFLARE_PROTECTED` refuses; `cf_api_request` with `dry_run` sends nothing; every write lands in `CLOUDFLARE_AUDIT_LOG`.
   - Undo everything, confirm nothing `mcp-live-test` is left, then delete the token.

**Open, needs a decision:**
- **SSL Full → strict on the GitHub Pages zone:** its origin serves a `*.github.io` certificate, and GitHub won't issue one for the custom domain while the records are proxied. Getting one means unproxying for a short window (during which the `/api/*` Worker routes don't run), or moving the site to Pages.
- **Workers Logs on the site Worker with reader searches:** left off on purpose. Invocation logs would keep request URLs, which include reader searches, and the privacy page says questions aren't stored.
- **workers.dev on prospect-slack-worker and floral-glade-b3df:** turning it off breaks anything that calls those URLs (the Slack app's request URL, for one); check first.
- **Old compatibility dates:** fabric-social-api (2025-06-01) and unifi-cloudflare-ddns.

## Differences from Cloudflare's own MCP servers

Cloudflare publishes remote MCP servers (API code mode, docs, bindings, builds, observability and others). This project is meant to be one local, self-hosted server that:

- runs with your own scoped token, offline spec and no remote dependency;
- puts guards in front of writes (read-only, destructive opt-in, protected resources, dry run, audit log);
- explains permission and plan errors from the spec;
- **reviews** an account and suggests fixes, rather than only executing calls;
- works with any MCP client over stdio or HTTP.

## Done

- **v1.1.0** (2026-12-06): every **Do first** item. Fixed B1 to B11. Added `verify_token`, the safety switches (`CLOUDFLARE_READ_ONLY` fails closed, `CLOUDFLARE_ALLOW_DESTRUCTIVE` off by default), pagination, and GraphQL analytics (checked live on a Free-plan zone). Tests went from 2 import checks to 82, and CI now runs Ruff, the tests on Python 3.10 and 3.13, a build and a stdio startup check. `agent-card.json` is now generated from the registry. Two Phase 3/6 items came early: zone names resolve to IDs, and account tools default to the token's only account.
- **v1.2.0** (2026-12-06): Phase 1. The spec is bundled (gzip, 1.4 MB, loads in about 0.6 s on first use). Added `cf_api_search` (BM25 with path-phrase and generality nudges), `cf_api_describe`, `cf_api_request` (fill, spec check, read-only/destructive guards, dry run, all_pages, 403 → permissions), `cf_graphql` and `cf_graphql_schema` (introspection format checked live), the output cap, `scripts/build_spec.py` and the weekly spec-check issue workflow (now `spec-update.yml`, which opens a PR). The plan said "compact index + full schemas on demand"; shipping the minified spec and indexing at load turned out simpler and faithful to the source. 116 tests.
- **v1.3.0** (2026-12-06): Phase 2. `cf_docs_search` indexes every product's `llms.txt` (112 products, about 6,500 pages; 0.8 s cold, about 80 ms warm), `cf_docs_read` reads a page or one section, `cf_limits` reads the live limits page (no hand-written numbers, unlike the curated table the plan described), and `cf_changelog` reads the RSS feeds. Docs requests use a separate client that never carries the token. ToolSpec `endpoints` and a spec test cover every dedicated tool.
- **v1.4.0** (2026-12-06): - **v1.4.0**: Phase 3. 40 curated tools in 16 toolsets (dns, security, workers, pages, storage, ai, zerotrust, email, network, logs, account, radar, ...), loaded with `CLOUDFLARE_TOOLSETS` (default all). Not yet: Spectrum, Waiting Rooms, Logpush, Page Shield, API Shield, Workers for Platforms; use `cf_api_request` for those.
- **v1.5.0** (2026-12-06): - **v1.5.0**: Phase 4. Seven review tools with about 50 checks, findings with evidence/why/fix/docs, scores, skipped checks with the permission needed, and `CLOUDFLARE_REVIEW_IGNORE`. Not yet: WAF managed rules and rate-limit coverage, Bot Fight Mode, R2 lifecycle, queue backlogs, tunnel hostnames without Access, token permissions vs. use.
- **v1.6.0** (2026-12-06): - **v1.6.0**: Phase 5. `project_inspect`, `dns_plan` (JSON records; BIND input goes through `import_dns_records`), `project_plan` (structured resource list rather than free text), 8 MCP prompts and 4 resources. `cloudflare://api/{operationId}` left out: `cf_api_describe` covers it.
- **v1.7.0** (2026-12-06): - **v1.7.0**: Phase 6. HTTP entry point with read/operator/admin bearer roles, `CLOUDFLARE_PROTECTED`, `CLOUDFLARE_AUDIT_LOG`, client-side rate limiting, account names, manual ghcr image workflow, README drift test. Not yet: PyPI publishing (needs the owner's go-ahead), fully generated README tables.
