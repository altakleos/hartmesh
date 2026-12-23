"""Which Slack app a stored block is for, and whether it is set up."""

import pytest

from app.channels.service import _channel_has_credentials
from app.channels.slack_app import SlackApp
from app.gateway.routers.channel_connections import _runtime_channel_configured

TOKENS = {"bot_token": "xoxb-made-up", "app_token": "xapp-made-up"}


@pytest.mark.parametrize("named", [{}, {"app": "own"}, {"app": None}, {"app": "something else"}], ids=["today's", "own", "null", "unknown"])
@pytest.mark.parametrize(
    ("block", "set_up", "credentials"),
    [
        (TOKENS, True, True),
        (TOKENS | {"team_id": "T1"}, True, True),
        ({"bot_token": "xoxb-made-up"}, False, True),
        ({"app_token": "xapp-made-up"}, False, True),
        ({"bot_token": " ", "app_token": ""}, False, False),
        ({"bot_token": None, "app_token": None}, False, False),
        ({"team_id": "T1"}, False, False),
        ({}, False, False),
    ],
)
def test_a_block_that_does_not_say_provider_is_the_companys_own_app(named, block, set_up, credentials):
    block = {"enabled": True} | block | named
    app = SlackApp.of(block)
    assert (app.origin, app.set_up, app.has_credentials) == ("own", set_up, credentials)
    assert _runtime_channel_configured("slack", {"slack": block}) is set_up
    assert _channel_has_credentials("slack", block) is credentials


@pytest.mark.parametrize(
    ("block", "set_up"),
    [
        ({"team_id": "T1", "bot_token": "xoxb-made-up"}, True),
        # Slack has taken the app out of the workspace: the token is gone, the company stays set up.
        ({"team_id": "T1"}, True),
        ({"bot_token": "xoxb-made-up"}, False),
        # Keys that a configuration file brings in do not make it set up.
        (TOKENS, False),
        ({"team_id": " "}, False),
        ({"team_id": None}, False),
    ],
)
def test_the_providers_app_is_set_up_with_a_workspace(block, set_up):
    block = {"enabled": True, "app": "provider"} | block
    app = SlackApp.of(block)
    assert (app.origin, app.set_up, app.has_credentials) == ("provider", set_up, set_up)
    assert _runtime_channel_configured("slack", {"slack": block}) is set_up
    assert _channel_has_credentials("slack", block) is set_up


def test_a_block_that_is_switched_off_in_the_settings_is_not_configured():
    assert not _runtime_channel_configured("slack", {"slack": {"app": "provider", "team_id": "T1"}})


def test_other_apps_do_not_know_of_the_two_ways():
    block = {"enabled": True, "app": "provider", "team_id": "T1"}
    assert not _runtime_channel_configured("discord", {"discord": block})
    assert not _channel_has_credentials("discord", block)
