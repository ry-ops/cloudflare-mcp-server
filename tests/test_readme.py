"""The README stays in step with the tool registry."""

import re
from pathlib import Path

from cloudflare_mcp_server.tools import ALL_SPECS

README = (Path(__file__).parent.parent / "README.md").read_text()


def test_every_tool_is_documented():
    missing = [s.name for s in ALL_SPECS if f"`{s.name}`" not in README]
    assert not missing, f"Add these tools to README.md: {missing}"


def test_tool_count_badge():
    badge = re.search(r"badge/tools-(\d+)-", README)
    assert badge and int(badge.group(1)) == len(ALL_SPECS)
    counts = re.search(r"Of the (\d+) tools, (\d+) only read", README)
    assert counts and int(counts.group(1)) == len(ALL_SPECS)
    assert int(counts.group(2)) == sum(s.read_only for s in ALL_SPECS)
