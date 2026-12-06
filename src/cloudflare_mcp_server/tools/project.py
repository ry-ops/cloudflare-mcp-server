"""Project help: compare a local Wrangler project with what's deployed, and plan changes."""

from __future__ import annotations

import asyncio
from typing import Any

from .. import spec as api_spec
from ..client import CloudflareAPIError
from ..context import Context
from ..project import (
    allowed_roots,
    dev_var_names,
    find_config,
    for_env,
    load_config,
    local_bindings,
    local_routes,
)
from ..registry import ACCOUNT, ZONE, ToolSpec
from ..review import Review
from .workers import _routes_for

# ======================= project_inspect =======================


async def _inventory(ctx: Context, account_id: str, kinds: set[str]) -> dict[str, Any]:
    """Names/IDs of existing resources of the kinds a project references."""
    base = f"/accounts/{account_id}"

    async def kv() -> set[str]:
        return {n["id"] for n in await ctx.all_items(f"{base}/storage/kv/namespaces")}

    async def d1() -> set[str]:
        return {
            x for d in await ctx.all_items(f"{base}/d1/database") for x in (d.get("uuid"), d.get("name")) if x
        }

    async def r2() -> set[str]:
        res = await ctx.client.get_result(f"{base}/r2/buckets", {"per_page": 1000}) or {}
        return {b["name"] for b in res.get("buckets") or []}

    async def queue() -> set[str]:
        return {q.get("queue_name") for q in await ctx.all_items(f"{base}/queues")}

    async def vectorize() -> set[str]:
        return {i.get("name") for i in await ctx.client.get_result(f"{base}/vectorize/v2/indexes") or []}

    async def hyperdrive() -> set[str]:
        return {h.get("id") for h in await ctx.all_items(f"{base}/hyperdrive/configs")}

    async def worker() -> set[str]:
        return {s.get("id") for s in await ctx.client.get_result(f"{base}/workers/scripts") or []}

    loaders = {
        "kv": kv,
        "d1": d1,
        "r2": r2,
        "queue": queue,
        "vectorize": vectorize,
        "hyperdrive": hyperdrive,
        "worker": worker,
    }

    async def one(kind: str) -> tuple[str, Any]:
        try:
            return kind, await loaders[kind]()
        except CloudflareAPIError as e:
            return kind, {"error": str(e), "token_needs_one_of": e.needed_permissions}

    return dict(await asyncio.gather(*(one(k) for k in sorted(kinds) if k in loaders)))


async def project_inspect(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    roots = allowed_roots(ctx.config.project_roots)
    path = find_config(args["path"], roots)
    cfg = for_env(load_config(path), args.get("env"))
    name = cfg.get("name")
    if not name:
        raise ValueError(f"{path.name} has no name")
    account_id = await ctx.account_id(args.get("account_id") or cfg.get("account_id"))
    base = f"/accounts/{account_id}/workers/scripts/{name}"
    r = Review(ctx, f"project:{path.parent.name} → worker:{name}")
    bindings = local_bindings(cfg)
    patterns, domains = local_routes(cfg)
    local = {
        "config_file": str(path),
        "worker": name,
        "environment": args.get("env"),
        "main": cfg.get("main"),
        "compatibility_date": cfg.get("compatibility_date"),
        "compatibility_flags": cfg.get("compatibility_flags"),
        "bindings": [{k: b[k] for k in ("name", "type") if k in b} for b in bindings],
        "routes": patterns,
        "custom_domains": domains,
        "observability": bool((cfg.get("observability") or {}).get("enabled")),
        "workers_dev": cfg.get("workers_dev", True if not (patterns or domains) else None),
    }

    # Do the resources the bindings point at exist?
    kinds = {b["kind"] for b in bindings if b.get("kind")}
    if (cfg.get("queues") or {}).get("consumers"):
        kinds.add("queue")
    inventory = await _inventory(ctx, account_id, kinds | {"worker"})
    for b in bindings:
        kind = b.get("kind")
        have = inventory.get(kind)
        if not kind or not b.get("ref"):
            continue
        if isinstance(have, dict):
            r.skipped.append(
                {
                    "check": f"{kind} bindings",
                    "reason": have["error"],
                    "token_needs_one_of": have.get("token_needs_one_of"),
                }
            )
            inventory[kind] = None
            continue
        if have is not None and b["ref"] not in have and b.get("label") not in have:
            r.add(
                "project.binding_target_missing",
                "high",
                f"binding:{b['name']}",
                f"{b['type']} binding {b['name']} points at {b['ref']}, which doesn't exist in the account",
                "The deploy will fail, or the binding will be broken.",
                f"Create it (project_plan) or fix the ID in {path.name}.",
                "/workers/runtime-apis/bindings/",
            )
    for q in (cfg.get("queues") or {}).get("consumers") or []:
        have = inventory.get("queue")
        if isinstance(have, set) and q.get("queue") not in have:
            r.add(
                "project.consumer_queue_missing",
                "high",
                f"queue_consumer:{q.get('queue')}",
                f"Consumer for queue {q.get('queue')}, which doesn't exist",
                "The deploy will fail.",
                "Create the queue first.",
                "/queues/configuration/configure-queues/",
            )

    workers = inventory.get("worker")
    deployed_info: dict[str, Any] = {"deployed": None}
    if isinstance(workers, set) and name not in workers:
        deployed_info["deployed"] = False
        r.add(
            "project.not_deployed",
            "info",
            f"worker:{name}",
            "No Worker with this name is deployed in the account",
            "Nothing to compare yet. Run wrangler deploy once the bindings exist.",
            None,
            "/workers/wrangler/commands/#deploy",
        )
    elif isinstance(workers, set):
        deployed_info["deployed"] = True
        settings, secrets, subdomain, custom = await asyncio.gather(
            ctx.client.get_result(f"{base}/settings"),
            _safe(ctx.client.get_result(f"{base}/secrets")),
            _safe(ctx.client.get_result(f"{base}/subdomain")),
            _safe(ctx.client.get_result(f"/accounts/{account_id}/workers/domains", {"service": name})),
        )
        settings = settings or {}
        deployed_bindings = {(b.get("name"), b.get("type")) for b in settings.get("bindings") or []}
        deployed_names = {n for n, _ in deployed_bindings}
        local_names = {b["name"] for b in bindings}
        for b in bindings:
            if b["name"] not in deployed_names:
                r.add(
                    "project.binding_not_deployed",
                    "medium",
                    f"binding:{b['name']}",
                    f"{b['type']} binding {b['name']} is in {path.name} but not on the deployed Worker",
                    "The deployed code may be older than the config; redeploy.",
                    "wrangler deploy",
                    "/workers/wrangler/commands/#deploy",
                )
        secret_names = {s.get("name") for s in secrets} if isinstance(secrets, list) else set()
        for n, t in sorted(deployed_bindings - {(None, None)}):
            if (
                n not in local_names
                and t not in ("secret_text", "secret_key", "assets", "version_metadata")
                and n not in secret_names
            ):
                r.add(
                    "project.binding_only_deployed",
                    "low",
                    f"binding:{n}",
                    f"{t} binding {n} is deployed but not in {path.name}",
                    "The next deploy from this config will remove it.",
                    f"Add it to {path.name} or accept the removal.",
                    "/workers/wrangler/configuration/",
                )
        if isinstance(secrets, list):
            for n in dev_var_names(path.parent):
                if n not in secret_names and n not in (cfg.get("vars") or {}):
                    r.add(
                        "project.secret_missing",
                        "medium",
                        f"secret:{n}",
                        f"{n} is in .dev.vars but isn't a secret on the deployed Worker",
                        "Code that reads it works locally and fails in production.",
                        f"wrangler secret put {n}",
                        "/workers/configuration/secrets/",
                    )
        else:
            r.skipped.append(
                {
                    "check": "secrets",
                    "reason": secrets.get("error") if isinstance(secrets, dict) else "unreadable",
                }
            )
        local_date, deployed_date = cfg.get("compatibility_date"), settings.get("compatibility_date")
        if local_date and deployed_date and local_date != deployed_date:
            r.add(
                "project.compat_date_drift",
                "low",
                f"worker:{name}",
                f"compatibility_date is {local_date} locally and {deployed_date} deployed",
                "Local and production run different runtime behaviour until you redeploy.",
                "wrangler deploy",
                "/workers/configuration/compatibility-dates/",
            )
        if local["observability"] != bool((settings.get("observability") or {}).get("enabled")):
            r.add(
                "project.observability_drift",
                "low",
                f"worker:{name}",
                f"observability is {'on' if local['observability'] else 'off'} locally and {'on' if not local['observability'] else 'off'} deployed",
                "The next deploy changes logging.",
                None,
                "/workers/observability/logs/workers-logs/",
            )
        deployed_routes = (
            {x["pattern"] for x in await _routes_for(ctx, name)} if args.get("include_routes", True) else None
        )
        if deployed_routes is not None:
            for p in sorted(set(patterns) - deployed_routes):
                r.add(
                    "project.route_not_deployed",
                    "medium",
                    f"route:{p}",
                    f"Route {p} is in {path.name} but not deployed",
                    "Traffic on that pattern doesn't reach this Worker yet.",
                    "wrangler deploy",
                    "/workers/configuration/routing/routes/",
                )
            for p in sorted(deployed_routes - set(patterns)):
                r.add(
                    "project.route_only_deployed",
                    "low",
                    f"route:{p}",
                    f"Route {p} sends traffic to this Worker but isn't in {path.name}",
                    "It stays after a deploy (Wrangler doesn't delete routes), so it's easy to forget.",
                    None,
                    "/workers/configuration/routing/routes/",
                )
        deployed_domains = {d.get("hostname") for d in custom} if isinstance(custom, list) else set()
        for d in sorted(set(domains) - deployed_domains):
            r.add(
                "project.domain_not_deployed",
                "medium",
                f"custom_domain:{d}",
                f"Custom domain {d} is in {path.name} but not attached",
                "The hostname doesn't serve this Worker yet.",
                "wrangler deploy",
                "/workers/configuration/routing/custom-domains/",
            )
        if isinstance(subdomain, dict) and subdomain.get("enabled") and cfg.get("workers_dev") is False:
            r.add(
                "project.workers_dev_drift",
                "low",
                f"worker:{name}",
                "workers_dev = false locally but workers.dev is on",
                "The workers.dev URL stays public until the next deploy.",
                "wrangler deploy",
                "/workers/configuration/routing/workers-dev/",
            )
        deployed_info.update(
            {
                "compatibility_date": deployed_date,
                "bindings": sorted(f"{n} ({t})" for n, t in deployed_bindings if n),
                "secrets": sorted(secret_names),
                "routes": sorted(deployed_routes or []),
                "custom_domains": sorted(deployed_domains),
                "workers_dev": (subdomain or {}).get("enabled") if isinstance(subdomain, dict) else None,
            }
        )
    out = r.report(args.get("min_severity") or "info")
    out.pop("score", None)
    out["local"] = local
    out["deployed"] = deployed_info
    out["note"] = (
        "Read-only. Secret values and var values are never read; .dev.vars is read for key names only."
    )
    return out


async def _safe(coro: Any) -> Any:
    try:
        return await coro
    except CloudflareAPIError as e:
        return {"error": str(e)}


# ======================= dns_plan =======================

KEY_FIELDS = ("ttl", "proxied", "priority", "comment")


def _fqdn(name: str, zone: str) -> str:
    name = (name or "@").strip().rstrip(".").lower()
    if name in ("@", "", zone):
        return zone
    return name if name.endswith("." + zone) else f"{name}.{zone}"


def _norm_content(rtype: str, content: Any) -> str:
    text = str(content or "").strip()
    if rtype in ("CNAME", "MX", "NS", "PTR"):
        return text.rstrip(".").lower()
    if rtype == "TXT":
        if text.startswith('"') and text.endswith('"'):
            text = text[1:-1].replace('" "', "")
    if rtype == "AAAA":
        return text.lower()
    return text


def _differs(want: dict[str, Any], have: dict[str, Any]) -> dict[str, Any]:
    return {k: want[k] for k in KEY_FIELDS if k in want and want[k] != have.get(k)}


async def dns_plan(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    zone_id = await ctx.zone_id(args["zone_id"])
    zone = await ctx.client.get_result(f"/zones/{zone_id}")
    zname = zone["name"]
    existing = await ctx.all_items(f"/zones/{zone_id}/dns_records", {"per_page": 5000})
    desired = []
    for i, d in enumerate(args["records"]):
        if not d.get("type") or d.get("content") is None:
            raise ValueError(f"records[{i}] needs type and content")
        rec = {**d, "type": d["type"].upper(), "name": _fqdn(d.get("name", "@"), zname)}
        desired.append(rec)
    managed_types = {t.upper() for t in args.get("types") or []} or None

    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for e in existing:
        if e.get("type") == "SOA" or (managed_types and e.get("type") not in managed_types):
            continue
        groups.setdefault((e["type"], e["name"].lower()), []).append(e)
    posts, patches, deletes, unchanged, unmanaged = [], [], [], 0, []
    wanted_keys = set()
    by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for d in desired:
        by_key.setdefault((d["type"], d["name"]), []).append(d)
    for key, wants in by_key.items():
        wanted_keys.add(key)
        haves = list(groups.get(key, []))
        left = []
        for w in wants:
            match = next(
                (
                    h
                    for h in haves
                    if _norm_content(w["type"], h.get("content")) == _norm_content(w["type"], w["content"])
                ),
                None,
            )
            if match:
                haves.remove(match)
                change = _differs(w, match)
                if change:
                    patches.append(
                        {
                            "id": match["id"],
                            **change,
                            "_was": {k: match.get(k) for k in change},
                            "_record": f"{key[0]} {key[1]}",
                        }
                    )
                else:
                    unchanged += 1
            else:
                left.append(w)
        for w in left:
            if haves:
                h = haves.pop(0)
                change = {"content": w["content"], **_differs(w, h)}
                patches.append(
                    {
                        "id": h["id"],
                        **change,
                        "_was": {
                            "content": h.get("content"),
                            **{k: h.get(k) for k in change if k != "content"},
                        },
                        "_record": f"{key[0]} {key[1]}",
                    }
                )
            else:
                posts.append(
                    {k: v for k, v in w.items() if k in ("type", "name", "content", *KEY_FIELDS, "data")}
                )
        for h in haves:
            (deletes if args.get("prune") else unmanaged).append(h)
    for key, haves in groups.items():
        if key in wanted_keys:
            continue
        for h in haves:
            if h["type"] == "NS" and h["name"].lower() == zname:
                continue
            (deletes if args.get("prune") else unmanaged).append(h)
    batch: dict[str, Any] = {}
    if posts:
        batch["posts"] = posts
    if patches:
        batch["patches"] = [{k: v for k, v in p.items() if not k.startswith("_")} for p in patches]
    if deletes:
        batch["deletes"] = [{"id": d["id"]} for d in deletes]
    summary = {
        "create": len(posts),
        "change": len(patches),
        "delete": len(deletes),
        "unchanged": unchanged,
        "not_in_plan": len(unmanaged),
    }
    out: dict[str, Any] = {
        "zone": zname,
        "summary": summary,
        "creates": [f"{p['type']} {p['name']} → {p['content']}" for p in posts],
        "changes": [
            {
                "record": p["_record"],
                "from": p["_was"],
                "to": {k: v for k, v in p.items() if not k.startswith("_") and k != "id"},
            }
            for p in patches
        ],
        "deletes": [f"{d['type']} {d['name']} → {d.get('content')}" for d in deletes],
    }
    if unmanaged:
        out["not_in_plan"] = [f"{u['type']} {u['name']} → {u.get('content')}" for u in unmanaged[:100]]
        out["not_in_plan_note"] = "Left alone. Pass prune: true to delete records that aren't in the plan."
    if batch:
        out["apply_with"] = {"tool": "batch_dns_records", "arguments": {"zone_id": zone_id, **batch}}
        if deletes:
            out["apply_with"]["note"] = "Deletes need CLOUDFLARE_ALLOW_DESTRUCTIVE=true."
    else:
        out["apply_with"] = None
    out["note"] = "Nothing was changed. Show the plan to the user before applying it."
    return out


# ======================= project_plan =======================

RESOURCE_TYPES = {
    "kv": ("POST", "/accounts/{account_id}/storage/kv/namespaces"),
    "d1": ("POST", "/accounts/{account_id}/d1/database"),
    "r2": ("POST", "/accounts/{account_id}/r2/buckets"),
    "queue": ("POST", "/accounts/{account_id}/queues"),
    "vectorize": ("POST", "/accounts/{account_id}/vectorize/v2/indexes"),
    "custom_domain": ("PUT", "/accounts/{account_id}/workers/domains"),
    "dns_record": ("POST", "/zones/{zone_id}/dns_records"),
    "zone": ("POST", "/zones"),
}


def _binding_name(item: dict[str, Any]) -> str:
    raw = item.get("binding") or item.get("name") or "BINDING"
    return "".join(c if c.isalnum() else "_" for c in raw).upper()


async def project_plan(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    account_id = await ctx.account_id(args.get("account_id"))
    items = args["resources"]
    for i, item in enumerate(items):
        if item.get("type") not in RESOURCE_TYPES:
            raise ValueError(f"resources[{i}].type must be one of {', '.join(RESOURCE_TYPES)}")
    kinds = {i["type"] for i in items} & {"kv", "d1", "r2", "queue", "vectorize"}
    kinds |= {"worker"} if any(i["type"] == "custom_domain" for i in items) else set()
    inventory = await _inventory(ctx, account_id, kinds)
    kv_titles: dict[str, str] = {}
    if "kv" in kinds and isinstance(inventory.get("kv"), set):
        kv_titles = {
            n.get("title"): n["id"]
            for n in await ctx.all_items(f"/accounts/{account_id}/storage/kv/namespaces")
        }
    spec = api_spec.load()
    steps, permissions, wrangler = [], set(), {}
    for item in items:
        kind, name = item["type"], item.get("name")
        method, template = RESOURCE_TYPES[kind]
        op = spec.by_key.get(f"{method} {template}")
        perms = list(op.permissions) if op else []
        path = template.replace("{account_id}", account_id)
        body: dict[str, Any]
        exists: Any = False
        if kind == "kv":
            body = {"title": name}
            exists = kv_titles.get(name, False)
            wrangler.setdefault("kv_namespaces", []).append(
                {"binding": _binding_name(item), "id": exists or "<id from the create call>"}
            )
        elif kind == "d1":
            body = {
                "name": name,
                **({"primary_location_hint": item["location"]} if item.get("location") else {}),
            }
            exists = isinstance(inventory.get("d1"), set) and name in inventory["d1"]
            wrangler.setdefault("d1_databases", []).append(
                {
                    "binding": _binding_name(item) if item.get("binding") else "DB",
                    "database_name": name,
                    "database_id": "<uuid from the create call>",
                }
            )
        elif kind == "r2":
            body = {"name": name, **({"locationHint": item["location"]} if item.get("location") else {})}
            exists = isinstance(inventory.get("r2"), set) and name in inventory["r2"]
            wrangler.setdefault("r2_buckets", []).append(
                {"binding": _binding_name(item), "bucket_name": name}
            )
        elif kind == "queue":
            body = {"queue_name": name}
            exists = isinstance(inventory.get("queue"), set) and name in inventory["queue"]
            q = wrangler.setdefault("queues", {"producers": [], "consumers": []})
            q["producers"].append({"binding": _binding_name(item), "queue": name})
            q["consumers"].append({"queue": name})
        elif kind == "vectorize":
            if not item.get("dimensions"):
                raise ValueError(
                    f"vectorize {name} needs dimensions (e.g. 768 for @cf/baai/bge-base-en-v1.5)"
                )
            body = {
                "name": name,
                "config": {"dimensions": int(item["dimensions"]), "metric": item.get("metric") or "cosine"},
            }
            exists = isinstance(inventory.get("vectorize"), set) and name in inventory["vectorize"]
            wrangler.setdefault("vectorize", []).append({"binding": _binding_name(item), "index_name": name})
        elif kind == "custom_domain":
            if not item.get("hostname") or not item.get("worker"):
                raise ValueError("custom_domain needs hostname and worker")
            zone_name = ".".join(item["hostname"].split(".")[-2:])
            body = {
                "hostname": item["hostname"],
                "service": item["worker"],
                "environment": "production",
                "zone_name": item.get("zone") or zone_name,
            }
            name = item["hostname"]
            wrangler.setdefault("routes", []).append({"pattern": item["hostname"], "custom_domain": True})
            if isinstance(inventory.get("worker"), set) and item["worker"] not in inventory["worker"]:
                body["_note"] = f"Worker {item['worker']} isn't deployed yet: deploy it first."
        elif kind == "dns_record":
            zone_id = await ctx.zone_id(item["zone"])
            path = template.replace("{zone_id}", zone_id)
            body = {
                k: item[k]
                for k in ("type", "name", "content", "proxied", "ttl", "priority", "comment")
                if k in item
            }
        else:  # zone
            body = {"name": name, "account": {"id": account_id}, "type": item.get("zone_type") or "full"}
        note = body.pop("_note", None)
        step: dict[str, Any] = {"resource": f"{kind}:{name}", "token_needs_one_of": perms}
        if exists:
            step["status"] = "exists"
            if isinstance(exists, str):
                step["id"] = exists
        else:
            step["status"] = "create"
            step["call"] = {"tool": "cf_api_request", "method": method, "path": path, "body": body}
            permissions.update(perms[:1])
        if note:
            step["note"] = note
        steps.append(step)
    out: dict[str, Any] = {
        "steps": steps,
        "permissions_needed": sorted(permissions),
        "note": "A dry run: nothing was created. Run the create calls in order after the user agrees, then deploy the Worker with wrangler deploy.",
    }
    if wrangler:
        out["wrangler_config"] = wrangler
    return out


SPECS = [
    ToolSpec(
        name="project_inspect",
        title="Compare a Wrangler project with production",
        group="project",
        description=(
            "Read a local Wrangler project (wrangler.jsonc/json/toml; optional env) and compare it with "
            "the deployed Worker: bindings pointing at KV/D1/R2/Queues/Vectorize/Hyperdrive/services that "
            "don't exist, bindings and routes in only one place, secrets in .dev.vars (names only) that "
            "aren't set in production, compatibility date and observability drift, custom domains. Paths "
            "must be inside CLOUDFLARE_PROJECT_ROOTS (default: your home folder)."
        ),
        properties={
            "path": {"type": "string", "description": "Project folder or its Wrangler config file"},
            "env": {"type": "string", "description": "Wrangler environment, e.g. staging"},
            "include_routes": {
                "type": "boolean",
                "description": "Compare routes (reads every zone; default true)",
            },
            "account_id": ACCOUNT,
        },
        required=("path",),
        handler=project_inspect,
    ),
    ToolSpec(
        name="dns_plan",
        title="Plan DNS changes",
        group="project",
        description=(
            "Diff the records you want against a zone and return a plan: what would be created, changed "
            "and (with prune) deleted, plus the batch_dns_records arguments that apply it in one atomic "
            "call. Names may be relative (@, www). Nothing is changed."
        ),
        properties={
            "zone_id": ZONE,
            "records": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Desired records: [{type, name, content, ttl?, proxied?, priority?, comment?}]",
            },
            "types": {
                "type": "array",
                "items": {"type": "string"},
                "description": 'Only manage these types, e.g. ["MX", "TXT"]',
            },
            "prune": {"type": "boolean", "description": "Delete records not in the plan (default false)"},
        },
        required=("zone_id", "records"),
        handler=dns_plan,
    ),
    ToolSpec(
        name="project_plan",
        title="Plan new resources",
        group="project",
        description=(
            "Plan the resources a project needs (kv, d1, r2, queue, vectorize, custom_domain, dns_record, "
            "zone): which already exist, the create calls for the rest, the token permissions they need, "
            "and the Wrangler config bindings to add. A dry run; nothing is created."
        ),
        properties={
            "resources": {
                "type": "array",
                "items": {"type": "object"},
                "description": (
                    "[{type, name, binding?}], plus: vectorize {dimensions, metric?}; custom_domain "
                    "{hostname, worker}; dns_record {zone, type, name, content, proxied?}; d1/r2 {location?}"
                ),
            },
            "account_id": ACCOUNT,
        },
        required=("resources",),
        handler=project_plan,
    ),
]
