"""What the operator reads of the provider's Slack app: whose app is used, its state, and what still has to leave."""

import json
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from support.provider_app import ADDRESS
from support.slack_adding import SLACK
from support.slack_adding import adding as adding
from support.slack_app import DAY
from support.slack_app_company import OWN
from support.slack_app_company import company as company
from test_channel_runtime_config_db_store import _cipher

from app.channels import slack_app_changes as changes
from deerflow.config import credentials_key
from deerflow.persistence.channel_app_tokens import ChannelAppTokenRow
from deerflow.persistence.service_connections.model import ProviderAppRow

pytestmark = pytest.mark.asyncio

OFFERED = f"chat app slack: the provider's app is offered (tested {DAY})"
NOW = datetime(2026, 12, 3, 9, 30, tzinfo=UTC)
SAID = {"state": "open", "state_at": NOW.isoformat()}
SAID_LINE = f"; the sign-in service last said open at {NOW.isoformat()}"


@pytest.fixture(autouse=True)
def key(company, monkeypatch):
    monkeypatch.setattr(credentials_key, "get_credentials_cipher", lambda: company.store._cipher)


def _slack(here):
    """The row and the line, as in the command and at a start."""
    report = here.service.status()["sign_in_service"]
    text = json.dumps(report)
    assert not any(bot in text for bot in here.bots)
    here.answers.append(text)
    [line] = [line for line in report["lines"] if line.startswith("chat app slack")]
    [row] = report["chat_apps"]
    assert (row.pop("app"), row.pop("verified"), row.pop("offered")) in {("slack", DAY, True), ("slack", None, False)}
    return row, line


async def _add(here, team="T1"):
    await here.add(team)
    here.company.change(ProviderAppRow, state_at=None)
    here.company.put(ProviderAppRow(app="slack", state="open", state_at=NOW))


async def test_from_the_first_app_to_the_last_workspace(adding):
    assert _slack(adding) == ({}, OFFERED)
    adding.company.store.set_provider_config("slack", dict(OWN))
    assert _slack(adding) == ({"in_use": "own"}, OFFERED + "; the company uses its own app")
    await _add(adding)
    used = SAID | {"in_use": "provider", "workspace": "T1", "removed": False}
    assert _slack(adding) == (used, OFFERED + SAID_LINE + "; the company uses it in workspace T1")
    await _add(adding, "T2")
    waiting = {"leaving": ["T1"], "not_left": []}
    assert _slack(adding) == (used | {"workspace": "T2"} | waiting, OFFERED + SAID_LINE + "; the company uses it in workspace T2; still to be taken out of 1 workspace (T1)")
    changes.mark_removed(adding.company.store, adding.company.block["added"])
    assert _slack(adding) == (used | {"workspace": "T2", "removed": True} | waiting, OFFERED + SAID_LINE + "; the company uses it in workspace T2, but it was removed in Slack; still to be taken out of 1 workspace (T1)")
    changes.disconnect(adding.company.store, adding.company.block["added"], "dora")
    assert _slack(adding) == (SAID | waiting, OFFERED + SAID_LINE + "; still to be taken out of 1 workspace (T1)")


async def test_a_workspace_that_the_service_does_not_let_go_is_named(adding):
    await _add(adding)
    await _add(adding, "T2")
    await _add(adding, "T3")
    adding.company.change(ChannelAppTokenRow, tried_at=None)
    with adding.company.sessions.begin() as session:
        session.execute(sa.update(ChannelAppTokenRow).where(ChannelAppTokenRow.team_id == "T1").values(tried_at=datetime.now(UTC) - timedelta(minutes=1)))
    row, line = _slack(adding)
    assert (row["leaving"], row["not_left"]) == (["T1", "T2"], ["T1"])
    assert line.endswith("; still to be taken out of 2 workspaces (T1, T2); the sign-in service was asked and has not confirmed it for T1")


async def test_a_pack_that_has_lost_the_app_does_not_hide_that_it_is_used(adding):
    await _add(adding)
    adding.install(shared="absent")
    row, line = _slack(adding)
    assert row["in_use"] == "provider" and line == "chat app slack: the pack does not have the provider's app any more" + SAID_LINE + "; the company uses it in workspace T1"
    changes.disconnect(adding.company.store, adding.company.block["added"], "dora")
    assert not [line for line in adding.service.status()["sign_in_service"]["lines"] if "slack" in line]


async def test_without_the_key_the_rest_is_still_told(adding, monkeypatch):
    await _add(adding)

    def lost():
        raise credentials_key.CredentialsKeyError("no key")

    monkeypatch.setattr(credentials_key, "get_credentials_cipher", lost)
    assert _slack(adding) == (SAID | {"in_use": None}, OFFERED + SAID_LINE + "; whose app the company uses cannot be read here")


@pytest.mark.parametrize("pack", [{}, {"shared": "absent", "address": None}], ids=["offered", "a pack without it"])
async def test_a_company_that_never_chose_the_providers_app_gets_no_new_error(adding, monkeypatch, caplog, pack):
    """Its keys are not opened to tell whose app it is, so a key that cannot open them is not reported once more."""
    adding.company.store.set_provider_config("slack", dict(OWN))
    monkeypatch.setattr(credentials_key, "get_credentials_cipher", _cipher)
    adding.install(**pack)
    caplog.clear()
    adding.service.startup()
    assert not [record for record in caplog.records if record.levelname == "ERROR"]
    if not pack:
        assert _slack(adding) == ({"in_use": "own"}, OFFERED + "; the company uses its own app")


async def test_an_own_app_after_the_providers_is_the_own_app(adding):
    """The last choice still names the provider's where that was not offered any more when the keys were saved."""
    await _add(adding)
    changes.disconnect(adding.company.store, adding.company.block["added"], "dora")
    adding.install(shared="absent")
    adding.company.store.set_provider_config("slack", dict(OWN))
    assert adding.company.choice[0] == "provider"
    assert not [line for line in adding.service.status()["sign_in_service"]["lines"] if "slack" in line]
    adding.install()
    assert _slack(adding) == (SAID | {"in_use": "own"}, OFFERED + SAID_LINE + "; the company uses its own app")


async def test_a_disconnect_that_got_no_answer_is_no_workspace_that_is_left_over(adding):
    await _add(adding)
    adding.signer.lost.add("leave")
    assert (await adding.ask("DELETE", SLACK)).status_code == 502
    assert _slack(adding) == (SAID | {"in_use": "provider", "workspace": "T1", "removed": False}, OFFERED + SAID_LINE + "; the company uses it in workspace T1")


async def test_it_is_among_the_lines_of_a_start(adding, caplog):
    await _add(adding)
    adding.install(address=ADDRESS)
    adding.service.startup()
    assert f"connections: {_slack(adding)[1]}" in [record.getMessage() for record in caplog.records]
