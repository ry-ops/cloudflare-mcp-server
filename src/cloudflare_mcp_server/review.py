"""Review engine: checks that read the account and return findings.

A check never changes anything. Each finding has a stable id, a severity, the resource, the
evidence, why it matters, the call that would fix it (never run here) and a docs link. A check
that can't run (a missing token permission, say) is reported as skipped, not as a failure.
"""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from .client import CloudflareAPIError
from .context import Context

SEVERITIES = ("critical", "high", "medium", "low", "info")
RANK = {s: i for i, s in enumerate(SEVERITIES)}
PENALTY = {"critical": 25, "high": 10, "medium": 4, "low": 1, "info": 0}
DOCS = "https://developers.cloudflare.com"


@dataclass
class Finding:
    id: str
    severity: str
    resource: str
    evidence: str
    why: str
    fix: dict[str, Any] | str | None = None
    docs: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out = {
            "id": self.id,
            "severity": self.severity,
            "resource": self.resource,
            "evidence": self.evidence,
            "why": self.why,
        }
        if self.fix:
            out["fix"] = self.fix
        if self.docs:
            out["docs"] = DOCS + self.docs if self.docs.startswith("/") else self.docs
        return out


def ignored(rules: frozenset[str], finding_id: str, resource: str) -> bool:
    """An ignore rule is a check id (dns.caa_missing), a prefix (dns.*), or id@part-of-resource."""
    for rule in rules:
        check, _, where = rule.partition("@")
        if check.endswith("*"):
            hit = finding_id.startswith(check[:-1])
        else:
            hit = finding_id == check
        if hit and (not where or where in resource):
            return True
    return False


@dataclass
class Review:
    ctx: Context
    scope: str
    findings: list[Finding] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    ignored_count: int = 0

    def add(
        self,
        finding_id: str,
        severity: str,
        resource: str,
        evidence: str,
        why: str,
        fix: Any = None,
        docs: str | None = None,
    ) -> None:
        if ignored(self.ctx.config.review_ignore, finding_id, resource):
            self.ignored_count += 1
            return
        self.findings.append(Finding(finding_id, severity, resource, evidence, why, fix, docs))

    async def run(self, name: str, check: Callable[[], Awaitable[Any]], permission: str | None = None) -> Any:
        """Run one check; a check that can't read what it needs is recorded as skipped."""
        self.checks.append(name)
        try:
            return await check()
        except CloudflareAPIError as e:
            entry: dict[str, Any] = {"check": name, "reason": str(e)}
            needs = e.needed_permissions or ([permission] if permission and e.status in (401, 403) else None)
            if needs:
                entry["token_needs_one_of"] = needs
            self.skipped.append(entry)
        except (httpx.HTTPError, LookupError, ValueError, PermissionError) as e:
            self.skipped.append({"check": name, "reason": str(e) or type(e).__name__})
        return None

    def report(self, min_severity: str = "info", limit: int | None = None) -> dict[str, Any]:
        cutoff = RANK.get(min_severity, RANK["info"])
        kept = sorted(
            (f for f in self.findings if RANK[f.severity] <= cutoff),
            key=lambda f: (RANK[f.severity], f.id, f.resource),
        )
        counts = {s: sum(1 for f in self.findings if f.severity == s) for s in SEVERITIES}
        score = max(0, 100 - sum(PENALTY[f.severity] for f in self.findings))
        out: dict[str, Any] = {
            "scope": self.scope,
            "score": score,
            "counts": counts,
            "findings": [f.to_dict() for f in (kept[:limit] if limit else kept)],
            "checks_run": len(self.checks),
        }
        if limit and len(kept) > limit:
            out["more_findings"] = len(kept) - limit
        if self.skipped:
            out["skipped"] = self.skipped
        if self.ignored_count:
            out["ignored_by_CLOUDFLARE_REVIEW_IGNORE"] = self.ignored_count
        out["note"] = "Fixes are suggestions; nothing was changed. Confirm with the user before running one."
        return out


# ----- DNS lookups (patched in tests) -----


async def resolves(host: str, timeout: float = 3.0) -> bool | None:
    """True if the name resolves, False if it doesn't exist, None if the lookup itself failed."""
    loop = asyncio.get_running_loop()
    try:
        await asyncio.wait_for(loop.getaddrinfo(host, None), timeout)
        return True
    except socket.gaierror as e:
        gone = {socket.EAI_NONAME, getattr(socket, "EAI_NODATA", socket.EAI_NONAME)}
        return False if e.errno in gone else None
    except (asyncio.TimeoutError, OSError):
        return None


def _txt(record: dict[str, Any]) -> str:
    content = (record.get("content") or "").strip()
    if content.startswith('"') and content.endswith('"'):
        content = content[1:-1].replace('" "', "")
    return content


def _fix(method: str, path: str, body: Any = None) -> dict[str, Any]:
    fix: dict[str, Any] = {"tool": "cf_api_request", "method": method, "path": path}
    if body is not None:
        fix["body"] = body
    return fix
