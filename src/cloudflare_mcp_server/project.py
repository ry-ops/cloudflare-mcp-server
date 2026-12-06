"""Reading local Wrangler projects, safely: only inside allowed roots, never secret values."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]

CONFIG_NAMES = ("wrangler.jsonc", "wrangler.json", "wrangler.toml")
# Bindings that an environment does not inherit from the top level.
NON_INHERITABLE = (
    "vars",
    "kv_namespaces",
    "d1_databases",
    "r2_buckets",
    "queues",
    "vectorize",
    "hyperdrive",
    "services",
    "durable_objects",
    "ai",
    "analytics_engine_datasets",
)


def allowed_roots(configured: tuple[str, ...]) -> list[Path]:
    roots = configured or (str(Path.home()),)
    return [Path(os.path.expanduser(r)).resolve() for r in roots]


def find_config(path: str, roots: list[Path]) -> Path:
    """The Wrangler config at path (a project directory or the config file), inside an allowed root."""
    target = Path(os.path.expanduser(path)).resolve()
    if not any(target == root or root in target.parents for root in roots):
        raise PermissionError(
            f"{target} is outside the allowed project roots ({', '.join(map(str, roots))}). "
            "Set CLOUDFLARE_PROJECT_ROOTS to allow it."
        )
    if target.is_dir():
        for name in CONFIG_NAMES:
            if (target / name).is_file():
                return target / name
        raise LookupError(f"No {', '.join(CONFIG_NAMES)} in {target}")
    if target.name not in CONFIG_NAMES or not target.is_file():
        raise LookupError(f"{target} isn't a Wrangler config ({', '.join(CONFIG_NAMES)})")
    return target


def strip_jsonc(text: str) -> str:
    """JSON with comments and trailing commas → JSON. Strings are left alone."""
    out = []
    i, n = 0, len(text)
    in_string = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end == -1 else end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
        else:
            out.append(ch)
            i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def load_config(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".toml":
        return tomllib.loads(text)
    return json.loads(strip_jsonc(text))


def for_env(config: dict[str, Any], env: str | None) -> dict[str, Any]:
    if not env:
        return config
    envs = config.get("env") or {}
    if env not in envs:
        raise LookupError(f"No environment {env!r} in the config. Environments: {', '.join(envs) or 'none'}")
    top = {k: v for k, v in config.items() if k not in NON_INHERITABLE and k not in ("env", "name")}
    merged = {**top, **envs[env]}
    merged.setdefault("name", f"{config.get('name')}-{env}")
    return merged


def dev_var_names(project_dir: Path) -> list[str]:
    """Names (never values) defined in .dev.vars."""
    path = project_dir / ".dev.vars"
    if not path.is_file():
        return []
    names = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            names.append(line.split("=", 1)[0].strip().removeprefix("export ").strip())
    return names


def local_bindings(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Bindings in the config as {name, type, ref, kind}; var values are left out."""
    out: list[dict[str, Any]] = []
    for b in cfg.get("kv_namespaces") or []:
        out.append({"name": b.get("binding"), "type": "kv_namespace", "ref": b.get("id"), "kind": "kv"})
    for b in cfg.get("d1_databases") or []:
        out.append(
            {
                "name": b.get("binding"),
                "type": "d1",
                "ref": b.get("database_id"),
                "label": b.get("database_name"),
                "kind": "d1",
            }
        )
    for b in cfg.get("r2_buckets") or []:
        out.append({"name": b.get("binding"), "type": "r2_bucket", "ref": b.get("bucket_name"), "kind": "r2"})
    queues = cfg.get("queues") or {}
    for b in queues.get("producers") or []:
        out.append({"name": b.get("binding"), "type": "queue", "ref": b.get("queue"), "kind": "queue"})
    for b in cfg.get("vectorize") or []:
        out.append(
            {"name": b.get("binding"), "type": "vectorize", "ref": b.get("index_name"), "kind": "vectorize"}
        )
    for b in cfg.get("hyperdrive") or []:
        out.append({"name": b.get("binding"), "type": "hyperdrive", "ref": b.get("id"), "kind": "hyperdrive"})
    for b in cfg.get("services") or []:
        out.append({"name": b.get("binding"), "type": "service", "ref": b.get("service"), "kind": "worker"})
    for b in (cfg.get("durable_objects") or {}).get("bindings") or []:
        out.append({"name": b.get("name"), "type": "durable_object_namespace", "ref": b.get("class_name")})
    if (cfg.get("ai") or {}).get("binding"):
        out.append({"name": cfg["ai"]["binding"], "type": "ai"})
    for name in cfg.get("vars") or {}:
        out.append({"name": name, "type": "plain_text"})
    return out


def local_routes(cfg: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(route patterns, custom domains) from route/routes."""
    routes = list(cfg.get("routes") or [])
    if cfg.get("route"):
        routes.append(cfg["route"])
    patterns, domains = [], []
    for r in routes:
        if isinstance(r, str):
            patterns.append(r)
        elif r.get("custom_domain"):
            domains.append(r.get("pattern"))
        else:
            patterns.append(r.get("pattern"))
    return patterns, domains
