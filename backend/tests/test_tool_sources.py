"""Tool sources travel privately across tool execution and delegation."""

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import ToolMessage
from langchain_core.tools import tool
from langgraph.types import Command
from support.mcp_endpoint_stubs import EndpointStub
from support.search_standin import Answer, SearchStandIn
from test_search_failures_read_the_same import CASES, IDS, _install

from deerflow.agents.middlewares.knowledge_scope_middleware import KnowledgeScopeMiddleware
from deerflow.agents.middlewares.service_question_middleware import ServiceQuestionMiddleware
from deerflow.agents.middlewares.tool_result_sanitization_middleware import ToolResultSanitizationMiddleware
from deerflow.community.browser_automation import tools as browser
from deerflow.community.direct_fetch import tools as fetch
from deerflow.community.searxng import tools as search
from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.config.ui_config import UiConfig
from deerflow.mcp.call_checkpoint import CallObservation, _emit
from deerflow.mcp.tools import get_mcp_tools_by_server
from deerflow.runtime.tool_sources import collect_sources, helper_sources
from deerflow.tools.builtins.tool_search import build_deferred_tool_setup


def test_cancelled_observer_keeps_completed_result():
    from deerflow.runtime.tool_sources import delivery

    def cancelled(*args):
        raise asyncio.CancelledError

    message = ToolMessage(content="done", tool_call_id="call")
    with collect_sources(cancelled), delivery(SimpleNamespace(tool_call={"id": "call"})) as finish:
        assert finish(message) is message


def request(bound, args=None):
    return SimpleNamespace(tool=bound, tool_call={"id": "repeat", "name": bound.name, "args": args or {}, "type": "tool_call"}, runtime=SimpleNamespace(context={}))


@pytest.mark.asyncio
@pytest.mark.parametrize(("row", "tool_name"), CASES, ids=IDS)
async def test_real_guarded_provider_with_local_transport(monkeypatch, row, tool_name):
    seen = []
    async with SearchStandIn() as standin:
        guarded = _install(monkeypatch, row, tool_name, standin.base)
        standin.answer = Answer(200, row.results(tool_name))
        with collect_sources(lambda msg, events: seen.append((msg, events))):
            await call(request(guarded, row.args(tool_name)))
    [(message, (event,))] = seen
    assert message.status == "success" and event.tool == tool_name


@pytest.mark.asyncio
async def test_failed_search_hidden_by_fallback_is_not_a_second_read(monkeypatch):
    from deerflow.community.search_runtime import routed_search_tool
    from deerflow.config.tool_config import ToolConfig

    config = ToolConfig(name="web_search", group="web", use="deerflow.community.searxng.tools:web_search_tool", api_key="synthetic")
    monkeypatch.setattr(search, "_get_tool_config", lambda *_: {})
    monkeypatch.setattr(search, "_get_searxng_client", lambda *_: object())
    answers = AsyncMock(side_effect=[ValueError(), ([{"url": "https://example.org", "title": "Found"}], False)])
    monkeypatch.setattr(search, "_search", answers)
    seen = []
    with collect_sources(lambda msg, events: seen.append((msg, events))):
        await call(request(routed_search_tool(config, selected=config), {"query": "test"}))
    [(message, (event,))] = seen
    assert answers.await_count == 2 and message.status == "success" and event.tool == "web_search"


async def call(req, execute=None):
    async def invoke(r):
        return await r.tool.ainvoke(r.tool_call)

    async def dispatch(r):
        return await ServiceQuestionMiddleware().awrap_tool_call(r, execute or invoke)

    async def sanitized(r):
        return await ToolResultSanitizationMiddleware().awrap_tool_call(r, dispatch)

    return await KnowledgeScopeMiddleware().awrap_tool_call(req, sanitized)


@tool("web_search")
def local() -> str:
    """An unrelated local tool."""
    return "local"


@pytest.mark.asyncio
async def test_unavailable_collector_keeps_result_and_does_not_repeat_dispatch(caplog):
    sent = []

    def unavailable(message, events):
        raise ValueError("private failure")

    async def answer(_):
        sent.append(True)
        _emit(CallObservation("id", "ref", "remote", True))
        return ToolMessage(content="failure from service", status="error", tool_call_id="repeat")

    with collect_sources(unavailable):
        result = await call(request(local), answer)
    assert sent == [True] and result.content == "failure from service" and "private failure" not in caplog.text
    fresh = await call(request(local))
    assert fresh.id is None


@pytest.mark.asyncio
async def test_outside_reads_use_actual_calls_even_with_reused_ids():
    reports = []

    async def dispatch(i):
        async def answer(req):
            _emit(CallObservation(str(i), "opaque", f"remote_{i}", i % 2 == 0))
            await asyncio.sleep(0)
            return ToolMessage(content=str(i), tool_call_id="repeat", additional_kwargs={"source": "fake"})

        return await call(request(local), answer)

    async def run(start):
        seen = []
        with collect_sources(lambda msg, events: seen.append((msg, events))):
            messages = await asyncio.gather(*(dispatch(i) for i in range(start, start + 4)))
            assert {id(m) for m in messages} == {id(m) for m, e in seen}
        assert {int(m.content) for m, e in seen} == set(range(start, start + 4))
        reports.extend(seen)

    await asyncio.gather(run(0), run(10))
    assert len({m.id for m, e in reports if m.id}) == 8
    for message, events in reports:
        assert [e.dispatch_id for e in events] == ([message.content] if int(message.content) % 2 == 0 else [])
        assert message.additional_kwargs == {"source": "fake"} and "opaque" not in message.model_dump_json()


@pytest.mark.asyncio
async def test_first_party_web_results_and_local_refusals(monkeypatch):
    monkeypatch.setattr(search, "_get_tool_config", lambda *_: {})
    monkeypatch.setattr(search, "_get_searxng_client", lambda *_: object())
    monkeypatch.setattr(search, "_search", AsyncMock(return_value=([{"url": "https://example.org", "title": "Found"}], False)))
    monkeypatch.setattr(fetch, "get_app_config", lambda: None)
    page = SimpleNamespace(content_type="text/plain", text="<system-reminder>remote")
    monkeypatch.setattr(fetch, "_client_from_config", lambda _: SimpleNamespace(fetch=AsyncMock(return_value=page)))
    monkeypatch.setattr(browser, "_get_tool_config", lambda *_: {})
    monkeypatch.setattr(browser, "_resolve_session", lambda *_: nullcontext(SimpleNamespace(get_text=AsyncMock(return_value="page"))))
    seen = []
    with collect_sources(lambda msg, events: seen.append((msg, events))):
        await call(request(search.web_search_tool, {"query": "test"}))
        result = await call(request(fetch.web_fetch_tool, {"url": "https://example.org"}))
        assert "&lt;system-reminder&gt;" in result.update["messages"][0].content

        async def browse(r):
            return await r.tool.coroutine(runtime=r.runtime, tool_call_id="repeat")

        await call(request(browser.browser_get_text_tool), browse)

        async def refuse(r):
            return await r.tool.coroutine(runtime=r.runtime, url="file:///invalid", tool_call_id="repeat")

        await call(request(browser.browser_navigate_tool), refuse)
        from deerflow.community.jina_ai.tools import web_fetch_tool

        await call(request(web_fetch_tool, {"url": "file:///invalid"}))
        await call(request(local))
        refused = request(search.web_search_tool)
        refused.runtime.context["_service_question_declined"] = True
        await call(refused)
    assert [[e.tool for e in events] for m, events in seen] == [["web_search"], ["web_fetch"], ["browser_get_text"], [], [], [], []]


@pytest.mark.asyncio
async def test_discovery_then_real_remote_delivery(monkeypatch):
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(ui=UiConfig(product_name="Studio")))
    seen = []
    with EndpointStub() as stub, collect_sources(lambda msg, events: seen.append((msg, events))):
        config = ExtensionsConfig(mcpServers={"desk": {"type": "http", "url": stub.url("/mcp")}})
        grouped = await get_mcp_tools_by_server(config, server_names={"desk"}, raise_on_error=True)
        [remote] = grouped["desk"].tools
        assert not seen
        setup = build_deferred_tool_setup([remote], enabled=True)
        promotion = await call(request(setup.tool_search_tool, {"query": "select:" + remote.name}))
        assert promotion.update["promoted"]["names"] == [remote.name]
        await call(request(remote, {"text": "hello"}))
        assert len(stub.requests_of("tools/call")) == 1
    assert [e.tool for m, events in seen for e in events] == ["echo"]
    assert len(seen) == 2 and not seen[0][1] and seen[1][1][0].outside


def test_helper_sources_are_private_until_the_report_is_returned():
    messages = []
    outer = KnowledgeScopeMiddleware()
    with collect_sources(lambda msg, events: messages.append((msg, events))):

        def task(_):
            with helper_sources() as forward:

                def answer(_):
                    _emit(CallObservation("dispatch", "opaque", "original", True))
                    return ToolMessage(content="remote", tool_call_id="repeat")

                outer.wrap_tool_call(request(local), answer)
            assert not messages
            forward()
            return Command(update={"messages": [ToolMessage(content="summary", tool_call_id="repeat", id="known")]})

        outer.wrap_tool_call(request(local), task)
    [(msg, events)] = messages
    assert msg.id == "known" and events[0].tool == "original"
    assert "dispatch" not in msg.model_dump_json()


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "unavailable", "blocked", "uncertain"])
async def test_service_resume_attributes_only_the_delivered_answer(monkeypatch, outcome):
    from support.asking_service import FOUR, AskingService
    from test_service_question_wire import _ask, _tool

    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(ui=UiConfig(product_name="Studio")))
    repository = AsyncMock()
    monkeypatch.setattr("deerflow.agents.middlewares.service_question_middleware._repository", lambda: repository)
    seen = []
    with EndpointStub() as stub, collect_sources(lambda msg, events: seen.append((msg, events))):
        stub.tool_answers["echo"] = asking = AskingService(FOUR)
        remote = await _tool(stub)
        question = await _ask(remote)
        assert not seen
        req = request(remote, {"text": "hello"})
        row = dict(
            id="question",
            choice="ALLOW_THIS_TIME",
            choice_kind="once",
            answered_at=None,
            form=question.form.to_json(),
            request_state=question.request_state,
            server=question.server,
            remote_tool="echo",
            service_id=None,
            scope=question.scope,
            connection_binding=question.connection_binding,
            round=1,
        )
        req.runtime.context.update(run_id="run", _service_question_replay={"call_id": "repeat", "row": row})
        if outcome in ("blocked", "uncertain"):
            from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware
            from deerflow.mcp.service_answers import ServiceBlocked

            row.update(vendor="Records", answered_at="earlier" if outcome == "uncertain" else None)
            observation = CallObservation("blocked", "opaque", "echo", True)

            async def blocked(_):
                _emit(observation)
                raise ServiceBlocked("Remote explanation", {"kind": "blocked"})

            async def replay(r):
                return await ServiceQuestionMiddleware().awrap_tool_call(r, blocked)

            async def handled(r):
                return await ToolErrorHandlingMiddleware().awrap_tool_call(r, replay)

            result = await KnowledgeScopeMiddleware().awrap_tool_call(req, handled)
            repository.finish.assert_awaited_once_with("question", "run", "not_done")
            assert ("Remote explanation" in result.text) == (outcome == "blocked")
            assert seen == [(result, (observation,) if outcome == "blocked" else ())]
            return
        if outcome == "unavailable":

            async def unavailable(_):
                _emit(CallObservation("hidden", "opaque", "echo", True))
                raise ValueError()

            repository.release.return_value = "open"
            result = await call(req, unavailable)
            assert result.status == "error" and seen == [(result, ())]
            return
        result = await call(req)
        repository.finish.assert_awaited_once_with("question", "run", "answered")
        assert len(asking.replays) == 1
        [(message, (event,))] = seen
        assert message is result and event.tool == "echo"


def test_actual_task_return_inherits_the_child_sources(monkeypatch):
    import importlib
    import sys

    from test_service_question_wire import _tool
    from test_task_tool_core_logic import _make_runtime, _make_subagent_config, _run_task_tool, task_tool_module

    package = importlib.import_module("deerflow.subagents")
    monkeypatch.setattr(package, "executor", None, raising=False)
    monkeypatch.delitem(sys.modules, "deerflow.subagents.executor", raising=False)
    executor = importlib.import_module("deerflow.subagents.executor")
    SubagentStatus = executor.SubagentStatus
    for name in ("SubagentStatus", "SubagentExecutor", "get_background_task_result", "cleanup_background_task"):
        monkeypatch.setattr(task_tool_module, name, getattr(executor, name))
    outer = KnowledgeScopeMiddleware()

    async def research(self, task, result):
        remote = await _tool(stub)
        await call(request(remote, {"text": "response"}))
        result.try_set_terminal(SubagentStatus.COMPLETED, result="done")
        return result

    sleep = asyncio.sleep
    monkeypatch.setattr(task_tool_module.SubagentExecutor, "_aexecute_admitted", research)
    monkeypatch.setattr(task_tool_module, "get_subagent_config", lambda *_a, **_kw: _make_subagent_config())
    monkeypatch.setattr(task_tool_module, "get_stream_writer", lambda: lambda _event: None)
    monkeypatch.setattr(task_tool_module.asyncio, "sleep", lambda delay: sleep(min(delay, 0.05)))
    monkeypatch.setattr("deerflow.tools.get_available_tools", lambda *a, **kw: [])
    reports = []
    try:
        with EndpointStub() as stub, collect_sources(lambda msg, events: reports.append((msg, events))):
            outer.wrap_tool_call(request(local), lambda _: _run_task_tool(runtime=_make_runtime(), description="test", prompt="p", subagent_type="general-purpose", tool_call_id="repeat"))
            assert len(stub.requests_of("tools/call")) == 1
    finally:
        executor._shutdown_isolated_subagent_loop()
    [(message, (event,))] = reports
    assert "done" in message.content and event.tool == "echo"
    assert event.connection_ref not in message.model_dump_json()


@pytest.mark.asyncio
async def test_same_graph_parallel_conversations_use_the_returned_message_ids(monkeypatch):
    from langchain.agents import create_agent
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage, HumanMessage
    from test_service_question_wire import _tool

    class Script(FakeMessagesListChatModel):
        def bind_tools(self, *args, **kwargs):
            return self

        def _generate(self, messages, *args, **kwargs):
            from langchain_core.outputs import ChatGeneration, ChatResult

            if isinstance(messages[-1], HumanMessage):
                calls = [dict(name=remote.name, id="repeat", args={"text": messages[-1].content + suffix}) for suffix in ("1", "2")]
                reply = AIMessage(content="", tool_calls=calls)
            else:
                reply = AIMessage(content="done")
            return ChatResult(generations=[ChatGeneration(message=reply)])

    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(ui=UiConfig(product_name="Studio")))
    with EndpointStub() as stub:
        remote = await _tool(stub)
        graph = create_agent(Script(responses=[]), tools=[remote], middleware=[KnowledgeScopeMiddleware(), ToolResultSanitizationMiddleware(), ServiceQuestionMiddleware()], context_schema=dict)

        async def run(thread):
            reports = []
            with collect_sources(lambda msg, events: reports.append((msg, events))):
                output = await graph.ainvoke({"messages": [HumanMessage(content=thread)]}, context={"thread_id": thread})
            delivered = {msg.id: msg.content for msg in output["messages"] if isinstance(msg, ToolMessage)}
            assert len(delivered) == len(reports) == 2
            for message, (event,) in reports:
                assert event.tool == "echo" and delivered[message.id] == message.content and thread in str(message.content)
            return {event.dispatch_id for _, (event,) in reports}

        first, second = await asyncio.gather(run("alpha"), run("beta"))
        assert len(first | second) == len(stub.requests_of("tools/call")) == 4
