"""While a branch of a conversation with a synth is being made, nobody joins it or changes its files.

The branch's row is listed to its maker before its folder is copied. A file put
there meanwhile made the copy fail, and the branch was removed again; an invitation
alone went through. Only both together left the unfinished conversation behind, as
it could not be removed with somebody else in it. The run store is the SQL one: what
refuses is the reservation the making holds in it.
"""

import pytest
import pytest_asyncio
from _storage_spaces_test_support import BOB, operation
from _synth_files_test_support import CAROL
from sqlalchemy import select
from test_agent_instances import instances as instances
from test_synth_branch import bound_threads, branch, conversation_with_files, leave_while_the_branch_is_made
from test_synth_branch import surface as surface

from deerflow.agent_instances.areas import BRANCH_BEING_MADE
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow
from deerflow.persistence.base import Base
from deerflow.persistence.models.run_event import RunEventRow, RunEventThreadSeqRow
from deerflow.persistence.run.model import CompletedRunSnapshotRow, RunChangeClockRow, RunProducerPolicyRow, RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.runtime import RunManager, ThreadOperationKind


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
