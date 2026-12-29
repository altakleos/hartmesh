"""Whoever locks accounts, conversations, Spaces and synths takes them in one order, forced on PostgreSQL.

One path is stopped right after each lock it takes, in turn, until the other
one waits or is done. Two that took the same rows in opposite orders would
then wait for each other, and PostgreSQL would end one of them.
"""

import asyncio
import inspect
import re
from contextvars import ContextVar
from itertools import count
from types import SimpleNamespace

import pytest
import pytest_asyncio
from _storage_spaces_test_support import operation
from fastapi import Request
from sqlalchemy import event, select, text, update
from sqlalchemy import inspect as inspect_database
from sqlalchemy.exc import DBAPIError
from sqlalchemy.util import await_only
from test_account_lock import LOCKS, ORDER
from test_agent_conversations import conversations
from test_agent_kind_release import agents
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts

from app.gateway import storage_spaces
from app.gateway.account_data.delete import delete_account
from app.gateway.account_data.register import Gone
from app.gateway.account_data.selection import statements
from app.gateway.auth import account_work
from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.accounts import AccountsCommand
from app.gateway.auth.models import User
from app.gateway.chat_storage import _snapshot
from app.gateway.conversation_file_import import CapturedFile, MyFileSource, _SourceRole, _spaces
from app.gateway.routers import agent_home
from app.gateway.search_corpus import GatewaySearchCorpus
from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryOwnerGone
from deerflow.agents.memory.database_storage import PeoplesMemories
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence import memory_items
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.base import Base
from deerflow.persistence.models.run_event import RunEventRow, RunEventThreadSeqRow
from deerflow.persistence.spaces.files import SpaceBackingRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.subagent_batches import bound
from deerflow.runtime.events.store.db import DbRunEventStore
from deerflow.runtime.runs.manager import RunManager
from deerflow.spaces.contract import Permission, PrincipalRef

pytestmark = pytest.mark.asyncio
# Whoever holds a person's memories takes nothing after them but the items. Only the removal of an
# account does, at a different place in each of its two steps; it holds the account all the while.
MEMORIES = (
    ("memories", r"^(INSERT INTO|UPDATE) memory_clearings |FROM memory_clearings.* FOR "),
    ("remembered items", r"^(INSERT INTO|UPDATE) memory_items|FROM memory_items.* FOR "),
)
OF_MEMORIES = [name for name, _ in MEMORIES]
KINDS = [(name, re.compile(pattern)) for name, pattern in (*LOCKS, *MEMORIES)]
PATH = ContextVar("path", default=None)
# How each transaction of an import begins: the Home and the source by their ids, the Home once more, the conversation, the synth.
ONCE = ["spaces", "spaces", "spaces", "conversations", "synths"]


class _Path:
    """One path's locks; it stops after number ``stop``, or after the first of that name, until it is let go on."""

    def __init__(self, name, work, stop=None):
        self.name, self.work, self.stop = name, work, stop
        self.locks, self.stopped, self.go_on = [], asyncio.Event(), asyncio.Event()

    async def run(self):
        PATH.set(self)
        try:
            return await self.work()
        except DBAPIError:
            raise
        except Exception as refused:
            # Refused under its locks, because of what the other one did: that is an answer.
            return refused
        finally:
            self.stopped.set()


def _after(_connection, _cursor, statement, *_rest):
    path = PATH.get()
    said = " ".join(statement.split())
    if path is None or not (name := next((name for name, pattern in KINDS if pattern.search(said)), None)):
        return
    path.locks.append(name)
    if not path.stopped.is_set() and path.stop in (len(path.locks), name):
        path.stopped.set()
        await_only(path.go_on.wait())


class _TakenBack(Exception):
    pass


@pytest_asyncio.fixture
async def world(account_storage, monkeypatch):  # noqa: F811 (shared fixture)
    app, repo, sf, files, catalog, _ = account_storage
    engine = sf.kw["bind"]
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite has one writer at a time")
    owner, create = await agents(account_storage, monkeypatch)
    colleague = await repo.create_user(User(email="colleague@example.com", password_hash="fixture"))
    actor = PrincipalRef("human", str(owner.id))
    _, authority, threads, _ = await conversations((app.state.agent_instances, files, sf, catalog))
    app.state.agent_conversations = authority
    async with engine.begin() as connection:
        for model in (RunEventRow, RunEventThreadSeqRow):
            await connection.run_sync(model.__table__.create, checkfirst=True)
    private, shared = await create(), await create("company")
    async with sf.begin() as session:
        session.add(AgentInstanceGrantRow(instance_id=shared.id, user_id=str(colleague.id)))
    chats = {name: (await authority.create(actor=actor, instance_id=synth.id, creation_id=operation()))["thread_id"] for name, synth in (("private", private), ("shared", shared))}
    request = Request({"type": "http", "app": app, "state": {"auth_source": "session", "user": owner}})
    corpus = GatewaySearchCorpus(threads, DbRunEventStore(sf), RunManager(), actor.subject_id, request=request)
    found = {thread.thread_id: thread for thread in await corpus.threads()}
    execution = await authority.execution(actor=actor, thread_id=chats["private"])
    command = AccountsCommand(repo, tokens=None, schedules=None, wait_seconds=0)
    monkeypatch.setattr(bound, "known_agent_batch_scope", lambda spec: SimpleNamespace(instance_id=private.id, token_version=0, system_role="admin", oauth_id=None, oauth_provider=None))
    job = SimpleNamespace(user_id=actor.subject_id, thread_id=chats["private"], execution_spec={}, continuation_json={"thread_incarnation": execution.thread_incarnation})
    names = count()

    async def index():
        async with sf.begin() as session:
            return await corpus.admit_index_write(session, found[chats["shared"]])

    async def admit_job():
        """What the admission of a large job locks, in its two steps."""
        async with sf.begin() as session:
            return await bound.matching_thread(session, job, lock=True) and await bound.matching_account(session, job)

    async def add_colleague():
        from deerflow.agent_instances import conversation_people

        return await conversation_people.add(authority, actor=actor, instance_id=shared.id, thread_id=chats["shared"], person_id=str(colleague.id))

    async def turn_on():
        if (await repo.get_user_by_id(actor.subject_id)).disabled_at is not None:
            await repo.enable_identity(LOCAL_ACCOUNT_ISSUER, actor.subject_id, actor=OPERATOR)

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        there = await connection.run_sync(lambda sync: set(inspect_database(sync).get_table_names()))
    gone = Gone(actor.subject_id, thread_ids=tuple(chats.values()), synth_ids=(private.id, shared.id), space_ids=(private.home_id,))

    async def delete_rows():
        """What a deletion does to the account's rows; taken back, so that it can be met again."""
        async with engine.connect() as connection:
            for table, statement in statements(gone, "postgresql"):
                if table in there:
                    await connection.execute(statement)
            await connection.rollback()

    async def remember(with_synth):
        """A save into what the person has with a synth, admitted as ``PeoplesMemories`` does; here on a connection of this engine."""

        def save(session):
            pool = SimpleNamespace(write=lambda work, seconds: work(session))

            def store(session):
                memory_items.lock(session, memory_items.of_person(actor.subject_id))
                held = memory_items.lock(session, memory_items.of_person_with(actor.subject_id, with_synth))
                fact = {"id": f"fact_{next(names)}", "content": "The shop opens at nine", "category": "context"}
                memory_items.apply_changes(session, held, {"upserts": [fact]}, scope={}, expected_revision=held.row.revision)

            PeoplesMemories(pool).write(actor.subject_id, store, with_synth=with_synth)

        async with sf.begin() as session:
            await session.run_sync(save)

    async def forget():
        """A clearing of everything the person's memories hold."""

        def clear(session):
            person, pool = actor.subject_id, SimpleNamespace(write=lambda work: work(session))
            PeoplesMemories(pool).empty(person, lambda sync: memory_items.clear_person(sync, person), of_deleted=lambda sync: memory_items.forget_person(sync, person))

        async with sf.begin() as session:
            await session.run_sync(clear)

    begin = account_work.begin

    async def begins(*args, **options):
        """The last thing a deletion does; it is taken back there, so that it can be met again."""
        claims = await begin(*args, **options)
        if (path := PATH.get()) is not None and path.name == "delete, taken back":
            raise _TakenBack
        return claims

    monkeypatch.setattr(account_work, "begin", begins)
    event.listen(engine.sync_engine, "after_cursor_execute", _after)
    try:
        yield SimpleNamespace(
            engine=engine,
            private=private,
            shared=shared,
            turn_on=turn_on,
            turn_off=lambda: repo.disable_identity(LOCAL_ACCOUNT_ISSUER, actor.subject_id, actor=OPERATOR),
            paths={
                "index a message": index,
                "admit a large job": admit_job,
                "add a colleague": add_colleague,
                "rename the conversation": lambda: threads.update_display_name(chats["shared"], f"Name {next(names)}", user_id=actor.subject_id),
                "read the context": lambda: authority.context_admission(execution),
                "remember with a synth": lambda: remember(private.id),
                "clear the memories": forget,
                "turn off": lambda: repo.disable_identity(LOCAL_ACCOUNT_ISSUER, actor.subject_id, actor=OPERATOR),
                "turn on": lambda: repo.enable_identity(LOCAL_ACCOUNT_ISSUER, actor.subject_id, actor=OPERATOR),
                "delete the account": lambda: command.run("release-seat", account_id=actor.subject_id),
                "delete the account's rows": delete_rows,
                "delete, taken back": lambda: delete_account(repo, actor.subject_id, actor=OPERATOR, allow_no_administrator=True),
            },
        )
    finally:
        event.remove(engine.sync_engine, "after_cursor_execute", _after)


async def _waits_or_ends(world, others, waiting):
    """Until each of the others has ended, stopped, or stands before a lock."""
    async with asyncio.timeout(20):
        while True:
            async with world.engine.connect() as connection:
                blocked = await connection.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"))
            if blocked >= waiting or all(other.done() for other in others):
                return
            await asyncio.sleep(0.02)


def _in_order(path):
    taken = list(dict.fromkeys(path.locks))
    if path.name in ("remember with a synth", "clear the memories"):
        whole = ["users", *(["synths"] if path.name.startswith("remember") else []), *OF_MEMORIES]
        assert taken == whole[: len(taken)], (path.name, path.locks)
        return
    taken = [name for name in taken if name not in OF_MEMORIES]
    assert taken == sorted(taken, key=ORDER.index), (path.name, path.locks)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("index a message", "turn off"),
        ("index a message", "add a colleague"),
        ("index a message", "rename the conversation"),
        ("admit a large job", "turn off"),
        ("admit a large job", "index a message"),
        ("delete the account's rows", "turn off"),
        ("delete the account's rows", "add a colleague"),
        ("delete the account's rows", "admit a large job"),
        *(("remember with a synth", other) for other in ("delete the account's rows", "delete, taken back", "add a colleague", "clear the memories")),
        *(("clear the memories", other) for other in ("delete the account's rows", "delete, taken back")),
        *(("delete, taken back", other) for other in ("turn off", "turn on", "index a message", "add a colleague", "rename the conversation", "admit a large job", "delete the account's rows")),
    ],
)
@pytest.mark.parametrize("turned", [False, True], ids=["first", "second"])
async def test_two_paths_stopped_after_every_lock_both_finish(world, one, other, turned):
    if turned:
        one, other = other, one
    for stop in count(1):  # Ends once the path is through before its next stop.
        deletes = "delete, taken back" in (one, other)
        await (world.turn_off() if deletes else world.turn_on())
        first, second = _Path(one, world.paths[one], stop), _Path(other, world.paths[other])
        tasks = [asyncio.create_task(first.run())]
        try:
            await asyncio.wait_for(first.stopped.wait(), 20)
            tasks.append(asyncio.create_task(second.run()))
            if not tasks[0].done():
                await _waits_or_ends(world, tasks[1:], 1)
        finally:
            first.go_on.set()
            outcomes = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 30)
        assert [outcome for outcome in outcomes if isinstance(outcome, DBAPIError)] == [], (stop, first.locks, second.locks)
        _in_order(first)
        _in_order(second)
        if deletes and "turn on" not in (one, other):
            assert any(isinstance(outcome, _TakenBack) for outcome in outcomes), "it was not the whole deletion"
        if len(first.locks) < stop:
            assert stop > 2, "it was stopped after more than one lock"
            return


async def test_nothing_is_remembered_with_a_deleted_synth(world):
    remember = world.paths["remember with a synth"]
    await remember()
    async with world.engine.begin() as connection:
        await connection.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == world.private.id).values(status="deleted"))
    with pytest.raises(MemoryOwnerGone):
        await remember()


async def _file_of(world, account_storage, monkeypatch, place):  # noqa: F811 (shared fixture)
    """The colleague's import of a file into the owner's shared synth, from Shared or from their own files."""
    app, repo, sf, files, catalog, _ = account_storage
    colleague = await repo.get_user_by_email("colleague@example.com")
    async with sf() as session:
        taken = set(await session.scalars(select(SpaceBackingRow.slot_id)))
    next(spec for slot, spec in catalog.volumes.items() if slot not in taken).kind = "user"
    await storage_spaces.assign_user_space(app, colleague)
    actor = PrincipalRef("human", str(colleague.id))
    authority = app.state.agent_conversations
    thread_id = (await authority.create(actor=actor, instance_id=world.shared.id, creation_id=operation()))["thread_id"]
    execution = await authority.execution(actor=actor, thread_id=thread_id)
    namespace, key = ("hm.company-space", "company") if place == "shared" else ("hm.user-space", "human:" + actor.subject_id)
    observed = await _snapshot(files, actor, namespace, key, required=Permission.READ | Permission.EXPORT)
    role = _SourceRole(files, actor, namespace, key, observed)

    async def known(*_args):
        return execution

    async def service(_request):
        return app.state.agent_instances

    async def capture(_request, _source, *, maximum_bytes):
        return CapturedFile("dates.txt", b"dates", "", role.recheck, role.recheck, _spaces(role))

    monkeypatch.setattr(agent_home, "_conversation", known)
    monkeypatch.setattr(agent_home, "_service", service)
    monkeypatch.setattr(agent_home, "get_auth_config", lambda: SimpleNamespace(jwt_secret="isolated fixture key"))

    def imports():
        source = MyFileSource(path="dates.txt")
        return inspect.unwrap(agent_home.import_into_home)(request=None, instance_id=world.shared.id, thread_id=thread_id, operation_id=operation(), source=source, capture=capture)

    return imports, role


@pytest.mark.parametrize("place", ["shared", "own files"])
async def test_an_import_locks_the_source_with_the_home_before_the_conversation(world, account_storage, monkeypatch, place):  # noqa: F811 (shared fixture)
    imports, _role = await _file_of(world, account_storage, monkeypatch, place)
    alone = _Path("import", imports)
    imported = await alone.run()
    assert not isinstance(imported, Exception), repr(imported)
    # The source is looked at again after them, and was held since before the conversation.
    ends = [at + len(ONCE) for at in range(len(alone.locks)) if alone.locks[at : at + len(ONCE)] == ONCE]
    assert len(ends) == 3, alone.locks
    assert all("spaces" in alone.locks[at : at + 4] for at in ends), alone.locks


async def test_an_import_from_shared_and_a_deleted_account_both_finish(world, account_storage, monkeypatch):  # noqa: F811 (shared fixture)
    """The deletion takes the company's Space and then the synths; the import takes both as well."""
    imports, _role = await _file_of(world, account_storage, monkeypatch, "shared")
    await world.turn_off()
    imported, deletion = await _meet(world, _Path("import", imports, "synths"), _Path("deletion", world.paths["delete the account"]))
    assert imported["filename"] == "dates.txt" and deletion["released"]


async def test_an_import_from_one_s_own_files_and_whoever_keeps_the_order_both_finish(world, account_storage, monkeypatch):  # noqa: F811 (shared fixture)
    imports, role = await _file_of(world, account_storage, monkeypatch, "own files")

    async def in_the_order():
        async with account_storage[2].begin() as session:
            await session.execute(select(SpaceRow.id).where(SpaceRow.id == role.space_id).with_for_update())
            await session.execute(select(AgentInstanceRow.id).where(AgentInstanceRow.id == world.shared.id).with_for_update())
        return "done"

    imported, other = await _meet(world, _Path("import", imports, "synths"), _Path("other", in_the_order))
    assert imported["filename"] == "dates.txt" and other == "done"


async def _meet(world, first, second):
    """``first`` stops, ``second`` runs until it waits, and both finish."""
    tasks = [asyncio.create_task(first.run())]
    try:
        await asyncio.wait_for(first.stopped.wait(), 20)
        assert first.locks[-1] == first.stop, first.locks
        tasks.append(asyncio.create_task(second.run()))
        await _waits_or_ends(world, tasks[1:], 1)
    finally:
        first.go_on.set()
        outcomes = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 30)
    assert [outcome for outcome in outcomes if isinstance(outcome, BaseException)] == [], (first.locks, second.locks)
    return outcomes


async def test_a_deleted_account_a_job_and_a_reply_do_not_wait_in_a_circle(world):
    """The job holds the conversation, the reply the Home; the deletion wants the Home and the account."""
    job = _Path("job", world.paths["admit a large job"], 1)
    reply = _Path("reply", world.paths["read the context"], 1)
    deletion = _Path("deletion", world.paths["delete the account"])
    tasks = [asyncio.create_task(reply.run())]
    try:
        await asyncio.wait_for(reply.stopped.wait(), 20)
        await world.turn_off()
        tasks.append(asyncio.create_task(job.run()))
        await asyncio.wait_for(job.stopped.wait(), 20)
        assert (job.locks, reply.locks) == (["conversations"], ["spaces"])
        tasks.append(asyncio.create_task(deletion.run()))
        await _waits_or_ends(world, tasks[2:], 1)
        reply.go_on.set()
        await _waits_or_ends(world, [tasks[0], tasks[2]], 2)
    finally:
        job.go_on.set()
        reply.go_on.set()
        outcomes = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 30)
    assert [outcome for outcome in outcomes if isinstance(outcome, DBAPIError)] == []
    assert outcomes[2]["released"]
    for path in (job, reply, deletion):
        _in_order(path)
