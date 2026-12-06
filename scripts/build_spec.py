"""Refresh the bundled Cloudflare OpenAPI spec and print what changed.

    uv run python scripts/build_spec.py            # download from cloudflare/api-schemas
    uv run python scripts/build_spec.py spec.json  # or use a local file

Writes src/cloudflare_mcp_server/data/openapi.json.gz (minified) and prints a Markdown summary of
added, removed and newly deprecated operations, used as the body of the weekly refresh PR.
"""

from __future__ import annotations

import gzip
import json
import sys
import urllib.request
from pathlib import Path

SOURCE = "https://raw.githubusercontent.com/cloudflare/api-schemas/main/openapi.json"
TARGET = Path(__file__).resolve().parent.parent / "src/cloudflare_mcp_server/data/openapi.json.gz"
METHODS = ("get", "post", "put", "patch", "delete")


def operations(spec: dict) -> dict[str, bool]:
    """{"GET /path": deprecated} for every operation."""
    out = {}
    for path, item in spec.get("paths", {}).items():
        for method in METHODS:
            op = item.get(method)
            if isinstance(op, dict):
                out[f"{method.upper()} {path}"] = bool(op.get("deprecated"))
    return out


def main() -> None:
    if len(sys.argv) > 1:
        raw = Path(sys.argv[1]).read_bytes()
    else:
        with urllib.request.urlopen(SOURCE, timeout=120) as response:  # noqa: S310 (fixed https URL)
            raw = response.read()
    new = json.loads(raw)
    if not new.get("paths"):
        sys.exit("The downloaded spec has no paths; not writing it.")
    old = json.loads(gzip.decompress(TARGET.read_bytes())) if TARGET.exists() else {"paths": {}}
    before, after = operations(old), operations(new)
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    deprecated = sorted(k for k in after if after[k] and not before.get(k, False) and k in before)

    TARGET.parent.mkdir(parents=True, exist_ok=True)
    minified = json.dumps(new, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    # mtime=0 keeps the file byte-identical when the spec hasn't changed.
    TARGET.write_bytes(gzip.compress(minified, compresslevel=9, mtime=0))

    print(
        f"**{len(after):,} operations** ({len(added)} added, {len(removed)} removed, "
        f"{len(deprecated)} newly deprecated)\n"
    )
    for title, items in (("Added", added), ("Removed", removed), ("Newly deprecated", deprecated)):
        if items:
            print(f"<details><summary>{title} ({len(items)})</summary>\n")
            print("\n".join(f"- `{i}`" for i in items[:300]))
            if len(items) > 300:
                print(f"- … and {len(items) - 300} more")
            print("\n</details>\n")


if __name__ == "__main__":
    main()
