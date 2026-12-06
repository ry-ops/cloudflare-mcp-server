import re
from pathlib import Path

from cloudflare_mcp_server.agent_card import build_card, render
from cloudflare_mcp_server.tools import ALL_SPECS

ROOT = Path(__file__).resolve().parent.parent


def test_card_matches_registry():
    card = build_card()
    names = [op["name"] for skill in card["skills"] for op in skill["operations"]]
    assert sorted(names) == sorted(s.name for s in ALL_SPECS)
    assert card["tool_count"] == len(ALL_SPECS)


def test_committed_card_is_current():
    # Regenerate with: uv run python -m cloudflare_mcp_server.agent_card
    committed = (ROOT / "agent-card.json").read_text(encoding="utf-8")
    assert committed == render(), "agent-card.json is stale; regenerate it"


def test_version_matches_pyproject():
    # tomllib needs Python 3.11; the project supports 3.10.
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    version = re.search(r'^version = "([^"]+)"', text, re.MULTILINE).group(1)
    assert build_card()["version"] == version


def test_names_are_unique():
    names = [s.name for s in ALL_SPECS]
    assert len(names) == len(set(names))
