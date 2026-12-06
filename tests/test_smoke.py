"""The package imports, and the server constructs (B1: the mcp 2.x API)."""

import subprocess
import sys

import cloudflare_mcp_server
from cloudflare_mcp_server import CloudflareMCPServer


def test_module_exposes_entrypoint():
    assert callable(cloudflare_mcp_server.main)


def test_server_constructs_with_the_installed_mcp():
    # v1.0.0 crashed here on mcp 2.x: 'Server' object has no attribute 'list_tools'.
    server = CloudflareMCPServer("token")
    assert {t.name for t in server.list_tools()} >= {"list_zones", "get_zone_analytics"}


def test_main_without_token_exits_with_a_message():
    run = subprocess.run(
        [sys.executable, "-m", "cloudflare_mcp_server"],
        env={"PATH": ""},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert run.returncode == 1
    assert "CLOUDFLARE_API_TOKEN is not set" in run.stderr
