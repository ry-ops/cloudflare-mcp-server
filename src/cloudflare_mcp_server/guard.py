"""Write protection and the audit log. Both hook into every non-GET request the client sends
while a write tool runs, so they cover the dedicated tools and cf_api_request alike."""

from __future__ import annotations

import json
import os
import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .client import CloudflareClient

# (tool name, whether it is a write tool) for the call in progress.
CURRENT_TOOL: ContextVar[tuple[str, bool] | None] = ContextVar("CURRENT_TOOL", default=None)
ZONE_PATH = re.compile(r"^/zones/([0-9a-f]{32})(/|$)")
RECORD_PATH = re.compile(r"^/zones/([0-9a-f]{32})/dns_records/([0-9a-f]{32})$")


class ProtectedError(PermissionError):
    pass


@dataclass
class Protector:
    """Refuses writes that touch a name listed in CLOUDFLARE_PROTECTED."""

    entries: frozenset[str]
    _zone_names: dict[str, str] = field(default_factory=dict)

    def match(self, targets: set[str]) -> str | None:
        for entry in sorted(self.entries):
            for t in targets:
                if t == entry or (entry.startswith("*.") and (t.endswith(entry[1:]) or t == entry[2:])):
                    return entry
        return None

    async def _zone_name(self, client: CloudflareClient, zone_id: str) -> str | None:
        if zone_id not in self._zone_names:
            try:
                zone = await client.get_result(f"/zones/{zone_id}")
                self._zone_names[zone_id] = (zone or {}).get("name", "").lower()
            except Exception:  # noqa: BLE001 - unknown zone: nothing more to match
                self._zone_names[zone_id] = ""
        return self._zone_names[zone_id] or None

    async def _record_name(self, client: CloudflareClient, zone_id: str, record_id: str) -> str | None:
        try:
            rec = await client.get_result(f"/zones/{zone_id}/dns_records/{record_id}")
            return (rec or {}).get("name", "").lower() or None
        except Exception:  # noqa: BLE001
            return None

    async def targets(self, client: CloudflareClient, path: str, body: Any) -> set[str]:
        out = {seg.lower() for seg in path.strip("/").split("/") if seg}
        zone = ZONE_PATH.match(path)
        zone_name = await self._zone_name(client, zone.group(1)) if zone else None
        if zone_name:
            out.add(zone_name)
        record = RECORD_PATH.match(path)
        if record:
            name = await self._record_name(client, record.group(1), record.group(2))
            if name:
                out.add(name)

        def add_name(value: Any) -> None:
            if isinstance(value, str) and value:
                name = value.lower().rstrip(".")
                if zone_name and name in ("@", ""):
                    name = zone_name
                elif zone_name and not name.endswith(zone_name):
                    name = f"{name}.{zone_name}"
                out.add(name)

        if isinstance(body, dict):
            add_name(body.get("name"))
            add_name(body.get("hostname"))
            for key in ("script", "service", "bucket_name", "queue_name", "title"):
                if isinstance(body.get(key), str):
                    out.add(body[key].lower())
            if zone:
                for kind in ("posts", "patches", "puts", "deletes"):
                    for item in body.get(kind) or []:
                        if not isinstance(item, dict):
                            continue
                        add_name(item.get("name"))
                        if item.get("id"):
                            name = await self._record_name(client, zone.group(1), item["id"])
                            if name:
                                out.add(name)
        return out

    async def check(self, client: CloudflareClient, method: str, path: str, body: Any) -> None:
        if not self.entries:
            return
        hit = self.match(await self.targets(client, path, body))
        if hit:
            raise ProtectedError(
                f"{method} {path} touches {hit!r}, which is protected (CLOUDFLARE_PROTECTED). "
                "Change it in the dashboard, or remove it from CLOUDFLARE_PROTECTED."
            )


@dataclass
class AuditLog:
    """One JSON line per write: time, tool, method, path, status. Never bodies or headers."""

    path: Path

    def write(self, **entry: Any) -> None:
        line = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), **entry}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, default=str) + "\n")


def parse_protected(raw: str | None) -> frozenset[str]:
    return frozenset(e.strip().lower().rstrip(".") for e in (raw or "").split(",") if e.strip())
