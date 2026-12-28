"""What the database keeps of memories that were cleared, on SQLite and PostgreSQL.

Times only go up, also when two connections write at the same moment, and the
records leave with their account, their conversation and their synth.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from test_account_goes_completely import _delete, company
from test_chat_goes_completely import copies as copies
from test_chat_goes_completely import gateway
from test_chat_goes_completely import lived_in_postgres as lived_in_postgres
from test_chat_goes_completely import lived_in_sqlite as lived_in_sqlite
from test_personal_data_register import _postgres

from app.gateway.account_data import removal, selection
from app.gateway.account_data.register import TABLES, Gone
from app.gateway.routers.threads import delete_thread_remains
from deerflow.agent_instances import ownership
from deerflow.agents.memory.backends.deermem.deer_mem import _resolve_agent_name
from deerflow.agents.memory.backends.deermem.deermem.core.paths import DEFAULT_AGENT_BUCKET
from deerflow.config.paths import make_safe_user_id
from deerflow.persistence import engine as persistence_engine
from deerflow.persistence import memory_clearings, models  # noqa: F401 -- register the application schema
from deerflow.persistence.agent_instances import memory_marks
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow
from deerflow.persistence.base import Base
from deerflow.persistence.memory_clearings import MemoryClearings
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow

T1 = datetime(2026, 5, 1, 12, 0, 0, 0, tzinfo=UTC)
T2 = T1 + timedelta(microseconds=1)
T3 = T1 + timedelta(hours=1)


class Store:
    def __init__(self, url, dialect):
        self.dialect = dialect
        self.engine = create_async_engine(url, poolclass=NullPool)
        self.sf = async_sessionmaker(self.engine, expire_on_commit=False)
        self.clearings = MemoryClearings(self.sf)

    async def create(self):
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    async def count(self, table):
        async with self.sf() as session:
            return await session.scalar(sa.text(f"SELECT count(*) FROM {table}"))


@pytest.fixture(params=["sqlite", "postgresql"])
def url(request, tmp_path):
    if request.param == "sqlite":
        yield f"sqlite+aiosqlite:///{tmp_path / 'records.db'}", "sqlite"
        return
    with _postgres() as made:
        yield made.url, "postgresql"


@asynccontextmanager
async def store(url):
    made = Store(*url)
    await made.create()
    try:
        yield made
    finally:
        await made.engine.dispose()


@pytest.fixture
def clock(monkeypatch):
    """The store's clock, set by the case."""
    now = SimpleNamespace(value=T1)
    monkeypatch.setattr(memory_clearings, "_now", lambda: now.value)
    return now


def run(url, work):
    async def body():
        async with store(url) as made:
            await work(made)

    asyncio.run(body())


# --- the record ------------------------------------------------------------------------


def test_a_memory_never_cleared_has_no_record(url):
    async def work(made):
        assert await made.clearings.read("ann") == (None, False)
        assert await made.clearings.read("ann", "helper") == (None, False)

    run(url, work)


def test_the_whole_memory_covers_each_agent_and_one_agent_covers_only_itself(url, clock):
    async def work(made):
        await made.clearings.record("ann", "Helper")
        assert await made.clearings.read("ann", "hELPER") == (T1, False)
        assert await made.clearings.read("ann") == (None, False)
        assert await made.clearings.read("ann", "other") == (None, False)
        assert await made.clearings.read("ben", "helper") == (None, False)

        clock.value = T3
        await made.clearings.record("ann")
        assert await made.clearings.read("ann") == (T3, False)
        assert await made.clearings.read("ann", "helper") == (T3, False)
        assert await made.clearings.read("ann", "other") == (T3, False)
        assert await made.clearings.read("ben") == (None, False)

    run(url, work)


def test_a_row_without_a_time_is_no_clearing_and_takes_the_next_one(url, clock):
    async def work(made):
        async with made.sf.begin() as session:
            session.add(memory_clearings.MemoryClearingRow(user_id="ann", agent_name="", cleared_at=None))
        assert await made.clearings.read("ann") == (None, False)
        token = await made.clearings.begin("ann", "helper")
        assert await made.clearings.read("ann", "helper") == (None, True)
        await made.clearings.withdraw(token)
        await made.clearings.record("ann", "helper")
        assert await made.clearings.read("ann", "helper") == (T1, False)
        assert await made.clearings.read("ann") == (None, False)
        clock.value = T3
        await made.clearings.record("ann")
        assert await made.clearings.read("ann") == (T3, False)

    run(url, work)


@pytest.mark.parametrize("name", [None, "__default__", "__DEFAULT__", "__Default__", "Helper"])
def test_the_same_names_mean_the_same_memory_as_in_the_default_backend(name):
    """The default backend keeps the main chat in its own bucket; here it has the empty name."""
    bucket = _resolve_agent_name(name)
    assert memory_clearings.memory_name(name) == ("" if bucket == DEFAULT_AGENT_BUCKET else bucket)


def test_the_main_chat_under_its_bucket_name_is_the_record_without_a_name(url, clock):
    async def work(made):
        await made.clearings.record("ann", "__Default__")
        assert await made.clearings.read("ann") == (T1, False)
        assert await made.count("memory_clearings WHERE agent_name = ''") == 1

    run(url, work)


def test_the_time_of_a_clearing_never_goes_back(url, clock):
    async def work(made):
        clock.value = T2
        await made.clearings.record("ann")
        clock.value = T1
        await made.clearings.record("ann")
        await made.clearings.confirm(await made.clearings.begin("ann"))
        assert await made.clearings.read("ann") == (T2, False)
        clock.value = T3
        await made.clearings.record("ann")
        found = await made.clearings.read("ann")
        assert found.cleared_at == T3 and found.cleared_at.utcoffset() == timedelta(0)

    run(url, work)


def test_a_time_of_another_zone_is_the_same_moment(url, clock):
    async def work(made):
        clock.value = T3.astimezone(timezone(timedelta(hours=-7)))
        await made.clearings.record("ann")
        clock.value = T2
        await made.clearings.record("ann")
        found = await made.clearings.read("ann")
        assert found.cleared_at == T3 and found.cleared_at.utcoffset() == timedelta(0)

    run(url, work)


def test_a_time_without_a_zone_is_refused(url, clock):
    async def work(made):
        clock.value = T1.replace(tzinfo=None)
        with pytest.raises(sa.exc.StatementError, match="zone"):
            await made.clearings.record("ann")

    run(url, work)


def test_a_provisional_row_counts_nothing_until_it_is_confirmed(url, clock):
    async def work(made):
        token = await made.clearings.begin("ann", "Helper")
        assert await made.clearings.read("ann", "helper") == (None, True)
        assert await made.clearings.read("ann") == (None, False)
        clock.value = T1 + timedelta(seconds=5)
        await made.clearings.confirm(token)
        assert await made.clearings.read("ann", "helper") == (clock.value, False)
        assert await made.count("memory_clearings_pending") == 0

        whole = await made.clearings.begin("ann")
        assert (await made.clearings.read("ann", "other")).under_way
        await made.clearings.withdraw(whole)

    run(url, work)


def test_a_withdrawn_row_leaves_no_trace_and_a_second_answer_changes_nothing(url, clock):
    async def work(made):
        withdrawn, confirmed, beside = await made.clearings.begin("ann"), await made.clearings.begin("ann"), await made.clearings.begin("ann")
        await made.clearings.withdraw(withdrawn)
        await made.clearings.withdraw(withdrawn)
        await made.clearings.confirm(withdrawn)
        assert await made.count("memory_clearings") == 0
        # Another change under way is not disturbed.
        assert await made.clearings.read("ann") == (None, True)

        await made.clearings.confirm(confirmed)
        clock.value = T1 + timedelta(minutes=1)
        await made.clearings.confirm(confirmed)
        await made.clearings.withdraw(confirmed)
        assert await made.clearings.read("ann") == (T1, True)
        await made.clearings.withdraw(beside)
        assert await made.clearings.read("ann") == (T1, False)

    run(url, work)


def test_a_provisional_row_left_for_ten_minutes_counts_from_when_it_began(url, clock):
    async def work(made):
        token = await made.clearings.begin("ann")
        clock.value = T1 + timedelta(minutes=10) - timedelta(microseconds=1)
        assert await made.clearings.read("ann") == (None, True)
        clock.value = T1 + timedelta(minutes=10)
        assert await made.clearings.read("ann") == (T1, False)
        assert await made.clearings.read("ann", "helper") == (T1, False)
        # What was slow and not dead still counts when it says so.
        clock.value = T3
        await made.clearings.confirm(token)
        assert await made.clearings.read("ann") == (T3, False)

    run(url, work)


@pytest.mark.parametrize("raw", ["ann", "wecom:" + "o" * 180 + "/é ü@corp.example"], ids=["an account", "a long sender id"])
def test_a_person_is_the_same_in_every_form_of_their_id(url, clock, raw):
    folder = make_safe_user_id(raw)

    async def work(made):
        await made.clearings.record(raw)
        assert await made.clearings.read(folder) == (T1, False)
        assert await made.clearings.read(raw) == (T1, False)
        token = await made.clearings.begin(raw, "helper")
        assert await made.clearings.read(folder, "helper") == (T1, True)
        clock.value = T3
        await made.clearings.confirm(token)
        assert await made.clearings.read(raw, "helper") == (T3, False)
        assert await made.count(f"memory_clearings WHERE user_id = '{folder}'") == 2

    run(url, work)


def test_a_read_is_one_statement(url):
    async def work(made):
        asked = []
        sa.event.listen(made.engine.sync_engine, "before_cursor_execute", lambda *args: asked.append(args[2]))
        await made.clearings.read("ann", "helper")
        assert len([text for text in asked if "memory_clearings" in text]) == len(asked) == 1
        assert "memory_clearings_pending" in asked[0]

    run(url, work)


@pytest.mark.parametrize("later", [timedelta(seconds=-30), timedelta(minutes=11)], ids=["set back", "after it counted"])
def test_a_confirmation_never_records_a_time_before_the_change_began(url, clock, later):
    async def work(made):
        token = await made.clearings.begin("ann")
        if later > timedelta(0):
            clock.value = T1 + later
            assert await made.clearings.read("ann") == (T1, False)
        # The clock of the process that confirms is behind.
        clock.value = T1 - timedelta(seconds=30)
        await made.clearings.confirm(token)
        assert await made.clearings.read("ann") == (T1, False)

    run(url, work)


@pytest.mark.parametrize("dialect", ["sqlite", "postgresql"])
def test_a_removal_takes_the_two_record_tables_in_the_order_a_confirmation_does(dialect):
    """The other order let PostgreSQL end one of the two as a deadlock."""
    # Declared, or the order between the two changes from one process to the next.
    assert next(table for table in TABLES if table.name == "memory_clearings").after == ("memory_clearings_pending",)
    order = [name for name, _statement in selection.statements(Gone("ann"), dialect)]
    assert order.index("memory_clearings_pending") < order.index("memory_clearings")


# --- the marks of a synth --------------------------------------------------------------


def test_the_mark_of_the_later_hand_over_stays(url):
    async def work(made):
        async def keep(mark, at, synth="s1", chat="t1"):
            async with made.sf.begin() as session:
                await memory_marks.keep_mark(session, synth, chat, mark, at)

        async def read(synth="s1", chat="t1"):
            async with made.sf() as session:
                return await memory_marks.read_mark(session, synth, chat)

        assert await read() is None
        await keep(["id", "b"], T2)
        await keep(["id", "a"], T1)
        await keep(["id", "again"], T2)
        assert await read() == ["id", "b"]
        await keep(["id", "c"], T3)
        assert await read() == ["id", "c"]
        await keep(["id", "other"], T1, chat="t2")
        await keep(["id", "theirs"], T1, synth="s2")
        assert (await read(), await read(chat="t2"), await read(synth="s2")) == (["id", "c"], ["id", "other"], ["id", "theirs"])

        async with made.sf.begin() as session:
            await memory_marks.forget_marks_of_thread(session, "t1")
        assert (await read(), await read(synth="s2"), await read(chat="t2")) == (None, None, ["id", "other"])

    # The marks here are of synths that have no row: SQLite enforces no foreign key here, and PostgreSQL's is dropped.
    async def with_synths(made):
        if made.dialect == "postgresql":
            async with made.engine.begin() as connection:
                await connection.execute(sa.text("ALTER TABLE agent_instance_memory_marks DROP CONSTRAINT agent_instance_memory_marks_instance_id_fkey"))
        await work(made)

    run(url, with_synths)


def test_the_marks_and_the_time_of_a_synth_that_goes_go_with_it(url):
    async def work(made):
        async with made.engine.begin() as connection:
            if made.dialect == "postgresql":
                await connection.execute(sa.text("ALTER TABLE agent_instance_memory_marks DROP CONSTRAINT agent_instance_memory_marks_instance_id_fkey"))
        async with made.sf.begin() as session:
            for synth in ("s1", "s2"):
                await memory_marks.keep_mark(session, synth, "t1", ["id", "a"], T1)
        async with made.sf.begin() as session:
            await ownership.forget(session, ["s1"])
        async with made.sf() as session:
            assert await memory_marks.read_mark(session, "s1", "t1") is None
            assert await memory_marks.read_mark(session, "s2", "t1") == ["id", "a"]

    run(url, work)


# --- two connections at the same moment (PostgreSQL) -----------------------------------


async def _until_one_waits(made):
    """Until the other connection is seen waiting for the first one's lock."""
    async with asyncio.timeout(10):
        while True:
            async with made.sf() as session:
                if await session.scalar(sa.text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()")):
                    return


@pytest.mark.parametrize("write", ["record", "confirm"])
def test_an_earlier_time_that_arrives_second_does_not_replace_a_later_one(url, clock, write):
    if url[1] != "postgresql":
        pytest.skip("SQLite lets one connection write at a time")

    async def work(made):
        token = await made.clearings.begin("ann") if write == "confirm" else None
        async with made.sf() as first:
            async with first.begin():
                first.add(memory_clearings.MemoryClearingRow(user_id="ann", agent_name="", cleared_at=T3))
                await first.flush()
                clock.value = T1
                second = asyncio.create_task(made.clearings.confirm(token) if token else made.clearings.record("ann"))
                await _until_one_waits(made)
        await asyncio.wait_for(second, 10)
        assert await made.clearings.read("ann") == (T3, False)

    run(url, work)


def test_two_answers_to_one_provisional_row_at_the_same_moment(url, clock):
    if url[1] != "postgresql":
        pytest.skip("SQLite lets one connection write at a time")

    async def work(made):
        token = await made.clearings.begin("ann")
        async with made.sf() as first:
            async with first.begin():
                row = await first.get(memory_clearings.MemoryClearingPendingRow, token)
                await first.delete(row)
                await first.flush()
                second = asyncio.create_task(made.clearings.confirm(token))
                await _until_one_waits(made)
        await asyncio.wait_for(second, 10)
        assert await made.count("memory_clearings") == 0

    run(url, work)


def test_an_earlier_mark_that_arrives_second_does_not_replace_a_later_one(url):
    if url[1] != "postgresql":
        pytest.skip("SQLite lets one connection write at a time")

    async def work(made):
        async with made.engine.begin() as connection:
            await connection.execute(sa.text("ALTER TABLE agent_instance_memory_marks DROP CONSTRAINT agent_instance_memory_marks_instance_id_fkey"))

        async def earlier():
            async with made.sf.begin() as session:
                await memory_marks.keep_mark(session, "s1", "t1", ["id", "old"], T1)

        async with made.sf() as first:
            async with first.begin():
                await memory_marks.keep_mark(first, "s1", "t1", ["id", "new"], T3)
                second = asyncio.create_task(earlier())
                await _until_one_waits(made)
        await asyncio.wait_for(second, 10)
        async with made.sf() as session:
            assert await memory_marks.read_mark(session, "s1", "t1") == ["id", "new"]

    run(url, work)


# --- account and conversation ----------------------------------------------------------

RECORDS = ("memory_clearings", "memory_clearings_pending")


async def _records_of(made, person):
    async with made.sf() as session:
        return [await session.scalar(sa.text(f"SELECT count(*) FROM {table} WHERE user_id = :person"), {"person": person}) for table in RECORDS]


@pytest.mark.parametrize("failure", [RuntimeError, NotImplementedError], ids=["refused", "cannot delete"])
def test_the_records_of_an_account_stay_until_its_memory_is_gone(copies, tmp_path, monkeypatch, failure):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            ann, ben = await _records_of(made, "ann"), await _records_of(made, "ben")
            assert all(ann) and all(ben)

            def refuses(*, user_id, agent_name=None):
                raise failure("not now")

            made.memory.clear_memory = refuses
            await _delete(made)
            await made.space_is_reclaimed()
            for _ in range(3):
                await made.look()
                made.restart()
                assert await _records_of(made, "ann") == ann
            del made.memory.clear_memory
            await made.finish()
            assert await _records_of(made, "ann") == [0, 0]
            assert await _records_of(made, "ben") == ben

    asyncio.run(body())


def test_a_mark_of_a_conversation_that_is_gone_does_not_hold_a_removal_open(copies, tmp_path, monkeypatch):
    """Forgetting it can fail while the conversation is deleted: of the person's own synth, and of one they shared."""

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            # Many batches of conversations: the look for such marks is not one of each batch.
            monkeypatch.setattr(removal, "AT_ONCE", 1)
            asked = []

            def seen(_connection, _cursor, statement, *_rest):
                if statement.startswith("SELECT") and "FROM agent_instance_memory_marks" in statement and "threads_meta" in statement and "instance_id" not in statement:
                    asked.append(statement)

            sa.event.listen(made.sf.kw["bind"].sync_engine, "before_cursor_execute", seen)
            left = sa.table("agent_instance_memory_marks", sa.column("instance_id"), sa.column("thread_id"), sa.column("mark", sa.JSON), sa.column("handed_at", sa.DateTime(timezone=True)))
            async with made.sf.begin() as session:
                # And one of the person's synth for a conversation that stays.
                for synth, chat in (("s-ann", "t-gone"), ("s-team", "t-gone-too"), ("s-ann", "t-both")):
                    await session.execute(left.insert().values(instance_id=synth, thread_id=chat, mark=["id"], handed_at=T1))
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            async with made.sf() as session:
                assert await session.scalar(sa.text("SELECT count(*) FROM agent_instance_memory_marks WHERE thread_id LIKE 't-gone%' OR instance_id = 's-ann'")) == 0
            # Once to find them and once to see that they are gone.
            assert len(asked) == 2

    asyncio.run(body())


def test_only_a_mark_of_no_conversation_goes_with_somebody_who_never_had_it(url):
    async def work(made):
        async with made.sf.begin() as session:
            if made.dialect == "postgresql":
                await session.execute(sa.text("SET LOCAL session_replication_role = replica"))
            for chat in ("t-none", "t-row", "t-bound", "t-theirs", "t-left", "t-empty"):
                await memory_marks.keep_mark(session, "s1", chat, ["id"], T1)
            session.add(ThreadMetaRow(thread_id="t-row", user_id="ben"))
            session.add(AgentConversationRow(thread_id="t-bound", instance_id="s1", requester_id="ben", creation_id="c1", kind="conversation"))
            # Without their own rows: one that somebody is still in, one they left, one with nothing left to read.
            for chat in ("t-theirs", "t-left", "t-empty"):
                session.add(AgentConversationRow(thread_id=chat, instance_id="s1", requester_id="ben", creation_id=chat, kind="conversation"))
                session.add(AgentConversationParticipantRow(thread_id=chat, user_id="ben", added_by="ben", left_at=T1 if chat == "t-left" else None))
            for chat in ("t-theirs", "t-left"):
                session.add(RunRow(run_id=chat, thread_id=chat, user_id="ben", status="success"))
        table = next(table for table in TABLES if table.name == "agent_instance_memory_marks")
        name, question, delete = selection.marks_of_no_conversation()
        assert name == table.name
        async with made.sf.begin() as session:
            # The rows of one account do not include them, so they are not asked for with each batch.
            assert set(await session.scalars(sa.select(sa.column("thread_id")).select_from(sa.table(name)).where(selection.rows(table, Gone("ann"))))) == set()
            assert await session.scalar(question) is not None
            await session.execute(delete)
            assert await session.scalar(question) is None
            # ``t-bound`` is what a deleted conversation of a synth leaves.
            assert set(await session.scalars(sa.text("SELECT thread_id FROM agent_instance_memory_marks"))) == {"t-row", "t-theirs"}

    run(url, work)


def test_a_mark_is_no_trace_of_a_conversation():
    assert "agent_instance_memory_marks" not in {name for name, _question in selection.names_of_chats(Gone("ann"))}


def test_deleting_a_synths_conversation_takes_its_marks_and_no_others(copies, tmp_path, monkeypatch):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            monkeypatch.setattr(persistence_engine, "get_session_factory", lambda: made.sf)

            async def marked():
                async with made.sf() as session:
                    return set((await session.execute(sa.text("SELECT instance_id, thread_id FROM agent_instance_memory_marks"))).all())

            before = await marked()
            gone = {mark for mark in before if mark[1] == "t-own"}
            assert gone and before - gone
            await delete_thread_remains(SimpleNamespace(app=made.app), "t-own")
            assert await marked() == before - gone

    asyncio.run(body())
