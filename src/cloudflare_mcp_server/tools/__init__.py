"""All tools, in the order clients list them."""

from __future__ import annotations

from ..registry import ToolSpec
from . import account, analytics, api, cache, dns, graphql, kv, zones

ALL_SPECS: list[ToolSpec] = [
    *account.SPECS,
    *api.SPECS,
    *graphql.SPECS,
    *zones.SPECS,
    *dns.SPECS,
    *cache.SPECS,
    *kv.SPECS,
    *analytics.SPECS,
]
