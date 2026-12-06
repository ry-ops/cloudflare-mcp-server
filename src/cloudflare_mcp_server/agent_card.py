"""agent-card.json, built from the tool registry so it can't drift from the code.

Regenerate with: uv run python -m cloudflare_mcp_server.agent_card
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from .registry import ToolSpec
from .server import VERSION
from .tools import ALL_SPECS

SKILLS = {
    "core": ("token", "Check the API token, its expiry and the accounts it reaches"),
    "api": (
        "universal_api",
        "Search, describe and call any of the Cloudflare API's operations, and query GraphQL Analytics",
    ),
    "docs": ("documentation", "Search and read developers.cloudflare.com, product limits and the changelog"),
    "zones": ("zone_management", "List zones (domains) and read a zone's details"),
    "dns": ("dns_management", "List, create, update and delete DNS records"),
    "cache": ("cache_management", "Purge cached content by URL, tag, host, prefix or everything"),
    "kv": ("kv_storage", "Workers KV namespaces, keys and values"),
    "analytics": ("analytics", "Zone traffic from the GraphQL Analytics API"),
    "security": ("security", "Zone settings, SSL/TLS certificates, rules and Turnstile"),
    "workers": ("workers", "Workers: scripts, bindings, routes, deployments and logs"),
    "pages": ("pages", "Pages projects and deployments"),
    "storage": ("storage", "R2, D1, Queues, Vectorize and Hyperdrive"),
    "ai": ("ai", "Workers AI models and AI Gateway"),
    "zerotrust": ("zero_trust", "Access applications, service tokens, Tunnels and Gateway rules"),
    "email": ("email", "Email Routing"),
    "network": ("network", "Load balancing and Registrar"),
    "logs": ("logs", "Account audit logs"),
    "account": ("account", "Account members and API tokens"),
    "radar": ("radar", "Cloudflare Radar"),
    "review": (
        "review",
        "Account, zone, Workers, storage, Zero Trust and traffic reviews with findings and fixes",
    ),
    "project": (
        "project",
        "Compare a local Wrangler project with production, and plan DNS and resource changes",
    ),
}

PERMISSIONS = {
    "minimum": ["Zone - Zone - Read", "Zone - DNS - Edit"],
    "recommended": [
        "Zone - Zone - Read",
        "Zone - DNS - Edit",
        "Account - Workers KV Storage - Edit",
        "Zone - Cache Purge - Purge",
        "Zone - Analytics - Read",
    ],
}


def _operation(spec: ToolSpec) -> dict[str, Any]:
    params = {}
    for name, schema in spec.properties.items():
        entry = {"type": schema.get("type", "string"), "required": name in spec.required}
        if "enum" in schema:
            entry["enum"] = schema["enum"]
        if schema.get("description"):
            entry["description"] = schema["description"]
        params[name] = entry
    return {
        "name": spec.name,
        "description": spec.description,
        "read_only": spec.read_only,
        "destructive": spec.destructive,
        "needs_allow_destructive": spec.gated,
        "parameters": params,
    }


def build_card() -> dict[str, Any]:
    skills = []
    for group, (name, description) in SKILLS.items():
        ops = [_operation(s) for s in ALL_SPECS if s.group == group]
        if ops:
            skills.append({"name": name, "description": description, "operations": ops})
    missing = {s.group for s in ALL_SPECS} - set(SKILLS)
    if missing:
        raise ValueError(f"No agent-card skill for tool groups: {sorted(missing)}")
    return {
        "name": "Cloudflare MCP Agent",
        "description": (
            "An MCP server for the whole Cloudflare API: search, describe and call any of its "
            "operations, GraphQL Analytics, and dedicated tools for zones, DNS, cache, Workers KV and "
            "traffic, with read-only and destructive-action switches."
        ),
        "version": VERSION,
        "protocol": "A2A",
        "url": "stdio://cloudflare-mcp-server",
        "capabilities": {"streaming": False, "tasks": False, "async": True, "batch_operations": False},
        "tool_count": len(ALL_SPECS),
        "skills": skills,
        "authentication": {
            "type": "bearer_token",
            "required": True,
            "env_variables": {
                "CLOUDFLARE_API_TOKEN": {"required": True, "description": "Cloudflare API token"},
                "CLOUDFLARE_ACCOUNT_ID": {
                    "required": False,
                    "description": "Account for KV tools (default: the token's only account)",
                },
                "CLOUDFLARE_READ_ONLY": {"required": False, "description": "Offer only tools that read"},
                "CLOUDFLARE_ALLOW_DESTRUCTIVE": {
                    "required": False,
                    "description": "Allow deletes and purge-everything (off by default)",
                },
                "CLOUDFLARE_MAX_ITEMS": {
                    "required": False,
                    "description": "Most items a list returns with all_pages (default 1000)",
                },
            },
            "permissions": PERMISSIONS,
        },
        "transport": {
            "type": "stdio",
            "commands": {
                "uv": {
                    "command": "uv",
                    "args": ["--directory", "/path/to/cloudflare-mcp-server", "run", "cloudflare-mcp-server"],
                    "description": "Recommended",
                },
                "docker": {
                    "command": "docker",
                    "args": ["run", "-i", "--rm", "-e", "CLOUDFLARE_API_TOKEN", "cloudflare-mcp-server"],
                    "description": "After docker build -t cloudflare-mcp-server .",
                },
            },
        },
        "dependencies": {"python": ">=3.10", "packages": ["mcp>=2.3,<3", "httpx>=0.28.1,<1"]},
        "metadata": {
            "license": "MIT",
            "repository": "https://github.com/ry-ops/cloudflare-mcp-server",
            "documentation": "https://github.com/ry-ops/cloudflare-mcp-server/blob/main/README.md",
            "examples": "https://github.com/ry-ops/cloudflare-mcp-server/blob/main/EXAMPLES.md",
            "tags": ["cloudflare", "dns", "cdn", "workers", "kv-storage", "cache", "analytics"],
            "category": "infrastructure",
        },
    }


def render() -> str:
    return json.dumps(build_card(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "agent-card.json")
    target.write_text(render(), encoding="utf-8")
    print(f"wrote {target}")
