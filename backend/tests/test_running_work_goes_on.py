"""Work that has begun goes on when whoever started it no longer reads the task.

Reading decides who starts work and who sees what comes of it. The run itself
needs only that its person can still use the synth. The hand-over of a synth
with a scheduled task at work is in ``test_timed_piece_ends``.
"""

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import delete, update
from test_agent_instances import instances as instances
from test_agent_instances import set_access
from test_agent_work_records import work as work
from test_work_execution import activation, run_record
from test_work_execution import execution as execution

from deerflow.agent_instances.contract import AgentDenied, WorkRefused
from deerflow.agent_instances.work_contract import DelegateWork, WorkSource
from deerflow.agent_instances.work_execution_contract import ReportWork
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow

CLOSED = "the giver closes it"
BACK = "the giver's account is on again"


class Begun:
    """Bob's task, started by the synth's owner Alice, who has not finished it."""

    def __init__(self, execution, row) -> None:
        self.service, first, _row, self.sf = execution
        self.instance, self.authority, self.row = first.instance, first.authority, row

    async def close(self, work_id=None):
        async with self.sf.begin() as session:
            await session.execute(update(AgentWorkRow).where(AgentWorkRow.id == (work_id or self.row["id"])).values(open_to_everyone=False))

    async def start(self):
        chat = await self.authority.assignment(actor=ALICE, instance_id=self.instance.id, work_id=self.row["id"])
        admitted = await self.authority.execution(actor=ALICE, thread_id=chat["thread_id"])
        self.scope = await self.service.reserve(execution=admitted, work_id=self.row["id"], request=activation(admitted, self.row))
        self.admitted = replace(admitted, work=self.scope)

    async def bind(self):
        self.run = run_record(self.admitted, self.scope)
        await self.scope.bind(self.admitted, self.run, self.admitted.thread_incarnation)

    async def report(self, *paths):
        current = (await self.scope.context(self.admitted))["work"]
        sources = [WorkSource(space_id=self.instance.home_id, path=path) for path in paths]
        return await self.scope.report(self.admitted, ReportWork(operation_id=operation(), expected_revision=current["revision"], action="outcome", statement="The report is written.", sources=sources))

    async def read(self, actor):
        return await self.service.work.get(actor=actor, instance_id=self.instance.id, work_id=self.row["id"])


async def given_by_bob(service, instance):
    return await service.work.delegate(actor=BOB, instance_id=instance.id, request=DelegateWork(operation_id=operation(), objective="Write the report", success_criteria="One page"))


@pytest_asyncio.fixture(params=[CLOSED, BACK])
async def lost(execution, request):
    """What makes Alice lose the task, which she can still read when she starts it."""
    service, first, _row, sf = execution
    begun = Begun(execution, await given_by_bob(service, first.instance))
    if request.param == BACK:
        async with sf.begin() as session:
            if await session.get(UserRow, "bob") is None:
                session.add(UserRow(id="bob", email="bob@example.com", system_role="user"))
            session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="bob", disabled_at=datetime.now(UTC)))
        await begun.close()

    async def lose():
        if request.param == CLOSED:
            await begun.close()
        else:
            async with sf.begin() as session:
                await session.execute(delete(DisabledIdentityRow))
        with pytest.raises(AgentDenied):
            await begun.read(ALICE)

    begun.lose = lose
    await begun.start()
    return begun


@pytest.mark.asyncio
async def test_it_goes_on_to_its_result(lost):
    await lost.bind()
    await lost.lose()

    await lost.admitted.validate()
    await lost.authority.update_run_metadata(lost.admitted, status="busy")
    named = f"assignments/{lost.row['id']}/outputs/report.md"
    told = await lost.report(named)
    # The synth knows its own file by name. "Unavailable" is for people.
    assert [source.get("path") for source in told["attempt"]["candidate"]["sources"]] == [named]
    await lost.scope.finish(lost.admitted, lost.run, settled=True)

    record = await lost.read(BOB)
    assert (record["status"], record["attempt"]["status"]) == ("submitted", "succeeded")
    assert [source.get("path") for source in record["outcome"]["sources"]] == [named]
    with pytest.raises(AgentDenied):
        await lost.read(ALICE)


@pytest.mark.asyncio
async def test_a_start_that_is_written_down_becomes_a_run(lost, monkeypatch):
    from app.gateway import agent_conversations

    async def alice(_request):
        return ALICE

    monkeypatch.setattr(agent_conversations, "_actor", alice)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(agent_conversations=lost.authority)))
    await lost.lose()

    thread_id = lost.admitted.thread_id
    prepared = await agent_conversations.execution_for_run(request, thread_id, work=lost.scope)
    assert prepared.work is lost.scope
    lost.admitted = prepared
    await lost.bind()
    # Without the start the same person is refused, and starts nothing new either.
    with pytest.raises(AgentDenied):
        await lost.authority.execution(actor=ALICE, thread_id=thread_id)
    with pytest.raises(AgentDenied):
        await lost.service.reserve(execution=replace(prepared, work=None), work_id=lost.row["id"], request=activation(prepared, lost.row))


@pytest.mark.asyncio
async def test_it_names_no_file_of_another_task_that_its_person_does_not_read(lost):
    other = await given_by_bob(lost.service, lost.instance)
    await lost.close(other["id"])
    await lost.bind()
    await lost.lose()
    with pytest.raises(WorkRefused) as refused:
        await lost.report(f"assignments/{other['id']}/outputs/report.md")
    assert refused.value.reason == "source-not-shared"


@pytest.mark.asyncio
async def test_it_ends_when_its_person_can_no_longer_use_the_synth(lost):
    await set_access(lost.sf, lost.instance.id, ALICE, None)
    with pytest.raises(AgentDenied):
        await lost.admitted.validate()
    with pytest.raises(AgentDenied):
        await lost.authority.execution(actor=ALICE, thread_id=lost.admitted.thread_id, work=lost.scope)
