"""What a tool handler gets: the API client, the settings and some lookups."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .client import CloudflareClient
from .config import Config
from .docs import Docs
from .registry import HEX32
from .web import WebClient


@dataclass
class Context:
    client: CloudflareClient
    config: Config
    web: WebClient = field(default_factory=WebClient)
    _zones: dict[str, str] = field(default_factory=dict)
    _account: str | None = None
    # Per-session caches (GraphQL schema types, ...).
    cache: dict[str, Any] = field(default_factory=dict)

    async def zone_id(self, value: str) -> str:
        """A zone ID, or a zone name looked up to its ID (cached)."""
        value = (value or "").strip()
        if HEX32.match(value):
            return value
        name = value.lower().rstrip(".")
        if name in self._zones:
            return self._zones[name]
        zones = await self.client.get_result("/zones", {"name": name})
        if not zones:
            raise ValueError(
                f"No zone named {name!r} is visible to this token. "
                "Check the spelling, or that the token's zone resources include it (list_zones)."
            )
        self._zones[name] = zones[0]["id"]
        return zones[0]["id"]

    async def account_id(self, value: str | None = None) -> str:
        """The account to use: the argument, CLOUDFLARE_ACCOUNT_ID, or the token's only account."""
        if value:
            value = value.strip()
            if HEX32.match(value):
                return value
            return await self._account_by_name(value)
        if self.config.account_id:
            return self.config.account_id
        if self._account:
            return self._account
        accounts = await self.client.get_result("/accounts", {"per_page": 50})
        if len(accounts or []) == 1:
            self._account = accounts[0]["id"]
            return self._account
        if not accounts:
            raise ValueError(
                "This token can't see any account. Set CLOUDFLARE_ACCOUNT_ID, or give the token an "
                "account-level permission."
            )
        names = ", ".join(f"{a.get('name')} ({a['id']})" for a in accounts[:10])
        raise ValueError(
            f"This token reaches {len(accounts)} accounts; pass account_id or set "
            f"CLOUDFLARE_ACCOUNT_ID. Accounts: {names}"
        )

    async def _account_by_name(self, name: str) -> str:
        accounts = await self.all_items("/accounts", {"per_page": 50})
        matches = [a for a in accounts if (a.get("name") or "").lower() == name.lower()]
        if len(matches) == 1:
            return matches[0]["id"]
        names = ", ".join(f"{a.get('name')} ({a['id']})" for a in accounts[:10])
        problem = "Several accounts are" if matches else "No account is"
        raise ValueError(f"{problem} named {name!r}. Accounts: {names or 'none'}")

    @property
    def docs(self) -> Docs:
        if "docs" not in self.cache:
            self.cache["docs"] = Docs(self.web)
        return self.cache["docs"]

    async def all_items(self, path: str, params: dict[str, Any] | None = None) -> list[Any]:
        """Every item of a page-numbered list, up to CLOUDFLARE_MAX_ITEMS."""
        listed = await self.client.list_pages(path, params, all_pages=True, max_items=self.config.max_items)
        return listed["items"]

    async def all_zones(self) -> list[dict[str, Any]]:
        if "zones" not in self.cache:
            self.cache["zones"] = await self.all_items("/zones", {"per_page": 50})
        return self.cache["zones"]

    def require_writes(self, what: str) -> None:
        if self.config.read_only:
            raise PermissionError(f"{what} is blocked: the server is read-only (CLOUDFLARE_READ_ONLY)")

    def require_destructive(self, what: str) -> None:
        if not self.config.allow_destructive:
            raise PermissionError(
                f"{what} is switched off. Set CLOUDFLARE_ALLOW_DESTRUCTIVE=true in the server's env "
                "to allow deletes and purge-everything."
            )

    @staticmethod
    def pick(args: dict[str, Any], *names: str) -> dict[str, Any]:
        return {n: args[n] for n in names if args.get(n) is not None}
