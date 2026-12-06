import httpx
import pytest
import respx

from cloudflare_mcp_server import CloudflareMCPServer, Config
from cloudflare_mcp_server.web import WebClient

API = "https://api.cloudflare.com/client/v4"
ZONE_ID = "023e105f4ecef8ad9ca31a8372d0c353"
ACCOUNT_ID = "01a7362d577a6c3019a474fd6f485823"


def ok(result=None, **extra):
    return httpx.Response(
        200, json={"success": True, "errors": [], "messages": [], "result": result, **extra}
    )


@pytest.fixture
def api():
    with respx.mock(base_url=API, assert_all_called=False) as router:
        yield router


@pytest.fixture
def make_server(api):
    def build(**overrides):
        cfg = Config(api_token="test-token", **{"account_id": ACCOUNT_ID, **overrides})
        return CloudflareMCPServer(
            config=cfg, http=httpx.AsyncClient(), web=WebClient(httpx.AsyncClient(), use_disk=False)
        )

    return build
