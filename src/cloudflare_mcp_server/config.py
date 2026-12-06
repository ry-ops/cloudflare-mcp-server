"""Settings, read from environment variables.

The switches fail closed: a value that isn't clearly "off" turns read-only mode on, and only a
value that is clearly "on" allows destructive calls. A typo can't turn on writes or deletes.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass

OFF = frozenset({"", "0", "false", "no", "off"})
ON = frozenset({"1", "true", "yes", "on"})

DEFAULT_MAX_ITEMS = 1000
DEFAULT_MAX_OUTPUT_CHARS = 80_000


def read_only_from(value: str | None) -> bool:
    """CLOUDFLARE_READ_ONLY: unset means off; anything other than a clear "off" means on."""
    if value is None:
        return False
    return value.strip().lower() not in OFF


def enabled_from(value: str | None) -> bool:
    """CLOUDFLARE_ALLOW_DESTRUCTIVE: on only for a clear "on" value."""
    return value is not None and value.strip().lower() in ON


def _int_from(name: str, value: str | None, default: int) -> int:
    if value is None or not value.strip():
        return default
    try:
        number = int(value)
    except ValueError:
        raise ValueError(f"{name} must be a whole number, got {value!r}") from None
    if number < 1:
        raise ValueError(f"{name} must be at least 1, got {number}")
    return number


@dataclass(frozen=True)
class Config:
    api_token: str
    account_id: str | None = None
    read_only: bool = False
    allow_destructive: bool = False
    max_items: int = DEFAULT_MAX_ITEMS
    max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS
    # None means every toolset.
    toolsets: frozenset[str] | None = None
    # Review checks to silence: ids, prefixes (dns.*) or id@resource-part.
    review_ignore: frozenset[str] = frozenset()
    # Folders project_inspect may read; empty means the home folder.
    project_roots: tuple[str, ...] = ()

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Config:
        env = os.environ if env is None else env
        token = (env.get("CLOUDFLARE_API_TOKEN") or "").strip()
        if not token:
            raise ValueError(
                "CLOUDFLARE_API_TOKEN is not set. Create a token at "
                "https://dash.cloudflare.com/profile/api-tokens and pass it in the server's env."
            )
        raw_sets = (env.get("CLOUDFLARE_TOOLSETS") or "").strip().lower()
        toolsets = (
            None
            if raw_sets in ("", "all")
            else frozenset(s.strip() for s in raw_sets.split(",") if s.strip())
        )
        review_ignore = frozenset(
            s.strip() for s in (env.get("CLOUDFLARE_REVIEW_IGNORE") or "").split(",") if s.strip()
        )
        roots_raw = env.get("CLOUDFLARE_PROJECT_ROOTS") or ""
        project_roots = tuple(r.strip() for r in re.split(r"[,:]", roots_raw) if r.strip())
        return cls(
            project_roots=project_roots,
            review_ignore=review_ignore,
            toolsets=toolsets,
            api_token=token,
            account_id=(env.get("CLOUDFLARE_ACCOUNT_ID") or "").strip() or None,
            read_only=read_only_from(env.get("CLOUDFLARE_READ_ONLY")),
            allow_destructive=enabled_from(env.get("CLOUDFLARE_ALLOW_DESTRUCTIVE")),
            max_items=_int_from("CLOUDFLARE_MAX_ITEMS", env.get("CLOUDFLARE_MAX_ITEMS"), DEFAULT_MAX_ITEMS),
            max_output_chars=_int_from(
                "CLOUDFLARE_MAX_OUTPUT_CHARS",
                env.get("CLOUDFLARE_MAX_OUTPUT_CHARS"),
                DEFAULT_MAX_OUTPUT_CHARS,
            ),
        )
