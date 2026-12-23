"""Slack's messages over the line of the provider's sign-in service.

The service is a real WebSocket on loopback, and Slack behind it tries again as
it does in life, only faster (``support/slack_line_stub.py``). The manager is
the real one; only what it does with a message is replaced by an echo. With
``TEST_POSTGRES_URI`` everything is stored there, the claims of messages too.
"""

import asyncio
import json
import logging
import os
import threading
import time
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from support import loopback_only
from support.local_sockets import LocalHttpServer, wait_until
from support.service_endpoint_stub import route_service_stubs
from support.sign_in_service_stub import App, Installation, SignInServiceStub
from support.slack_line_stub import HOST, PACE, PUBLIC_IP, LineStub, Slack, message

from app.channels import slack_line
from app.channels.dedupe_store import PostgresInboundDedupeStore
from app.channels.leadership import ChannelLeadership
from app.channels.message_bus import OutboundMessage
from app.channels.service import ChannelService
from app.channels.slack import SlackChannel
from app.channels.slack_line import LineService
from app.channels.store import JsonChannelStore
from deerflow.mcp import service_credentials
from deerflow.persistence.base import Base
from deerflow.persistence.channel_connections import ChannelConnectionRepository
from deerflow.persistence.channel_leases import ChannelLeaseRow, SqlChannelLeaseRepository
from deerflow.persistence.channel_runtime_configs.switches import set_switch
from deerflow.persistence.engine import SQLITE_CONNECT_ARGS
from deerflow.persistence.webhook_delivery.model import WebhookDeliveryRow

pytestmark = pytest.mark.asyncio

ID, SECRET, TOKEN = "fictional-installation", "fictional-line-secret", "xoxb-made-up"
BLOCK = {"enabled": True, "app": "provider", "team_id": "T1", "bot_token": TOKEN, "bot_user_id": "UBOT", "added": "adding-1"}
TABLES = (
    "users",
    "user_preferences",
    "disabled_identities",
    "role_limits",
    "identity_holds",
    "channel_switches",
    "channel_runtime_configs",
    "channel_connections",
    "channel_credentials",
    "channel_oauth_states",
    "channel_conversations",
    WebhookDeliveryRow.__tablename__,
)
POSTGRES = os.getenv("TEST_POSTGRES_URI")
MINUTE = 60 * PACE
WAIT = 10  # Generous: a busy machine must not fail a test.


class Company:
    """An installation, its sign-in service and its Slack."""

    def __init__(self, folder, repo, signer, line, slack):
        self.folder, self.repo, self.signer, self.line, self.slack = folder, repo, signer, line, slack
        self.block = dict(BLOCK, web_client_factory=slack.web)
        self.taken = []  # The text of every message somebody begins to work on.
        self.may_answer = asyncio.Event()
        self.may_answer.set()
        self.removed = []  # What was stored as removed.
        self.stores = self.stores_fail = 0
        self.services = []
        self.pauses = []

    async def start(self, *, wait=True, **options):
        settings = {"slack": self.block, **options.pop("settings", {})}
        service = ChannelService(
            settings, connection_repo=self.repo, store=JsonChannelStore(self.folder / f"threads-{len(self.services)}.json"), slack_line_service=options.pop("line_service", LineService(f"https://{HOST}", ID, SECRET)), **options
        )
        service.catalog_apps = service.manager._catalog_apps = frozenset(["slack"])
        if POSTGRES:
            service.manager._inbound_dedupe_store = PostgresInboundDedupeStore(self.repo.session_factory)
        service.manager._handle_message = self._work_of(service)
        service._load_channel_config = lambda name: None
        self.services.append(service)
        await service.start()
        if wait:
            await wait_until(lambda: self.channel is not None and self.channel.is_running and self.channel.line_down_since is None, timeout=WAIT)
        return service

    def _work_of(self, service):
        async def work(msg):
            self.taken.append(msg.text)
            await self.may_answer.wait()
            await service.bus.publish_outbound(OutboundMessage("slack", msg.chat_id, "thread", f"Answer to {msg.text}", thread_ts=msg.thread_ts, metadata=msg.metadata, connection_id=msg.connection_id))

        return work

    @property
    def service(self):
        return self.services[-1]

    @property
    def channel(self):
        return self.service.get_channel("slack")

    def answers(self, text):
        return self.slack.texts().count(f"Answer to {text}")

    async def answered(self, text):
        await wait_until(lambda: self.answers(text), timeout=WAIT)

    async def settled(self):
        """Long enough for Slack's last try, and for whatever would come twice."""
        await asyncio.sleep(0.1)
        await self.service.bus.join_inbound()


@asynccontextmanager
async def _database(path, *names):
    """A new database with these tables: a schema of ``TEST_POSTGRES_URI``, or a file."""
    schema = f"slack_line_{uuid4().hex}" if POSTGRES else None
    engine = _postgres(schema) if POSTGRES else _sqlite(path)
    try:
        async with engine.begin() as db:
            if schema:
                await db.execute(sa.schema.CreateSchema(schema))
            await db.run_sync(Base.metadata.create_all, tables=[Base.metadata.tables[name] for name in names])
        yield engine
        if schema:
            async with engine.begin() as db:
                await db.execute(sa.schema.DropSchema(schema, cascade=True))
    finally:
        await engine.dispose()


def _postgres(schema):
    url = sa.make_url(POSTGRES)
    return create_async_engine(url.set(drivername="postgresql+asyncpg", query={}), connect_args={"server_settings": {"search_path": schema}})


def _sqlite(path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}", connect_args=SQLITE_CONNECT_ARGS)

    @sa.event.listens_for(engine.sync_engine, "connect")
    def hurry(connection, _):
        cursor = connection.cursor()
        cursor.execute("PRAGMA synchronous=OFF")
        cursor.close()

    return engine


@pytest.fixture
def fast(monkeypatch):
    """The back-off as fast as Slack here is."""
    monkeypatch.setattr(slack_line, "FIRST_PAUSE_SECONDS", 1 * PACE)
    monkeypatch.setattr(slack_line, "LAST_PAUSE_SECONDS", MINUTE)
    monkeypatch.setattr(slack_line, "HELD_SECONDS", MINUTE)
    monkeypatch.setattr(slack_line, "DOWN_SECONDS", MINUTE)
    monkeypatch.setattr(slack_line, "_CHECK_SECONDS", 0.05)


@pytest_asyncio.fixture
async def company(tmp_path, monkeypatch, fast):
    monkeypatch.setattr(service_credentials, "_told", set())
    monkeypatch.setattr(service_credentials, "_refused_at", set())
    monkeypatch.setattr(slack_line, "_trouble", None, raising=False)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    guard = loopback_only.install(monkeypatch)
    guard.names[HOST] = [PUBLIC_IP]
    # The tables alone, and no waiting for the disk: every test starts an installation.
    databases = AsyncExitStack()
    engine = await databases.enter_async_context(_database(tmp_path / "app.db", *TABLES))
    repo = ChannelConnectionRepository(async_sessionmaker(engine, expire_on_commit=False))
    for person in ("1", "2"):
        await repo.upsert_connection(owner_user_id=f"user-{person}", provider="slack", external_account_id=f"U{person}", workspace_id="T1")
    signer = SignInServiceStub(host=HOST, apps={"slack": App()}, installations={ID: Installation(SECRET, "https://app.example.test/api/connections/callback")})
    with signer:
        route_service_stubs(monkeypatch, SimpleNamespace(host=HOST, port=signer.port))
        async with LineStub({ID: SECRET}, tmp_path) as line:
            signer.line = line
            guard.routes[(PUBLIC_IP, 443)] = ("127.0.0.1", line.port)
            slack = Slack(line.trust)
            monkeypatch.setattr("slack_sdk.web.async_client.AsyncWebClient", slack.asynchronous)
            here = Company(tmp_path, repo, signer, line, slack)
            here.guard = guard

            def mark_removed(store, added):
                here.stores += 1
                if here.stores_fail:
                    here.stores_fail -= 1
                    raise RuntimeError("the database is away")
                here.removed.append(added)
                return True

            monkeypatch.setattr("app.channels.service.mark_removed", mark_removed)
            pause = SlackChannel._pause

            async def noted(channel, seconds):
                here.pauses.append(seconds)
                await pause(channel, seconds)

            monkeypatch.setattr(SlackChannel, "_pause", noted)
            try:
                yield here
            finally:
                here.may_answer.set()
                for service in here.services:
                    await service.stop()
                await databases.aclose()
    guard.assert_nothing_blocked()


# A line that holds


async def test_a_message_is_taken_in_confirmed_and_answered(company):
    await company.start()
    assert await company.line.slack_sends(message("Which jobs?", ts="1.1")) == 1
    await company.answered("Which jobs?")
    assert company.slack.texts() == [":hourglass_flowing_sand: Working on it...", "Answer to Which jobs?"]
    assert ("1.1", "eyes") in company.slack.reactions
    # No key of the company's own is asked for, and the service knows who asks.
    assert {path for path in company.signer.saw(SECRET)} == {"/slack/connections"}
    assert company.channel.link_values == {"team": "T1", "bot_user": "UBOT", "app_id": "A1"}


async def test_a_mention_in_a_channel_is_answered_without_the_name_of_the_bot(company):
    await company.start()
    assert await company.line.slack_sends(message("<@UBOT> Which jobs?", ts="1.1", channel="C1", kind="app_mention")) == 1
    await company.answered("Which jobs?")


async def test_what_needs_no_answer_is_confirmed(company):
    await company.start()
    for payload in (
        message("I am the bot", ts="1.1", bot_id="B1"),
        message("", ts="1.2"),
        message("joined", ts="1.3", subtype="channel_join"),
        message("edited", ts="1.4", subtype="message_changed", message={"text": "edited", "user": "U1"}),
        {"team_id": "T1", "event": {"type": "team_rename"}},
        {"team_id": "T1"},
        {"team_id": "T1", "event": "odd"},
    ):
        assert await company.line.slack_sends(payload) == 1, payload
    assert company.taken == [] and company.slack.posts == []


async def test_the_same_message_as_two_events_loses_neither(company):
    """Slack sends a reply that also went to the channel as an ignored kind and as a mention."""
    await company.start()
    assert await company.line.slack_sends(message("<@UBOT> Which jobs?", ts="1.1", channel="C1", subtype="thread_broadcast")) == 1
    assert await company.line.slack_sends(message("<@UBOT> Which jobs?", ts="1.1", channel="C1", kind="app_mention")) == 1
    await company.answered("Which jobs?")


# A line that breaks


@pytest.mark.parametrize("cut", ["before", "during", "after"])
async def test_a_break_around_confirming_loses_nothing_and_answers_once(company, cut):
    await company.start()
    company.line.cut = cut
    assert await company.line.slack_sends(message("Which jobs?", ts="1.1"), comes_back=True) in (2, 3, 4)
    await company.answered("Which jobs?")
    await company.settled()
    assert company.taken == ["Which jobs?"]
    assert company.slack.texts().count(":hourglass_flowing_sand: Working on it...") == 1


async def test_a_break_of_ten_seconds(company):
    await company.start()
    company.line.go()
    trying = asyncio.create_task(company.line.slack_sends(message("in the break", ts="1.1"), comes_back=True))
    await asyncio.sleep(10 * PACE)
    company.line.away = False
    assert await trying in (3, 4)
    assert await company.line.slack_sends(message("after it", ts="1.2")) in (1, 2, 3)
    await company.answered("in the break")
    await company.answered("after it")
    await company.settled()
    assert company.taken == ["in the break", "after it"]


async def test_a_break_of_ten_minutes(company):
    """What Slack gave up on is not answered later. The rest is, once."""
    await company.start()
    company.line.go()
    assert await company.line.slack_sends(message("too early", ts="1.1")) is None
    tried = company.line.tries
    late = asyncio.create_task(company.line.slack_sends(message("in time", ts="1.2"), comes_back=True))
    await wait_until(lambda: company.line.tries == tried + 3, timeout=WAIT)
    assert company.channel.is_running and company.service.get_status()["channels"]["slack"]["running"] is False
    company.line.away = False
    assert await late == 4
    await company.answered("in time")
    await company.settled()
    assert company.taken == ["in time"]
    assert company.service.get_status()["channels"]["slack"]["running"] is True


async def test_a_restart(company):
    first = await company.start()
    assert await company.line.slack_sends(message("before", ts="1.1")) == 1
    await company.answered("before")
    stopping = asyncio.create_task(first.stop())
    trying = asyncio.create_task(company.line.slack_sends(message("in the restart", ts="1.2"), comes_back=True))
    await stopping
    await company.start()
    assert await trying in (1, 2, 3, 4)
    await company.answered("in the restart")
    assert await company.line.slack_sends(message("after", ts="1.3")) in (1, 2)
    await company.answered("after")
    await company.settled()
    assert company.taken == ["before", "in the restart", "after"]


async def test_an_answer_that_is_ready_while_the_line_is_down_is_sent(company):
    await company.start()
    company.may_answer.clear()
    assert await company.line.slack_sends(message("Which jobs?", ts="1.1")) == 1
    await wait_until(lambda: company.taken, timeout=WAIT)
    company.line.go()
    await wait_until(lambda: company.channel.line_down_since, timeout=WAIT)
    # Longer than the monitor needs to find an app that does not run.
    await asyncio.sleep(2.3)
    company.may_answer.set()
    await company.answered("Which jobs?")
    assert company.line.line is None and company.channel.is_running


async def test_a_line_that_ends_without_a_word_is_noticed_at_once(company):
    await company.start()
    began = time.monotonic()
    company.line.drop()
    await wait_until(lambda: len(company.line.lines) == 2, timeout=WAIT)
    assert time.monotonic() - began < 3  # The SDK alone needs more than twenty seconds.


# Not taken in, so not confirmed


async def test_a_full_queue_does_not_confirm(company):
    await company.start(settings={"inbound_queue_maxsize": 1, "max_concurrency": 1})
    company.may_answer.clear()
    assert await company.line.slack_sends(message("at work", ts="1.1")) == 1
    await wait_until(lambda: company.taken, timeout=WAIT)
    assert await company.line.slack_sends(message("in the queue", ts="1.2")) == 1
    company.line.waits = 0.7
    said = len(company.slack.posts)
    trying = asyncio.create_task(company.line.slack_sends(message("too many", ts="1.3")))
    await wait_until(lambda: company.line.sent == 4, timeout=WAIT)
    assert not trying.done()
    await asyncio.sleep(0.05)
    assert len(company.slack.posts) == said  # Nobody is told that work begins.
    company.line.waits = WAIT
    company.may_answer.set()
    # The first try found no place. Which later one does depends on how fast the store is.
    assert await trying in (2, 3, 4)
    await company.answered("too many")
    await company.settled()
    assert company.taken == ["at work", "in the queue", "too many"]


@pytest.mark.parametrize("gives_back", [True, False], ids=["claim given back", "claim kept by the database"])
async def test_a_database_that_is_away_does_not_confirm(company, monkeypatch, gives_back):
    service = await company.start()
    monkeypatch.setattr(slack_line, "LOOK_UP_SECONDS", 0.4)
    question, find, away = message("Which jobs?", ts="1.1"), company.repo.find_connection_by_external_identity, ["error", "silence"]

    async def broken(**asked):
        if not away:
            return await find(**asked)
        if away.pop(0) == "error":
            raise RuntimeError("the database is away: Which jobs?")
        await asyncio.sleep(60)

    monkeypatch.setattr(company.repo, "find_connection_by_external_identity", broken)
    if not gives_back:
        service.manager._inbound_dedupe_store.forget = AsyncMock(side_effect=RuntimeError("away as well"))
    for left in (["silence"], []):
        assert not await company.line.deliver(question, waits=1)
        await wait_until(lambda left=left: away == left and not service._slack_intake._works, timeout=WAIT)
    monkeypatch.setattr(slack_line, "LOOK_UP_SECONDS", WAIT)
    assert await company.line.deliver(question, waits=WAIT)
    await company.answered("Which jobs?")
    await company.settled()
    assert company.taken == ["Which jobs?"]


async def test_a_code_is_not_confirmed_while_the_database_is_away(company, monkeypatch):
    await company.start()
    code = await _code(company)
    confirm, away = company.repo.confirm_binding, [1]

    async def broken(**asked):
        if away:
            away.pop()
            raise RuntimeError
        return await confirm(**asked)

    monkeypatch.setattr(company.repo, "confirm_binding", broken)
    connecting = message(f"/connect {code}", ts="1.1", user="U3")
    assert not await company.line.deliver(connecting, waits=1)
    await wait_until(lambda: not away and not company.service._slack_intake._works, timeout=WAIT)
    assert await company.line.deliver(connecting, waits=WAIT)
    await wait_until(lambda: company.slack.posts, timeout=WAIT)
    assert "Is that not you" in company.slack.texts()[0]


async def test_a_slow_slack_does_not_hold_the_confirmation_or_the_loop(company, monkeypatch):
    monkeypatch.setattr(slack_line, "TAKE_IN_SECONDS", 4)  # The claim comes out of it as well.
    await company.start()
    asked, go_on = threading.Event(), threading.Event()
    monkeypatch.setattr(Slack, "reactions_add", lambda self, **_: asked.set() or go_on.wait(6 * WAIT))
    try:
        # The other side of the line runs on the same loop.
        assert await company.line.deliver(message("Which jobs?", ts="1.1"), waits=WAIT)
        assert asked.is_set() and not go_on.is_set()
    finally:
        go_on.set()


# The same event twice


@pytest.mark.parametrize("at_once", [True, False])
async def test_the_same_event_twice_is_answered_once(company, at_once):
    await company.start()
    payload = message("Which jobs?", ts="1.1")
    if at_once:
        assert await asyncio.gather(*(company.line.deliver(payload) for _ in range(4))) == [True] * 4
    else:
        assert [await company.line.deliver(payload) for _ in range(3)] == [True] * 3
    await company.answered("Which jobs?")
    await company.settled()
    assert company.taken == ["Which jobs?"]
    assert len(company.slack.posts) == 2 and [name for _, name in company.slack.reactions].count("eyes") == 1


async def test_of_two_at_once_neither_is_confirmed_if_the_first_is_not_taken_in(company, monkeypatch):
    await company.start()
    company.line.waits = 1
    find, inside, go_on = company.repo.find_connection_by_external_identity, asyncio.Event(), asyncio.Event()

    async def breaks(**asked):
        inside.set()
        await go_on.wait()
        raise RuntimeError

    monkeypatch.setattr(company.repo, "find_connection_by_external_identity", breaks)
    payload = message("Which jobs?", ts="1.1")
    first = asyncio.create_task(company.line.deliver(payload))
    await asyncio.wait_for(inside.wait(), WAIT)
    second = asyncio.create_task(company.line.deliver(payload))
    await asyncio.sleep(0.2)
    go_on.set()
    assert [await first, await second] == [False, False]
    monkeypatch.setattr(company.repo, "find_connection_by_external_identity", find)
    assert await company.line.deliver(payload, waits=WAIT) is True
    await company.answered("Which jobs?")
    await company.settled()
    assert company.taken == ["Which jobs?"]


async def _code(company):
    code = "A" * 21 + "w"
    await company.repo.create_oauth_state(owner_user_id="user-3", provider="slack", state=code, expires_at=datetime.now(UTC) + timedelta(minutes=5))
    return code


@pytest.mark.parametrize("at_once", [True, False])
async def test_connecting_twice_is_answered_once(company, at_once):
    await company.start()
    payload = message(f"/connect {await _code(company)}", ts="1.1", user="U3")
    if at_once:
        assert await asyncio.gather(*(company.line.deliver(payload) for _ in range(3))) == [True] * 3
    else:
        assert [await company.line.deliver(payload) for _ in range(3)] == [True] * 3
    await wait_until(lambda: company.slack.posts, timeout=WAIT)
    await company.settled()
    assert len(company.slack.posts) == 1 and "Is that not you" in company.slack.texts()[0]
    assert len(await company.repo.list_connections("user-3")) == 1


async def test_a_code_that_others_can_read_is_refused_once_and_kept_for_its_sender(company):
    await company.start()
    code = await _code(company)
    payload = message(f"<@UBOT> /connect {code}", ts="1.1", user="U3", channel="C1", kind="app_mention")
    assert [await company.line.deliver(payload) for _ in range(2)] == [True] * 2
    await wait_until(lambda: company.slack.posts, timeout=WAIT)
    await company.settled()
    assert company.slack.texts() == ["Nothing is connected. Send this to me as a direct message, not in a channel."]
    assert await company.line.slack_sends(message(f"/connect {code}", ts="1.2", user="U2", channel="D2")) == 1
    await wait_until(lambda: len(company.slack.posts) == 2, timeout=WAIT)
    assert await company.repo.list_connections("user-3") == []


async def test_connecting_does_not_wait_for_the_names(company, monkeypatch):
    await company.start()
    go_on = threading.Event()
    monkeypatch.setattr(Slack, "users_info", lambda self, **_: go_on.wait(WAIT) and {})
    assert await company.line.deliver(message(f"/connect {await _code(company)}", ts="1.1", user="U3"))
    assert company.slack.posts == []
    go_on.set()


# Which events are ours


async def test_an_event_of_another_workspace_is_confirmed_and_dropped(company, caplog):
    await company.start()
    with caplog.at_level(logging.INFO):
        assert await company.line.slack_sends(message("not ours", ts="1.1", team="T2")) == 1
    assert company.taken == [] and company.slack.posts == []
    (line,) = [record.getMessage() for record in caplog.records if "another workspace" in record.getMessage()]
    assert not any(value in line for value in ("not ours", "T2", "U1", "D1"))


async def test_what_was_written_while_slack_was_off_is_confirmed_and_dropped(company):
    await company.start()
    stamp = datetime.now(UTC).timestamp()
    for enabled in (False, True):
        await set_switch(company.repo.session_factory, "slack", enabled, "admin", configured=True)
    await company.service.refresh_switch("slack")
    assert await company.line.slack_sends(message("while off", ts=str(stamp - 60))) == 1
    assert await company.line.slack_sends(message("while on", ts=str(stamp + 60))) == 1
    await company.answered("while on")
    assert company.taken == ["while on"]


# Dialling


async def test_every_dial_takes_a_new_address(company):
    await company.start()
    for count in (2, 3):
        company.line.drop()
        await wait_until(lambda count=count: len(company.line.lines) == count, timeout=WAIT)
    assert len(set(company.line.dials)) == len(company.line.dials) >= 3


async def test_an_address_that_was_used_does_not_stop_the_line(company):
    await company.start()
    company.line.hands_out = company.line.given[0]
    company.line.drop()
    await wait_until(lambda: company.line.dials.count(company.line.dials[0]) >= 3, timeout=WAIT)
    company.line.hands_out = None
    await wait_until(lambda: company.channel.line_down_since is None, timeout=WAIT)
    assert await company.line.slack_sends(message("Which jobs?", ts="1.1")) == 1


async def test_an_address_that_is_not_the_services_own_is_never_dialled(company, caplog, monkeypatch):
    monkeypatch.setattr(slack_line, "LAST_PAUSE_SECONDS", PACE)
    addresses = [
        "wss://elsewhere.example.test/line?ticket=secret-ticket",
        f"ws://{HOST}/line?ticket=secret-ticket",
        f"wss://{HOST}:8443/line?ticket=secret-ticket",
        f"wss://{HOST}@elsewhere.example.test/line?ticket=secret-ticket",
        f"wss://{HOST}.elsewhere.example.test/line?ticket=secret-ticket",
        f"wss://{HOST}/line?ticket=secret-ticket\r\nX: 1",
        "wss://[broken/secret-ticket",
        7,
    ]
    company.line.hands_out = addresses[0]
    await company.start(wait=False)
    for address in addresses:
        company.line.hands_out = address
        # The third is asked for only once the second was judged.
        await wait_until(lambda address=address: company.line.given.count(address) >= 3, timeout=WAIT)
        assert company.line.dials == [] and company.guard.routed == [], address
    assert [record.getMessage() for record in caplog.records if "not its own" in record.getMessage()] == ["slack: the sign-in service named an address for its line that is not its own; it is not used"]
    assert "secret-ticket" not in caplog.text


async def test_the_pauses_grow_to_a_minute_and_begin_again_after_a_line_that_held(company, monkeypatch):
    monkeypatch.setattr(slack_line, "HELD_SECONDS", 6 * WAIT)  # No line here holds for a minute, yet.
    company.line.away = True
    await company.start(wait=False)
    await wait_until(lambda: len(company.pauses) >= 9, timeout=WAIT)
    in_life = [pause / PACE for pause in company.pauses[:9]]
    for pause, least in zip(in_life, (1, 2, 4, 8, 16, 32, 60, 60, 60)):
        assert least <= pause * 1.0001 and pause <= min(60, least * 1.25) * 1.0001
    company.line.away = False
    await wait_until(lambda: company.line.line, timeout=WAIT)
    del company.pauses[:]
    company.line.drop()  # It held for less than a minute.
    await wait_until(lambda: len(company.line.lines) == 2 and company.channel.line_down_since is None, timeout=WAIT)
    assert company.pauses[0] / PACE > 30
    monkeypatch.setattr(slack_line, "HELD_SECONDS", MINUTE)
    await asyncio.sleep(MINUTE * 1.3)
    del company.pauses[:]
    company.line.drop()
    await wait_until(lambda: company.pauses, timeout=WAIT)
    assert company.pauses[0] / PACE < 2


async def test_a_new_line_that_is_asked_for_is_there_before_the_old_one_goes(company):
    await company.start()
    await asyncio.sleep(2 * PACE)
    del company.pauses[:]
    await company.line.ask_to_dial_again()
    async with asyncio.timeout(WAIT):
        while len(company.line.lines) < 2:
            assert company.channel.line_down_since is None
            await asyncio.sleep(0.005)
    assert company.pauses == [] and company.slack.dialled_by_sdk == 0
    assert await company.line.slack_sends(message("Which jobs?", ts="1.1")) in (1, 2)
    await company.answered("Which jobs?")
    await wait_until(lambda: len(_line_threads()) <= 6, timeout=WAIT)  # Those of one line.


async def test_two_installations_with_one_id_do_not_pull_at_each_other(company):
    """A newer line ends an older one. Each side waits longer every time."""
    await company.start()
    await company.start()
    company.line.lines.clear()
    await asyncio.sleep(6 * MINUTE)
    assert len(company.line.lines) < 25


async def test_a_line_that_never_greets_is_given_up(company, monkeypatch):
    monkeypatch.setattr(slack_line, "_ANSWER_SECONDS", 3)  # Getting the address has to fit in too.
    company.line.silent = True
    await company.start(wait=False)
    await wait_until(lambda: len(company.line.dials) >= 2, timeout=WAIT)
    assert company.channel.line_down_since is not None


async def test_a_refused_id_is_told_once_and_tried_every_minute(company, caplog):
    company.line.installations[ID] = "another secret"
    await company.start(wait=False)
    await wait_until(lambda: len(company.pauses) >= 3, timeout=WAIT)
    assert all(pause / PACE == pytest.approx(60) for pause in company.pauses)
    assert sum("does not accept this installation's ID and secret" in record.getMessage() for record in caplog.records) == 1
    company.line.installations[ID] = SECRET
    await wait_until(lambda: company.channel.line_down_since is None, timeout=WAIT)


# Whether it runs


async def test_less_than_a_minute_is_nobodys_concern(company, monkeypatch):
    service = await company.start()
    company.line.go()
    await wait_until(lambda: company.channel.line_down_since, timeout=WAIT)
    down = company.channel.line_down_since
    now = SimpleNamespace(monotonic=lambda: down + MINUTE * 0.98)
    monkeypatch.setattr("app.channels.service.time", now)
    assert service.get_status()["channels"]["slack"]["running"] is True
    now.monotonic = lambda: down + MINUTE * 1.02  # Not exactly: the difference of two floats may round down.
    assert service.get_status()["channels"]["slack"]["running"] is False
    assert company.channel.is_running


async def test_no_workspace_ends_the_dialling_and_is_stored(company):
    company.line.no_workspace = True
    await company.start(wait=False)
    await wait_until(lambda: "slack" in company.service._refused_apps, timeout=WAIT)
    asked = len(company.signer.requests_to("/slack/connections"))
    await asyncio.sleep(0.5)
    assert len(company.signer.requests_to("/slack/connections")) == asked == 1
    assert company.removed == ["adding-1"] and company.channel is None


async def test_a_token_that_slack_refuses_at_the_start_is_a_removed_app(company):
    company.slack.refuses = "account_inactive"
    await company.start(wait=False)
    await wait_until(lambda: "slack" in company.service._refused_apps, timeout=WAIT)
    assert company.removed == ["adding-1"] and company.line.given == []


@pytest.mark.parametrize("trouble", ["missing_scope", None])
async def test_other_trouble_with_slack_at_the_start_removes_nothing(company, trouble):
    company.slack.refuses, company.slack.away = trouble, trouble is None
    await company.start(wait=False)
    await wait_until(lambda: company.slack.asked, timeout=WAIT)
    company.slack.refuses, company.slack.away = None, False
    await wait_until(lambda: company.channel is not None and company.channel.line_down_since is None, timeout=WAIT)
    assert company.removed == []


async def test_an_app_that_was_taken_out_and_not_added_again_waits(company):
    company.block.pop("bot_token")
    await company.start(wait=False)
    await wait_until(lambda: "slack" in company.service._refused_apps, timeout=WAIT)
    assert company.removed == [] and company.slack.asked == 0 and company.line.given == []


async def test_the_app_is_removed_in_slack(company, monkeypatch):
    await company.start()
    gone = {"team_id": "T1", "event": {"type": "app_uninstalled"}}
    # A late one: the app was added again since, and its token is good.
    assert await company.line.slack_sends(gone) == 1
    assert company.removed == [] and company.channel.is_running
    # Another workspace's is not ours.
    company.slack.refuses = "token_revoked"
    assert await company.line.slack_sends(gone | {"team_id": "T2"}) == 1
    assert company.removed == []
    company.stores_fail = 1
    assert not await company.line.deliver(gone, waits=1)
    await wait_until(lambda: company.stores == 1, timeout=WAIT)
    assert await company.line.deliver(gone, waits=WAIT)
    assert company.removed == ["adding-1"] and company.stores == 2
    await wait_until(lambda: company.channel is None, timeout=WAIT)
    assert "slack" in company.service._refused_apps


async def test_nothing_is_dialled_without_the_services_settings(company):
    # Keys of the company's own that a file brings in do not make it start either.
    company.block["app_token"] = "xapp-made-up"
    await company.start(wait=False, line_service=None)
    await asyncio.sleep(0.2)
    assert not company.service.get_status()["channels"]["slack"]["running"]
    assert company.slack.asked == 0 and company.line.given == [] and company.guard.routed == []


async def test_the_service_is_known_only_with_address_id_and_secret():
    def given(**changes):
        named = {"sign_in_address": f"https://{HOST}", "client_id": ID, "client_secret": SECRET} | changes
        return LineService.of(SimpleNamespace(catalog=SimpleNamespace(sign_in_address=named["sign_in_address"]), sign_in_settings=SimpleNamespace(client_id=named["client_id"], client_secret=named["client_secret"])))

    assert given() == LineService(f"https://{HOST}", ID, SECRET)
    assert SECRET not in repr(given()) and ID not in repr(given())
    assert LineService.of(None) is None
    assert [given(**{name: None}) for name in ("sign_in_address", "client_id", "client_secret")] == [None] * 3


async def test_of_two_processes_only_the_one_with_the_lease_dials(company, tmp_path):
    leases = AsyncExitStack()
    engine = await leases.enter_async_context(_database(tmp_path / "leases.db", ChannelLeaseRow.__tablename__))

    def lease(owner):
        leadership = ChannelLeadership(SqlChannelLeaseRepository(async_sessionmaker(engine, expire_on_commit=False)), owner_id=owner, lease_seconds=30, grace_seconds=10)
        leadership.operation_timeout = 30
        return leadership

    try:
        a = await company.start(wait=False, leadership=lease("A"))
        await a._supervise_once()
        await wait_until(lambda: (channel := a.get_channel("slack")) is not None and channel.line_down_since is None, timeout=WAIT)
        b = await company.start(wait=False, leadership=lease("B"))
        await b._supervise_once()
        assert b.get_channel("slack") is None and len(company.line.lines) == 1
        await a._supervise_once()
        await b._supervise_once()
        assert b.get_status()["channels"]["slack"]["running"] is True
        # The holder tells the others of a line that is down for a minute.
        company.line.go()
        await asyncio.sleep(MINUTE * 1.5)
        await a._supervise_once()
        await b._supervise_once()
        assert a.get_channel("slack").is_running
        assert b.get_status()["channels"]["slack"]["running"] is False
        # One that has lost its lease does not dial again, before it is stopped too.
        a._leadership.forget("slack")
        await asyncio.sleep(0.1)
        given = len(company.signer.requests_to("/slack/connections"))
        await asyncio.sleep(MINUTE * 2.5)
        assert len(company.signer.requests_to("/slack/connections")) == given
    finally:
        for service in company.services:
            await service.stop()
        await leases.aclose()


# What is left behind


def _line_threads():
    return [thread for thread in threading.enumerate() if "slack_sdk" in getattr(getattr(thread, "_target", None), "__module__", "") or "slack_sdk" in repr(getattr(thread, "_target", ""))]


@pytest.mark.parametrize("moment", ["idle", "dialling", "between dials", "taking in"])
async def test_stopping_leaves_nothing_behind(company, monkeypatch, moment):
    threads, tasks = set(threading.enumerate()), asyncio.all_tasks()
    if moment == "dialling":
        company.line.silent = True
    if moment == "between dials":
        company.line.away = True
        monkeypatch.setattr(slack_line, "FIRST_PAUSE_SECONDS", 60)
        monkeypatch.setattr(slack_line, "LAST_PAUSE_SECONDS", 60)
    service = await company.start(wait=moment in ("idle", "taking in"))
    trying = None
    if moment == "taking in":
        company.line.waits = 1
        inside = asyncio.Event()

        async def hangs(**_):
            inside.set()
            await asyncio.sleep(60)

        monkeypatch.setattr(slack_line, "LOOK_UP_SECONDS", 60)
        monkeypatch.setattr(company.repo, "find_connection_by_external_identity", hangs)
        trying = asyncio.create_task(company.line.deliver(message("Which jobs?", ts="1.1")))
        await asyncio.wait_for(inside.wait(), WAIT)
    elif moment == "dialling":
        await wait_until(lambda: company.line.lines, timeout=WAIT)
    elif moment == "between dials":
        await wait_until(lambda: company.pauses, timeout=WAIT)
    began = time.monotonic()
    await service.stop()
    assert time.monotonic() - began < 2
    if trying is not None:
        assert await trying is False
        # The claim is given back, so that another process takes the message in.
        assert await service.manager._inbound_dedupe_store.record(("slack", "T1", "D1", "1.1")) is False
    for line in company.line.lines:
        await asyncio.wait_for(line.wait_closed(), WAIT)
    await wait_until(lambda: not [task for task in asyncio.all_tasks() - tasks if "websockets" not in repr(task) and "_talk" not in repr(task)], timeout=WAIT)

    def left():
        # The pool of ``asyncio.to_thread`` and the stubs keep theirs.
        return [thread for thread in set(threading.enumerate()) - threads if not thread.name.startswith("asyncio_") and "process_request" not in thread.name and "aiosqlite" not in repr(thread)]

    await wait_until(lambda: not left(), timeout=WAIT)


async def test_a_stop_ends_the_line_although_a_library_lost_its_cancellation(company, monkeypatch):
    """The HTTP client ends its own attempts to connect by cancelling, and can take a stop's for one of those."""
    asked, given = asyncio.Event(), LineService.new_address

    async def loses_it(service):
        asked.set()
        with suppress(asyncio.CancelledError):
            await asyncio.sleep(60)
        return await given(service)

    monkeypatch.setattr(LineService, "new_address", loses_it)
    service = await company.start(wait=False)
    await asyncio.wait_for(asked.wait(), WAIT)
    await wait_until(lambda: company.channel, timeout=WAIT)
    channel = company.channel
    await service.stop()
    assert channel._lines == [] and channel.line_down_since is None
    for line in company.line.lines:
        await asyncio.wait_for(line.wait_closed(), WAIT)


async def test_no_token_secret_address_or_text_is_logged(company, monkeypatch, caplog):
    """With the SDK's real client for the answers, and everything logged that can be."""
    from slack_sdk import WebClient

    caplog.set_level(logging.DEBUG)
    # The WebSocket server here is the other side. The SQLite driver shows every
    # value of every statement at this level, whatever the product does.
    for name in ("websockets.server", "aiosqlite"):
        monkeypatch.setattr(logging.getLogger(name), "disabled", True)
    async with LocalHttpServer(body={"ok": True, "ts": "2.2"}) as web:
        company.block["web_client_factory"] = lambda **options: WebClient(base_url=f"http://127.0.0.1:{web.port}/", ssl=company.line.trust, **options)
        await company.start()
        assert await company.line.slack_sends(message("a very private question", ts="1.1")) == 1
        await wait_until(lambda: any("Answer to a very private question" in str(sent) for sent in web.requests), timeout=WAIT)
        assert await company.line.slack_sends(message("of another company", ts="1.2", team="T2")) == 1
        await company.line.line.send("{ a very private question")
        await company.line.line.send(json.dumps({"type": "odd", "text": "a very private question"}))
        monkeypatch.setattr(company.repo, "find_connection_by_external_identity", AsyncMock(side_effect=RuntimeError("a very private question")))
        company.line.waits = 1
        assert await company.line.deliver(message("a very private question", ts="1.3")) is False
        company.line.hands_out = company.line.given[0]
        company.line.drop()
        await wait_until(lambda: len(company.line.dials) >= 3, timeout=WAIT)
        await company.service.stop()
    everything = "\n".join(f"{record.getMessage()} {record.args} {record.exc_text or ''}" for record in caplog.records)
    assert "[Bus] inbound enqueued" in everything
    for secret in (TOKEN, SECRET, "ticket-", "very private question", "of another company"):
        assert secret not in everything
