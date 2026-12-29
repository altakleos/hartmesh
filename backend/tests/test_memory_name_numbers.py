"""What the database keeps of memories' names, on SQLite and PostgreSQL.

A memory's number only goes up, a custom agent has a row from before its first
name is used, and the names of private instances deleted with an account stay
until the account's memory is gone.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
import sqlalchemy as sa
from test_account_goes_completely import _delete, company
from test_chat_goes_completely import copies as copies
from test_chat_goes_completely import lived_in_postgres as lived_in_postgres
from test_chat_goes_completely import lived_in_sqlite as lived_in_sqlite
from test_memory_clearing_records import T1, T3, _until_one_waits, run
from test_memory_clearing_records import clock as clock
from test_memory_clearing_records import url as url

from app.gateway.account_data import selection
from app.gateway.account_data.register import Gone
from deerflow.agents.memory import clearings
from deerflow.agents.memory.manager import InstanceMemoryName, PersonInstanceMemoryName, PersonMemoryName
from deerflow.persistence import memory_clearings
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.memory_clearings import MemoryClearings
from deerflow.persistence.memory_items import lock, of_person_with
from deerflow.persistence.user.model import UserRow


def name(agent=None, number=0, user="ann"):
    return PersonMemoryName(user, agent, number)


async def rows(made):
    async with made.sf() as session:
        found = await session.execute(sa.text("SELECT agent_name, number, cleared_at IS NOT NULL FROM memory_clearings WHERE user_id = 'ann'"))
        return {agent: (number, bool(timed)) for agent, number, timed in found}


def statements(made):
    asked = []
    sa.event.listen(made.engine.sync_engine, "before_cursor_execute", lambda *args: asked.append(args[2]))
    return asked


# --- one read --------------------------------------------------------------------------


def test_the_main_chat_writes_to_its_own_name_and_reads_each_agents_too(url, clock):
    async def work(made):
        assert await made.clearings.names("ann") == (None, False, name(), (name(),))
        assert await made.count("memory_clearings") == 0, "the main chat's first name needs no row"

        assert await made.clearings.names("ann", "Helper") == (None, False, name("helper"), (name("helper"),))
        await made.clearings.names("ann", "clerk")
        await made.clearings.names("ben", "other")
        found = await made.clearings.names("ann", "__default__")
        assert found == (None, False, name(), (name(), name("clerk"), name("helper")))

    run(url, work)


def test_what_a_person_has_with_a_synth_is_none_of_their_agents(url):
    async def body(made):
        await made.clearings.names("ann", "helper")
        async with made.sf() as session, session.begin():
            await session.run_sync(lambda session: lock(session, of_person_with("ann", "s1")))
        both = (name(), name("helper"))
        assert (await made.clearings.names("ann")).read == both
        await made.clearings.renew("ann")
        assert (await made.clearings.names("ann")).read == (name(number=1), name("helper", 1))
        with_synth = {PersonInstanceMemoryName("ann", "s1", number) for number in (0, 1)}
        assert set(await made.clearings.names_so_far("ann", current=True)) == {*both, name(number=1), name("helper", 1), *with_synth}
        # Clearing one agent's memory asks for that agent's names alone.
        assert await made.clearings.names_so_far("ann", "helper", current=True) == (name("helper", 1), name("helper"))

    run(url, body)


def test_a_person_has_one_spelling_in_the_names(url):
    async def work(made):
        found = await made.clearings.names("wecom:Ann", "helper")
        assert found.write.user_id != "wecom:Ann" and found.write == (await made.clearings.names(found.write.user_id, "helper")).write

    run(url, work)


def test_a_read_that_needs_no_new_row_is_one_statement(url):
    async def work(made):
        await made.clearings.names("ann", "helper")
        asked = statements(made)
        for agent in (None, "helper"):
            asked.clear()
            await made.clearings.names("ann", agent)
            assert len(asked) == 1 and "memory_clearings_pending" in asked[0]

    run(url, work)


# --- clearing --------------------------------------------------------------------------


def test_clearing_the_whole_memory_gives_every_name_a_new_number(url, clock):
    async def work(made):
        await made.clearings.names("ann", "helper")
        await made.clearings.record("ann", "clerk")
        await made.clearings.names("ben", "helper")
        clock.value = T3
        await made.clearings.renew("ann")
        assert await made.clearings.names("ann") == (T3, False, name(number=1), (name(number=1), name("clerk", 1), name("helper", 1)))
        assert await made.clearings.names("ann", "helper") == (T3, False, name("helper", 1), (name("helper", 1),))
        await made.clearings.renew("ann")
        assert await rows(made) == {"": (2, True), "clerk": (2, True), "helper": (2, False)}
        assert (await made.clearings.names("ben", "helper")).write == name("helper", user="ben")

    run(url, work)


def test_clearing_one_agent_gives_that_name_alone_a_new_number(url, clock):
    async def work(made):
        await made.clearings.names("ann", "helper")
        await made.clearings.renew("ann", "Clerk")
        await made.clearings.renew("ann", "helper")
        await made.clearings.renew("ann", "helper")
        assert await rows(made) == {"": (0, False), "clerk": (1, True), "helper": (2, True)}
        assert (await made.clearings.names("ann")).cleared_at is None

    run(url, work)


def test_a_new_number_is_given_also_when_the_time_on_record_is_later(url, clock):
    async def work(made):
        for agent in (None, "helper"):
            clock.value = T3
            await made.clearings.renew("ann", agent)
            clock.value = T1
            await made.clearings.renew("ann", agent)
        assert await rows(made) == {"": (2, True), "helper": (2, True)}
        assert (await made.clearings.names("ann", "helper")).cleared_at == T3

    run(url, work)


def test_recording_and_an_import_keep_the_name(url, clock):
    async def work(made):
        await made.clearings.record("ann")
        await made.clearings.record("ann", "helper")
        await made.clearings.confirm(await made.clearings.begin("ann", "helper"))
        assert await rows(made) == {"": (0, True), "helper": (0, True)}

    run(url, work)


def test_the_forms_with_a_session_take_part_in_its_transaction(url, clock):
    async def work(made):
        await made.clearings.names("ann", "helper")
        token = await made.clearings.begin("ann", "helper", renews=True)
        with pytest.raises(LookupError):
            async with made.sf.begin() as session:
                await memory_clearings.renew_in(session, "ann")
                await memory_clearings.record_in(session, "ann", "clerk")
                await memory_clearings.confirm_in(session, token)
                await memory_clearings.begin_in(session, "ann")
                raise LookupError
        assert await rows(made) == {"": (0, False), "helper": (0, False)}
        assert await made.count("memory_clearings_pending") == 1
        async with made.sf.begin() as session:
            await memory_clearings.withdraw_in(session, token)
        assert await made.count("memory_clearings_pending") == 0

    run(url, work)


# --- a deletion of an agent ------------------------------------------------------------


def test_the_confirmed_deletion_of_an_agent_gives_a_new_name_and_keeps_the_row(url, clock):
    async def work(made):
        await made.clearings.names("ann", "helper")
        withdrawn = await made.clearings.begin("ann", "helper", renews=True)
        await made.clearings.withdraw(withdrawn)
        token = await made.clearings.begin("ann", "helper", renews=True)
        assert (await made.clearings.names("ann", "helper"))[1:3] == (True, name("helper"))
        await made.clearings.confirm(token)
        await made.clearings.confirm(token)
        assert await made.clearings.names("ann", "helper") == (T1, False, name("helper", 1), (name("helper", 1),))

    run(url, work)


@pytest.mark.parametrize("reader", ["the agent", "the main chat", "read"])
def test_a_deletion_left_unanswered_is_confirmed_by_the_first_reader(url, clock, reader):
    async def ask(made):
        if reader == "read":
            return await made.clearings.read("ann", "helper")
        return await made.clearings.names("ann", "helper" if reader == "the agent" else None)

    async def work(made):
        await made.clearings.names("ann", "helper")
        await made.clearings.begin("ann", "helper", renews=True)
        clock.value = T1 + timedelta(minutes=10) - timedelta(microseconds=1)
        await ask(made)
        assert await made.count("memory_clearings_pending") == 1

        clock.value = T1 + timedelta(minutes=10)
        found = await ask(made)
        assert not found.under_way
        assert await rows(made) == {"": (0, False), "helper": (1, True)}
        assert await made.count("memory_clearings_pending") == 0
        if reader == "the main chat":
            assert found.read == (name(), name("helper", 1))
        else:
            assert found.cleared_at == T1, "from when it began: what was said since is still learned"
        await ask(made)
        assert await rows(made) == {"": (0, False), "helper": (1, True)}

    run(url, work)


def test_two_readers_of_a_deletion_left_unanswered_confirm_it_once(url, clock):
    async def work(made):
        await made.clearings.names("ann", "helper")
        await made.clearings.begin("ann", "helper", renews=True)
        clock.value = T3
        await asyncio.gather(made.clearings.names("ann", "helper"), made.clearings.names("ann"))
        assert (await rows(made))["helper"] == (1, True)

    run(url, work)


def test_a_read_in_the_callers_session_confirms_it_there(url, clock):
    async def work(made):
        await made.clearings.begin("ann", "helper", renews=True)
        clock.value = T3
        with pytest.raises(LookupError):
            async with made.sf.begin() as session:
                assert await memory_clearings.read_in(session, "ann", "helper") == (T1, False)
                raise LookupError
        assert await made.count("memory_clearings_pending") == 1, "the caller's transaction was not committed"
        async with made.sf.begin() as session:
            await memory_clearings.read_in(session, "ann", "helper")
        assert await made.count("memory_clearings_pending") == 0

    run(url, work)


def test_a_new_name_is_never_recorded_from_before_the_deletion_began(url, clock):
    async def work(made):
        token = await made.clearings.begin("ann", "helper", renews=True)
        clock.value = T1 - timedelta(seconds=30)
        await made.clearings.confirm(token)
        assert await made.clearings.read("ann", "helper") == (T1, False)

    run(url, work)


def test_a_save_that_reads_the_record_commits_what_it_confirms(url, clock, monkeypatch):
    async def work(made):
        monkeypatch.setattr(clearings, "open_session_factory", lambda: made.sf)
        loop = asyncio.get_running_loop()
        monkeypatch.setattr(clearings, "run_on_engine_loop", lambda ask, *, timeout: asyncio.run_coroutine_threadsafe(ask(), loop).result(timeout))
        await made.clearings.begin("ann", "helper", renews=True)
        clock.value = T3
        assert await asyncio.to_thread(clearings.still_to_learn, "ann", "helper", []) == []
        assert await made.count("memory_clearings_pending") == 0

    run(url, work)


def test_two_readers_of_two_deletions_left_unanswered_do_not_deadlock(url, clock, monkeypatch):
    """The first holds the main chat's row when the second comes for one of the two."""
    if url[1] != "postgresql":
        pytest.skip("SQLite lets one connection write at a time")

    async def work(made):
        for agent in ("clerk", "helper"):
            await made.clearings.names("ann", agent)
            await made.clearings.begin("ann", agent, renews=True)
        clock.value = T3
        renew, others = memory_clearings._renew, []

        async def holding(session, user_id, agent_name=None, **kwargs):
            await renew(session, user_id, agent_name, **kwargs)
            if not others:
                other = "helper" if agent_name == "clerk" else "clerk"
                others.append(asyncio.create_task(made.clearings.names("ann", other)))
                await _until_one_waits(made)

        monkeypatch.setattr(memory_clearings, "_renew", holding)
        first = await asyncio.wait_for(made.clearings.names("ann"), 20)
        await asyncio.wait_for(others[0], 20)
        assert first.read == (name(), name("clerk", 1), name("helper", 1))
        assert await made.count("memory_clearings_pending") == 0

    run(url, work)


def test_a_new_agent_does_not_deadlock_with_the_end_of_one_of_two_deletions(url, clock, monkeypatch):
    """The end of the later one holds its row and comes for the main chat's while both are being finished."""
    if url[1] != "postgresql":
        pytest.skip("SQLite lets one connection write at a time")

    async def work(made):
        await made.clearings.names("ann", "helper")
        tokens = sorted([await made.clearings.begin("ann", "helper", renews=True) for _ in range(2)])
        renew, finishing = memory_clearings._renew, []

        async def holding(session, *args, **kwargs):
            if not finishing:
                finishing.append(asyncio.create_task(made.clearings.finish_deletion("ann", "helper", None)))
                await _until_one_waits(made)
            await renew(session, *args, **kwargs)

        monkeypatch.setattr(memory_clearings, "_renew", holding)
        await asyncio.wait_for(made.clearings.confirm(tokens[1]), 20)
        await asyncio.wait_for(finishing[0], 20)
        assert await made.count("memory_clearings_pending") == 0

    run(url, work)


@pytest.mark.parametrize("other", ["a reader of two deletions left unanswered", "a clearing of everything"])
def test_the_removal_of_an_account_does_not_deadlock_with(url, clock, other):
    """The other one holds the first of its rows when the removal comes, for which the later one is stored first."""
    if url[1] != "postgresql":
        pytest.skip("SQLite lets one connection write at a time")
    tables = {"memory_clearings_pending", "memory_clearings"}

    async def work(made):
        async def remove():
            async with made.sf.begin() as session:
                # Rows are then found in the order in which they are stored.
                await session.execute(sa.text("SET LOCAL enable_indexscan = off"))
                await session.execute(sa.text("SET LOCAL enable_bitmapscan = off"))
                for table, statement in selection.statements(Gone("ann"), "postgresql"):
                    if table in tables:
                        await session.execute(statement)

        await made.clearings.names("ann", "helper")
        await made.clearings.record("ann")  # An update stores the row anew, after the agent's.
        removals = []
        async with made.sf.begin() as session:
            for token in ("b", "a"):
                session.add(memory_clearings.MemoryClearingPendingRow(token=token, user_id="ann", agent_name="helper", started_at=T1, renews=True))
                await session.flush()
        async with made.sf.begin() as session:
            execute = session.execute

            async def then_the_removal(*args, **kwargs):
                found = await execute(*args, **kwargs)
                if not removals:
                    removals.append(asyncio.create_task(remove()))
                    await _until_one_waits(made)
                return found

            session.execute = then_the_removal
            if other == "a clearing of everything":
                await memory_clearings.renew_in(session, "ann")
            else:
                await memory_clearings._confirm_abandoned(session, "ann", {"b": "helper", "a": "helper"})
        await asyncio.wait_for(removals[0], 20)
        assert [await made.count(table) for table in sorted(tables)] == [0, 0]

    run(url, work)


# --- an agent's first name beside a clearing of the whole memory ------------------------


@pytest.mark.parametrize("moment", ["before the row is made", "after the row is made"])
def test_a_first_name_shows_a_clearing_that_came_in_between(url, clock, moment, monkeypatch):
    async def work(made):
        read, reads = MemoryClearings._rows, []

        async def between(self, *args, **kwargs):
            reads.append(args)
            if moment == "after the row is made" and len(reads) == 2:
                await made.clearings.renew("ann")
            found = await read(self, *args, **kwargs)
            if moment == "before the row is made" and len(reads) == 1:
                await made.clearings.renew("ann")
            return found

        monkeypatch.setattr(MemoryClearings, "_rows", between)
        found = await made.clearings.names("ann", "helper")
        number = 1 if moment == "after the row is made" else 0
        assert found == (T1, False, name("helper", number), (name("helper", number),))
        assert len(reads) == 2

    run(url, work)


def test_a_first_name_waits_for_a_clearing_that_is_not_committed(url, clock):
    """Without the wait it would take the old name and the old time, and nothing would renew it."""
    if url[1] != "postgresql":
        pytest.skip("SQLite lets one connection write at a time")

    async def work(made):
        async with made.sf() as first:
            async with first.begin():
                await memory_clearings.renew_in(first, "ann")
                second = asyncio.create_task(made.clearings.names("ann", "helper"))
                await _until_one_waits(made)
        found = await asyncio.wait_for(second, 10)
        assert found == (T1, False, name("helper"), (name("helper"),))

    run(url, work)


@pytest.mark.parametrize("main_row", ["no main row", "a main row"])
@pytest.mark.parametrize("insert", ["record", "renew", "confirm"])
def test_a_clearing_waits_for_an_agents_row_that_is_not_committed(url, clock, insert, main_row):
    if url[1] != "postgresql":
        pytest.skip("SQLite lets one connection write at a time")

    async def work(made):
        if main_row == "a main row":
            await made.clearings.record("ann")
        token = await made.clearings.begin("ann", "helper", renews=True)
        async with made.sf() as first:
            async with first.begin():
                if insert == "confirm":
                    await memory_clearings.confirm_in(first, token)
                else:
                    await getattr(memory_clearings, f"{insert}_in")(first, "ann", "helper")
                second = asyncio.create_task(made.clearings.renew("ann"))
                await _until_one_waits(made)
        await asyncio.wait_for(second, 10)
        assert (await rows(made))["helper"][0] == (1 if insert == "record" else 2)

    run(url, work)


def test_a_first_name_is_made_also_while_that_agents_deletion_is_under_way(url, clock):
    async def work(made):
        await made.clearings.begin("ann", "helper", renews=True)
        assert (await made.clearings.names("ann", "helper"))[1:3] == (True, name("helper"))
        assert await rows(made) == {"": (0, False), "helper": (0, False)}

    run(url, work)


def test_a_change_under_way_does_not_hide_the_number(url, clock):
    async def work(made):
        await made.clearings.renew("ann", "helper")
        await made.clearings.begin("ann", "helper")
        assert (await made.clearings.names("ann", "helper")).write == name("helper", 1)
        assert (await made.clearings.names("ann")).read == (name(), name("helper", 1))

    run(url, work)


def test_two_first_reads_at_once_make_one_row(url, clock, monkeypatch):
    async def work(made):
        read, both = MemoryClearings._rows, asyncio.Barrier(2)

        async def together(self, *args, **kwargs):
            found = await read(self, *args, **kwargs)
            if not found:
                await both.wait()
            return found

        monkeypatch.setattr(MemoryClearings, "_rows", together)
        first, second = await asyncio.wait_for(asyncio.gather(made.clearings.names("ann", "helper"), made.clearings.names("ann", "helper")), 20)
        assert first == second
        assert await rows(made) == {"": (0, False), "helper": (0, False)}

    run(url, work)


def test_an_agents_read_leaves_another_agents_deletion_alone(url, clock):
    async def work(made):
        await made.clearings.names("ann", "clerk")
        await made.clearings.begin("ann", "clerk", renews=True)
        clock.value = T3
        await made.clearings.names("ann", "helper")
        assert await made.count("memory_clearings_pending") == 1
        assert (await rows(made))["clerk"] == (0, False)

    run(url, work)


@pytest.mark.parametrize("when", ["before the read", "between the two reads"])
def test_an_account_deleted_around_a_confirmation_is_answered_with_nothing(url, clock, when, monkeypatch):
    async def work(made):
        async with made.sf.begin() as session:
            session.add(UserRow(id="ann", email="ann@example.test"))
        await made.clearings.begin("ann", "helper", renews=True)
        clock.value = T3
        gone = sa.update(UserRow).where(UserRow.id == "ann").values(released_at=T1)
        confirm = memory_clearings._confirm_abandoned

        async def deleted_after(session, *left):
            await confirm(session, *left)
            await session.execute(gone)

        if when == "between the two reads":
            monkeypatch.setattr(memory_clearings, "_confirm_abandoned", deleted_after)
        else:
            async with made.sf.begin() as session:
                await session.execute(gone)
        async with made.sf.begin() as session:
            assert await memory_clearings.read_in(session, "ann", "helper", of_account=True) is None
        assert await made.count("memory_clearings_pending") == (1 if when == "before the read" else 0)

    run(url, work)


# --- private instances deleted with an account ------------------------------------------


def test_the_names_of_instances_are_their_epochs(url):
    async def work(made):
        first, second, other, last = "a" * 32, "b" * 32, "c" * 32, "d" * 32
        async with made.sf.begin() as session:
            if made.dialect == "postgresql":
                await session.execute(sa.text("SET LOCAL session_replication_role = replica"))
            for instance, epoch in ((first, 3), (other, 7), (last, 2)):
                session.add(AgentMemoryRow(instance_id=instance, epoch=epoch))
        async with made.sf.begin() as session:
            # Noted in this order, told in the order of the ids.
            await memory_clearings.keep_instance_names(session, "ann", [last])
            await memory_clearings.keep_instance_names(session, "ann", [first, second])
            await memory_clearings.keep_instance_names(session, "ann", [])
        async with made.sf() as session:
            assert await memory_clearings.instance_names_left(session, "ann") == (InstanceMemoryName(first, 3), InstanceMemoryName(last, 2))
            assert await memory_clearings.instance_names_left(session, "ben") == ()

    run(url, work)


@pytest.mark.parametrize("failure", [RuntimeError, NotImplementedError], ids=["refused", "cannot delete"])
def test_an_accounts_deletion_keeps_the_names_of_its_private_instances_until_its_memory_is_gone(copies, tmp_path, monkeypatch, failure):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:

            async def left():
                async with made.sf() as session:
                    return (await session.execute(sa.text("SELECT account_id, instance_id, epoch FROM instance_memory_names_left"))).all()

            async with made.sf.begin() as session:
                await session.execute(sa.text("DELETE FROM instance_memory_names_left"))
                # The person's private synth, not deleted before her.
                await session.execute(sa.text("UPDATE agent_instances SET status = 'active' WHERE id = 's-ann'"))
                epochs = dict((await session.execute(sa.text("SELECT instance_id, epoch FROM agent_instance_memory"))).all())

            def refuses(*, user_id, agent_name=None):
                raise failure("not now")

            made.memory.clear_memory = refuses
            await _delete(made)
            # Not the shared one, which stays.
            expected = [("ann", "s-ann", epochs["s-ann"])]
            assert await left() == expected
            await made.space_is_reclaimed()
            for _ in range(3):
                await made.look()
                made.restart()
                assert await left() == expected
            del made.memory.clear_memory
            await made.finish()
            assert await left() == []

    asyncio.run(body())


# --- who only reads, and who comes too late ---------------------------------------------


def test_whoever_only_reads_leaves_no_row_and_the_first_write_makes_it(url, clock):
    async def work(made):
        assert (await made.clearings.names("ann", "helper", write=False)).read == (name("helper"),)
        assert await rows(made) == {}
        # Nothing was ever written under that name, so clearing everything has nothing to renew.
        await made.clearings.renew("ann")
        assert (await made.clearings.names("ann", "helper")).write == name("helper")
        assert await rows(made) == {"": (1, True), "helper": (0, False)}
        await made.clearings.renew("ann")
        assert (await made.clearings.names("ann", "helper", write=False)).write == name("helper", 1)

    run(url, work)


@pytest.mark.parametrize("agent", [None, "helper"])
def test_a_deleted_account_has_no_names_and_gets_no_row(url, agent):
    async def work(made):
        async with made.sf() as session, session.begin():
            session.add(UserRow(id="ann", email="ann@example.com", released_at=T1))
        assert await made.clearings.names("ann", agent, of_account=True) is None
        assert await made.clearings.names("ben", agent, of_account=True) is not None
        assert await rows(made) == {}

    run(url, work)


def test_an_account_deleted_between_the_read_and_the_first_name_gets_no_row(url, monkeypatch):
    async def work(made):
        hold = memory_clearings._hold_main_chat

        async def deleted_first(session, user_id):
            async with made.sf() as other, other.begin():
                other.add(UserRow(id="ann", email="ann@example.com", released_at=T1))
            await hold(session, user_id)

        monkeypatch.setattr(memory_clearings, "_hold_main_chat", deleted_first)
        assert await made.clearings.names("ann", "helper", of_account=True) is None
        assert await rows(made) == {}

    run(url, work)


def test_all_names_so_far_are_those_before_the_current_one(url, clock):
    async def work(made):
        assert await made.clearings.names_so_far("ann") == ()
        assert await made.clearings.names_so_far("ann", current=True) == (name(),)
        await made.clearings.names("ann", "helper")
        await made.clearings.renew("ann")
        await made.clearings.renew("ann", "Helper")
        assert await made.clearings.names_so_far("ann") == (name(), name("helper", 1), name("helper")), "the newest first"
        assert await made.clearings.names_so_far("ann", "HELPER") == (name("helper", 1), name("helper"))
        assert await made.clearings.names_so_far("ann", current=True) == (name(number=1), name("helper", 2), name(), name("helper", 1), name("helper"))
        assert await made.clearings.names_so_far("ann", "clerk") == ()

    run(url, work)
