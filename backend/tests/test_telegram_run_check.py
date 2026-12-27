"""One permission check of a run is one short look: what it asks, how late it still sees a change, what it costs.

The run's path checks sixteen times, before every effect and after every wait. Nothing of a check is kept for the
next one. These tests take one fact away at every point inside a check, and between two checks.
"""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime

import pytest
from _telegram_repository_test_support import db as db
from sqlalchemy import event, insert, select, text, update
from sqlalchemy.util.concurrency import await_only
from test_telegram_instance_publication import publication as publication
from test_telegram_open_questions import chat as chat
from test_telegram_publication_authority import attempt_environment as attempt_environment
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from app.channels.execution import ChannelExecutionProtocolError
from deerflow.config.app_config import peek_loaded_app_config
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.config.authorization_config import AuthorizationConfig
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentInstanceRow
from deerflow.persistence.channel_connections.model import ChannelConnectionRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow, TelegramInstancePolicyRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio

FACTS = ("account", "conversation right", "synth right", "link", "connection", "synth", "policy", "access", "participant", "conversation", "sign-on only", "roles", "thread owner", "link state", "link health", "record")
# How many statements of the check may follow the last question about a fact: a change that lands among them is for
# the next check to see. Every other fact is asked by the last statement. A larger number means a later refusal.
# Before each fact was asked once, 12 or 15 followed the right to the conversation, 5 the right to synths, 9 or 12 the
# connection, 3 the configuration's sign-on-only mode and 5 its roles. A damaged record of a synth had 1 as well.
AFTER_THE_LAST_QUESTION = {"conversation right": 2, "synth right": 2, "connection": 3, "sign-on only": 2, "roles": 2, "record": 1}
STATEMENTS = {"thread_read": 4, "run_create": 8}  # Creating asks everything again after the machine.
TRANSACTIONS = {"thread_read": 2, "run_create": 4}  # The configuration is read between two.


@pytest.fixture
def synth(publication):
    """A synth's conversation, with accounts looked up as at the Gateway: in the session of who asks."""
    from app.gateway.storage_spaces import human_lookup

    publication.http_app.state.agent_instances.directory.human = human_lookup(publication.live.users)
    return publication


def _changes(e, fact):
    """The rows that take this fact away, and what they say then."""
    link = e.link
    synth = AgentInstanceRow.id == link.agent_ref
    gone = {"owner_id": None, "previous_owner_id": link.owner_user_id, "ownerless_since": datetime.now(UTC), "ownerless_reason": "account-off", "sharing": "shared"}
    return {
        "conversation right": (UserRow, UserRow.id == link.owner_user_id, {"system_role": "admin"}),
        "synth right": (UserRow, UserRow.id == link.owner_user_id, {"system_role": "admin"}),
        "link": (TelegramBotLinkRow, TelegramBotLinkRow.id == link.id, {"token_revision": link.token_revision + 1}),
        "link state": (TelegramBotLinkRow, TelegramBotLinkRow.id == link.id, {"state": "held"}),
        "link health": (TelegramBotLinkRow, TelegramBotLinkRow.id == link.id, {"health": "conflict"}),
        "connection": (ChannelConnectionRow, ChannelConnectionRow.id == link.connection_id, {"status": "revoked"}),
        "synth": (AgentInstanceRow, synth, {"status": "suspended"}),
        "record": (AgentInstanceRow, synth, {"name": ""}),
        "policy": (TelegramInstancePolicyRow, TelegramInstancePolicyRow.instance_id == link.agent_ref, {"policy": "off"}),
        "access": (AgentInstanceRow, synth, gone),
        "participant": (AgentConversationParticipantRow, AgentConversationParticipantRow.thread_id == e.thread_id, {"left_at": datetime.now(UTC)}),
        "conversation": (AgentConversationRow, AgentConversationRow.thread_id == e.thread_id, {"requester_id": "somebody-else"}),
        "thread owner": (ThreadMetaRow, ThreadMetaRow.thread_id == e.thread_id, {"user_id": "somebody-else"}),
        "account": (DisabledIdentityRow, DisabledIdentityRow.subject == link.owner_user_id, {"issuer": LOCAL_ACCOUNT_ISSUER}),
    }[fact]


async def take_away(e, fact):
    """Commit the change on a connection of its own, or change the configuration. Gives what puts it back."""
    if fact in ("sign-on only", "roles"):
        config = peek_loaded_app_config()
        owner, name, value = (config.auth.local, "enabled", False) if fact == "sign-on only" else (config, "authorization", rights({"allow": "*", "deny": ["agents:read"]}))
        kept = getattr(owner, name)
        setattr(owner, name, value)

        async def restored():
            setattr(owner, name, kept)

        return restored
    table, where, values = _changes(e, fact)
    async with e.db.sessions.begin() as writer:
        before = (await writer.execute(select(*(table.__table__.c[name] for name in values)).where(where))).mappings().one()
        assert (await writer.execute(update(table).where(where).values(**values))).rowcount == 1

    async def restore():
        async with e.db.sessions.begin() as writer:
            await writer.execute(update(table).where(where).values(**before))

    return restore


def rights(user, admin=None):
    """What the two roles may do."""
    roles = {"user": {"routes": user}, "admin": {"routes": admin or user}}
    provider = {"use": "deerflow.authz.rbac:RbacAuthorizationProvider", "config": {"roles": roles}}
    return AuthorizationConfig.model_validate({"enabled": True, "provider": provider})


async def with_rows(e, monkeypatch, denied="threads:read"):
    """Every fact has a row to change, and an administrator lacks one right here."""
    config = peek_loaded_app_config()
    monkeypatch.setattr(config, "authorization", rights({"allow": "*"}, {"allow": "*", "deny": [denied]}))
    monkeypatch.setattr(config.auth.local, "enabled", True)
    at = datetime.now(UTC)
    async with e.db.sessions.begin() as writer:
        await writer.execute(insert(TelegramInstancePolicyRow).values(instance_id=e.link.agent_ref, policy="allowed", updated_by=e.link.owner_user_id, updated_at=at))
        # An unrelated issuer turns nobody off.
        await writer.execute(insert(DisabledIdentityRow).values(issuer="https://elsewhere.example", subject=e.link.owner_user_id, disabled_at=at))


async def captured(e):
    return await e.host.capture(e.link, thread_id=e.thread_id, endpoint_id=e.http_client.endpoint_id)


@dataclass
class Seen:
    statements: list
    transactions: set
    connections: int = 0  # The most that were out of the pool at once.


@asynccontextmanager
async def watched(engine, before=None):
    """The statements and the transactions of the block. ``before(n)`` runs just before statement n goes out."""
    seen, asleep, begun = Seen([], set()), [False], [0]

    def begin(connection):
        begun[0] += 1
        connection.info["begun"] = begun[0]

    def statement(connection, _cursor, words, *_):
        if asleep[0]:
            return
        seen.statements.append(words)
        seen.transactions.add(connection.info["begun"])
        if before is not None:
            asleep[0] = True
            try:
                await_only(before(len(seen.statements)))
            finally:
                asleep[0] = False

    def checkout(*_):
        seen.connections = max(seen.connections, engine.pool.checkedout())

    event.listen(engine.sync_engine, "checkout", checkout)
    event.listen(engine.sync_engine, "begin", begin)
    event.listen(engine.sync_engine, "before_cursor_execute", statement)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "checkout", checkout)
        event.remove(engine.sync_engine, "begin", begin)
        event.remove(engine.sync_engine, "before_cursor_execute", statement)


async def refused(attempt, operation):
    try:
        await attempt.admission.authorize(operation)
    except ChannelExecutionProtocolError:
        return True
    return False


@pytest.mark.parametrize("fact", FACTS)
@pytest.mark.parametrize("operation", ["thread_read", "run_create"])
async def test_a_fact_taken_away_inside_a_check_is_seen_as_late_as_ever(synth, monkeypatch, operation, fact):
    e, length = synth, STATEMENTS[operation]
    await with_rows(e, monkeypatch, "agents:read" if fact == "synth right" else "threads:read")
    answers = []
    for point in range(1, length + 1):
        attempt, put_back = await captured(e), []

        async def change(number, point=point, put_back=put_back):
            if number == point:
                put_back.append(await take_away(e, fact))

        async with watched(e.db.engine, change):
            answers.append(await refused(attempt, operation))
        await put_back[0]()
    seen = length - AFTER_THE_LAST_QUESTION.get(fact, 0)
    assert answers == [True] * seen + [False] * (length - seen)


@pytest.mark.parametrize("fact", FACTS)
@pytest.mark.parametrize("operation", ["thread_read", "run_create"])
async def test_a_fact_taken_away_between_two_checks_stops_the_next_one(synth, monkeypatch, operation, fact):
    """Nothing of a check that allowed it helps the next one."""
    await with_rows(synth, monkeypatch, "agents:read" if fact == "synth right" else "threads:read")
    attempt = await captured(synth)
    assert not await refused(attempt, operation)
    await take_away(synth, fact)
    assert await refused(attempt, operation)


@pytest.mark.parametrize("operation", ["thread_read", "run_create"])
async def test_a_check_is_this_many_statements_in_this_many_transactions(synth, operation):
    attempt = await captured(synth)
    for _again in range(2):
        async with watched(synth.db.engine) as seen:
            await attempt.admission.authorize(operation)
        assert (len(seen.statements), len(seen.transactions), seen.connections) == (STATEMENTS[operation], TRANSACTIONS[operation], 1)
    assert synth.db.engine.pool.checkedout() == 0


async def test_an_ordinary_chat_is_checked_in_two_transactions(attempt_environment):
    e = attempt_environment
    attempt = await e.host.capture(e.link, thread_id="original-thread", endpoint_id=e.client.endpoint_id)
    async with watched(e.db.engine) as seen:
        await attempt.admission.authorize("run_create")
    assert (len(seen.statements), len(seen.transactions)) == (3, 2)


async def test_the_machine_is_asked_without_a_connection_held_and_every_fact_is_read_again_after_it(synth, monkeypatch):
    """The machine reads on its own and may take a while: what the person may do is asked again then."""
    e, held = synth, []
    machine = e.live.authority.admit_synth

    async def asked(view):
        held.append(e.db.engine.pool.checkedout())
        await machine(view)
        put_back.append(await take_away(e, "access"))

    monkeypatch.setattr(e.live.authority, "admit_synth", asked)
    put_back = []
    assert await refused(await captured(e), "run_create")
    assert held == [0]


async def test_a_run_closed_after_the_first_look_does_not_ask_the_machine(synth, monkeypatch):
    e, asked, returned = synth, [], []

    async def machine(view):
        asked.append(view)

    def given_back(*_):
        returned.append(True)
        if len(returned) == 2:  # First for the configuration, then after the look.
            e.host.close_creation()

    monkeypatch.setattr(e.live.authority, "admit_synth", machine)
    attempt = await captured(e)
    event.listen(e.db.engine.sync_engine, "checkin", given_back)
    try:
        assert await refused(attempt, "run_create")
    finally:
        event.remove(e.db.engine.sync_engine, "checkin", given_back)
    assert len(returned) == 2 and asked == []


async def test_a_run_closed_while_the_machine_is_asked_asks_nothing_more(synth, monkeypatch):
    e, before = synth, []

    async def machine(view):
        before.append(len(seen.statements))
        e.host.close_creation()

    monkeypatch.setattr(e.live.authority, "admit_synth", machine)
    attempt = await captured(e)
    async with watched(e.db.engine) as seen:
        assert await refused(attempt, "run_create")
    assert before == [len(seen.statements)]


@pytest.mark.parametrize("change", [{"state": "held"}, {"state": "blocked"}, {"health": "conflict"}, {"health": "token_rejected"}])
async def test_an_ordinary_chat_needs_its_link_connected_and_sound(attempt_environment, change):
    e = attempt_environment
    attempt = await e.host.capture(e.link, thread_id="original-thread", endpoint_id=e.client.endpoint_id)
    await attempt.admission.authorize("run_create")
    async with e.db.sessions.begin() as writer:
        await writer.execute(update(TelegramBotLinkRow).where(TelegramBotLinkRow.id == e.link.id).values(**change))
    assert await refused(attempt, "run_create")


async def test_a_provider_of_rights_is_asked_without_a_connection_held(synth, monkeypatch):
    from app.gateway import authz

    e, held = synth, []
    await with_rows(e, monkeypatch)
    attempt = await captured(e)
    asked = authz._aget_cached_route_provider

    async def provider(config):
        held.append(e.db.engine.pool.checkedout())
        return await asked(config)

    monkeypatch.setattr(authz, "_aget_cached_route_provider", provider)
    await attempt.admission.authorize("run_create")
    assert held and set(held) == {0}


@asynccontextmanager
async def threads_all_busy():
    """As when commands in sandboxes hold every thread of the default executor. Gives how many calls wait for one."""
    loop, free, threads = asyncio.get_running_loop(), threading.Event(), ThreadPoolExecutor(1)
    loop.set_default_executor(threads)
    held = loop.run_in_executor(None, free.wait)
    try:
        yield threads._work_queue.qsize
    finally:
        free.set()
        await held


async def many_checks_wait_without_a_connection(engine, attempts):
    async def says_yes(attempt):
        await attempt.admission.authorize("run_create")

    async with threads_all_busy() as waiting:
        # One after the other, until all wait at once: each finds the connection that the one before gave back. A new
        # one would wait for a thread itself, to look up the name of the database's host.
        checks, until = [], asyncio.get_running_loop().time() + 10
        for attempt in attempts:
            checks.append(asyncio.create_task(says_yes(attempt)))
            while waiting() < len(checks) and asyncio.get_running_loop().time() < until:
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        held, reached = engine.pool.checkedout(), waiting()
        try:
            async with asyncio.timeout(3), engine.connect() as other:
                answered = await other.scalar(text("SELECT 1")) == 1
        except TimeoutError:
            answered = False
    done = await asyncio.gather(*checks, return_exceptions=True)
    assert (held, reached, answered) == (0, len(checks), True)
    assert done == [None] * len(checks)


async def test_checks_that_wait_for_a_thread_keep_no_connection_from_others(synth):
    """The configuration is read in a thread, and all of them may be busy for minutes."""
    engine = synth.db.engine
    many = engine.pool.size() + engine.pool._max_overflow + 5
    await many_checks_wait_without_a_connection(engine, [await captured(synth) for _ in range(many)])


async def test_checks_of_ordinary_chats_that_wait_for_a_thread_keep_none_either(attempt_environment):
    e = attempt_environment
    engine = e.db.engine
    many = engine.pool.size() + engine.pool._max_overflow + 5
    scope = {"thread_id": "original-thread", "endpoint_id": e.client.endpoint_id}
    await many_checks_wait_without_a_connection(engine, [await e.host.capture(e.link, **scope) for _ in range(many)])


async def test_the_file_of_a_custom_agent_is_read_without_a_connection_held(attempt_environment, monkeypatch):
    e, held = attempt_environment, []
    async with e.db.sessions.begin() as writer:
        await writer.execute(update(TelegramBotLinkRow).where(TelegramBotLinkRow.id == e.link.id).values(agent_kind="custom_agent", agent_ref="helper"))
    e.channel.link = link = replace(e.link, agent_kind="custom_agent", agent_ref="helper")
    monkeypatch.setattr("deerflow.config.agents_config.load_agent_config", lambda *_, **__: held.append(e.db.engine.pool.checkedout()))
    attempt = await e.host.capture(link, thread_id="original-thread", endpoint_id=e.client.endpoint_id)
    held.clear()
    await attempt.admission.authorize("run_create")
    assert held == [0]


async def test_the_way_to_the_run_is_checked_sixteen_times(chat, monkeypatch):
    """Before each effect and after each wait. Fewer needs a reason in the pull request, not only a smaller number."""
    from app.telegram_bots.publication_authority import _Admission

    await chat.say(8000, "The first makes the conversation")
    await chat.finish()
    checks, check, started, start = [], _Admission.authorize, [], chat.gateway.start

    async def counted(self, operation):
        if not started:
            checks.append(operation)
        await check(self, operation)

    monkeypatch.setattr(_Admission, "authorize", counted)
    monkeypatch.setattr(chat.gateway, "start", lambda *args: (started.append(True), start(*args)))
    await chat.say(8001, "Good morning")
    assert (len(checks), checks.count("run_create"), checks.count("thread_read"), checks.count("run_read")) == (16, 8, 6, 2)


@pytest.mark.parametrize("number", range(1, 9))
async def test_access_lost_between_two_checks_stops_the_message_at_the_next_one(chat, monkeypatch, number):
    """``number`` counts the checks that lead to the run: from the reservation to the request itself."""
    from app.telegram_bots.publication_authority import _Admission

    await chat.say(8000, "The first makes the conversation")
    await chat.finish()
    checks, check, sent = [], _Admission.authorize, asyncio.Event()

    async def before(self, operation):
        if operation == "run_create" and not sent.is_set():
            checks.append(operation)
            if len(checks) == number:
                async with chat.e.db.sessions.begin() as writer:
                    await writer.execute(chat.e.db.access_lost())
                sent.set()
                with pytest.raises(ChannelExecutionProtocolError):
                    await check(self, operation)
                raise ChannelExecutionProtocolError()
        await check(self, operation)

    monkeypatch.setattr(_Admission, "authorize", before)
    runs = len(chat.gateway.runs)
    await chat.say(8001, "Good morning", admitted=False)
    async with asyncio.timeout(20):
        await sent.wait()
    await asyncio.sleep(0.2)
    assert len(checks) == number and len(chat.gateway.runs) == runs
