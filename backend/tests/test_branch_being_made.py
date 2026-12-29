"""While a branch of a conversation with a synth is being made, nobody joins it or changes its files.

The branch's row is listed to its maker before its folder is copied. A file put
there meanwhile made the copy fail, and the branch was removed again; an invitation
alone went through. Only both together left the unfinished conversation behind, as
it could not be removed with somebody else in it. The run store is the SQL one: what
refuses is the reservation the making holds in it.
"""

import asyncio
import os
import subprocess
import sys
from itertools import count

import pytest
import pytest_asyncio
from _storage_spaces_test_support import BOB, operation
from _synth_files_test_support import CAROL
from sqlalchemy import select
from test_agent_instances import instances as instances
from test_synth_branch import bound_threads, branch, conversation_with_files, leave_while_the_branch_is_made
from test_synth_branch import surface as surface

from deerflow.agent_instances import areas
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow
from deerflow.persistence.base import Base
from deerflow.persistence.models.run_event import RunEventRow, RunEventThreadSeqRow
from deerflow.persistence.run.model import BRANCH_BEING_MADE, CompletedRunSnapshotRow, RunChangeClockRow, RunProducerPolicyRow, RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.runtime import RunManager, ThreadOperationKind
from deerflow.utils.file_io import await_drained


@pytest_asyncio.fixture
async def stored(surface):
    """The surface with its runs and reservations in the database, as a deployment keeps them."""
    rows = (RunChangeClockRow, RunEventRow, RunEventThreadSeqRow, CompletedRunSnapshotRow, RunProducerPolicyRow)
    async with surface.sf.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=[row.__table__ for row in rows])
    surface.app.state.run_store = RunRepository(surface.sf)
    surface.app.state.run_manager = RunManager(store=surface.app.state.run_store)
    return surface


async def invite(surface, chat):
    return await surface.post(BOB, f"/conversations/{chat}/participants", user_id=CAROL.subject_id)


async def people(surface, chat):
    async with surface.sf() as session:
        return sorted(await session.scalars(select(AgentConversationParticipantRow.user_id).where(AgentConversationParticipantRow.thread_id == chat)))


async def the_branch(surface, source):
    async with surface.sf() as session:
        return (await session.scalars(select(AgentConversationRow.thread_id).where(AgentConversationRow.thread_id != source))).one()


@pytest.mark.asyncio
async def test_a_branch_being_made_takes_nobody_and_no_file(stored, monkeypatch):
    chat = await conversation_with_files(stored, BOB)
    answers = {}

    async def meanwhile():
        new = await the_branch(stored, chat)
        answers["invite"] = await invite(stored, new)
        answers["attach"] = await stored.attach(BOB, new)
        answers["remove"] = await stored.remove(BOB, f"/conversations/{new}/files/remove", "outputs/report.md")

    with monkeypatch.context() as patch:
        await leave_while_the_branch_is_made(stored, patch, meanwhile)
        made = await branch(stored, BOB, chat)
    assert made.status_code == 200, made.text
    assert {name: (answer.status_code, answer.json().get("reason")) for name, answer in answers.items()} == dict.fromkeys(("invite", "attach", "remove"), (409, "storage-busy"))
    new = made.json()["thread_id"]
    folder = (await stored.root()) / f"conversations/{new}"
    assert await people(stored, new) == ["bob"] and not list(folder.rglob("given.txt")) and (folder / "outputs/report.md").is_file()
    # Once it is made it is a conversation like any other.
    assert (await invite(stored, new)).status_code == 201
    assert (await stored.attach(CAROL, new)).status_code == 201
    assert await people(stored, new) == ["bob", "carol"]


@pytest.mark.asyncio
async def test_a_branch_that_fails_after_somebody_tried_to_join_leaves_nothing(stored, monkeypatch):
    chat = await conversation_with_files(stored, BOB)
    before = await bound_threads(stored)
    folders = set(((await stored.root()) / "conversations").iterdir())

    async def tried_then_broke():
        new = await the_branch(stored, chat)
        await invite(stored, new)
        await stored.attach(BOB, new)
        raise OSError("The disk stopped answering")

    await leave_while_the_branch_is_made(stored, monkeypatch, tried_then_broke)
    with pytest.raises(OSError):
        await branch(stored, BOB, chat)
    assert await bound_threads(stored) == before
    assert set(((await stored.root()) / "conversations").iterdir()) == folders


@pytest.mark.asyncio
async def test_another_write_to_a_conversation_closes_it_to_nobody(stored):
    """Saving a goal or compacting holds the same kind of reservation as a branch does on the one it makes."""
    chat = await conversation_with_files(stored, BOB)
    async with stored.app.state.run_manager.reserve_thread_operation(chat, kind=ThreadOperationKind.checkpoint_write, user_id=BOB.subject_id):
        assert (await invite(stored, chat)).status_code == 201
        assert (await stored.attach(BOB, chat)).status_code == 201


@pytest.mark.asyncio
async def test_a_reservation_that_has_ended_closes_a_conversation_to_nobody(stored):
    chat = await conversation_with_files(stored, BOB)
    async with stored.sf() as session, session.begin():
        session.add(RunRow(run_id=operation(), thread_id=chat, user_id="bob", operation_kind="branch", status="error"))
        session.add(RunRow(run_id=operation(), thread_id=chat, user_id="bob", operation_kind="checkpoint_write", status="success", metadata_json={BRANCH_BEING_MADE: True}))
    assert (await invite(stored, chat)).status_code == 201
    assert (await stored.attach(BOB, chat)).status_code == 201


class CancelAt:
    """Await ``work``, cancelling its task at the given suspension, and at each later one when ``again``."""

    def __init__(self, work, step, again):
        self.work, self.step, self.again, self.cancelled = work, step, again, False

    def __await__(self):
        steps = self.work.__await__()
        send, value = steps.send, None
        for suspension in count(1):
            try:
                waiting = send(value)
            except StopIteration as stop:
                return stop.value
            if suspension == self.step or (self.again and suspension > self.step):
                self.cancelled = True
                asyncio.current_task().cancel()
            try:
                send, value = steps.send, (yield waiting)
            except BaseException as error:
                send, value = steps.throw, error


async def held(surface, source, made):
    async with surface.sf() as session:
        return await areas.branching(session, source), await areas.being_made(session, made)


async def make_a_branch(surface, source, made):
    """The two reservations a branch holds, with work between that a cancellation does not stop."""
    manager = surface.app.state.run_manager

    async def copy():
        await asyncio.sleep(0)
        assert await held(surface, source, made) == (True, True)

    async with manager.reserve_thread_operation(source, kind=ThreadOperationKind.branch, user_id="bob"):
        async with manager.reserve_thread_operation(made, kind=ThreadOperationKind.checkpoint_write, user_id="bob", metadata={BRANCH_BEING_MADE: True}):
            await await_drained(copy())


@pytest.mark.asyncio
@pytest.mark.parametrize("again", [False, True], ids=["cancelled once", "cancelled at every later step"])
async def test_a_cancelled_branch_holds_nothing_wherever_it_was_cancelled(stored, again):
    async with asyncio.timeout(120):
        for step in count(1):
            source, made = f"source-{step}", f"made-{step}"
            attempt = CancelAt(make_a_branch(stored, source, made), step, again)

            async def cancelled_attempt():
                await attempt

            task = asyncio.ensure_future(cancelled_attempt())
            await asyncio.wait({task})
            if not attempt.cancelled:
                task.result()
                break
            assert task.cancelled(), (step, task.exception())
            assert await held(stored, source, made) == (False, False), step
            assert not stored.app.state.run_manager._runs, step
            # A second attempt works at once.
            await make_a_branch(stored, source, made)


@pytest.mark.asyncio
async def test_a_reservation_whose_admission_fails_after_it_was_written_is_released(stored, monkeypatch):
    store = stored.app.state.run_store
    write = store.create_thread_operation_atomic

    async def written_then_lost(*args, **kwargs):
        await write(*args, **kwargs)
        raise OSError("The answer was lost")

    with monkeypatch.context() as patch:
        patch.setattr(store, "create_thread_operation_atomic", written_then_lost)
        with pytest.raises(OSError):
            await make_a_branch(stored, "source", "made")
    assert await held(stored, "source", "made") == (False, False)
    await make_a_branch(stored, "source", "made")


async def until(condition):
    async with asyncio.timeout(20):
        while not condition():
            await asyncio.sleep(0.01)


def stuck(patch, store, name):
    """Make the store's next ``name`` wait until ``go`` is set; ``reached`` says it is waiting."""
    real, reached, go = getattr(store, name), asyncio.Event(), asyncio.Event()

    async def wait_once(*args, **kwargs):
        patch.setattr(store, name, real)
        reached.set()
        await go.wait()
        return await real(*args, **kwargs)

    patch.setattr(store, name, wait_once)
    return reached, go


def reserve(stored, thread="source", body=None):
    async def use():
        async with stored.app.state.run_manager.reserve_thread_operation(thread, kind=ThreadOperationKind.branch, user_id="bob"):
            if body is not None:
                await body()

    return asyncio.ensure_future(use())


async def ends(task):
    done, _ = await asyncio.wait({task}, timeout=20)
    assert done, "still waiting for the release"


async def released_at_last(stored, go):
    """The release that was left running ends once the database answers, and nothing stays held."""
    manager = stored.app.state.run_manager
    go.set()
    await until(lambda: not manager._releases)
    await ends(reserve(stored))
    assert await held(stored, "source", "made") == (False, False)
    assert not manager._runs and not manager._pending_operation_releases


@pytest.mark.asyncio
async def test_a_request_cancelled_before_the_release_does_not_wait_for_a_stuck_database(stored, monkeypatch):
    """The only case that waits out the real limit, so one that grows fails here."""
    reached, go = stuck(monkeypatch, stored.app.state.run_store, "delete_thread_operation")
    inside = asyncio.Event()

    async def body():
        inside.set()
        await asyncio.Event().wait()

    task = reserve(stored, body=body)
    await inside.wait()
    task.cancel()
    await ends(task)
    assert task.cancelled() and reached.is_set()
    await released_at_last(stored, go)


@pytest.fixture
def short_limit(monkeypatch):
    monkeypatch.setattr("deerflow.runtime.runs.manager._CANCELLED_RELEASE_SECONDS", 0.05)


@pytest.mark.asyncio
async def test_a_request_cancelled_during_the_release_does_not_wait_for_a_stuck_database(stored, monkeypatch, short_limit):
    reached, go = stuck(monkeypatch, stored.app.state.run_store, "delete_thread_operation")
    task = reserve(stored)
    await reached.wait()
    task.cancel()
    await ends(task)
    assert task.cancelled()
    # A second attempt does not wait for the release that was left.
    await ends(reserve(stored))
    await released_at_last(stored, go)


@pytest.mark.asyncio
async def test_a_time_limit_in_the_body_does_not_wait_for_a_stuck_database(stored, monkeypatch, short_limit):
    _, go = stuck(monkeypatch, stored.app.state.run_store, "delete_thread_operation")

    async def body():
        raise TimeoutError

    task = reserve(stored, body=body)
    await ends(task)
    assert isinstance(task.exception(), TimeoutError)
    await released_at_last(stored, go)


@pytest.mark.asyncio
async def test_a_cancellation_the_body_turned_into_another_error_does_not_wait_for_a_stuck_database(stored, monkeypatch, short_limit):
    _, go = stuck(monkeypatch, stored.app.state.run_store, "delete_thread_operation")
    inside = asyncio.Event()

    async def body():
        inside.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            raise OSError("Cleaning up failed") from None

    task = reserve(stored, body=body)
    await inside.wait()
    task.cancel()
    await ends(task)
    assert isinstance(task.exception(), OSError)
    await released_at_last(stored, go)


@pytest.mark.asyncio
async def test_a_cancelled_admission_does_not_wait_for_the_one_queued_behind_it(stored, monkeypatch, short_limit):
    store = stored.app.state.run_store
    write, written, lost = store.create_thread_operation_atomic, asyncio.Event(), asyncio.Event()

    async def written_and_not_answered(*args, **kwargs):
        monkeypatch.setattr(store, "create_thread_operation_atomic", write)
        row = await write(*args, **kwargs)
        written.set()
        await lost.wait()
        return row

    monkeypatch.setattr(store, "create_thread_operation_atomic", written_and_not_answered)
    first = reserve(stored)
    await written.wait()
    # The one behind it releases the first one's row, and the database does not answer that.
    reached, go = stuck(monkeypatch, store, "delete_thread_operation")
    second = reserve(stored)
    first.cancel()
    await ends(first)
    assert first.cancelled() and reached.is_set() and not second.done()
    go.set()
    await ends(second)
    second.result()


@pytest.mark.asyncio
async def test_an_admission_queued_behind_a_cancelled_one_is_not_refused(stored, monkeypatch):
    store = stored.app.state.run_store
    written, go = asyncio.Event(), asyncio.Event()
    write = store.create_thread_operation_atomic

    async def written_and_not_answered(*args, **kwargs):
        monkeypatch.setattr(store, "create_thread_operation_atomic", write)
        row = await write(*args, **kwargs)
        written.set()
        await go.wait()
        return row

    monkeypatch.setattr(store, "create_thread_operation_atomic", written_and_not_answered)
    first = reserve(stored)
    await written.wait()
    second = reserve(stored)
    await until(lambda: stored.app.state.run_manager._admission_locks._entries_by_loop[asyncio.get_running_loop()]["source"].participants == 2)
    first.cancel()
    await ends(first)
    await ends(second)
    second.result()


@pytest.mark.asyncio
@pytest.mark.parametrize("answers", [True, False], ids=["the database answers", "it does not"])
async def test_shutdown_waits_its_time_for_a_release_that_was_left_running(stored, monkeypatch, short_limit, answers):
    manager = stored.app.state.run_manager
    reached, go = stuck(monkeypatch, stored.app.state.run_store, "delete_thread_operation")
    task = reserve(stored)
    await reached.wait()
    task.cancel()
    await ends(task)
    left = set(manager._releases)
    assert left
    if answers:
        asyncio.get_running_loop().call_later(0.05, go.set)
    async with asyncio.timeout(20):
        await manager.shutdown(timeout=10 if answers else 0.05)
    assert all(release.done() for release in left) is answers
    assert not any(release.cancelling() for release in left)
    go.set()
    await until(lambda: all(release.done() for release in left))


@pytest.mark.asyncio
async def test_a_late_release_forgets_nothing_that_failed_after_it(stored, monkeypatch, short_limit):
    manager, store = stored.app.state.run_manager, stored.app.state.run_store
    reached, go = stuck(monkeypatch, store, "delete_thread_operation")
    first = reserve(stored)
    await reached.wait()
    first.cancel()
    await ends(first)
    remove = store.delete_thread_operation

    async def refused(*args, **kwargs):
        raise OSError("The database is away")

    async def lose_the_database():
        monkeypatch.setattr(store, "delete_thread_operation", refused)

    await ends(reserve(stored, body=lose_the_database))
    owed = dict(manager._pending_operation_releases["source"])
    go.set()
    await until(lambda: not manager._releases)
    assert manager._pending_operation_releases == {"source": owed}
    monkeypatch.setattr(store, "delete_thread_operation", remove)
    await released_at_last(stored, go)


SHUTDOWN_WITH_A_LOCKED_FILE = """
import asyncio, logging, sqlite3, sys
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from deerflow.persistence.run.model import CompletedRunSnapshotRow, RunChangeClockRow, RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.runtime import RunManager, ThreadOperationKind
from deerflow.runtime.runs import manager as manager_module

logging.basicConfig(level=logging.ERROR)
manager_module._CANCELLED_RELEASE_SECONDS = 0.1


async def main():
    engine = create_async_engine(f"sqlite+aiosqlite:///{sys.argv[1]}", connect_args={"timeout": 2})
    tables = [RunRow.metadata.tables["users"], RunRow.__table__, RunChangeClockRow.__table__, CompletedRunSnapshotRow.__table__]
    async with engine.begin() as connection:
        await connection.run_sync(lambda c: RunRow.metadata.create_all(c, tables=tables))
    manager = RunManager(store=RunRepository(async_sessionmaker(engine, expire_on_commit=False)))
    inside = asyncio.Event()

    async def use():
        async with manager.reserve_thread_operation("thread", kind=ThreadOperationKind.branch, user_id="bob"):
            inside.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(use())
    await inside.wait()
    # Another writer holds the file from here until the process is gone.
    writer = sqlite3.connect(sys.argv[1], isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    task.cancel()
    await asyncio.wait({task})
    await manager.shutdown(timeout=0.1)
    await engine.dispose()
    assert manager._releases, "the release was over before the loop closed"


asyncio.run(main())
print("the loop ended")
"""


def test_the_process_ends_when_another_writer_holds_a_sqlite_file_through_shutdown(tmp_path):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    done = subprocess.run([sys.executable, "-c", SHUTDOWN_WITH_A_LOCKED_FILE, str(tmp_path / "runs.sqlite")], env=env, capture_output=True, text=True, timeout=90)
    assert (done.returncode, done.stdout) == (0, "the loop ended\n"), done.stderr
    assert "Task was destroyed" not in done.stderr and "never retrieved" not in done.stderr and "Traceback" not in done.stderr, done.stderr
