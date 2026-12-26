"""An assignment's run has an unattended run's step budget, and says when it used it up."""

import asyncio
import logging
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain.tools import ToolRuntime
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from sqlalchemy import select, update
from support.run_config import run_model
from test_agent_instances import instances as instances
from test_agent_instances import set_access
from test_agent_work_records import command, in_hand_of
from test_agent_work_records import work as work
from test_gateway_services import _make_start_run_persistence_context
from test_work_execution import activation
from test_work_execution import execution as execution
from test_work_internal_caller import app_for

from app.gateway import services
from app.gateway.authz import AuthContext
from app.gateway.work_execution import activate_work, activate_work_run
from app.telegram_bots.authority import internal_request
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.agent_instances.runtime import InstanceSandboxProvider
from deerflow.agent_instances.work_execution_contract import ReportWork
from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox
from deerflow.config.app_config import AppConfig, reset_app_config, set_app_config
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow
from deerflow.persistence.run.model import RunChangeClockRow, RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.spaces.files import SpaceBackingRow
from deerflow.persistence.thread_meta.sql import ThreadMetaRepository
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.user_context import reset_current_user, set_current_user

USER = SimpleNamespace(id="alice", system_role="user", role="user")


@asynccontextmanager
async def gateway(execution, **settings):
    """The real run admission over real SQL, as a signed-in person's request."""
    service, admitted, _row, sf = execution
    async with sf.kw["bind"].begin() as conn:
        for model in (RunRow, RunChangeClockRow):
            await conn.run_sync(lambda connection, table=model.__table__: table.create(connection, checkfirst=True))
    request, _, _ = _make_start_run_persistence_context()
    state = request.app.state
    state.run_manager = RunManager(store=RunRepository(sf))
    state.thread_store = ThreadMetaRepository(sf, instance_authority=admitted.authority)
    state.agent_conversations, state.agent_instances = admitted.authority, service.agents
    state.stream_bridge = SimpleNamespace(publish=AsyncMock(), publish_end=AsyncMock(), cleanup=AsyncMock())
    request.state.user = USER
    request.state.auth = AuthContext(USER, ["runs:create", "runs:read"])
    request.state.auth_source = "session"
    request.url = "http://test/api/threads/" + admitted.thread_id + "/runs"
    set_app_config(AppConfig.model_validate({"models": [run_model()], "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, **settings}))
    token = set_current_user(USER)
    try:
        yield request
    finally:
        await state.run_manager.shutdown()
        reset_current_user(token)
        reset_app_config()


async def start(execution, request, row):
    """One press of "Work on this" or "Resume", to the end of its run."""
    service, admitted, _row, _sf = execution
    current = await service.work.get(actor=ALICE, instance_id=admitted.instance.id, work_id=row["id"])
    scope = await activate_work_run(request, service, admitted, row["id"], activation(admitted, current))
    record = await request.app.state.run_manager.get(scope.run_id)
    await asyncio.wait_for(record.task, 60)
    return record


async def read(execution, row, actor=ALICE):
    service, admitted, _row, _sf = execution
    return await service.work.get(actor=actor, instance_id=admitted.instance.id, work_id=row["id"])


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["work-on-this", "resume", "save-and-resume", "telegram"])
async def test_every_start_of_an_assignment_reaches_the_runner_with_the_chat_step_budget(execution, monkeypatch, how):
    service, admitted, row, sf = execution
    runner = AsyncMock()
    monkeypatch.setattr(services, "run_agent", runner)
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *_args: lambda **_kwargs: None)
    async with gateway(execution) as request:
        if how in ("resume", "save-and-resume"):
            earlier = await service.reserve(execution=admitted, work_id=row["id"], request=activation(admitted, row))
            from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow

            async with sf() as session, session.begin():
                (await session.get(AgentWorkAttemptRow, earlier.attempt_id)).status = "failed"
        current = await read(execution, row)
        if how == "save-and-resume":
            current = await service.work.command(actor=ALICE, instance_id=admitted.instance.id, work_id=row["id"], request=command(current, "edit", objective="Compare two price lists"))
        if how == "telegram":
            app = app_for(execution, monkeypatch)
            for name, value in vars(request.app.state).items():
                setattr(app.state, name, value)
            monkeypatch.setattr(services, "resolve_trusted_internal_owner_for_attribution", AsyncMock(return_value=USER))
            await activate_work(internal_request(app, "alice"), instance_id=admitted.instance.id, work_id=row["id"], body=activation(admitted, current))
            manager = app.state.run_manager
        else:
            await activate_work_run(request, service, admitted, row["id"], activation(admitted, current))
            manager = request.app.state.run_manager
        await asyncio.gather(*(record.task for record in manager._runs.values() if record.task is not None))
        runner.assert_awaited_once()
        assert runner.await_args.kwargs["config"]["recursion_limit"] == 1000


@pytest.mark.asyncio
@pytest.mark.parametrize("configured,used", [(400, 400), (5000, 1000)])
async def test_the_operators_step_budget_is_used_and_a_high_one_lowered_with_a_warning(execution, monkeypatch, caplog, configured, used):
    _service, _admitted, row, _sf = execution
    runner = AsyncMock()
    monkeypatch.setattr(services, "run_agent", runner)
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *_args: lambda **_kwargs: None)
    async with gateway(execution, scheduler={"recursion_limit": configured}) as request:
        with caplog.at_level(logging.WARNING, logger=services.logger.name):
            await start(execution, request, row)
    assert runner.await_args.kwargs["config"]["recursion_limit"] == used
    warned = [message for message in caplog.messages if "scheduler.recursion_limit" in message]
    assert bool(warned) is (configured != used)
    assert all("assignments" in message for message in warned)


class _Turns(BaseChatModel):
    """Takes one tool call a turn, and answers on the last turn."""

    turns: list[int]
    last: int = 25
    fail: bool = False

    @property
    def _llm_type(self) -> str:
        return "scripted-assignment"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.turns.append(len(self.turns) + 1)
        turn = len(self.turns)
        if self.fail:
            raise RuntimeError("scripted failure")
        if turn >= self.last:
            return ChatResult(generations=[ChatGeneration(message=AIMessage("The comparison is written."))])
        call = {"name": "compare", "args": {"n": turn}, "id": f"call-{turn}"}
        return ChatResult(generations=[ChatGeneration(message=AIMessage("", tool_calls=[call]))])


def _step(name):
    """A middleware that only takes a graph step, as the agent's own chain does."""
    return type(name, (AgentMiddleware,), {"before_model": lambda self, state, runtime: None})()


async def script(execution, monkeypatch, *, fail=False):
    """Run the real worker over a scripted model; returns the assignment's folder."""
    service, admitted, row, sf = execution
    async with sf() as session:
        backing = (await session.execute(select(SpaceBackingRow).where(SpaceBackingRow.space_id == admitted.instance.home_id))).scalar_one()
    folder = service.work.agents.files.catalog.verify(backing.slot_id).data_path / "assignments" / row["id"]
    await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)

    @tool
    async def compare(n: int, runtime: ToolRuntime) -> str:
        """Read one price list and add it to the comparison."""
        await asyncio.to_thread((folder / f"part-{n}.md").write_text, f"list {n}\n", encoding="utf-8")
        if n == 1:
            active = runtime.context[AGENT_EXECUTION_CONTEXT_KEY]
            current = (await active.work.context(active))["work"]
            await active.work.report(active, ReportWork(operation_id=operation(), expected_revision=current["revision"], action="outcome", statement="One comparison of the lists"))
        return "added"

    async def prepare(bound, *, app_config, run_id):
        with patch("deerflow.community.aio_sandbox.aio_sandbox.AioSandboxClient"):
            sandbox = AioSandbox(id="step-limit", base_url="http://localhost:8080")
        return InstanceSandboxProvider(bound, sandbox, app_config=app_config, skill_revision="step-limit")

    def factory(**_kwargs):
        model = _Turns(turns=[], fail=fail)
        return create_agent(model=model, tools=[compare], middleware=[_step(f"step{n}") for n in range(5)], context_schema=dict)

    monkeypatch.setattr("deerflow.agent_instances.runtime.prepare_environment", prepare)
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *_args: factory)
    return folder


@pytest.mark.asyncio
async def test_an_assignment_of_25_turns_ends_with_its_result_ready_for_review(execution, monkeypatch):
    _service, _admitted, row, _sf = execution
    await script(execution, monkeypatch)
    async with gateway(execution) as request:
        record = await start(execution, request, row)
    assert (record.status, record.stop_reason) == ("success", None), record.error
    value = await read(execution, row)
    assert (value["status"], value["review_state"], value["attempt"]["status"]) == ("submitted", "pending", "succeeded")


@pytest.mark.asyncio
async def test_an_assignment_at_the_step_limit_is_open_says_so_and_resumes(execution, monkeypatch):
    _service, admitted, row, sf = execution
    await set_access(sf, admitted.instance.id, BOB, "shared")
    await in_hand_of(sf, row, ALICE)
    folder = await script(execution, monkeypatch)
    async with gateway(execution, scheduler={"recursion_limit": 40}) as request:
        record = await start(execution, request, row)
    assert (record.status, record.stop_reason) == ("error", "recursion_capped"), record.error
    for actor in (ALICE, BOB):
        value = await read(execution, row, actor)
        assert (value["status"], value["outcome"], value["attempt"]["status"]) == ("open", None, "failed")
        assert value["attempt"]["stop_reason"] == "recursion_capped"
    assert (folder / "part-1.md").read_text(encoding="utf-8") == "list 1\n"
    async with gateway(execution) as request:
        resumed = await start(execution, request, row)
    assert resumed.status == "success", resumed.error
    value = await read(execution, row)
    assert value["status"] == "submitted" and "stop_reason" not in value["attempt"]


@pytest.mark.asyncio
async def test_an_assignment_that_fails_otherwise_names_no_step_limit(execution, monkeypatch):
    _service, _admitted, row, sf = execution
    await script(execution, monkeypatch, fail=True)
    async with gateway(execution) as request:
        record = await start(execution, request, row)
    assert record.status == "error" and record.stop_reason is None
    value = await read(execution, row)
    assert value["attempt"]["status"] == "failed" and "stop_reason" not in value["attempt"]
    # Everybody who reads the assignment gets this one reason, no other, and not for work that was taken away.
    for reason, contained, told in (("recursion_capped", None, True), ("token_capped", None, False), ("recursion_capped", "lifecycle", False)):
        async with sf.begin() as session:
            await session.execute(update(RunRow).where(RunRow.run_id == value["attempt"]["run_id"]).values(stop_reason=reason))
            await session.execute(update(AgentWorkAttemptRow).where(AgentWorkAttemptRow.id == value["attempt"]["id"]).values(contained_reason=contained))
        assert ("stop_reason" in (await read(execution, row))["attempt"]) is told, (reason, contained)
