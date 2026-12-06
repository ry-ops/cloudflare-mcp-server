"""A small async client for the Cloudflare API v4 envelope and the GraphQL Analytics API."""

from __future__ import annotations

import asyncio
from collections import deque
from typing import Any

import httpx

from .guard import CURRENT_TOOL, AuditLog, ProtectedError, Protector

API_BASE = "https://api.cloudflare.com/client/v4"
USER_AGENT = "cloudflare-mcp-server"

# Wait at most this long for a Retry-After before giving up on a 429.
MAX_RETRY_WAIT = 30.0
RETRY_STATUSES_ANY = frozenset({429})
RETRY_STATUSES_GET = frozenset({502, 503, 504})


class CloudflareAPIError(Exception):
    """A failed API call, with Cloudflare's own error codes and messages."""

    def __init__(
        self,
        status: int,
        errors: list[dict[str, Any]] | None = None,
        *,
        method: str = "",
        path: str = "",
        messages: list[dict[str, Any]] | None = None,
        body: str | None = None,
    ) -> None:
        self.status = status
        self.errors = [_error_entry(e) for e in (errors or [])]
        self.messages = messages or []
        self.method = method
        self.path = path
        self.body = body
        # Set by callers that know the operation: the token permission groups that can call it.
        self.needed_permissions: list[str] = []
        super().__init__(self._summary())

    @property
    def codes(self) -> list[int]:
        return [e["code"] for e in self.errors if isinstance(e.get("code"), int)]

    def _summary(self) -> str:
        where = f" on {self.method} {self.path}" if self.method else ""
        if self.errors:
            detail = "; ".join(
                f"[{e['code']}] {e['message']}" if e.get("code") is not None else str(e["message"])
                for e in self.errors
            )
        elif self.body:
            detail = self.body
        else:
            detail = "no error details in the response"
        return f"Cloudflare API {self.status}{where}: {detail}"

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"error": str(self), "status": self.status}
        if self.errors:
            out["errors"] = self.errors
        if self.method:
            out["request"] = f"{self.method} {self.path}"
        if self.needed_permissions:
            out["token_needs_one_of"] = self.needed_permissions
        return out


def _error_entry(e: Any) -> dict[str, Any]:
    if isinstance(e, dict):
        entry = {"code": e.get("code"), "message": e.get("message") or str(e)}
        chain = e.get("error_chain")
        if chain:
            entry["error_chain"] = [_error_entry(c) for c in chain]
        return entry
    return {"code": None, "message": str(e)}


def _clean(params: dict[str, Any] | None) -> dict[str, Any] | None:
    if not params:
        return None
    out = {}
    for k, v in params.items():
        if v is None:
            continue
        out[k] = ("true" if v else "false") if isinstance(v, bool) else v
    return out or None


def _retry_after(response: httpx.Response, attempt: int) -> float:
    header = response.headers.get("retry-after")
    try:
        wait = float(header) if header else 2.0**attempt
    except ValueError:
        wait = 2.0**attempt
    return min(max(wait, 0.0), MAX_RETRY_WAIT)


class RateLimiter:
    """At most `limit` requests in any `window` seconds (Cloudflare allows 1,200 per 5 minutes)."""

    def __init__(self, limit: int, window: float = 300.0) -> None:
        self.limit = limit
        self.window = window
        self._sent: deque[float] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        if self.limit <= 0:
            return
        async with self._lock:
            loop = asyncio.get_running_loop()
            while True:
                now = loop.time()
                while self._sent and now - self._sent[0] >= self.window:
                    self._sent.popleft()
                if len(self._sent) < self.limit:
                    self._sent.append(now)
                    return
                await asyncio.sleep(self.window - (now - self._sent[0]) + 0.01)


class CloudflareClient:
    def __init__(
        self,
        api_token: str,
        *,
        http: httpx.AsyncClient | None = None,
        base_url: str = API_BASE,
        max_retries: int = 3,
        rate_limit: int = 0,
        protector: Protector | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        self._token = api_token
        self.limiter = RateLimiter(rate_limit)
        self.protector = protector
        self.audit = audit
        self._own_http = http is None
        self.http = http or httpx.AsyncClient(timeout=30.0)
        self.base_url = base_url.rstrip("/")
        self.max_retries = max_retries

    async def aclose(self) -> None:
        if self._own_http:
            await self.http.aclose()

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._token}", "User-Agent": USER_AGENT}
        if extra:
            headers.update(extra)
        return headers

    async def send(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        content: bytes | str | None = None,
        files: Any = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """Send one request, retrying 429s (and 5xx on GET). Raises CloudflareAPIError on failure."""
        method = method.upper()
        url = f"{self.base_url}{path}"
        current = CURRENT_TOOL.get()
        is_write = method != "GET" and current is not None and current[1] and path != "/graphql"
        if is_write and self.protector:
            try:
                await self.protector.check(self, method, path, json)
            except ProtectedError as e:
                if self.audit:
                    self.audit.write(
                        tool=current[0], method=method, path=path, outcome="refused", reason=str(e)
                    )
                raise
        attempt = 0
        while True:
            await self.limiter.acquire()
            response = await self.http.request(
                method,
                url,
                params=_clean(params),
                json=json,
                content=content,
                files=files,
                headers=self._headers(headers),
            )
            retryable = response.status_code in RETRY_STATUSES_ANY or (
                method == "GET" and response.status_code in RETRY_STATUSES_GET
            )
            if retryable and attempt < self.max_retries:
                await asyncio.sleep(_retry_after(response, attempt))
                attempt += 1
                continue
            if is_write and self.audit:
                self.audit.write(
                    tool=current[0],
                    method=method,
                    path=path,
                    status=response.status_code,
                    outcome="ok" if response.status_code < 400 else "error",
                )
            if response.status_code >= 400:
                raise self._error(response, method, path)
            return response

    def _error(self, response: httpx.Response, method: str, path: str) -> CloudflareAPIError:
        errors: list[dict[str, Any]] = []
        messages: list[dict[str, Any]] = []
        body = None
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            errors = payload.get("errors") or []
            messages = payload.get("messages") or []
        if not errors:
            body = (response.text or "").strip()[:500] or None
        return CloudflareAPIError(
            response.status_code, errors, method=method, path=path, messages=messages, body=body
        )

    async def request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        """Send a request and return the v4 envelope ({success, errors, messages, result, ...})."""
        response = await self.send(method, path, **kwargs)
        try:
            payload = response.json()
        except ValueError:
            raise CloudflareAPIError(
                response.status_code,
                method=method.upper(),
                path=path,
                body=f"expected JSON, got {response.headers.get('content-type', 'no content type')}",
            ) from None
        if isinstance(payload, dict) and payload.get("success") is False:
            raise CloudflareAPIError(
                response.status_code,
                payload.get("errors") or [],
                method=method.upper(),
                path=path,
                messages=payload.get("messages"),
            )
        return payload if isinstance(payload, dict) else {"result": payload}

    async def get_result(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return (await self.request("GET", path, params=params)).get("result")

    async def list_pages(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        all_pages: bool = False,
        max_items: int = 1000,
    ) -> dict[str, Any]:
        """A page-numbered list. With all_pages, keep reading pages up to max_items items."""
        params = dict(params or {})
        envelope = await self.request("GET", path, params=params)
        items = list(envelope.get("result") or [])
        info = envelope.get("result_info") or {}
        pages_read = 1
        if all_pages:
            page = int(params.get("page") or info.get("page") or 1)
            total_pages = int(info.get("total_pages") or 1)
            while page < total_pages and len(items) < max_items:
                page += 1
                envelope = await self.request("GET", path, params={**params, "page": page})
                items.extend(envelope.get("result") or [])
                info = envelope.get("result_info") or info
                pages_read += 1
        return _list_result(items, info, max_items, pages_read)

    async def list_cursor(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        all_pages: bool = False,
        max_items: int = 1000,
    ) -> dict[str, Any]:
        """A cursor-paged list (result_info.cursor), such as KV keys."""
        params = dict(params or {})
        envelope = await self.request("GET", path, params=params)
        items = list(envelope.get("result") or [])
        info = envelope.get("result_info") or {}
        pages_read = 1
        while all_pages and info.get("cursor") and len(items) < max_items:
            envelope = await self.request("GET", path, params={**params, "cursor": info["cursor"]})
            items.extend(envelope.get("result") or [])
            info = envelope.get("result_info") or {}
            pages_read += 1
        return _list_result(items, info, max_items, pages_read)

    async def graphql(self, query: str, variables: dict[str, Any] | None = None) -> Any:
        """Run a GraphQL Analytics API query and return its data. Raises on GraphQL errors."""
        response = await self.send("POST", "/graphql", json={"query": query, "variables": variables or {}})
        payload = response.json()
        errors = payload.get("errors") if isinstance(payload, dict) else None
        if errors:
            raise CloudflareAPIError(
                response.status_code,
                [
                    {"code": (e.get("extensions") or {}).get("code"), "message": e.get("message")}
                    for e in errors
                ],
                method="POST",
                path="/graphql",
            )
        return payload.get("data") if isinstance(payload, dict) else payload


def _list_result(items: list[Any], info: dict[str, Any], max_items: int, pages_read: int) -> dict[str, Any]:
    truncated = len(items) > max_items
    items = items[:max_items]
    total = info.get("total_count")
    more = truncated or bool(info.get("cursor")) or (isinstance(total, int) and total > len(items))
    out: dict[str, Any] = {"count": len(items), "items": items, "more_available": more}
    if total is not None:
        out["total_count"] = total
    if info.get("cursor"):
        out["next_cursor"] = info["cursor"]
    if pages_read > 1:
        out["pages_read"] = pages_read
    if more:
        out["note"] = (
            "Not everything was returned. Pass all_pages: true to read more pages "
            f"(up to {max_items} items), or narrow the filters."
            if pages_read == 1
            else f"Stopped at {max_items} items (CLOUDFLARE_MAX_ITEMS). Narrow the filters to see the rest."
        )
    return out
