"""All tools, in the order clients list them."""

from __future__ import annotations

from ..registry import ToolSpec
from . import account, analytics, cache, dns, kv, zones

ALL_SPECS: list[ToolSpec] = [
    *account.SPECS,
    *zones.SPECS,
    *dns.SPECS,
    *cache.SPECS,
    *kv.SPECS,
    *analytics.SPECS,
]
