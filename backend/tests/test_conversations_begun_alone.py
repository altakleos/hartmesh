"""A conversation records, when it is made, whether it holds nobody else's words.

``true`` says that one person started it on their own. Anything that can't be
told, also a conversation from before the record, does not count as that.
"""

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from _synth_files_test_support import CAROL
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import update
from test_agent_conversations import join
from test_agent_instances import instances as instances
from test_synth_branch import branch, checkpoint
from test_synth_branch import surface as surface

from deerflow.persistence.agent_instances.model import AgentConversationRow
from deerflow.persistence.base import Base
from deerflow.persistence.models.run_event import RunEventRow, RunEventThreadSeqRow
from deerflow.persistence.run.model import CompletedRunSnapshotRow, RunChangeClockRow, RunProducerPolicyRow, RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.runtime import RunManager


async def begun_alone(surface, thread):
    async with surface.sf() as session:
        return (await session.get(AgentConversationRow, thread)).begun_alone


async def started(surface, person):
    """A conversation started on the web, with one question and its answer."""
    made = await surface.post(person, "/conversations", creation_id=operation())
    assert made.status_code == 201, made.text
    return await answered(surface, made.json()["thread_id"])


async def answered(surface, chat):
    human, reply = HumanMessage(id="human", content="hi"), AIMessage(id="answer", content="hello")
    first = await checkpoint(surface, chat, {"messages": [human]}, step=1)
    await checkpoint(surface, chat, {"messages": [human, reply]}, step=2, parent=first)
    return chat


async def ran(surface, chat, user_id):
    async with surface.sf() as session, session.begin():
        session.add(RunRow(run_id=operation(), thread_id=chat, user_id=user_id, status="success"))


async def record(surface, chat, value):
    async with surface.sf() as session, session.begin():
        await session.execute(update(AgentConversationRow).where(AgentConversationRow.thread_id == chat).values(begun_alone=value))


async def branched(surface, person, chat):
    made = await branch(surface, person, chat)
    assert made.status_code == 200, made.text
    return await begun_alone(surface, made.json()["thread_id"])


@pytest.mark.asyncio
async def test_a_conversation_started_on_the_web_is_begun_alone_and_stays_so(surface):
    creation = operation()
    first = await surface.post(BOB, "/conversations", creation_id=creation)
    assert first.status_code == 201, first.text
    chat = first.json()["thread_id"]
    assert await begun_alone(surface, chat) is True
    await join(surface.sf, {"thread_id": chat}, CAROL)
    assert (await surface.post(BOB, "/conversations", creation_id=creation)).json()["thread_id"] == chat
    # It says how the conversation began; who is in it now is asked where it is used.
    assert await begun_alone(surface, chat) is True


@pytest.mark.asyncio
async def test_a_conversation_nobody_vouches_for_is_not_begun_alone(surface):
    assert await begun_alone(surface, await surface.chat(BOB)) is False
    work = await surface.assignment()
    task = await surface.authority.assignment(actor=ALICE, instance_id=surface.agent.id, work_id=work)
    assert await begun_alone(surface, task["thread_id"]) is False


@pytest.mark.asyncio
async def test_a_branch_of_ones_own_conversation_is_begun_alone(surface):
    chat = await started(surface, BOB)
    await ran(surface, chat, BOB.subject_id)
    # Who is in another conversation, and whose runs it has, says nothing about this one.
    other = await started(surface, CAROL)
    await ran(surface, other, CAROL.subject_id)
    assert await branched(surface, BOB, chat) is True


@pytest.mark.asyncio
async def test_with_runs_kept_in_the_database_the_branch_of_ones_own_conversation_is_still_begun_alone(surface):
    """Making a branch holds a reservation on its source, a row among the source's runs that must count as the brancher's."""
    rows = (RunChangeClockRow, RunEventRow, RunEventThreadSeqRow, CompletedRunSnapshotRow, RunProducerPolicyRow)
    async with surface.sf.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=[row.__table__ for row in rows])
    surface.app.state.run_store = RunRepository(surface.sf)
    surface.app.state.run_manager = RunManager(store=surface.app.state.run_store)
    chat = await started(surface, BOB)
    assert await branched(surface, BOB, chat) is True


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["someone joined", "someone left", "another person's run", "a run without a name", "from before the record", "not begun alone"])
async def test_a_branch_of_anything_else_is_not(surface, source):
    chat = await started(surface, BOB)
    if source.startswith("someone"):
        await join(surface.sf, {"thread_id": chat}, CAROL, left=source.endswith("left"))
    elif source == "another person's run":
        await ran(surface, chat, CAROL.subject_id)
    elif source == "a run without a name":
        await ran(surface, chat, None)
    else:
        await record(surface, chat, None if source == "from before the record" else False)
    assert await branched(surface, BOB, chat) is False
