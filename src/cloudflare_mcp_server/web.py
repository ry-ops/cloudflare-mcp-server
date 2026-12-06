"""Fetching public Cloudflare pages (docs, changelog) with a small disk cache.

This client never sends the API token: it is separate from the API client on purpose.
"""

from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

ALLOWED_HOSTS = frozenset({"developers.cloudflare.com"})
USER_AGENT = "cloudflare-mcp-server (docs reader)"


def cache_dir() -> Path:
    base = os.environ.get("CLOUDFLARE_CACHE_DIR") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "cloudflare-mcp-server"
    )
    return Path(base)


class WebClient:
    def __init__(self, http: httpx.AsyncClient | None = None, *, use_disk: bool = True) -> None:
        self._own = http is None
        self.http = http or httpx.AsyncClient(
            timeout=30.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}
        )
        self.use_disk = use_disk
        self._memory: dict[str, tuple[float, str]] = {}

    async def aclose(self) -> None:
        if self._own:
            await self.http.aclose()

    @staticmethod
    def check_url(url: str) -> str:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
            raise ValueError(f"Only https://developers.cloudflare.com pages can be read, not {url!r}")
        return url

    def _path(self, url: str) -> Path:
        return cache_dir() / (hashlib.sha256(url.encode()).hexdigest()[:32] + ".txt")

    async def get_text(self, url: str, *, ttl: float = 86400) -> str:
        """GET a page, cached in memory and on disk for ttl seconds."""
        self.check_url(url)
        now = time.time()
        hit = self._memory.get(url)
        if hit and now - hit[0] < ttl:
            return hit[1]
        path = self._path(url)
        if self.use_disk:
            try:
                if now - path.stat().st_mtime < ttl:
                    text = path.read_text(encoding="utf-8")
                    self._memory[url] = (now, text)
                    return text
            except OSError:
                pass
        response = await self.http.get(url)
        if response.status_code == 404:
            raise LookupError(f"No page at {url}")
        response.raise_for_status()
        text = response.text
        self._memory[url] = (now, text)
        if self.use_disk:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            except OSError:
                pass  # the cache is a nicety
        return text
