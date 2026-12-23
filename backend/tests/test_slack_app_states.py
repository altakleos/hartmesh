"""Every way Slack can stand while the provider has an app of its own: what each person is told, and whether the app runs."""

import asyncio
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker
from support.provider_app import SETTINGS, build
from support.slack_app import DAY, ready_to_sign_in, write_slack_pack
from support.slack_app_company import MARK, OWN, bot
from test_channel_connections_router import _non_admin_user, _user
from test_channel_pause_instances import _until
from test_channel_pause_instances import transports as transports
from test_channel_service_leader_lease import _round
from test_channel_switch_routes import SLACK
from test_channel_switch_routes import env as env
from test_slack_app_follow import NEW, WHO, Line, _accounts, _in_use, _quick, _started
from test_slack_app_follow import offered as offered

from app.channels import slack_app_changes as changes
from app.channels import slack_app_state
from app.channels.slack_line import DOWN_SECONDS
from app.gateway.refusals import refusal_handler
from app.gateway.routers import channel_connections as routes
from deerflow.agent_instances.contract import Refusal
from deerflow.mcp.service_connections import get_connection_store, set_connection_store
from deerflow.persistence.channel_runtime_configs import ChannelRuntimeConfigRow
from deerflow.persistence.channel_runtime_configs.switches import ChannelSwitchRow, set_switch
from deerflow.persistence.service_connections.model import ProviderAppRow

pytestmark = pytest.mark.asyncio

PROVIDER_APP = {"in_use": "provider", "state": "open", "tested": True, "own_offered": True, "workspace": {"id": "T1", "name": "Workspace T1"}, "removed": False, "kept": True, "back_keeps_accounts": True}
NO_APP = {"in_use": None, "state": "open", "tested": True, "own_offered": True, "workspace": None, "removed": False, "kept": False, "back_keeps_accounts": False}


def _word(offered, state):
    with sessionmaker(offered.env.sync).begin() as session:
        session.merge(ProviderAppRow(app="slack", state=state, state_at=datetime.now(UTC)))


def _long_ago(offered, service):
    """The app was changed and started more than a minute ago."""
    with sessionmaker(offered.env.sync).begin() as session:
        session.execute(sa.update(ChannelRuntimeConfigRow).values(updated_at=time.time() - DOWN_SECONDS))
        session.execute(sa.update(ChannelSwitchRow).values(changed_at=datetime.fromtimestamp(time.time() - DOWN_SECONDS, UTC)))
    service.running_since = time.monotonic() - DOWN_SECONDS


async def _told(offered, person=_user):
    answer = await offered.env.client(person).get("/api/channels/providers")
    assert answer.status_code == 200 and MARK not in answer.text
    return next((item for item in answer.json()["providers"] if item["provider"] == "slack"), None)


async def _member_reads_todays_words(offered, *, running):
    """Nothing of the two apps, and nobody's name."""
    item = await _told(offered, _non_admin_user)
    assert not {"shared_app", "reason", "unavailable_reason", "credential_values", "guide"} & item.keys()
    assert "provider's" not in str(item) and "Test Provider" not in str(item)
    assert (item["configured"], item["running"], item["connectable"], item["withdrawn"]) == (True, running, running, False)


async def _account(offered, person=_user):
    await offered.env.repo.upsert_connection(owner_user_id=str(person().id), provider="slack", external_account_id=f"U{person().id}", workspace_id="T1", status="connected")


async def _heeded(service, condition):
    for _ in range(3):
        await service.follow_config("slack")
        await asyncio.gather(*service._switch_actions.values())
    await _until(condition)


# --- the provider's app is in use ------------------------------------------------


@pytest.mark.parametrize("word", ["open", "stopped"])
async def test_in_use_and_up(offered, word):
    service = await _in_use(offered)
    try:
        _word(offered, word)
        await service.follow_config("slack")
        item = await _told(offered)
        assert item["shared_app"] == PROVIDER_APP | {"state": word}
        assert item["running"] and "reason" not in item and item["unavailable_reason"] is None
        assert item["credential_values"] == {}, "Not even that there is a token."
        await _member_reads_todays_words(offered, running=True)
        assert Line.events == [("start", bot().token)], "Stopped is only for those who come new."
    finally:
        await service.stop()


@pytest.mark.parametrize("accounts", [True, False])
async def test_the_provider_ended_the_app(offered, accounts):
    service = await _in_use(offered)
    if accounts:
        await _account(offered)
    before = await offered.block()
    try:
        _word(offered, "ended")
        told = await _told(offered)
        assert told["reason"] == "app-ended" and not told["running"], "Told at once, though this instance has yet to stop."
        await _heeded(service, lambda: not service._channels)
        assert Line.events == [("start", bot().token), ("stop", bot().token)]
        item = await _told(offered)
        assert item["shared_app"] == PROVIDER_APP | {"state": "ended", "back_keeps_accounts": not accounts} and item["reason"] == "app-ended"
        assert item["unavailable_reason"] == "HartMesh can't be used in Slack right now. " + ("Every account is kept. " if accounts else "") + "Ask your provider when it comes back."
        assert (item["configured"], item["switched_on"], item["connectable"]) == (True, True, False)
        await _member_reads_todays_words(offered, running=False)
        assert await offered.block() == before and len(await _accounts(offered)) == accounts
        await service.ensure_channel_ready("slack")
        assert len(Line.events) == 2, "No line, whoever asks."

        _word(offered, "open")
        await _heeded(service, lambda: service._transport_running("slack"))
        assert Line.events[2:] == [("start", bot().token)] and "reason" not in await _told(offered)
    finally:
        await service.stop()


async def test_ended_holds_over_a_restart_and_starts_nothing(offered):
    await offered.do(changes.add, bot())
    _word(offered, "ended")
    service = offered.single()
    offered.env.serve(service)
    await service.start()
    try:
        assert await service.follow_config("slack") is True
        assert Line.events == [] and not service._channels
        assert (await _told(offered))["reason"] == "app-ended"
    finally:
        await service.stop()


async def test_the_loop_hears_of_the_end_and_of_the_return(offered, monkeypatch):
    _quick(monkeypatch)
    service = await _in_use(offered)
    try:
        _word(offered, "ended")
        await _until(lambda: Line.events[1:] == [("stop", bot().token)])
        _word(offered, "open")
        await _until(lambda: Line.events[2:] == [("start", bot().token)])
    finally:
        await service.stop()


async def test_an_app_that_does_not_stop_when_it_ends_is_stopped_later(offered, monkeypatch):
    _quick(monkeypatch)
    service = await _in_use(offered)
    try:
        Line.stuck = True
        _word(offered, "ended")
        await asyncio.sleep(0.2)
        assert Line.events == [("start", bot().token)]
        Line.stuck = False
        await _until(lambda: Line.events[1:] == [("stop", bot().token)] and not service._channels)
    finally:
        Line.stuck = False
        await service.stop()


async def test_a_read_that_fails_changes_nothing(offered, monkeypatch):
    service = await _in_use(offered)
    try:
        with monkeypatch.context() as broken:
            broken.setattr("app.channels.service.provider_word", lambda catalog: (_ for _ in ()).throw(ConnectionError(MARK)))
            assert await service.follow_config("slack") is False
        assert service._transport_running("slack") and Line.events == [("start", bot().token)]
    finally:
        await service.stop()


@pytest.mark.parametrize("gone", ["settings", "pack"])
async def test_not_offered_any_more_is_like_ended_and_can_still_be_left(offered, tmp_path, monkeypatch, gone):
    """After a restart without the ID and secret, or with a pack that has no such app and no way for an own one."""
    await offered.own()
    await offered.do(changes.add, bot())
    await _account(offered)
    await _account(offered, _non_admin_user)
    before = get_connection_store()
    if gone == "settings":
        pack, settings, own = tmp_path / "pack", {}, True
    else:
        pack, settings, own = write_slack_pack(tmp_path / "another", verified=None), SETTINGS, False
    offered.env.config = offered.env.configured(root=pack, **ready_to_sign_in(monkeypatch, settings))
    offered.catalog = offered.env.config.channel_connections._catalog
    set_connection_store(build(pack, sessionmaker(offered.env.sync), settings=settings).store)
    service = offered.single()
    offered.env.serve(service)
    try:
        await service.start()
        await service.follow_config("slack")
        assert Line.events == []
        item = await _told(offered)
        assert item["shared_app"] == PROVIDER_APP | {"state": "ended", "own_offered": own, "tested": own, "back_keeps_accounts": False}
        assert (item["reason"], item["configured"], item["switched_on"], item["withdrawn"], item["running"]) == ("app-ended", True, True, False, False)
        assert item["unavailable_reason"].startswith("HartMesh can't be used in Slack right now. Every account is kept.")
        await _member_reads_todays_words(offered, running=False)
    finally:
        await service.stop()
        set_connection_store(before)


@pytest.mark.parametrize(("word", "then"), [("open", "Add it again to go on."), ("stopped", "It can't be added right now. Ask your provider when it comes back.")])
async def test_removed_in_slack(offered, word, then):
    text = f"HartMesh was removed in Slack. Every account is kept. {then}"
    service = await _in_use(offered)
    await _account(offered)
    try:
        _word(offered, word)
        changes.mark_removed(offered.store, (await offered.block())["added"])
        assert (await _told(offered))["reason"] == "app-removed"
        await _heeded(service, lambda: not service._channels)
        item = await _told(offered)
        assert item["shared_app"] == PROVIDER_APP | {"state": word, "removed": True, "back_keeps_accounts": False}
        assert (item["reason"], item["unavailable_reason"]) == ("app-removed", text)
        await _member_reads_todays_words(offered, running=False)
    finally:
        await service.stop()
    again = offered.single()
    offered.env.serve(again)
    await again.start()
    try:
        assert (await _told(offered))["reason"] == "app-removed" and len(Line.events) == 2
    finally:
        await again.stop()


async def test_ended_comes_before_removed(offered):
    service = await _in_use(offered)
    try:
        _word(offered, "ended")
        changes.mark_removed(offered.store, (await offered.block())["added"])
        assert (await _told(offered))["reason"] == "app-ended"
    finally:
        await service.stop()


async def test_a_line_that_is_down(offered):
    service = await _in_use(offered)
    try:
        _long_ago(offered, service)
        channel = service._channels["slack"]
        channel.line_down_since = time.monotonic() - DOWN_SECONDS + 5
        item = await _told(offered)
        assert item["running"] and "reason" not in item, "For a minute nobody is told."
        channel.line_down_since = time.monotonic() - DOWN_SECONDS
        item = await _told(offered)
        assert (item["reason"], item["running"]) == ("line-down", False)
        assert item["unavailable_reason"] == "Messages in Slack do not arrive right now. This passes by itself."
        assert item["shared_app"] == PROVIDER_APP and service._transport_running("slack")
        await _member_reads_todays_words(offered, running=False)
    finally:
        await service.stop()


@pytest.mark.parametrize("recent", ["change", "switch", "start"])
async def test_a_line_that_is_just_being_opened_is_no_news(offered, recent):
    await offered.do(changes.add, bot())
    service = offered.single()
    offered.env.serve(service)
    service._running = True  # Its transport has yet to come.
    _long_ago(offered, service)
    assert (await _told(offered))["reason"] == "line-down"
    if recent == "start":
        service.running_since = time.monotonic()
    else:
        with sessionmaker(offered.env.sync).begin() as session:
            session.execute(sa.update(ChannelRuntimeConfigRow).values(updated_at=time.time()) if recent == "change" else sa.update(ChannelSwitchRow).values(changed_at=datetime.now(UTC)))
    item = await _told(offered)
    assert not item["running"] and "reason" not in item and item["unavailable_reason"] is None


@pytest.mark.parametrize("word", ["open", "ended"])
async def test_switched_off_comes_first(offered, word):
    service = await _in_use(offered)
    try:
        _word(offered, word)
        await set_switch(offered.env.sessions, "slack", False, WHO, configured=True)
        await service.refresh_switch("slack")
        item = await _told(offered)
        assert (item["switched_on"], item["running"], item["unavailable_reason"]) == (False, False, None) and "reason" not in item
        assert item["shared_app"] == PROVIDER_APP | {"state": word}
        await _member_reads_todays_words(offered, running=False)
    finally:
        await service.stop()


async def test_the_process_that_does_not_hold_the_line_says_the_same(offered):
    await offered.own()
    await offered.do(changes.add, bot())
    a, b = offered.instance("A"), offered.instance("B")
    await _started(a)
    await b.start()
    offered.env.serve(b)

    async def rounds():
        for service in (a, b):
            await service._heed_slack_word()
            await asyncio.gather(*service._switch_actions.values())
            await _round(service)

    try:
        await rounds()
        await rounds()
        item = await _told(offered)
        assert item["running"] and item["shared_app"] == PROVIDER_APP and not b._channels
        _long_ago(offered, b)
        a._channels["slack"].line_down_since = time.monotonic() - DOWN_SECONDS
        await rounds()
        assert (await _told(offered))["reason"] == "line-down"
        a._channels["slack"].line_down_since = None
        _word(offered, "ended")
        assert (await _told(offered))["reason"] == "app-ended"
        for _ in range(3):
            await rounds()
        assert Line.events == [("start", bot().token), ("stop", bot().token)] and not a._channels and not b._channels
        assert not a._leadership.has_record("slack") and not b._leadership.has_record("slack")
        assert (await _told(offered))["reason"] == "app-ended"
        _word(offered, "open")
        a._lease_start_backoff.clear()
        for _ in range(3):
            await rounds()
        assert Line.events[2:] == [("start", bot().token)]
    finally:
        await a.stop()
        await b.stop()


# --- the company's own app, or none ----------------------------------------------


@pytest.mark.parametrize("word", ["open", "stopped", "ended"])
async def test_the_own_app_is_as_today_beside_the_providers(offered, word):
    await offered.own()
    _word(offered, word)
    service = offered.single()
    offered.env.serve(service)
    await _started(service)
    try:
        item = await _told(offered)
        assert item["shared_app"] == NO_APP | {"in_use": "own", "state": word}
        assert item["running"] and item["credential_values"] == {"bot_token": "********", "app_token": "********"}
        assert await service.follow_config("slack") is True and Line.events == [("start", OWN["bot_token"])]
        await service._channels["slack"].stop()
        service._link_disabled.add("slack")
        item = await _told(offered)
        assert item["reason"] == "link-disabled" and "Check the credentials" in item["unavailable_reason"]
        await _member_reads_todays_words(offered, running=False)
    finally:
        await service.stop()


@pytest.mark.parametrize(
    ("word", "before", "told"),
    [
        ("open", None, NO_APP),
        ("open", "disconnected", NO_APP),
        ("stopped", None, None),
        ("ended", None, None),
        ("stopped", "own", None),
        ("stopped", "disconnected", NO_APP | {"state": "stopped"}),
        ("ended", "disconnected", NO_APP | {"state": "ended"}),
    ],
)
async def test_without_an_app(offered, word, before, told):
    if before:
        await offered.do(changes.add, bot())
        await offered.do(changes.disconnect, (await offered.block())["added"])
    if before == "own":
        await offered.do(changes.save_own, dict(OWN))
        offered.store.set_provider_disconnected("slack")
    _word(offered, word)
    item = await _told(offered)
    assert item.get("shared_app") == told and ("shared_app" in item) is (told is not None)
    assert not item["configured"] and "reason" not in item
    assert await _told(offered, _non_admin_user) is None


@pytest.mark.parametrize("word", ["open", "stopped"])
async def test_only_the_providers_app_is_offered(offered, tmp_path, word):
    """Its page says that it cannot be added right now, since there is no other way to show."""
    offered.env.config = offered.env.configured(root=write_slack_pack(tmp_path / "another", shared={"verified": DAY}, address="https://sign-in.example.test", verified=None), **offered.ready)
    _word(offered, word)
    assert (await _told(offered))["shared_app"] == NO_APP | {"state": word, "own_offered": False}


async def test_own_keys_are_refused_where_that_way_is_not_offered(offered, tmp_path):
    service = await _in_use(offered)
    offered.env.config = offered.env.configured(root=write_slack_pack(tmp_path / "another", shared={"verified": DAY}, address="https://sign-in.example.test", verified=None), **offered.ready)
    before = await offered.block()
    client = offered.env.client()
    client._transport.app.add_exception_handler(Refusal, refusal_handler)
    try:
        refused = await client.post(SLACK + "/runtime-config", json=NEW)
        assert (refused.status_code, refused.json()["reason"]) == (409, "way-not-offered"), refused.text
        assert await offered.block() == before and Line.events == [("start", bot().token)]
    finally:
        await service.stop()


@pytest.mark.parametrize(("closed", "offered"), [("pack", SETTINGS), ("settings", {}), ("a file", SETTINGS)], indirect=["offered"])
async def test_where_it_is_neither_offered_nor_used_nothing_is_said(offered, tmp_path, closed):
    if closed == "pack":
        offered.catalog.shared.clear()
    store = offered.store
    if closed == "a file":
        from app.channels.runtime_config_store import ChannelRuntimeConfigStore

        store = ChannelRuntimeConfigStore(tmp_path / "runtime.json")
    assert slack_app_state.read_state(offered.catalog, store) is None
    assert slack_app_state.read_state(None, store) is None
    if closed != "a file":
        await offered.own()
        assert "shared_app" not in await _told(offered)


async def test_a_name_that_slack_did_not_give_is_the_id():
    state = slack_app_state.SlackState(slack_app_state.SlackApp.of({"app": "provider", "team_id": "T9"}), "open", True, True, None, 0.0)
    shared = state.shared_app(SimpleNamespace(own_offered=lambda name: False, shared={}), own_in_use=False)
    assert routes.SharedChatAppResponse(**shared).model_dump() == {
        "in_use": "provider",
        "state": "open",
        "tested": False,
        "own_offered": False,
        "workspace": {"id": "T9", "name": "T9"},
        "removed": False,
        "kept": False,
        "back_keeps_accounts": False,
    }
