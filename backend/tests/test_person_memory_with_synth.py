"""What one person and one synth have between them alone.

The pottery again: Alice owns the synth "Kiln", which Bob and Carol work with too. What Bob and
Kiln have between them is Bob's. The default backend keeps it in the database, an invented backend
and mem0's stand-in keep it under a name.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from _synth_files_test_support import CAROL, introduce
from langchain_core.messages import HumanMessage
from sqlalchemy import create_engine, delete, event, func, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from test_agent_conversations import join
from test_agent_instances import create, owned_by, set_access
from test_agent_instances import instances as instances
from test_person_memory_names import DEFAULT, INVENTED, MEM0
from test_synth_memory_names import CLAY, GLAZE, OVEN, Pottery

from app.gateway import account_export
from app.gateway.account_data.removal import Removal
from app.gateway.routers import memory as memory_routes
from deerflow.agent_instances import conversation_people, memory_search, person_memory
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.agents.memory import manager as manager_module
from deerflow.agents.memory import reach, tools
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryOwnerGone
from deerflow.agents.memory.clearings import clear_recorded
from deerflow.agents.memory.database_pool import MemoryPool
from deerflow.agents.memory.database_storage import DatabaseMemoryStorage
from deerflow.agents.memory.manager import InstanceMemoryName, MemoryNotRemoved, MemoryNotTheirs, PersonInstanceMemoryName, PersonMemoryName
from deerflow.agents.memory.names import memory_text
from deerflow.agents.memory.with_synth_storage import WithSynthStorage
from deerflow.persistence import memory_items
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.memory_clearings import MemoryClearingRow, keep_instance_names
from deerflow.persistence.memory_items import MemoryItemRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio
named = pytest.mark.parametrize("kind", [INVENTED, MEM0])
each = pytest.mark.parametrize("kind", [DEFAULT, INVENTED, MEM0])


def context(runtime):
    return runtime.context[AGENT_EXECUTION_CONTEXT_KEY]


class Between(Pottery):
    """The pottery with a third person, and people's memories where the synths' are."""

    @classmethod
    async def open(cls, instances, tmp_path, monkeypatch):
        self = await super().open(instances, tmp_path, monkeypatch)
        self.pool = None
        introduce(self.agents, CAROL)
        async with self.sf() as session, session.begin():
            session.add(UserRow(id="carol", email="carol@example.com"))
        await set_access(self.sf, self.synth.id, CAROL, "shared")
        return self

    async def url(self):
        """The same database for the threads of a person's memory."""
        if self.database.dialect.name == "sqlite":
            return str(self.database.url.set(drivername="sqlite"))
        async with self.sf() as session:
            schema = await session.scalar(text("SELECT current_schema()"))
        url = make_url(self.database.url).set(drivername="postgresql+psycopg")
        return url.update_query_dict({"sslmode": "disable", "options": f"-csearch_path={schema}"}).render_as_string(hide_password=False)

    async def use(self, kind, *, database=True, **options):
        await super().use(kind, **options)
        if kind == DEFAULT and database:
            self.pool = self.pool or MemoryPool(await self.url())
            settings = {"storage_path": str(self.folder), "token_counting": "char", "retrieval_adapter": "", "host_llm": object()}
            backend = DeerMem.from_config(settings, make_storage=lambda config: DatabaseMemoryStorage(config, self.pool))
            self.monkeypatch.setattr(manager_module, "_memory_manager", backend)
        return self

    async def run(self, actor=BOB, synth=None, *, alone=True, kind="conversation"):
        chat = await self.authority.create(actor=actor, instance_id=(synth or self.synth).id, creation_id=operation(), kind=kind, starts_empty=alone)
        return await self.run_in(chat["thread_id"], actor)

    # ── In a run ─────────────────────────────────────────────────────────

    async def bound(self, runtime):
        return await asyncio.to_thread(reach.with_synth_in_run, context(runtime))

    async def learn(self, manager, words):
        """Store something in it. Nothing in the product does."""

        def store():
            if hasattr(manager, "_storage"):
                manager.create_fact(words, agent_name="analyst", user_id=manager._storage.scope.actor.subject_id)
            else:
                manager.admitted(write=True).add("a-thread", [HumanMessage(content=words)])

        await asyncio.to_thread(store)

    async def told(self, words, actor=BOB, synth=None):
        await self.learn(await self.bound(await self.run(actor, synth)), words)

    async def read_in(self, runtime):
        return contents(await asyncio.to_thread((await self.bound(runtime)).get_memory, user_id=context(runtime).requester.subject_id, agent_name="analyst"))

    # ── The person ───────────────────────────────────────────────────────

    async def has(self, person="bob", synth=None):
        manager = await reach.with_synth(person, (synth or self.synth).id)
        return contents(await asyncio.to_thread(manager.get_memory, user_id=person))

    async def clear_with(self, person="bob", synth=None):
        await reach.clear_with_synth(person, (synth or self.synth).id)

    async def ones_own(self, person):
        """What a person's own pages show."""
        manager, _agent = await memory_routes.memory_of_person(person, None)
        return contents(await asyncio.to_thread(manager.get_memory, user_id=person))

    async def clear_everything(self, person):
        """What the page of a person's memory does."""
        manager = self.backend()
        await clear_recorded(manager, person, None, lambda: asyncio.to_thread(manager.clear_memory, user_id=person))

    async def rows(self, *only):
        async with self.sf() as session:
            return await session.scalar(select(func.count()).select_from(MemoryItemRow).where(*only))


def contents(memory):
    return {fact["content"] for fact in memory["facts"]}


@pytest_asyncio.fixture
async def pottery(instances, tmp_path, monkeypatch):
    with patch("deerflow.agents.memory.backends.deermem.deermem.core.queue.threading.Timer"):
        made = await Between.open(instances, tmp_path, monkeypatch)
        yield made
        if made.pool is not None:
            made.pool.close()


# ── Whose memory ──────────────────────────────────────────────────────────


@each
async def test_what_a_run_with_one_person_learns_is_there_in_their_next_conversation_and_nowhere_else(pottery, kind):
    await pottery.use(kind)
    other = await create(pottery.agents, name="Wheel", shared_with=BOB)
    await pottery.told(GLAZE)
    assert await pottery.read_in(await pottery.run()) == await pottery.has() == {GLAZE}
    assert await pottery.read_in(await pottery.run(CAROL)) == await pottery.has("carol") == set()
    assert await pottery.read_in(await pottery.run(ALICE)) == await pottery.has("alice") == set()
    assert await pottery.read_in(await pottery.run(BOB, other)) == await pottery.has(synth=other) == set()
    # Neither the synth's own memory, which its owner sees, nor the person's others.
    assert (await pottery.ask("GET")).json()["facts"] == []
    assert await pottery.ones_own("bob") == await pottery.ones_own("alice") == set()
    for person in (BOB, CAROL):
        assert GLAZE not in await pottery.prompt(await pottery.run(person))


@each
async def test_it_stays_the_persons_when_the_synth_changes_hands_or_its_name(pottery, kind):
    await pottery.use(kind)
    await pottery.told(GLAZE)
    await owned_by(pottery.agents, pottery.synth, CAROL)
    await pottery.change(name="Kiln Two")
    assert await pottery.read_in(await pottery.run()) == await pottery.has() == {GLAZE}
    assert await pottery.has("alice") == await pottery.has("carol") == set()


@pytest.mark.parametrize("kind", ["files", "noop"])
async def test_where_nothing_can_keep_it_there_is_none(pottery, kind):
    await (pottery.use(DEFAULT, database=False) if kind == "files" else pottery.use("noop"))
    with pytest.raises(NotImplementedError):
        await pottery.bound(await pottery.run())
    with pytest.raises(NotImplementedError):
        await pottery.has()
    with pytest.raises(NotImplementedError):
        await pottery.clear_with()
    assert await reach.synths_with("bob") == []


# ── Which run may use it ──────────────────────────────────────────────────


async def _joined(pottery, chat):
    await join(pottery.sf, {"thread_id": chat}, CAROL)


async def _was_there(pottery, chat):
    await join(pottery.sf, {"thread_id": chat}, CAROL, left=True)


async def _anothers_run(pottery, chat):
    async with pottery.sf() as session, session.begin():
        session.add(RunRow(run_id=operation(), thread_id=chat, user_id="carol", status="success"))


async def _nobodys_run(pottery, chat):
    async with pottery.sf() as session, session.begin():
        session.add(RunRow(run_id=operation(), thread_id=chat, user_id=None, status="success"))


def _bound_with(**values):
    async def change(pottery, chat):
        async with pottery.sf() as session, session.begin():
            await session.execute(update(AgentConversationRow).where(AgentConversationRow.thread_id == chat).values(**values))

    return change


async def _of_a_task(pottery, chat):
    synth, told = pottery.synth, {"objective": "Fire it", "success_criteria": "Fired", "priority": "normal", "status": "open", "review_state": "none"}
    async with pottery.sf() as session, session.begin():
        session.add(AgentWorkRow(id=chat, instance_id=synth.id, creator_id="bob", definition_revision=synth.definition_revision, assignment_revision=1, revision=1, review_required=False, **told))
    await _bound_with(kind="assignment", work_id=chat)(pottery, chat)


async def _no_participant(pottery, chat):
    async with pottery.sf() as session, session.begin():
        await session.execute(delete(AgentConversationParticipantRow).where(AgentConversationParticipantRow.thread_id == chat))


NOT_ALONE = {
    "no participant": _no_participant,
    "somebody joined": _joined,
    "somebody was there": _was_there,
    "another's run": _anothers_run,
    "nobody's run": _nobodys_run,
    "not begun alone": _bound_with(begun_alone=False),
    "nobody knows how it began": _bound_with(begun_alone=None),
    "a task's conversation": _of_a_task,
    "begun by somebody else": _bound_with(requester_id="carol"),
}


@each
@pytest.mark.parametrize("why", NOT_ALONE)
async def test_a_conversation_that_was_ever_anybody_elses_neither_reads_nor_changes_it(pottery, kind, why):
    await pottery.use(kind)
    await pottery.told(GLAZE)
    runtime = await pottery.run()
    chat, manager = runtime.context["thread_id"], await pottery.bound(runtime)
    # It could a moment ago, so that this case is refused for its own reason.
    assert contents(await asyncio.to_thread(manager.get_memory, user_id="bob", agent_name="analyst")) == {GLAZE}
    await NOT_ALONE[why](pottery, chat)
    for use in (lambda: pottery.bound(runtime), lambda: asyncio.to_thread(manager.get_memory, user_id="bob", agent_name="analyst"), lambda: pottery.learn(manager, CLAY)):
        with pytest.raises(AgentDenied):
            await use()
    assert await pottery.has() == {GLAZE}


async def test_the_only_participant_left_before_the_run_used_their_memory(pottery):
    await pottery.use(DEFAULT)
    execution = context(await pottery.run())
    async with pottery.sf() as session:
        assert (await session.execute(person_memory.may_use(execution.thread_id, pottery.synth.id, "bob"))).one_or_none() is not None
    await join(pottery.sf, {"thread_id": execution.thread_id}, BOB, left=True)
    async with pottery.sf() as session:
        with pytest.raises(AgentDenied):
            await session.run_sync(lambda session: person_memory.of_run(session, execution, write=False))


async def test_an_assignments_run_does_not_use_it_whatever_the_conversation_says(pottery):
    await pottery.use(DEFAULT)
    execution = context(await pottery.run())
    async with pottery.sf() as session, session.begin():
        allowed = await session.run_sync(lambda session: person_memory.of_run(session, execution, write=False))
        assert allowed[0].memory == memory_items.of_person_with("bob", pottery.synth.id)
        with pytest.raises(AgentDenied):
            await session.run_sync(lambda session: person_memory.of_run(session, SimpleNamespace(requester=execution.requester, instance=execution.instance, thread_id=execution.thread_id, work=object()), write=False))


async def test_runs_and_people_of_other_conversations_say_nothing_about_this_one(pottery):
    await pottery.use(DEFAULT)
    await pottery.told(GLAZE)
    for change in (_joined, _anothers_run, _nobodys_run):
        await change(pottery, (await pottery.run()).context["thread_id"])
    runtime = await pottery.run()
    async with pottery.sf() as session, session.begin():
        session.add(RunRow(run_id=operation(), thread_id=runtime.context["thread_id"], user_id="bob", status="running"))
    assert await pottery.read_in(runtime) == {GLAZE}


async def test_a_telegram_conversation_and_a_branch_of_ones_own_use_it(pottery):
    await pottery.use(DEFAULT)
    await pottery.told(GLAZE)
    assert await pottery.read_in(await pottery.run(kind="telegram")) == {GLAZE}
    source = (await pottery.run()).context["thread_id"]
    for change, expected in ((None, {GLAZE}), (_joined, None)):
        if change is not None:
            await change(pottery, source)
        made = await pottery.authority.create(actor=BOB, instance_id=pottery.synth.id, creation_id=operation(), source_thread_id=source)
        branch = await pottery.run_in(made["thread_id"], BOB)
        if expected is None:
            with pytest.raises(AgentDenied):
                await pottery.read_in(branch)
        else:
            assert await pottery.read_in(branch) == expected


@pytest.mark.parametrize("change", [{"status": "suspended"}, {"sharing": "private"}])
async def test_everything_asked_for_the_synths_own_memory_is_asked_too(pottery, change):
    await pottery.use(DEFAULT)
    await pottery.told(GLAZE)
    runtime = await pottery.run()
    manager = await pottery.bound(runtime)
    await pottery.change(**change)
    with pytest.raises(AgentDenied):
        await asyncio.to_thread(manager.get_memory, user_id="bob", agent_name="analyst")
    # The person still has it.
    assert await pottery.has() == {GLAZE}


async def test_whoever_is_being_added_comes_before_or_after_a_use(pottery, monkeypatch):
    """The conversation is held from before the look at who was in it until the use ends."""
    await pottery.use(DEFAULT)
    await pottery.told(GLAZE)
    runtime = await pottery.run()
    manager, chat, tried = await pottery.bound(runtime), runtime.context["thread_id"], []
    somebody_else, asked = create_engine(await pottery.url()), person_memory.of_run

    def meanwhile(session, execution, *, write):
        with somebody_else.connect() as another:
            try:
                if another.dialect.name == "sqlite":
                    another.exec_driver_sql("PRAGMA busy_timeout=0")
                    another.exec_driver_sql("BEGIN IMMEDIATE")
                else:
                    another.execute(select(ThreadMetaRow.thread_id).where(ThreadMetaRow.thread_id == chat).with_for_update(nowait=True))
            except OperationalError:
                tried.append("waits")
            else:
                tried.append("goes on")
            another.rollback()
        return asked(session, execution, write=write)

    try:
        with monkeypatch.context() as between:
            between.setattr(person_memory, "of_run", meanwhile)
            assert contents(await asyncio.to_thread(manager.get_memory, user_id="bob", agent_name="analyst")) == {GLAZE}
            await pottery.learn(manager, CLAY)
    finally:
        somebody_else.dispose()
    assert tried and set(tried) == {"waits"}
    # And once somebody was added as the page does it, the run that goes on is refused.
    await conversation_people.add(pottery.authority, actor=BOB, instance_id=pottery.synth.id, thread_id=chat, person_id="carol")
    with pytest.raises(AgentDenied):
        await asyncio.to_thread(manager.get_memory, user_id="bob", agent_name="analyst")
    with pytest.raises(AgentDenied):
        await pottery.learn(manager, OVEN)
    assert await pottery.has() == {GLAZE, CLAY}


async def test_only_the_person_changes_it_on_their_way_and_nobody_elses_id_opens_it(pottery):
    await pottery.use(DEFAULT)
    await pottery.told(GLAZE)
    storage = pottery.backend()._storage
    given = storage.with_synth("bob", pottery.synth.id)
    with pytest.raises(MemoryNotTheirs):
        await asyncio.to_thread(given.add_item, CLAY, "fact", 0.9, user_id="bob")
    for refused in (lambda: given.clear_all(), lambda: given.clear_all(user_id="bob"), lambda: given.load(user_id="alice")):
        with pytest.raises(MemoryNotTheirs):
            await asyncio.to_thread(refused)
    theirs = storage.with_synth("bob", pottery.synth.id, changes=True)
    assert isinstance(theirs, WithSynthStorage)
    with pytest.raises(NotImplementedError):
        theirs.save({"facts": []}, user_id="bob")
    with pytest.raises(NotImplementedError):
        theirs.replace_from_import({"facts": []}, agent_name=None, user_id="bob", updater=None)
    # A run reads and changes; to clear is for the person.
    manager = await pottery.bound(await pottery.run())
    with pytest.raises(AgentDenied):
        await asyncio.to_thread(manager.clear_memory, user_id="bob")
    assert await pottery.has() == {GLAZE}


async def test_a_use_asks_no_more_than_one_of_the_synths_own_memory_and_a_save_holds_the_account_the_synth_and_the_memory_in_this_order(pottery):
    await pottery.use(DEFAULT)
    runtime = await pottery.run()
    theirs, own = await pottery.bound(runtime), await asyncio.to_thread(reach.for_run_sync, runtime, user_id="bob", agent_name="analyst")
    await pottery.learn(theirs, GLAZE)
    asked = []
    event.listen(pottery.database.sync_engine, "before_cursor_execute", lambda *args: asked.append(args[2]))
    counts = []
    for manager in (own, theirs):
        asked.clear()
        await asyncio.to_thread(manager.get_memory, user_id="bob", agent_name="analyst")
        counts.append(len(asked))
    assert counts[0] == counts[1]
    asked.clear()
    await pottery.learn(theirs, CLAY)
    if pottery.database.dialect.name == "postgresql":
        held = [table for statement in asked if " FOR " in statement for table in ("threads_meta", "users", "agent_instances", "memory_clearings") if f"FROM {table}" in statement.replace("\n", " ")]
        assert list(dict.fromkeys(held)) == ["threads_meta", "users", "agent_instances", "memory_clearings"]


# ── Losing access ─────────────────────────────────────────────────────────


@each
async def test_without_access_no_run_uses_it_and_the_person_still_reads_downloads_and_clears_it(pottery, kind):
    await pottery.use(kind)
    await pottery.told(GLAZE)
    runtime = await pottery.run()
    manager = await pottery.bound(runtime)
    await set_access(pottery.sf, pottery.synth.id, BOB, None)
    with pytest.raises(AgentDenied):
        await asyncio.to_thread(manager.get_memory, user_id="bob", agent_name="analyst")
    assert await reach.synths_with("bob") == [pottery.synth.id] and await pottery.has() == {GLAZE}
    document = await account_export.synth_memory_export_document("bob", pottery.synth.id)
    assert contents(document) == {GLAZE} and document["synth_id"] == pottery.synth.id
    assert "Kiln" not in str(document)
    await pottery.clear_with()
    assert await pottery.has() == set()
    # Access again: the same memory goes on.
    await set_access(pottery.sf, pottery.synth.id, BOB, "shared")
    await pottery.told(CLAY)
    assert await pottery.has() == {CLAY}


# ── Clearing ──────────────────────────────────────────────────────────────


@each
@pytest.mark.parametrize("alone", [True, False], ids=["alone", "with everything"])
@pytest.mark.parametrize("kept", [True, False], ids=["something kept", "nothing yet"])
async def test_a_clearing_empties_it_and_a_later_save_of_what_was_said_before_is_not_read(pottery, kind, alone, kept):
    await pottery.use(kind)
    other = await create(pottery.agents, name="Wheel", shared_with=BOB)
    await pottery.told(OVEN, CAROL)
    await pottery.told(OVEN, synth=other)
    if kept:
        await pottery.told(GLAZE)
    before = await pottery.bound(await pottery.run())
    await (pottery.clear_with() if alone else pottery.clear_everything("bob"))
    assert await pottery.has() == set()
    assert await pottery.has("carol") == {OVEN} and await pottery.has(synth=other) == ({OVEN} if alone else set())
    with pytest.raises(AgentDenied):
        await pottery.learn(before, CLAY)
    assert await pottery.has() == await pottery.read_in(await pottery.run()) == set()
    await pottery.told(CLAY)
    assert await pottery.has() == {CLAY}


async def test_the_first_item_after_a_whole_clearing_inherits_its_time(pottery):
    await pottery.use(DEFAULT)
    await pottery.clear_everything("bob")
    await pottery.told(GLAZE)
    async with pottery.sf() as session:
        whole = await session.get(MemoryClearingRow, ("bob", ""))
        own = await session.get(MemoryClearingRow, ("bob", "with." + pottery.synth.id))
        assert whole.cleared_at is not None and own.cleared_at == whole.cleared_at


async def test_an_earlier_name_cannot_write_even_when_the_time_is_unchanged(pottery):
    await pottery.use(DEFAULT)
    await pottery.told(GLAZE)
    before = await pottery.bound(await pottery.run())
    async with pottery.sf() as session, session.begin():
        row = await session.get(MemoryClearingRow, ("bob", "with." + pottery.synth.id))
        row.number += 1
    with pytest.raises(AgentDenied):
        await pottery.learn(before, CLAY)
    assert await pottery.has() == {GLAZE}


async def test_the_persons_memory_does_not_move_the_synths_place_in_a_conversation(pottery):
    await pottery.use(DEFAULT)
    runtime = await pottery.run()
    theirs = await pottery.bound(runtime)
    own = await asyncio.to_thread(reach.for_run_sync, runtime, user_id="bob", agent_name="analyst")
    thread = context(runtime).thread_id
    await asyncio.to_thread(theirs._storage.set_extraction_watermark, thread, ["first"], agent_name="analyst", user_id="bob")
    assert await asyncio.to_thread(own._storage.get_extraction_watermark, thread, agent_name="analyst", user_id="bob") is None


async def test_clearing_it_alone_leaves_the_persons_other_memories(pottery):
    await pottery.use(DEFAULT)
    manager, _agent = await memory_routes.memory_of_person("bob", None)
    await asyncio.to_thread(manager.create_fact, OVEN, user_id="bob")
    await pottery.told(GLAZE)
    await pottery.clear_with()
    assert await pottery.ones_own("bob") == {OVEN} and await pottery.has() == set()


@named
async def test_what_a_service_stores_after_a_clearing_is_never_read(pottery, kind):
    await pottery.use(kind)
    await pottery.told(GLAZE)
    pottery.service.hold()
    await pottery.told(CLAY)
    await pottery.clear_with()
    pottery.service.store_late()
    pottery.service.hold(False)
    assert pottery.service.everything() == {CLAY} and await pottery.has() == set()
    # What came late is removed with the next clearing.
    await pottery.clear_with()
    assert pottery.service.everything() == set()


@named
async def test_a_service_that_does_not_remove_it_is_told_and_nothing_of_it_is_read(pottery, kind):
    await pottery.use(kind)
    await pottery.told(GLAZE)
    pottery.service.refuse()
    with pytest.raises(MemoryNotRemoved):
        await pottery.clear_with()
    assert pottery.service.everything() == {GLAZE} and await pottery.has() == await pottery.read_in(await pottery.run()) == set()
    pottery.service.refuse(False)
    await pottery.clear_with()
    assert pottery.service.everything() == set()


async def test_a_clearing_that_fails_halfway_changes_nothing(pottery, monkeypatch):
    await pottery.use(DEFAULT)
    await pottery.told(GLAZE)
    with monkeypatch.context() as broken:
        broken.setattr(memory_items, "clear", lambda *_args: (_ for _ in ()).throw(OSError("the disk is full")))
        with pytest.raises(OSError):
            await pottery.clear_with()
    assert await pottery.has() == {GLAZE}
    async with pottery.sf() as session:
        row = await session.scalar(select(MemoryClearingRow).where(MemoryClearingRow.agent_name == "with." + pottery.synth.id))
        assert (row.number, row.cleared_at) == (0, None)


# ── Deleting ──────────────────────────────────────────────────────────────


@each
async def test_it_goes_with_the_synth_whoever_it_was_with(pottery, kind):
    await pottery.use(kind)
    await pottery.told(GLAZE)
    await pottery.clear_with()
    await pottery.told(CLAY)
    await pottery.told(OVEN, CAROL)
    manager = await pottery.bound(await pottery.run())
    if kind != DEFAULT:
        names = []
        backend, removed = type(pottery.backend()), type(pottery.backend()).remove
        pottery.monkeypatch.setattr(backend, "remove", lambda self, asked: (names.extend(asked), removed(self, asked))[1])
    await pottery.delete()
    assert await pottery.rows() == 0
    if kind != DEFAULT:
        assert pottery.service.everything() == set()
        assert {memory_text(name) for name in names} >= {f"{person}.with.{pottery.synth.id}.{number}" for person, number in (("bob", 0), ("bob", 1), ("carol", 0))}
    with pytest.raises(AgentDenied):
        await pottery.learn(manager, GLAZE)
    for use in (pottery.has, pottery.clear_with):
        with pytest.raises(KeyError):
            await use()
    assert await reach.synths_with("bob") == [] and await pottery.rows() == 0
    assert await account_export.synth_memory_export_document("bob", pottery.synth.id) is None


async def test_clearing_a_named_memory_cannot_revive_it_after_the_synth_was_removed(pottery, monkeypatch):
    await pottery.use(INVENTED)
    await pottery.delete()

    async def stale_numbers(*args):
        return {pottery.synth.id: 0}

    monkeypatch.setattr(reach, "numbers_with", stale_numbers)
    with pytest.raises(KeyError):
        await pottery.clear_with()
    async with pottery.sf() as session:
        assert await session.get(MemoryClearingRow, ("bob", "with." + pottery.synth.id)) is None


@pytest.mark.parametrize("removed", ["person", "synth"])
async def test_a_previous_handle_cannot_make_a_clearing_row_after_removal(pottery, removed):
    await pottery.use(DEFAULT)
    storage = pottery.backend()._storage.with_synth("bob", pottery.synth.id, changes=True)
    if removed == "person":
        async with pottery.sf() as session, session.begin():
            await session.execute(update(UserRow).where(UserRow.id == "bob").values(released_at=func.now()))
        with pytest.raises(MemoryOwnerGone):
            await asyncio.to_thread(storage.load, user_id="bob")
    else:
        await pottery.delete()
    with pytest.raises(MemoryOwnerGone):
        await asyncio.to_thread(storage.clear_all, user_id="bob")
    async with pottery.sf() as session:
        assert await session.get(MemoryClearingRow, ("bob", "with." + pottery.synth.id)) is None


@named
async def test_an_accounts_removal_asks_for_it_and_for_what_others_had_with_its_private_synths(pottery, kind):
    await pottery.use(kind)
    await pottery.told(GLAZE)
    await pottery.told(CLAY, CAROL)
    async with pottery.sf() as session, session.begin():
        await keep_instance_names(session, "alice", [pottery.synth.id])
    removal = Removal(SimpleNamespace(state=SimpleNamespace()), pottery.sf)
    # Bob's account: only what is his.
    assert await removal._memory_by_names("bob", pottery.backend()) == {}
    assert pottery.service.everything() == {CLAY}
    pottery.service.refuse()
    assert (await removal._memory_by_names("alice", pottery.backend()))["memory"] == 1
    pottery.service.refuse(False)
    assert await removal._memory_by_names("alice", pottery.backend()) == {}
    assert pottery.service.everything() == set()


@each
async def test_nothing_is_read_or_stored_for_a_deleted_account(pottery, kind):
    await pottery.use(kind)
    await pottery.told(GLAZE)
    manager, before = await pottery.bound(await pottery.run()), await pottery.rows()
    async with pottery.sf() as session, session.begin():
        await session.execute(update(UserRow).where(UserRow.id == "bob").values(released_at=func.now()))
    assert await reach.synths_with("bob") == []
    for use in (pottery.has, pottery.clear_with):
        with pytest.raises(KeyError):
            await use()
    if kind == DEFAULT:
        # The admission holds the account, whatever its directory still says.
        with pytest.raises(AgentDenied):
            await pottery.learn(manager, CLAY)
        assert await pottery.rows() == before


# ── The download ──────────────────────────────────────────────────────────


@each
async def test_the_download_holds_what_the_person_has_and_says_with_which_synth(pottery, kind):
    await pottery.use(kind)
    other = await create(pottery.agents, name="Wheel", shared_with=BOB)
    await pottery.told(GLAZE)
    await pottery.told(CLAY, synth=other)
    await pottery.told(OVEN, CAROL)
    skipped = []
    found = {document["synth_name"]: document for document in await account_export.AccountExportService._synth_memories("bob", skipped)}
    assert {name: contents(document) for name, document in found.items()} == {"Kiln": {GLAZE}, "Wheel": {CLAY}} and skipped == []
    assert found["Kiln"]["synth_id"] == pottery.synth.id
    # The owner's download has nothing of it.
    assert await account_export.AccountExportService._synth_memories("alice", skipped) == []
    await pottery.clear_with()
    assert [document["synth_name"] for document in await account_export.AccountExportService._synth_memories("bob", skipped)] == ["Wheel"]


async def test_one_that_cannot_be_read_is_named_by_its_id_and_the_others_are_downloaded(pottery, monkeypatch, caplog):
    await pottery.use(DEFAULT)
    other = await create(pottery.agents, name="Wheel", shared_with=BOB)
    await pottery.told(GLAZE)
    await pottery.told(CLAY, synth=other)
    given, skipped = reach.with_synth, []

    async def with_synth(user_id, instance_id):
        if instance_id == pottery.synth.id:
            raise OSError(GLAZE)
        return await given(user_id, instance_id)

    monkeypatch.setattr(reach, "with_synth", with_synth)
    [document] = await account_export.AccountExportService._synth_memories("bob", skipped)
    assert document["synth_name"] == "Wheel"
    assert skipped == [{"path": f"synth-memories/{pottery.synth.id}/memory.json", "reason": "unreadable"}]
    monkeypatch.setattr(reach, "synths_with", lambda _user_id: (_ for _ in ()).throw(OSError(GLAZE)))
    assert await account_export.AccountExportService._synth_memories("bob", skipped) == []
    assert skipped[1:] == [{"path": "synth-memories", "reason": "unreadable"}]
    assert GLAZE not in caplog.text


# ── The search of several memories ────────────────────────────────────────


async def search(pottery, memories, actor=BOB, query=GLAZE):
    found = await memory_search.search_memories(pottery.agents, query, memories, actor=actor)
    assert all("source" not in result for result in found if not isinstance(result["memory"], PersonMemoryName))
    return {(result["content"], result["memory"]) for result in found}


@pytest.mark.parametrize("kind", [DEFAULT, MEM0])
async def test_the_search_of_several_memories_finds_it_for_the_person_alone(pottery, kind):
    await pottery.use(kind)
    await pottery.told(GLAZE)
    theirs, main, synths = PersonInstanceMemoryName("bob", pottery.synth.id), PersonMemoryName("bob"), InstanceMemoryName(pottery.synth.id)
    assert await search(pottery, [main, theirs]) == {(GLAZE, theirs)}
    for person in (ALICE, CAROL):
        with pytest.raises(memory_search.MemorySearchRefused):
            await search(pottery, [theirs], person)
    # The owner's search of the synth's own memory doesn't lead there.
    assert await search(pottery, [synths, PersonInstanceMemoryName("alice", pottery.synth.id)], ALICE) == set()
    await set_access(pottery.sf, pottery.synth.id, BOB, None)
    assert await search(pottery, [theirs]) == {(GLAZE, theirs)}
    for name in (PersonInstanceMemoryName("bob", "0" * 32), PersonInstanceMemoryName("bob", "Kiln"), PersonInstanceMemoryName("bob", None)):
        with pytest.raises(memory_search.MemorySearchRefused):
            await search(pottery, [main, name])
    await pottery.clear_with()
    assert await search(pottery, [theirs]) == set()


async def test_the_search_is_refused_where_nothing_can_keep_it(pottery):
    await pottery.use(DEFAULT, database=False)
    with pytest.raises(memory_search.MemorySearchRefused):
        await search(pottery, [PersonInstanceMemoryName("bob", pottery.synth.id)])


async def test_a_clearing_while_a_service_searches_is_not_answered_with_what_was_there(pottery):
    await pottery.use(MEM0)
    await pottery.told(GLAZE)
    backend, loop = type(pottery.backend()), asyncio.get_running_loop()
    original = backend.search_memories

    def searches(self, *args, **options):
        answer = original(self, *args, **options)
        asyncio.run_coroutine_threadsafe(pottery.clear_with(), loop).result(20)
        return answer

    pottery.monkeypatch.setattr(backend, "search_memories", searches)
    with pytest.raises(memory_search.MemorySearchRefused):
        await search(pottery, [PersonInstanceMemoryName("bob", pottery.synth.id)])


# ── Nothing learns into it ────────────────────────────────────────────────


@each
async def test_no_way_the_product_learns_writes_into_it(pottery, kind, caplog):
    caplog.set_level(logging.DEBUG)
    await pottery.use(kind)
    runtime = await pottery.run()
    await pottery.hand_over(runtime, GLAZE)
    await pottery.compact(runtime, CLAY)
    await pottery.tool(runtime, tools.memory_add_tool, OVEN)
    await pottery.ask("POST", "/facts", json={"content": OVEN})
    await pottery.ask("POST", "/import", json={"facts": [{"id": "f", "content": OVEN}]})
    assert await pottery.has() == await pottery.has("alice") == set() and await reach.synths_with("bob") == []
    assert await pottery.rows(MemoryItemRow.user_id != "", MemoryItemRow.instance_id != "") == 0
    # Nor does a log say anything of it.
    caplog.clear()
    await pottery.told(GLAZE)
    await pottery.read_in(runtime)
    await pottery.clear_with()
    assert GLAZE not in caplog.text
