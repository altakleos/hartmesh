"""A synth's batch reports reach a person without their thinking, whenever they were stored."""

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
import pytest_asyncio
import test_task_tool_core_logic as helpers
from _router_auth_helpers import make_authed_test_app
from langchain_core.messages import ToolMessage
from support.subagent_batches import batch_repository as batch_repository
from support.subagent_batches import create_batch

from app.gateway.routers import subagent_batches
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, AgentExecution
from deerflow.agent_instances.hidden_context import without_hidden_context
from deerflow.config.subagent_batches_config import SubagentBatchesConfig
from deerflow.config.subagent_runtime_config import SubagentRuntimeConfig
from deerflow.persistence.thread_meta import ThreadMetaRepository
from deerflow.subagents import batch_service
from deerflow.tools.builtins import batch_task_tool

# The thinking is longer than a preview, so a preview cut from the stored text would hold only it.
RAW = "<think>" + "quince " * 400 + "</think>\n\nThe report."
UNTAGGED = "quince weighed\n</think>\n\nThe report."
ITEMS = "/api/threads/thread-1/subagent-batches/batch-1/items"


@pytest_asyncio.fixture
async def stored(batch_repository):
    """Four items as an earlier build stored them: the whole report, and its start as the preview."""
    repo = batch_repository
    await create_batch(repo, count=4, max_live=4, max_running=4)
    now = datetime.now(UTC)
    claimed = await repo.claim_items(now=now, lease_owner="worker-1", lease_seconds=60, limit=3)
    for item, report in zip(claimed, (RAW, UNTAGGED, "<think>quince</think>"), strict=True):
        assert await repo.finalize_item(
            item["id"], lease_owner="worker-1", succeeded=True, result=report, result_preview=report[:2000], result_truncated=False, error=None, stop_reason=None, token_usage=None, model_name="model-a", completed_at=now
        )
    return repo


async def client_of(repo, *, synth):
    user = SimpleNamespace(id="user-1", system_role="user")
    app = make_authed_test_app(user_factory=lambda: user, bind_current_user=True, signed_in=True)
    app.include_router(subagent_batches.router)

    @app.middleware("http")
    async def conversation(request, call_next):
        if synth:  # What the read rule of a synth's conversation leaves on the request.
            request.state.agent_conversation_thread_id = "thread-1"
        return await call_next(request)

    app.state.subagent_batch_repo = repo
    app.state.subagent_batch_service = batch_service.SubagentBatchService(repository=repo, config=SubagentBatchesConfig(), runtime_config=SubagentRuntimeConfig(), app_config=SimpleNamespace())
    app.state.thread_store = ThreadMetaRepository(repo._sf)
    await app.state.thread_store.create("thread-1", user_id="user-1")
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def read_all(client):
    response = await client.get(ITEMS)
    assert response.status_code == 200, response.text
    listed = response.json()
    detail = [(await client.get(f"{ITEMS}/{position}")).json() for position in range(4)]
    export = [json.loads(line) for line in (await client.get("/api/threads/thread-1/subagent-batches/batch-1/results.jsonl")).text.splitlines()]
    return listed, detail, export


@pytest.mark.asyncio
async def test_a_synth_conversation_is_given_reports_without_thinking(stored):
    async with await client_of(stored, synth=True) as client:
        listed, detail, export = await read_all(client)
    assert [item["result_preview"] for item in listed] == ["The report.", "The report.", None, None]
    assert [item["report"] for item in detail] == ["The report.", "The report.", None, None]
    assert [item["result"] for item in export] == ["The report.", "The report.", None, None]
    assert [item["result_preview"] for item in export] == ["The report.", "The report.", None, None]
    assert "quince" not in json.dumps([listed, detail, export])
    # The list stays the light one.
    assert all("result" not in item and "result_artifact" not in item for item in listed)


@pytest.mark.asyncio
async def test_a_persons_own_chat_is_given_reports_as_stored(stored):
    async with await client_of(stored, synth=False) as client:
        listed, detail, export = await read_all(client)
    assert listed[0]["result_preview"] == RAW[:2000]
    assert detail[0]["report"] == export[0]["result"] == RAW
    assert detail[1]["report"] == UNTAGGED


class Submitter:
    async def read_batch_item(self, **kwargs):
        return {"id": "item", "item_key": "one", "position": 0, "status": "succeeded", "result": RAW, "result_truncated": False, "error": None}


async def read_with_the_tool(monkeypatch, context):
    monkeypatch.setattr(batch_task_tool, "_batch_submitter", lambda: Submitter())
    runtime = SimpleNamespace(context={"thread_id": "thread-1", "user_id": "user-1", **context}, config={}, tool_call_id="call-9", state={})
    return await batch_task_tool.read_batch_result.coroutine(runtime, batch_id="batch-1")


@pytest.mark.asyncio
async def test_a_synth_reads_a_report_without_its_thinking_and_people_may_read_that(monkeypatch):
    execution = object.__new__(AgentExecution)
    message = await read_with_the_tool(monkeypatch, {AGENT_EXECUTION_CONTEXT_KEY: execution})
    assert isinstance(message, ToolMessage) and message.tool_call_id == "call-9" and message.name == "read_batch_result"
    assert "The report." in message.content and "quince" not in message.content
    assert without_hidden_context(message.model_dump())["content"] == message.content


@pytest.mark.asyncio
async def test_a_persons_own_chat_reads_the_report_as_stored(monkeypatch):
    content = await read_with_the_tool(monkeypatch, {})
    assert isinstance(content, str) and "quince" in content


def test_what_a_synth_read_before_is_not_given_to_people():
    old = ToolMessage(content=json.dumps({"status": "ok", "content": '{"result":"quince'}), tool_call_id="call-1", name="read_batch_result", id="t1")
    other = ToolMessage(content="kept", tool_call_id="call-2", name="bash", id="t2")
    shown = without_hidden_context([old.model_dump(), other.model_dump()])
    assert [message["content"] for message in shown] == ["", "kept"]
    assert without_hidden_context(old)["content"] == ""  # A message object, as a checkpoint's metadata holds it.


@pytest.mark.parametrize("synth", [True, False])
@pytest.mark.parametrize("status", ["COMPLETED", "FAILED"])
def test_a_subagent_report_is_kept_as_people_may_read_it(monkeypatch, synth, status):
    """What a synth's subagent answered is cleaned before it is kept, so also the file of a long one."""
    report = "<think>quince</think>\n\n" + "The report. " * 2000
    runtime = helpers._make_runtime()
    if synth:
        runtime.context[AGENT_EXECUTION_CONTEXT_KEY] = MagicMock(spec=AgentExecution)

    class Executor:
        def __init__(self, **kwargs):
            pass

        def execute_async(self, prompt, task_id=None):
            return "execution-1"

    ended = helpers._make_result(getattr(helpers.FakeSubagentStatus, status), result=report, error="stopped")
    module = helpers.task_tool_module
    monkeypatch.setattr(module, "SubagentStatus", helpers.FakeSubagentStatus)
    monkeypatch.setattr(module, "SubagentExecutor", Executor)
    monkeypatch.setattr(module, "get_subagent_config", lambda _name, **_kwargs: helpers._make_subagent_config())
    monkeypatch.setattr(module, "get_background_task_result", lambda _: ended)
    monkeypatch.setattr(module, "cleanup_background_task", lambda _: None)
    monkeypatch.setattr(module, "get_stream_writer", lambda: lambda _: None)
    monkeypatch.setattr(module, "resolve_subagent_skills", lambda config, *args, **kwargs: config.skills)
    monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **kwargs: [])
    kept = []
    build = module._task_result_command
    monkeypatch.setattr(module, "_task_result_command", lambda **kwargs: (kept.append(kwargs.get("result")), build(**kwargs))[1])

    helpers._run_task_tool(runtime=runtime, description="d", prompt="p", subagent_type="general-purpose", tool_call_id="call-1")

    if status == "COMPLETED":
        assert kept == [report if not synth else ("The report. " * 2000).strip()]
    else:  # A failed one's partial report is kept only after its stream broke.
        assert kept == [None]


@pytest.mark.asyncio
async def test_a_batch_item_is_stored_without_thinking_also_when_its_run_stops(monkeypatch):
    execution = MagicMock(spec=AgentExecution)
    snapshots = []
    environment = SimpleNamespace(execution=execution, provider=object(), run_record=None, bound_batch_items=SimpleNamespace(observe_background_result=lambda _id, _result, *, snapshot, **_: snapshots.append(snapshot)))
    module = helpers.task_tool_module
    monkeypatch.setattr("deerflow.agent_instances.runtime.current_environment", lambda: environment)
    monkeypatch.setattr("langgraph.config.get_config", lambda: {})
    monkeypatch.setattr("dataclasses.replace", lambda value, **changes: value)
    monkeypatch.setattr(module, "SubagentStatus", helpers.FakeSubagentStatus)

    async def delegate(*args, result_builder, observe_background_result, **kwargs):
        observe_background_result(SimpleNamespace(status=helpers.FakeSubagentStatus.COMPLETED, result=RAW, token_usage_records=[], ai_messages=[]), "model-a")
        return result_builder(status="completed", result=RAW)

    monkeypatch.setattr(module, "_execute_delegation", delegate)
    runtime = helpers._make_runtime(app_config=SimpleNamespace(subagent_batches=SubagentBatchesConfig()))
    runtime.context[AGENT_EXECUTION_CONTEXT_KEY] = execution
    runtime.stream_writer = runtime.store = None
    item = {"id": "one", "item_key": "one", "prompt": "p", "batch": {"subagent_type": "general-purpose"}}

    built = await module.execute_bound_item(runtime.state, runtime, item)

    for stored in (built, snapshots[0]()):
        assert (stored["result"], stored["result_preview"], stored["result_truncated"]) == ("The report.", "The report.", False)
