# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed
- Refreshed the bundled Cloudflare OpenAPI spec (4,159 operations). `/analytics/sql` and `/analytics/sql/introspection` are now marked deprecated.
- The README, roadmap and `cf_api_search` description no longer give an exact operation count, which went stale with each spec refresh.

### Fixed
- **`review_storage` no longer calls D1 databases with data empty.** Cloudflare's database list can report 0 tables for a database that has some, so the review suggested deleting databases in use. It now confirms with each database's own record before reporting `storage.d1_empty`.

## [1.8.0] - 2026-12-06

### Added
- **Cache ratio on Pages and Workers zones is info, not a problem.** When every proxied web record points at Pages (`*.pages.dev`) or Workers (`*.workers.dev`, `100::`, `192.0.2.1`), `review_traffic` and `review_zone` report `traffic.low_cache_ratio_platform` (info): those platforms answer from their own storage, which zone analytics doesn't count as cache hits. CNAMEs to names inside the zone (a wildcard to the apex) don't count either way.

### Docs
- ROADMAP "Live account follow-ups": what was fixed on the live account, what still isn't checked (API tokens; write and guard tests) and what needs a decision.

## [1.7.3] - 2026-12-06

### Changed
- **The traffic review tells Early Hints noise apart from real errors.** With Early Hints on, Cloudflare's edge fetches pages itself (user agent `nginx-ssl early hints`) to learn their Link headers, and those fetches can time out (504) against Pages. When at least 80% of the last day's 5xx are those fetches, `review_traffic` and `review_zone` report an info finding, `traffic.5xx_early_hints`, with a fix that turns Early Hints off, instead of a medium "visitors are getting errors". Found on a live account where 3,331 of 3,369 5xx in a day were Early Hints fetches.

### Docs
- ROADMAP: "Live account follow-ups" lists what the first live run didn't check (API tokens, the write and guard tests) and the open findings left for later.

## [1.7.2] - 2026-12-06

### Fixed
Found by the first live run against a real account:
- **Dangling-CNAME check reported DKIM keys as takeover risks.** It used the local resolver's address lookup, so a name that exists but has only TXT records (Proton's DKIM targets, for example) looked gone. It now asks Cloudflare's public resolver over DNS-over-HTTPS and reports only NXDOMAIN. Names inside your own zones are still not looked up.
- **`backup_issued` certificate packs were reported as problems.** Only expired, timed-out, pending-validation and pending-expiration packs are reported now.
- `query_worker_logs` with `group_by` returns compact `{group, count}` rows, largest first.
- `radar_domain` returns `{domain, rank, bucket, categories, top_locations, as_of}` instead of the raw `details_0` wrapper.

## [1.7.1] - 2026-12-06

### Added
- **PyPI publishing** (`publish.yml`): each published release is tested, built and uploaded to PyPI with trusted publishing (OIDC, no stored token). Install with `uvx cloudflare-mcp-server`.
- The **container image** now builds and pushes to `ghcr.io/ry-ops/cloudflare-mcp-server` on every published release.
- PyPI metadata: classifiers, keywords and project links.

### Fixed
- README images and links are absolute, so they work on PyPI.

## [1.7.0] - 2026-12-06

### Added
- **HTTP with roles**: `cloudflare-mcp-server-http` serves MCP over streamable HTTP at `/mcp`. `MCP_AUTH_TOKENS` maps bearer tokens (16+ characters, compared in constant time) to `read`, `operator` or `admin`; each role gets its own server, so a client only sees the tools its role allows. `/healthz` for probes; `MCP_HOST`/`MCP_PORT`.
- **Protected names**: `CLOUDFLARE_PROTECTED` lists zones, record names (wildcards allowed), scripts, buckets and IDs that writes refuse to touch. Checked on every write request, including `cf_api_request` and DNS batches (record IDs are looked up to their names).
- **Audit log**: `CLOUDFLARE_AUDIT_LOG` appends one JSON line per write request (time, tool, method, path, status, or refused), mode 600, never bodies or headers.
- **Rate limiting**: requests are kept under 1,100 per 5 minutes (`CLOUDFLARE_RATE_LIMIT`; Cloudflare allows 1,200), on top of the existing Retry-After backoff.
- **Account names**: `account_id` arguments also take an account name.
- **Container image workflow** (`image.yml`): multi-arch build to ghcr.io with SBOM and provenance, run by hand for a release tag. CI now builds the image and checks the HTTP entry point.
- A test keeps the README's tool list and counts in step with the registry.
- `starlette` and `uvicorn` are now explicit dependencies (the MCP SDK already installed them).

## [1.6.0] - 2026-12-06

### Added
- **Project help** (`project` toolset): `project_inspect` compares a local Wrangler project (jsonc/json/toml, environments) with the deployed Worker: missing binding targets, bindings/routes/custom domains in only one place, `.dev.vars` names not set as secrets, compatibility date and observability drift. Reads only inside `CLOUDFLARE_PROJECT_ROOTS` (default: home folder) and never returns secret or var values.
- `dns_plan`: diff desired records against a zone into create/change/delete, with the `batch_dns_records` arguments to apply it. The apex NS records are never pruned.
- `project_plan`: which resources exist, the create calls for the rest, the permissions they need (from the spec), and the Wrangler bindings to add.
- **MCP prompts**: audit_account, harden_zone, investigate_5xx, setup_domain, move_dns, ship_worker, clean_up, explain_rules. Each appears only when its tools are loaded.
- **MCP resources**: `cloudflare://accounts`, `cloudflare://zones`, `cloudflare://inventory`, and the template `cloudflare://zone/{name}/summary`.
- `tomli` on Python 3.10 for reading `wrangler.toml`.

## [1.5.0] - 2026-12-06

### Added
- **Review engine** (`review` toolset): `review_zone`, `review_account`, `review_workers`, `review_storage`, `review_zero_trust`, `review_traffic` and `review_all`. They only read, and return findings with a stable id, severity, resource, evidence, why it matters, a suggested `cf_api_request` fix (never run) and a docs link, plus a score out of 100.
- Zone checks: dangling CNAMEs (subdomain takeover, looked up with the local resolver), origin IPs exposed by DNS-only records, SPF/DMARC/CAA, DNS-only wildcards, DNSSEC, SSL mode, minimum TLS, Always Use HTTPS, HSTS, TLS 1.3, certificates, security level, Development Mode, performance settings, paused zones, 5xx rate and cache ratio.
- Account checks: members without 2FA, Super Administrator count, stale invitations, API token expiry/use/IP restriction, Registrar expiry and transfer lock.
- Workers checks: old compatibility dates, observability off, routes to deleted scripts, error rate and idle scripts from GraphQL, `workers.dev` left on beside a custom domain.
- Storage and Zero Trust checks: public `r2.dev` buckets, empty D1/KV, queues without consumers, Access apps with no policy or an Everyone allow/bypass, service tokens near expiry, tunnels down.
- Checks the token can't run are reported under `skipped` with the permission they need.
- `CLOUDFLARE_REVIEW_IGNORE` silences checks by id, prefix (`perf.*`) or id@resource.

## [1.3.0] - 2026-12-06

### Added
- **Docs knowledge** (roadmap Phase 2):
  - `cf_docs_search`: searches all of developers.cloudflare.com (about 6,500 pages across 112 products) through the docs' own `llms.txt` indexes, fetched in parallel and cached for a day.
  - `cf_docs_read`: reads a page as Markdown, whole or one section by heading. Only developers.cloudflare.com URLs are allowed.
  - `cf_limits`: a product's current limits, read live from its docs limits page.
  - `cf_changelog`: recent changelog entries, for all products or one, with optional word filtering.
- `CLOUDFLARE_CACHE_DIR` sets where docs are cached.
- Each dedicated tool declares the REST endpoints it calls, and a test checks they all exist in the spec and aren't deprecated.

### Changed
- The weekly spec check opens a pull request (signed commit, branch `automation/cloudflare-spec`) instead of an issue. The PR body says what was added, removed or deprecated, and whether the tests pass against the new spec.

## [1.2.0] - 2026-12-06

### Added
- **The whole Cloudflare API** (roadmap Phase 1). The Cloudflare OpenAPI spec (3,976 operations, from `cloudflare/api-schemas`) ships with the server, and five tools use it:
  - `cf_api_search`: ranked search over the spec, filterable by method, product and scope. Results include the token permissions and plan limits.
  - `cf_api_describe`: an operation's parameters, request body schema (refs resolved, within a size budget), result shape, permissions, plans and a ready-to-run call.
  - `cf_api_request`: calls any endpoint. Fills `{account_id}`/`{zone_id}` (zone names work), checks the path against the spec, and sends JSON, text or multipart bodies. Supports `dry_run` and `all_pages`. Explains a 403 with the permissions the token needs, and warns on deprecated or plan-limited endpoints.
  - `cf_graphql`: runs GraphQL Analytics queries (read-only).
  - `cf_graphql_schema`: lists datasets and shows each one's filters, sort orders and fields, read by introspection and cached per session.
- `CLOUDFLARE_MAX_OUTPUT_CHARS` (default 80,000) caps every tool result. `CLOUDFLARE_SPEC_PATH` uses another copy of the spec.
- `scripts/build_spec.py` refreshes the bundled spec and summarizes what changed. A weekly workflow opens an issue when Cloudflare's spec changes.
- A test checks that every dedicated tool maps to a real, non-deprecated operation in the spec.

### Changed
- `read_kv_value` cuts values at 50,000 characters (was 100,000), so the value fits under the output cap.

## [1.1.0] - 2026-12-06

### Fixed
- **The server crashed on startup with any fresh install** (`'Server' object has no attribute 'list_tools'`). `mcp` wasn't pinned and mcp 2.x removed the decorator API. The server now uses the mcp 2.x handler API, requires `mcp>=2.3,<3`, and ships a `uv.lock`.
- `get_zone_analytics` used the deprecated Zone Analytics REST endpoint. It now uses the GraphQL Analytics API (`httpRequests1dGroups`) and adds the cache hit ratio, 4xx/5xx error rates, status codes, top countries and a daily breakdown. `since`/`until` take dates, ISO times, spans (`7d`, `24h`) or the old negative minutes.
- Cloudflare's error codes and messages are kept on 4xx/5xx responses, and failures are returned as MCP errors (`isError`) with a hint.
- KV key names are URL-encoded, so keys with `/`, `?`, `#`, `%` or spaces work.
- `write_kv_value` sends metadata as multipart, as the API expects (it was sent as a query parameter and dropped).
- `update_dns_record` uses PATCH and changes only the fields you pass. PUT used to reset `proxied`, TTL and comment.
- `python -m cloudflare_mcp_server` works (there was no `__main__.py`), so the Docker image starts.

### Added
- `verify_token`: token status and expiry, the accounts it reaches, and the server's safety settings.
- Pagination: list tools return `count`, `items`, `more_available` and `total_count`; `all_pages: true` reads every page up to `CLOUDFLARE_MAX_ITEMS` (default 1000).
- `zone_id` accepts a domain name. Account tools default to the token's only account when `CLOUDFLARE_ACCOUNT_ID` is unset.
- DNS: `name_contains`, `content_contains`, `proxied` and `search` filters; `tags`, `data` (SRV, CAA, HTTPS, ...) and `settings` on create/update.
- `purge_cache` takes `prefixes`; `read_kv_value` can return the key's metadata and cuts values over 100,000 characters.
- Tool annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`) and integer types where the API needs whole numbers.
- 429 responses are retried after `Retry-After`, and 5xx responses on GET are retried too.
- Tests: 78 tests with the API mocked (respx) and the MCP protocol driven in-process. CI runs Ruff, the tests on Python 3.10 and 3.13, a build, and a stdio startup check.

### Changed
- **Safety switches.** `CLOUDFLARE_READ_ONLY` offers only tools that read and fails closed (any value other than false/0/no/off turns it on). **Deletes and purge-everything are now off by default.** Set `CLOUDFLARE_ALLOW_DESTRUCTIVE=true` to use `delete_dns_record`, `delete_kv_value` or `purge_everything`.
- List tools return `{count, items, more_available, ...}` instead of a bare array.
- Results are compact JSON.
- The code is split into modules (`client`, `config`, `server`, `tools/*`). The Docker image uses uv with the lock file and runs as a non-root user.

## [1.0.0] - 2025-10-05

### Added
- Initial release of Cloudflare MCP Server (Python version)
- Built with Python 3.10+ and async/await
- Managed with uv for fast dependency management
- Zone management tools (list_zones, get_zone)
- DNS record management (list, create, update, delete)
- Cache purging capabilities (purge_cache)
- Workers KV operations (list, read, write, delete namespaces and keys)
- Zone analytics retrieval
- Comprehensive documentation (README, QUICKSTART, EXAMPLES, CONTRIBUTING)
- Full type hints for better IDE support
- Error handling for all API operations
- Support for pagination in list operations
- Filter support for DNS records and zones
- httpx async client for reliable HTTP requests

### Features by Category

#### DNS Management
- Create DNS records (A, AAAA, CNAME, TXT, MX, and more)
- Update existing DNS records
- Delete DNS records
- List and filter DNS records by type, name, content
- Support for proxied records
- Custom TTL configuration
- Priority support for MX/SRV records
- Record comments support

#### Zone Operations
- List all zones with filtering
- Get detailed zone information
- Filter by zone status
- Pagination support

#### Cache Management  
- Purge entire zone cache
- Purge specific files by URL
- Purge by cache tags
- Purge by hostname

#### Workers KV
- List all KV namespaces
- Read values from KV storage
- Write values with optional TTL
- Delete keys from KV
- List keys with prefix filtering
- Metadata support for key-value pairs
- Pagination for key listings

#### Analytics
- Retrieve zone analytics
- Customizable time ranges
- Traffic and bandwidth statistics
- Threat and security metrics

### Technical Details
- Built with Python 3.10+
- Uses MCP SDK (Python) v1.1.2+
- httpx for async HTTP requests
- Full async/await support
- Type hints throughout
- uv-compatible pyproject.toml
- ruff for linting and formatting
- Comprehensive error handling
- JSON response formatting

### Development Features
- uv support for fast package management
- Editable install with `uv pip install -e .`
- Dev dependencies for testing and linting
- ruff configuration for code quality
- pytest-ready structure (tests to be implemented)

## [1.4.0] - 2026-12-06

### Added
- **Toolsets.** Tools are grouped by product and `CLOUDFLARE_TOOLSETS` (default `all`) loads only the groups you name; `core` and `api` are always on. An unknown name stops the server with the list of valid ones.
- **dns**: `batch_dns_records` (atomic posts/patches/puts/deletes; deletes need `CLOUDFLARE_ALLOW_DESTRUCTIVE`), `export_dns_records` and `import_dns_records` (BIND), `find_dns_records` across every zone, `get_dnssec`.
- **security**: `get_zone_settings` (reads settings one by one; the all-settings endpoint is deprecated), `update_zone_setting`, `list_certificate_packs`, `explain_rules` (every ruleset phase as readable rules), `list_turnstile_widgets`.
- **workers**: `list_workers`, `get_worker` (bindings, secret names, compatibility, observability, workers.dev, custom domains, deployments, optional routes), `list_worker_routes`, `query_worker_logs` (Workers Logs telemetry: events, errors, text search, grouped counts).
- **pages**: `list_pages_projects`, `list_pages_deployments`.
- **storage**: `list_r2_buckets`, `get_r2_bucket`, `list_d1_databases`, `d1_query` (read-only SQL only), `d1_execute`, `list_queues`, `list_vectorize_indexes`, `vectorize_query` (by vector, or by text embedded with a matching Workers AI model), `list_hyperdrive_configs` (no passwords).
- **ai**: `search_ai_models`, `run_ai_model`, `list_ai_gateways`, `list_ai_gateway_logs`.
- **zerotrust**: `list_access_apps`, `list_access_service_tokens`, `list_tunnels`, `list_gateway_rules`.
- **email** `get_email_routing`; **network** `list_load_balancers`, `list_registrar_domains`; **logs** `get_audit_logs`; **account** `list_account_members`, `list_api_tokens`; **radar** `radar_domain`.
- Every new tool declares the API operations it uses, and a test checks they exist in the bundled spec and aren't deprecated.

### Planned Features
- Automated tests with pytest
- Cloudflare Workers script management
- R2 storage operations
- Pages deployment management
- Load Balancer configuration
- Stream video operations
- Email routing configuration
- WAF rule management
- Rate limiting configuration
- Better error messages
- Rate limit handling
- Batch operations
- Response caching

### Improvements
- Add mypy for static type checking
- Add more comprehensive tests
- Improve error messages
- Add request retry logic
- Add response validation

---

## Version History

### Format
- `Added` for new features
- `Changed` for changes in existing functionality
- `Deprecated` for soon-to-be removed features
- `Removed` for now removed features
- `Fixed` for any bug fixes
- `Security` for vulnerability fixes

---

## Migration from Node.js Version

This is a complete rewrite in Python. Key differences:
- Uses Python's async/await instead of TypeScript/Node.js
- Managed with uv instead of npm
- Uses httpx instead of fetch
- Uses MCP Python SDK instead of TypeScript SDK
- Same functionality, different implementation

*Note: This is version 1.0.0 - the initial Python release.*

