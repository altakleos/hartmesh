"""Changing the Slack app while the provider's has a real line.

The sign-in service, its line and Slack are the stand-ins of ``test_slack_line``;
the stored block, the changes and following them are the real ones. The company's
own app gets a socket of the same kind from Slack itself. With
``TEST_POSTGRES_URI`` everything is stored there, else in a file.
"""

import asyncio
import time
from contextlib import AsyncExitStack
from uuid import uuid4

import pytest
import pytest_asyncio
import sqlalchemy as sa
import test_slack_line
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import sessionmaker
from support.local_sockets import wait_until
from support.provider_app import SETTINGS, build
from support.slack_app import DAY, ready_to_sign_in, write_slack_pack
from support.slack_app_company import MARK, OWN
from support.slack_line_stub import HOST, message
from test_channel_runtime_config_db_store import TOMBSTONE, _cipher, _store
from test_slack_line import MINUTE, POSTGRES, WAIT, _database
from test_slack_line import company as company
from test_slack_line import fast as fast

from app.channels import service as service_module
from app.channels import slack, slack_app_changes
from app.channels.leadership import ChannelLeadership
from app.channels.runtime_config_store import overlay_runtime_channel_configs
from app.channels.service import ChannelService
from app.channels.slack import SlackChannel
from deerflow.config import app_config
from deerflow.config.app_config import AppConfig
from deerflow.mcp.service_connections import set_connection_store
from deerflow.persistence.channel_leases import ChannelLeaseRow, SqlChannelLeaseRepository
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def tables(monkeypatch):
    monkeypatch.setattr(test_slack_line, "TABLES", (*test_slack_line.TABLES, "channel_app_tokens", "provider_apps"))


def _bot(number=1):
    return slack_app_changes.NewBot(f"xoxb-{number}-{MARK}", "T1", "Example", "UBOT")


class Changing:
    """The company of the line, with a stored block that decides which app runs."""

    def __init__(self, line, store, config):
        self.line, self.store, self.config = line, store, config
        self.starts = []  # Which app was started, in order.
        self.rounds, self.hurried = [], False

    async def do(self, name, *arguments):
        return await asyncio.to_thread(getattr(slack_app_changes, name), self.store, *arguments, "dora")

    async def block(self):
        return await asyncio.to_thread(self.store.get_provider_config, "slack")

    async def start(self, **options):
        """A process that begins with what is stored."""
        settings = {}
        overlay_runtime_channel_configs(settings, self.config.channel_connections, await asyncio.to_thread(self.store.load_all))
        if "slack" not in settings:
            settings["slack"] = {"enabled": False}
        service = await self.line.start(wait=False, settings=settings, runtime_config_store=self.store, **options)
        service._catalog = self.config.channel_connections._catalog
        return service

    async def up(self, app, service=None):
        service = service or self.line.service

        def there():
            channel = service.get_channel("slack")
            return channel is not None and channel.is_running and channel.line_down_since is None and channel.config.get("app", "own") == app and self.line.line.line is not None

        await wait_until(there, timeout=WAIT)

    async def answers(self, text):
        """One message of Slack's, and one answer."""
        assert await self.line.line.slack_sends(message(text, ts=f"{time.time():.6f}")), text
        await self.line.answered(text)
        await self.line.settled()
        assert self.line.answers(text) == 1

    async def ten_rounds(self):
        """Of the loop that follows, which otherwise never comes round here."""
        self.rounds.clear()
        self.hurried = True
        await wait_until(lambda: len(self.rounds) >= 10, timeout=WAIT)
        self.hurried = False
        return self.rounds


def _ended(channel):
    return not channel._running and channel._line_task is None and channel._socket_client is None


@pytest_asyncio.fixture
async def changing(company, tmp_path, monkeypatch):  # noqa: F811
    async with company.repo.session_factory() as session:
        schema = await session.scalar(sa.text("SELECT current_schema()")) if POSTGRES else None
    if POSTGRES:
        engine = sa.create_engine(sa.make_url(POSTGRES).set(drivername="postgresql+psycopg", query={}), connect_args={"options": f"-csearch_path={schema}"})
    else:
        engine = sa.create_engine(f"sqlite:///{tmp_path / 'app.db'}", connect_args={"timeout": 30})
    sessions = sessionmaker(engine, expire_on_commit=False)
    with sessions.begin() as session:
        session.add(UserRow(id="dora", email="dora@example.test", system_role="admin"))
    pack = write_slack_pack(tmp_path / "pack", shared={"verified": DAY}, address=f"https://{HOST}")
    config = AppConfig.model_validate({"sandbox": {"use": "test"}, "product_pack": {"path": str(pack)}, **ready_to_sign_in(monkeypatch)})
    monkeypatch.setattr(app_config, "get_app_config", lambda: config)
    here = Changing(company, _store(sessions, cipher=_cipher()), config)
    monkeypatch.setattr("slack_sdk.WebClient", company.slack.web)

    async def signs_in(keys):
        """Slack takes the company's own keys and gives an address of its own."""
        assert keys["app_token"] == OWN["app_token"]
        company.line.away = False  # The trouble was the service's, and this line is Slack's.
        path = f"/line?ticket=own-{uuid4().hex}"
        company.line._good[path] = time.monotonic()
        return "UBOT", "station", f"wss://{HOST}{path}"

    monkeypatch.setattr(slack, "check_sign_in", signs_in)
    sleep, follow = asyncio.sleep, ChannelService.follow_config

    async def sleeps(delay, *rest):
        if delay != 15:
            return await sleep(delay, *rest)
        await sleep(0.02)
        while not here.hurried:
            await sleep(0.02)

    async def counted(service, name):
        here.rounds.append(await follow(service, name))
        return here.rounds[-1]

    monkeypatch.setattr(asyncio, "sleep", sleeps)
    monkeypatch.setattr(ChannelService, "follow_config", counted)
    channels, at_once, start = [], [], SlackChannel.start

    async def noted(channel):
        at_once.extend(other for other in channels if other is not channel and not _ended(other))
        if channel not in channels:
            channels.append(channel)
            here.starts.append(channel.config.get("app", "own"))
        await start(channel)

    monkeypatch.setattr(SlackChannel, "start", noted)

    def removed(store, added):
        company.removed.append(added)
        return slack_app_changes.mark_removed(store, added)

    monkeypatch.setattr(service_module, "mark_removed", removed)
    before = set_connection_store(build(pack, sessions, settings=SETTINGS).store)
    try:
        yield here
    finally:
        set_connection_store(before)
        for service in company.services:
            await service.stop()
        engine.dispose()
    await wait_until(lambda: not test_slack_line._line_threads(), timeout=WAIT)  # Of either app.
    assert at_once == [], "One app was started while the other had not ended."


async def _own(here):
    await asyncio.to_thread(here.store.set_provider_config, "slack", dict(OWN))


async def _provider(here, **options):
    """The provider's app runs, and the own app's keys are kept."""
    await _own(here)
    await here.do("add", _bot())
    service = await here.start(**options)
    if not options:
        await here.up("provider")
    return service


async def test_from_the_own_app_to_the_providers_and_back(changing, monkeypatch):
    await _own(changing)
    service = await changing.start()
    await changing.up("own")
    await changing.answers("First?")

    await changing.do("add", _bot())
    assert await service.follow_config("slack") is True
    await changing.up("provider")
    await changing.answers("Second?")
    await changing.do("use_own")
    assert await service.follow_config("slack") is True
    await changing.up("own")
    await changing.answers("Third?")
    assert changing.starts == ["own", "provider", "own"]
    assert set(await changing.ten_rounds()) == {True}
    assert changing.starts == ["own", "provider", "own"]


async def test_ten_rounds_leave_a_line_alone(changing):
    service = await _provider(changing)
    channel = changing.line.channel
    assert set(await changing.ten_rounds()) == {True}
    assert service.get_channel("slack") is channel
    assert changing.starts == ["provider"] and len(changing.line.line.dials) == 1
    # Nor one that is down, which the channel brings back by itself.
    changing.line.line.go()
    await changing.ten_rounds()
    changing.line.line.away = False
    await changing.up("provider")
    assert service.get_channel("slack") is channel and changing.starts == ["provider"]


async def test_new_keys_of_the_same_app_do_start_it_again(changing):
    service = await _provider(changing)
    await changing.do("add", _bot(2))
    assert await service.follow_config("slack") is True
    await changing.up("provider")
    assert service.get_channel("slack").config["bot_token"] == _bot(2).token
    await changing.answers("Which jobs?")


# --- Slack takes the app out ----------------------------------------------------


@pytest.mark.parametrize("told", ["by an event", "by the service", "at the start"])
async def test_a_removal_is_stored_followed_and_ends_the_dialling(changing, monkeypatch, told):
    line = changing.line.line
    if told == "at the start":
        changing.line.slack.refuses = "account_inactive"
        await _own(changing)
        await changing.do("add", _bot())
        service = await changing.start()
    else:
        service = await _provider(changing)
    added = (await changing.block())["added"]
    if told == "by an event":
        changing.line.slack.refuses = "token_revoked"
        assert await line.slack_sends({"team_id": "T1", "event": {"type": "app_uninstalled"}})
    elif told == "by the service":
        line.no_workspace = True
        line.drop()

    # Without a round of the loop, which comes only after fifteen seconds.
    await wait_until(lambda: service._config["slack"].get("removed_at") and "slack" not in service._channels, timeout=WAIT)
    block = await changing.block()
    assert changing.line.removed == [added] and block["app"] == "provider" and block["removed_at"] and "bot_token" not in block
    given, starts, asked = len(line.given), list(changing.starts), changing.line.slack.asked
    await changing.ten_rounds()
    await service.ensure_channel_ready("slack")
    await asyncio.sleep(MINUTE)
    assert (len(line.given), changing.starts, changing.line.slack.asked) == (given, starts, asked), "It is not dialled again."
    assert not service.get_status()["channels"]["slack"]["running"]

    # Added again, it works.
    line.no_workspace, changing.line.slack.refuses = False, None
    await changing.do("add", _bot(2))
    await service.follow_config("slack")
    await changing.up("provider")
    await changing.answers("Which jobs?")


async def test_a_late_word_of_a_removal_leaves_an_app_that_was_added_again(changing):
    service = await _provider(changing)
    first = (await changing.block())["added"]
    await changing.do("add", _bot(2))
    await service._store_slack_removal(first)
    await changing.up("provider")
    await wait_until(lambda: service._config["slack"]["bot_token"] == _bot(2).token, timeout=WAIT)
    assert "removed_at" not in await changing.block()


# --- a change at a bad moment ---------------------------------------------------


@pytest.mark.parametrize("change", ["use_own", "add", "disconnect"])
@pytest.mark.parametrize("moment", ["the line is down", "it is dialled", "a message is taken in"])
async def test_a_change_at_any_moment_ends_the_old_line_and_answers_once(changing, monkeypatch, change, moment):
    line, asking = changing.line.line, None
    service = await _provider(changing)
    channel, go_on = service.get_channel("slack"), asyncio.Event()
    if moment == "the line is down":
        line.go()
        await wait_until(lambda: channel.line_down_since is not None, timeout=WAIT)
    elif moment == "it is dialled":
        line.silent = True
        line.drop()
        await wait_until(lambda: len(line.lines) >= 2, timeout=WAIT)
        line.silent = False  # The next line is greeted, this one never.
    else:
        claim, claiming = service.bus.claim_inbound, asyncio.Event()

        async def slowly(message, **options):
            claiming.set()
            await go_on.wait()
            return await claim(message, **options)

        monkeypatch.setattr(service.bus, "claim_inbound", slowly)
        asking = asyncio.create_task(line.slack_sends(message("At a bad moment?", ts=f"{time.time():.6f}")))
        await claiming.wait()

    added = [(await changing.block())["added"]] if change == "disconnect" else [_bot(2)] if change == "add" else []
    await changing.do(change, *added)
    following = asyncio.create_task(service.follow_config("slack"))
    await asyncio.sleep(0.1)
    go_on.set()
    assert await following is True
    line.away = False
    assert _ended(channel)
    if change == "disconnect":
        if asking is not None:
            await asking
        assert await changing.block() == TOMBSTONE and service.get_channel("slack") is None
        given = len(line.given)
        await asyncio.sleep(MINUTE)
        assert len(line.given) == given and changing.starts == ["provider"]
        assert changing.line.answers("At a bad moment?") <= 1
        return
    await changing.up("own" if change == "use_own" else "provider")
    if asking is not None:
        assert await asking
        await changing.line.answered("At a bad moment?")
        await changing.line.settled()
        assert changing.line.answers("At a bad moment?") == 1
    await changing.answers("And now?")
    assert changing.starts == ["provider", "own" if change == "use_own" else "provider"]


# --- two processes --------------------------------------------------------------


async def test_of_two_processes_the_holder_follows_and_the_lease_goes_last(changing, tmp_path):
    leases = AsyncExitStack()
    engine = await leases.enter_async_context(_database(tmp_path / "leases.db", ChannelLeaseRow.__tablename__))

    def lease(owner):
        leadership = ChannelLeadership(SqlChannelLeaseRepository(async_sessionmaker(engine, expire_on_commit=False)), owner_id=owner, lease_seconds=30, grace_seconds=10)
        leadership.operation_timeout = 30
        return leadership

    async def rounds(service, number=1):
        for _ in range(number):
            await service._supervise_once()
            if service._lease_actions:
                await asyncio.gather(*list(service._lease_actions.values()))

    try:
        a = await _provider(changing, leadership=lease("A"))
        await rounds(a)
        await changing.up("provider", a)
        b = await changing.start(leadership=lease("B"))
        await rounds(b)
        await rounds(a, 10)
        await rounds(b, 10)
        assert changing.starts == ["provider"] and b.get_channel("slack") is None

        # Changed at the one that is not connected; the holder follows in its round.
        await changing.do("use_own")
        assert await b.follow_config("slack") is True
        await rounds(b)
        assert changing.starts == ["provider"]
        await rounds(a)
        await changing.up("own", a)
        await changing.do("add", _bot(2))
        await rounds(a)
        await changing.up("provider", a)
        assert changing.starts == ["provider", "own", "provider"]

        # The lease of Slack is free only when nothing of this process is left to answer.
        release, left = a._leadership.release, []

        async def noted(name):
            left.append((name, [task.get_name() for task in asyncio.all_tasks() if task.get_name() == "slack-line"], a.get_channel(name)))
            return await release(name)

        a._leadership.release = noted
        await a.stop()
        assert left == [("slack", [], None)]
        b._lease_start_backoff.clear()
        await rounds(b)
        await changing.up("provider", b)
        assert changing.starts[3:] == ["provider"]
    finally:
        for service in changing.line.services:
            await service.stop()
        await leases.aclose()
