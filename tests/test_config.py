import pytest

from cloudflare_mcp_server.config import Config, enabled_from, read_only_from


@pytest.mark.parametrize("value", [None, "", "false", "0", "no", "off", " FALSE "])
def test_read_only_off(value):
    assert read_only_from(value) is False


@pytest.mark.parametrize("value", ["true", "1", "yes", "ture", "flase", "anything"])
def test_read_only_fails_closed(value):
    # A typo must not turn writes on.
    assert read_only_from(value) is True


@pytest.mark.parametrize("value", ["true", "1", "yes", "on", " True "])
def test_destructive_on(value):
    assert enabled_from(value) is True


@pytest.mark.parametrize("value", [None, "", "false", "ture", "2", "y"])
def test_destructive_fails_closed(value):
    assert enabled_from(value) is False


def test_from_env():
    cfg = Config.from_env(
        {"CLOUDFLARE_API_TOKEN": " t ", "CLOUDFLARE_ACCOUNT_ID": "a", "CLOUDFLARE_MAX_ITEMS": "50"}
    )
    assert (cfg.api_token, cfg.account_id, cfg.read_only, cfg.allow_destructive, cfg.max_items) == (
        "t",
        "a",
        False,
        False,
        50,
    )


def test_from_env_errors():
    with pytest.raises(ValueError, match="CLOUDFLARE_API_TOKEN"):
        Config.from_env({})
    with pytest.raises(ValueError, match="CLOUDFLARE_MAX_ITEMS"):
        Config.from_env({"CLOUDFLARE_API_TOKEN": "t", "CLOUDFLARE_MAX_ITEMS": "lots"})
