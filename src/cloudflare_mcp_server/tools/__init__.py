"""All tools, in the order clients list them."""

from __future__ import annotations

from ..registry import ToolSpec
from . import (
    account,
    analytics,
    api,
    cache,
    dns,
    docs,
    graphql,
    kv,
    platform,
    project,
    review,
    security,
    storage,
    workers,
    zones,
)

ALL_SPECS: list[ToolSpec] = [
    *account.SPECS,
    *api.SPECS,
    *graphql.SPECS,
    *docs.SPECS,
    *zones.SPECS,
    *dns.SPECS,
    *security.SPECS,
    *cache.SPECS,
    *analytics.SPECS,
    *workers.SPECS,
    *kv.SPECS,
    *storage.SPECS,
    *platform.SPECS,
    *review.SPECS,
    *project.SPECS,
]

TOOLSETS = frozenset(s.group for s in ALL_SPECS)
