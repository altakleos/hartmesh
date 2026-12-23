"""After the Slack app changed, every instance goes by what is stored: the old app stops, then the new one starts."""

import asyncio
import threading
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker
from support.provider_app import ADDRESS, SETTINGS, build
from support.slack_app import DAY, ready_to_sign_in, write_slack_pack
from support.slack_app_company import KEPT, MARK, OWN, bot
from test_channel_connections_router import _non_admin_user, _user
from test_channel_pause_instances import Transport, _single, _until
from test_channel_pause_instances import transports as transports
from test_channel_runtime_config_db_store import TOMBSTONE
from test_channel_service_leader_lease import _round, _service
from test_channel_switch_routes import SLACK
from test_channel_switch_routes import env as env

from app.channels import service as service_module
from app.channels import slack
from app.channels import slack_app_changes as changes
from app.channels.message_bus import OutboundMessage
from app.channels.runtime_config_store import overlay_runtime_channel_configs
from app.connections import service_status
from app.gateway.refusals import refusal_handler
from app.gateway.routers import channel_connections as routes
from deerflow import reflection
from deerflow.agent_instances.contract import Refusal
from deerflow.config import app_config
from deerflow.mcp.service_connections import set_connection_store
from deerflow.persistence.channel_app_tokens import ChannelAppTokenRow
from deerflow.persistence.channel_runtime_configs.switches import set_switch
from deerflow.persistence.service_connections.model import ProviderAppRow
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio
WHO = str(_user().id)
NEW = {"values": {"bot_token": f"xoxb-new-{MARK}", "app_token": f"xapp-new-{MARK}"}}


class Line(Transport):
    """A connection that notes when it starts and ends, and with which token."""

    events: list[tuple[str, str]] = []
    stuck = False

    async def start(self):
        await super().start()
        Line.events.append(("start", self.config["bot_token"]))

    async def stop(self):
        if Line.stuck:
            raise ConnectionError("it does not close")
        await super().stop()
        Line.events.append(("stop", self.config["bot_token"]))


class Offered:
    """An installation whose provider offers its Slack app."""

    def __init__(self, env, tmp_path, monkeypatch, settings):
        self.env, self.tmp_path = env, tmp_path
        pack = write_slack_pack(tmp_path / "pack", shared={"verified": DAY}, address=ADDRESS)
        self.ready = ready_to_sign_in(monkeypatch, settings)
        env.config = env.configured(root=pack, **self.ready)
        self.catalog = env.config.channel_connections._catalog
        self.connections = build(pack, sessionmaker(env.sync), settings=settings)
        self.store = env.store
        monkeypatch.setattr(app_config, "get_app_config", lambda: env.config)
        with sessionmaker(env.sync).begin() as session:
            for person in (_user(), _non_admin_user()):
                session.add(UserRow(id=str(person.id), email=person.email, system_role=person.system_role))

    def _prepare(self, service, store):
        service.catalog_apps, service._catalog, service._runtime_config_store = frozenset({"slack"}), self.catalog, store
        service._config.clear()
        overlay_runtime_channel_configs(service._config, self.env.config.channel_connections, self.store.load_all())
        return service

    def single(self):
        return self._prepare(_single(self.env.sessions, self.tmp_path), self.env.store)

    def instance(self, owner):
        service = _service(None, owner, self.tmp_path, repo=self._leases())
        service._connection_repo = self.env.repo
        return self._prepare(service, self.env.store)

    def _leases(self):
        from deerflow.persistence.channel_leases import SqlChannelLeaseRepository

        return SqlChannelLeaseRepository(self.env.sessions)

    def withdraw(self):
        """The pack does not have the provider's app any more."""
        for catalog in (self.catalog, self.connections.channels):
            catalog.shared.clear()

    async def own(self):
        await asyncio.to_thread(self.store.set_provider_config, "slack", dict(OWN))
        await set_switch(self.env.sessions, "slack", True, WHO, configured=True)

    async def do(self, change, *arguments, **options):
        return await asyncio.to_thread(change, self.store, *arguments, WHO, **options)

    async def block(self):
        return await asyncio.to_thread(self.store.get_provider_config, "slack")


@pytest_asyncio.fixture
async def offered(env, tmp_path, monkeypatch, request):
    monkeypatch.setattr(reflection, "resolve_class", lambda *args, **kwargs: Line)
    Line.events, Line.stuck = [], False
    here = Offered(env, tmp_path, monkeypatch, getattr(request, "param", SETTINGS))
    before = set_connection_store(here.connections.store)
    try:
        yield here
    finally:
        set_connection_store(before)


async def _started(service):
    await service.start()
    await _until(lambda: service._transport_running("slack"))


async def test_the_old_app_stops_before_the_new_one_starts_and_back(offered):
    await offered.own()
    service = offered.single()
    await _started(service)
    try:
        assert await service.follow_config("slack") is True
        assert Line.events == [("start", OWN["bot_token"])], "Nothing changed, so nothing restarts."
        await offered.do(changes.add, bot())
        assert Line.events == [("start", OWN["bot_token"])], "Until it is stored the old app runs."
        assert await service.follow_config("slack") is True
        assert Line.events[1:] == [("stop", OWN["bot_token"]), ("start", bot().token)]
        assert "kept" not in service._config["slack"] and "app_token" not in service._config["slack"]

        await offered.do(changes.use_own)
        assert await service.follow_config("slack") is True
        assert Line.events[3:] == [("stop", bot().token), ("start", OWN["bot_token"])]
    finally:
        await service.stop()


async def test_removing_the_kept_keys_restarts_nothing(offered):
    await offered.own()
    await offered.do(changes.add, bot())
    service = offered.single()
    await _started(service)
    try:
        await offered.do(changes.drop_kept)
        assert await service.follow_config("slack") is True
        assert Line.events == [("start", bot().token)]
    finally:
        await service.stop()


async def test_the_first_app_of_a_company_starts(offered):
    service = offered.single()
    await service.start()
    try:
        assert await service.follow_config("slack") is False, "Nothing is stored."
        await offered.do(changes.add, bot())
        assert await service.follow_config("slack") is True
        await _until(lambda: service._transport_running("slack"))
        assert Line.events == [("start", bot().token)]
    finally:
        await service.stop()


@pytest.mark.parametrize("switched", ["on", "off meanwhile"])
async def test_the_regular_look_at_the_switches_does_not_stop_an_app_that_was_just_started(offered, monkeypatch, switched):
    """It falls between the change and the start, and gets its turn when the app runs."""
    service = offered.single()
    await service.start()
    may_start, reached, go_on = service._may_start, asyncio.Event(), asyncio.Event()

    async def held(name):
        reached.set()
        await go_on.wait()
        return await may_start(name)

    monkeypatch.setattr(service, "_may_start", held)
    try:
        await offered.do(changes.add, bot())
        following = asyncio.create_task(service.follow_config("slack"))
        await reached.wait()
        await service.refresh_switch(wait=False)
        look = service._switch_actions["slack"]
        await asyncio.sleep(0.05)
        assert not look.done(), "It waits for the start."
        go_on.set()
        if switched != "on":
            await _until(lambda: service._transport_running("slack"))
            await set_switch(offered.env.sessions, "slack", False, WHO, configured=True)
            await service.refresh_switch("slack")
        await asyncio.gather(following, look)
        # A message that the app took in as soon as it ran is answered now.
        app = Line.started[-1]
        asked = app._make_inbound(chat_id="C1", user_id="U1", text="Which jobs?")
        await service.bus.publish_outbound(OutboundMessage(channel_name="slack", chat_id="C1", thread_id="", text="Two jobs.", metadata=asked.metadata))
        found = (app.answers, service._transport_running("slack"), Line.events)
        start, stop = (("start", bot().token), ("stop", bot().token))
        assert found == ((["Two jobs."], True, [start]) if switched == "on" else ([], False, [start, stop]))
        assert not service._switch_pending
    finally:
        go_on.set()
        await service.stop()


@pytest.mark.parametrize("then", ["on", "off"])
@pytest.mark.parametrize("way", ["the provider's app added", "own keys while it is switched on", "own keys for an app that is gone", "the same with leases"])
async def test_looks_at_the_switches_leave_an_app_alone_that_takes_long_to_start(offered, monkeypatch, way, then):
    """One look falls before the start and one into it. Only a switch that is off by then ends the app."""
    leases, gone = "leases" in way, "added" not in way and "switched" not in way
    if "switched" in way:
        await offered.own()
        await set_switch(offered.env.sessions, "slack", False, WHO, configured=True)
    if gone:
        await offered.do(changes.add, bot())
        offered.withdraw()
    service = offered.instance("A") if leases else offered.single()
    before, starts, go_on, connected = (asyncio.Event() for _ in range(4))
    may_start, start = service._may_start, Line.start

    async def held(name):
        before.set()
        await go_on.wait()
        return await may_start(name)

    async def slow(line):
        starts.set()
        await connected.wait()
        await start(line)

    async def signed_in(config):
        before.set()
        await go_on.wait()
        return "bot", None, "wss://example.invalid"

    async def rounds():
        await _round(service)  # Reads what was saved. The next one takes the lease and starts.
        await _round(service)

    async def look():
        await service._heed_slack_word()
        await service.refresh_switch(wait=False)
        await asyncio.sleep(0.05)

    await service.start()
    service._switch_task.cancel()  # Nobody looks but this test.
    try:
        monkeypatch.setattr(Line, "start", slow)
        if "switched" in way:
            monkeypatch.setattr("app.channels.slack.check_sign_in", signed_in)
            starting = asyncio.create_task(service.configure_channel("slack", dict(OWN)))
            await before.wait()
            await set_switch(offered.env.sessions, "slack", True, WHO, configured=True)
        else:
            monkeypatch.setattr(service, "_may_start", held)
            await (asyncio.to_thread(changes.save_own, offered.store, dict(OWN), WHO) if gone else offered.do(changes.add, bot()))
            starting = asyncio.create_task(rounds() if leases else service.follow_config("slack"))
        await asyncio.wait_for(before.wait(), 10)
        if not leases:  # There it puts the start off to the next round.
            await look()
        go_on.set()
        await asyncio.wait_for(starts.wait(), 10)
        app = service._channels["slack"]
        await look()
        if then == "off":
            await set_switch(offered.env.sessions, "slack", False, WHO, configured=True)
        await look()
        connected.set()
        await asyncio.gather(starting, *service._switch_actions.values(), return_exceptions=True)
        await _until(lambda: service._transport_running("slack") is (then == "on"))
        token = OWN["bot_token"] if gone or "switched" in way else bot().token
        if then == "on":
            assert (Line.events, service._channels.get("slack") is app, app.retired) == ([("start", token)], True, False)
        else:
            assert app.retired and "slack" not in service._channels
            assert Line.events[-1] != ("start", token)
        assert not service._switch_pending
    finally:
        go_on.set()
        connected.set()
        await service.stop()


async def test_a_change_while_slack_is_off_starts_nothing_until_it_is_on(offered):
    await offered.own()
    await set_switch(offered.env.sessions, "slack", False, WHO, configured=True)
    service = offered.single()
    await service.start()
    try:
        await offered.do(changes.add, bot())
        assert await service.follow_config("slack") is True
        assert Line.events == []
        await set_switch(offered.env.sessions, "slack", True, WHO, configured=True)
        await service.refresh_switch("slack")
        await _until(lambda: service._transport_running("slack"))
        assert Line.events == [("start", bot().token)]
    finally:
        await service.stop()


@pytest.mark.parametrize("ending", ["removed", "disconnected"])
async def test_an_app_that_is_gone_stops_and_is_not_tried_again(offered, ending):
    await offered.do(changes.add, bot())
    service = offered.single()
    await _started(service)
    try:
        added = (await offered.block())["added"]
        if ending == "removed":
            await asyncio.to_thread(changes.mark_removed, offered.store, added)
        else:
            await offered.do(changes.disconnect, added)
        assert await service.follow_config("slack") is True
        assert Line.events == [("start", bot().token), ("stop", bot().token)]
        assert not service._wants_transport("slack") and not service._channels
        await service.ensure_channel_ready("slack")
        assert len(Line.events) == 2
    finally:
        await service.stop()


async def test_an_old_app_that_does_not_stop_keeps_the_new_one_away_until_it_does(offered):
    await offered.own()
    service = offered.single()
    await _started(service)
    try:
        await offered.do(changes.add, bot())
        Line.stuck = True
        assert await service.follow_config("slack") is False
        assert await service.follow_config("slack") is False, "It is not taken as done."
        assert Line.events == [("start", OWN["bot_token"])]
        Line.stuck = False
        assert await service.follow_config("slack") is True
        assert Line.events[1:] == [("stop", OWN["bot_token"]), ("start", bot().token)]
    finally:
        Line.stuck = False
        await service.stop()


async def test_a_follow_that_is_cancelled_while_the_old_app_stops_is_not_taken_as_done(offered):
    await offered.own()
    service = offered.single()
    await _started(service)
    stopping, may_stop, stop = asyncio.Event(), asyncio.Event(), service._channels["slack"].stop

    async def slowly():
        stopping.set()
        await may_stop.wait()
        await stop()

    service._channels["slack"].stop = slowly
    try:
        await offered.do(changes.add, bot())
        following = asyncio.create_task(service.follow_config("slack"))
        await stopping.wait()
        following.cancel()
        with pytest.raises(asyncio.CancelledError):
            await following
        assert Line.events == [("start", OWN["bot_token"])]
        may_stop.set()
        assert await service.follow_config("slack") is True
        assert Line.events[1:] == [("stop", OWN["bot_token"]), ("start", bot().token)]
    finally:
        may_stop.set()
        await service.stop()


async def test_the_loop_goes_on_until_the_provider_app_that_is_no_longer_offered_has_stopped(offered, monkeypatch):
    _quick(monkeypatch)
    service = await _in_use(offered)
    offered.withdraw()
    try:
        Line.stuck = True
        await offered.do(changes.use_own)
        assert await service.follow_config("slack") is False
        Line.stuck = False
        await _until(lambda: len(Line.events) == 3)
        assert Line.events[1:] == [("stop", bot().token), ("start", OWN["bot_token"])]
    finally:
        Line.stuck = False
        await service.stop()


async def test_a_database_that_fails_is_no_error_and_shows_no_token(offered, monkeypatch, caplog):
    await offered.own()
    service = offered.single()
    await _started(service)
    try:
        await offered.do(changes.add, bot())
        with monkeypatch.context() as broken:
            broken.setattr(service, "_read_channel_config", lambda name: (_ for _ in ()).throw(ConnectionError(f"at {MARK}")))
            assert await service.follow_config("slack") is False
        assert MARK not in caplog.text and Line.events == [("start", OWN["bot_token"])]
        assert await service.follow_config("slack") is True
        assert MARK not in caplog.text
    finally:
        await service.stop()


def _quick(monkeypatch):
    """Rounds of the loop that take no time."""
    sleep = asyncio.sleep
    monkeypatch.setattr(service_module.asyncio, "sleep", lambda delay, *rest: sleep(0.01 if delay == 15 else delay, *rest))


async def test_the_loop_follows_too_and_reads_in_a_thread(offered, monkeypatch):
    """A change that no route told this instance about."""
    await offered.own()
    service = offered.single()
    threads = set()
    for owner, name in ((service._runtime_config_store, "versions"), (service, "_read_channel_config")):
        read = getattr(owner, name)
        monkeypatch.setattr(owner, name, lambda *args, read=read: (threads.add(threading.current_thread()), read(*args))[1])
    _quick(monkeypatch)
    await _started(service)
    try:
        await offered.do(changes.add, bot())
        await _until(lambda: Line.events[1:] == [("stop", OWN["bot_token"]), ("start", bot().token)])
        assert threads and threading.main_thread() not in threads
    finally:
        await service.stop()
    assert service._follow_task is None or service._follow_task.done()


@pytest.mark.parametrize(("closed", "offered"), [("pack", SETTINGS), ("secret", {"HARTMESH_SIGN_IN_SERVICE_ID": "made-up"}), ("no settings", {})], indirect=["offered"])
async def test_where_the_app_is_not_offered_the_loop_asks_nothing_more(offered, monkeypatch, closed):
    if closed == "pack":
        offered.withdraw()
    await offered.own()
    service = offered.single()
    follow, rounds = AsyncMock(), []
    refresh = service.refresh_switch
    monkeypatch.setattr(service, "follow_config", follow)

    async def counted(*args, **options):
        rounds.append(args)
        await refresh(*args, **options)

    monkeypatch.setattr(service, "refresh_switch", counted)
    _quick(monkeypatch)
    await _started(service)
    try:
        await _until(lambda: len(rounds) > 5)
        follow.assert_not_called()
        # Once it is used it is followed, also when it is no longer offered.
        service._config["slack"] = {"enabled": True, "app": "provider", "team_id": "T1"}
        await _until(lambda: follow.called)
    finally:
        await service.stop()


async def test_with_leases_the_holder_follows_a_change_made_elsewhere(offered):
    await offered.own()
    a, b = offered.instance("A"), offered.instance("B")
    await _started(a)
    await b.start()
    await _round(b)
    try:
        await offered.do(changes.add, bot())
        assert await b.follow_config("slack") is True
        await _round(b)
        assert Line.events == [("start", OWN["bot_token"])] and not b._channels, "Two of them never run at once."
        assert b._config["slack"]["app"] == "provider"
        await _round(a)
        assert Line.events[1:] == [("stop", OWN["bot_token"]), ("start", bot().token)]
        # Whoever takes over runs the new app.
        await a.stop()
        b._lease_start_backoff.clear()
        await _round(b)
        assert Line.events[3:] == [("stop", bot().token), ("start", bot().token)] and b._transport_running("slack")
    finally:
        await a.stop()
        await b.stop()


# --- a company that only ever has its own app ------------------------------------


def _slack_asked():
    """The keys of every question to Slack, and of every connection."""
    asked = [call.args[0] for call in slack.check_sign_in.await_args_list]
    return [(block["bot_token"], block["app_token"]) for block in asked], [(line.config["bot_token"], line.config["app_token"], line.config.get("app")) for line in Line.started]


@pytest.fixture(params=["not in the pack", "offered"])
def either_way(request, offered):
    if request.param != "offered":
        offered.withdraw()


async def _account(offered):
    await offered.env.repo.upsert_connection(owner_user_id=WHO, provider="slack", external_account_id="U1", workspace_id="T1", status="connected")


async def _accounts(offered):
    return [(row["external_account_id"], row["status"]) for row in await offered.env.repo.list_connections(WHO)]


async def test_own_keys_are_the_ones_slack_is_called_with_also_after_a_restart(offered, either_way):
    old, new = (OWN["bot_token"], OWN["app_token"]), (NEW["values"]["bot_token"], NEW["values"]["app_token"])
    await offered.own()
    await _account(offered)
    service = offered.single()
    offered.env.serve(service)
    await _started(service)
    try:
        assert _slack_asked() == ([], [(*old, None)])
        saved = await offered.env.client().post(SLACK + "/runtime-config", json=NEW)
        assert saved.status_code == 200, saved.text
        assert _slack_asked() == ([new], [(*old, None), (*new, None)])
        assert Line.events == [("start", old[0]), ("stop", old[0]), ("start", new[0])]
    finally:
        await service.stop()
    stored = await offered.block()
    assert stored == {"enabled": True, **NEW["values"]}

    again = offered.single()
    await _started(again)
    try:
        assert await again.follow_config("slack") is True
        assert _slack_asked()[1][2:] == [(*new, None)], "It starts once, with what was saved."
        assert await offered.block() == stored and await _accounts(offered) == [("U1", "connected")]
    finally:
        await again.stop()


async def test_own_keys_saved_in_one_process_are_used_by_the_one_that_is_connected(offered, either_way):
    await offered.own()
    await _account(offered)
    a, b = offered.instance("A"), offered.instance("B")
    await _started(a)
    await b.start()
    await _round(b)
    offered.env.serve(b)
    try:
        saved = await offered.env.client().post(SLACK + "/runtime-config", json=NEW)
        assert saved.status_code == 200, saved.text
        await _round(b)
        assert Line.events == [("start", OWN["bot_token"])] and not b._channels
        await _round(a)
        assert Line.events[1:] == [("stop", OWN["bot_token"]), ("start", NEW["values"]["bot_token"])]
        assert _slack_asked()[1][1:] == [(NEW["values"]["bot_token"], NEW["values"]["app_token"], None)]
        await _round(a)
        await _round(b)
        assert len(Line.events) == 3 and await _accounts(offered) == [("U1", "connected")]
        assert await offered.block() == {"enabled": True, **NEW["values"]}
    finally:
        await a.stop()
        await b.stop()


# --- the company saves keys of its own while the provider's app is there ---------


async def _in_use(offered):
    await offered.own()
    await offered.do(changes.add, bot())
    service = offered.single()
    offered.env.serve(service)
    await _started(service)
    return service


async def test_own_keys_saved_take_over_from_the_provider_app(offered, caplog):
    service = await _in_use(offered)
    try:
        saved = await offered.env.client().post(SLACK + "/runtime-config", json=NEW)
        assert saved.status_code == 200, saved.text
        assert MARK not in saved.text and MARK not in caplog.text
        assert await offered.block() == {"enabled": True, **NEW["values"]}
        assert Line.events == [("start", bot().token), ("stop", bot().token), ("start", NEW["values"]["bot_token"])]
        assert service._config["slack"] == {"enabled": True, **NEW["values"]}
        with sessionmaker(offered.env.sync)() as session:
            [waiting] = session.scalars(sa.select(ChannelAppTokenRow))
            assert (waiting.purpose, offered.store.unseal(waiting.token_enc)) == ("leaving", bot().token)
            assert session.get(ProviderAppRow, changes.CHOICE).in_use == "own"
        assert await service.follow_config("slack") is True and len(Line.events) == 3
    finally:
        await service.stop()


@pytest.mark.parametrize("values", [{"app_token": NEW["values"]["app_token"]}, {"bot_token": "********", "app_token": NEW["values"]["app_token"]}])
async def test_the_token_of_the_provider_app_is_never_taken_for_the_companys_own(offered, values):
    service = await _in_use(offered)
    try:
        before = await offered.block()
        refused = await offered.env.client().post(SLACK + "/runtime-config", json={"values": values})
        assert refused.status_code in (400, 422), refused.text
        assert MARK not in refused.text
        assert await offered.block() == before and Line.events == [("start", bot().token)]
    finally:
        await service.stop()


async def test_a_save_that_fails_brings_the_provider_app_back(offered, monkeypatch):
    service = await _in_use(offered)
    try:
        before = await offered.block()
        monkeypatch.setattr(changes, "save_own", lambda *args, **options: (_ for _ in ()).throw(ConnectionError("no database")))
        with pytest.raises(ConnectionError):
            await offered.env.client().post(SLACK + "/runtime-config", json=NEW)
        assert await offered.block() == before and service._config["slack"]["app"] == "provider"
        await _until(lambda: Line.events[-1] == ("start", bot().token))
        assert service._transport_running("slack")
    finally:
        await service.stop()


@pytest.mark.parametrize("leases", [False, True])
async def test_keys_that_were_not_saved_do_not_stay_in_use_when_their_connection_does_not_stop(offered, monkeypatch, leases):
    """The stored version is the one already seen: only what runs tells that something is left to do."""
    await offered.own()
    await offered.do(changes.add, bot())
    service = offered.instance("A") if leases else offered.single()
    offered.env.serve(service)
    await _started(service)
    try:
        assert await service.follow_config("slack") is True

        def refused(*args, **options):
            Line.stuck = True
            raise Refusal("no", reason="not-administrator", status=403)

        monkeypatch.setattr(changes, "save_own", refused)
        with pytest.raises(Refusal):
            await offered.env.client().post(SLACK + "/runtime-config", json=NEW)
        assert Line.events[-1] == ("start", NEW["values"]["bot_token"])
        assert await service.follow_config("slack") is False, "They still run."
        Line.stuck = False
        if leases:
            await _round(service)
        else:
            assert await service.follow_config("slack") is True
        assert Line.events[-2:] == [("stop", NEW["values"]["bot_token"]), ("start", bot().token)]
        assert await service.follow_config("slack") is True and service._transport_running("slack")
        ended = len(Line.events)
        for _ in range(10):
            await (_round(service) if leases else service.follow_config("slack"))
        assert len(Line.events) == ended
    finally:
        Line.stuck = False
        await service.stop()


async def _remove_keys(offered):
    client = offered.env.client()
    client._transport.app.add_exception_handler(Refusal, refusal_handler)
    return await client.delete(SLACK + "/runtime-config", headers={"X-HartMesh-Channel-Action": "disable-for-everyone"})


@pytest.mark.parametrize("still_offered", [True, False])
@pytest.mark.parametrize("since", ["before", "meanwhile"])
async def test_removing_the_keys_never_removes_the_provider_app(offered, monkeypatch, since, still_offered):
    """An old page, or another administrator who adds the app at this moment. It has a removal of its own."""
    await offered.own()
    await _account(offered)
    if since == "before":
        await offered.do(changes.add, bot())
    service = offered.single()
    offered.env.serve(service)
    await _started(service)
    if not still_offered:
        offered.withdraw()
    interrupt = service._interrupt_app

    async def added_meanwhile(name):
        await interrupt(name)
        if since == "meanwhile":
            await offered.do(changes.add, bot())

    monkeypatch.setattr(service, "_interrupt_app", added_meanwhile)
    try:
        refused = await _remove_keys(offered)
        assert (refused.status_code, refused.json().get("reason")) == (409, "app-changed"), refused.text
        assert MARK not in refused.text
        block = await offered.block()
        assert (block["app"], block["bot_token"], block["kept"]) == ("provider", bot().token, KEPT | {"team_id": "T1"})
        assert await _accounts(offered) == [("U1", "connected")]
        await _until(lambda: Line.events[-1] == ("start", bot().token))
        if since == "before":
            assert len(Line.events) == 1, "Not even a restart."
        if still_offered:
            assert await service.follow_config("slack") is True and service._transport_running("slack")
        else:
            await service.follow_config("slack")
            await _until(lambda: Line.events[-1] == ("stop", bot().token) and not service._channels)
    finally:
        await service.stop()


async def test_removing_the_keys_of_the_own_app_goes_on_as_before(offered, either_way):
    await offered.own()
    await _account(offered)
    service = offered.single()
    offered.env.serve(service)
    await _started(service)
    try:
        removed = await _remove_keys(offered)
        assert removed.status_code == 200, removed.text
        assert await offered.block() == TOMBSTONE and await _accounts(offered) == [("U1", "revoked")]
        assert Line.events == [("start", OWN["bot_token"]), ("stop", OWN["bot_token"])] and not service._channels
    finally:
        await service.stop()


async def test_a_company_without_the_provider_app_is_not_asked_for_more_when_it_saves(offered, monkeypatch):
    """Before the switch, before the start and for the answer: once each, as before this work."""
    offered.withdraw()
    await offered.own()
    read, reads = routes._get_channels_config, []

    async def counted(request):
        reads.append(request)
        return await read(request)

    monkeypatch.setattr(routes, "_get_channels_config", counted)
    saved = await offered.env.client().post(SLACK + "/runtime-config", json=NEW)
    assert saved.status_code == 200 and len(reads) == 3


async def test_a_member_saves_nothing(offered):
    service = await _in_use(offered)
    try:
        before = await offered.block()
        refused = await offered.env.client(_non_admin_user).post(SLACK + "/runtime-config", json=NEW)
        assert refused.status_code == 403 and await offered.block() == before
        assert Line.events == [("start", bot().token)]
    finally:
        await service.stop()


# --- the sign-in service's word --------------------------------------------------


async def test_the_word_about_the_slack_app_is_asked_for_and_leaves_the_choice_alone(offered, monkeypatch):
    await offered.do(changes.add, bot())
    monkeypatch.setattr(service_status, "get_service_json", AsyncMock(return_value=(200, {"slack": "stopped"})))
    assert offered.connections.provider_apps() == ["slack"]
    assert await service_status.ask(offered.connections) is True
    with sessionmaker(offered.env.sync)() as session:
        rows = {row.app: (row.state, row.in_use) for row in session.scalars(sa.select(ProviderAppRow))}
    assert rows["slack"][0] == "stopped" and rows[changes.CHOICE][1] == "provider" and set(rows) == {"slack", changes.CHOICE}


@pytest.mark.parametrize(("closed", "offered"), [("pack", SETTINGS), ("secret", {"HARTMESH_SIGN_IN_SERVICE_ID": "made-up"})], indirect=["offered"])
async def test_nothing_is_asked_about_an_app_that_is_not_offered(offered, monkeypatch, closed):
    if closed == "pack":
        offered.withdraw()
    monkeypatch.setattr(service_status, "get_service_json", question := AsyncMock())
    assert offered.connections.provider_apps() == []
    assert await service_status.ask(offered.connections) is False
    question.assert_not_called()


async def test_the_kept_keys_are_nobodys_to_read(offered):
    """No answer of the product shows them. Only administrators learn that they are there."""
    service = await _in_use(offered)
    try:
        assert (await offered.block())["kept"] == KEPT
        for person in (_user, _non_admin_user):
            answer = await offered.env.client(person).get("/api/channels/providers")
            assert answer.status_code == 200 and MARK not in answer.text
            assert ('"kept":true' in answer.text) is (person is _user) and ("kept" in answer.text) is (person is _user)
    finally:
        await service.stop()
