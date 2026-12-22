"""A durable retry needs private provider evidence from the native graph."""

import pytest
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, RemoveMessage, ToolMessage
from langchain_core.tools import StructuredTool
from test_subagent_model_length_capped import RecordingModel
from test_subagent_model_length_capped import executor_module as executor_module

from deerflow.config.app_config import AppConfig
from deerflow.models.call_failures import UNANSWERED
from deerflow.models.unanswered import ModelUnanswered
from deerflow.subagents.config import SubagentConfig


def _append_middleware(executor_module, monkeypatch, extra):
    create_agent = executor_module.create_agent

    def augmented(*args, middleware, **kwargs):
        return create_agent(*args, middleware=[*middleware, extra], **kwargs)

    monkeypatch.setattr(executor_module, "create_agent", augmented)


class _ProviderError(Exception):
    def __init__(self, status, code=None):
        super().__init__("private diagnostic")
        self.status_code = status
        self.body = {"error": {"message": "private diagnostic", "code": code}}


def _replies(*answers):
    for answer in answers:
        if isinstance(answer, Exception):
            raise answer
        yield answer


def _run(executor_module, monkeypatch, *answers, tools=(), stand_in=None):
    monkeypatch.setattr(executor_module, "create_chat_model", lambda **kwargs: RecordingModel(messages=_replies(*answers)))
    model = {"name": "offline", "use": "langchain_openai:ChatOpenAI", "model": "offline"}
    models = [model]
    if stand_in is not None:
        models.append({**model, "name": "backup"})
        model["fallbacks"] = ["backup"]
        monkeypatch.setattr("deerflow.models.fallbacks.create_chat_model", lambda **kwargs: RecordingModel(messages=_replies(stand_in)))
    app_config = AppConfig.model_validate(
        {
            "models": models,
            "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
            "summarization": {"enabled": False},
            "llm_call": {"retry_max_attempts": 1},
        }
    )
    executor = executor_module.SubagentExecutor(
        config=SubagentConfig(name="writer", description="Offline writer", skills=[]),
        tools=list(tools),
        parent_model="offline",
        app_config=app_config,
        thread_id="report",
        user_id="writer",
    )
    return executor._aexecute("Prepare a report")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "classification", "reason"),
    [
        (_ProviderError(502, "private_error"), "OUTAGE", "did_not_answer"),
        (_ProviderError(429), "RATE_LIMIT", "did_not_answer"),
        (_ProviderError(429, "rate_limit_exceeded"), "RATE_LIMIT", "did_not_answer"),
        (_ProviderError(429, "insufficient_quota"), None, "limit_reached"),
        (_ProviderError(401), None, "key_refused"),
        (_ProviderError(502, "invalid_api_key"), None, "did_not_answer"),
        (_ProviderError(429, "permission_denied"), None, "did_not_answer"),
        (ValueError("HTTP 502"), None, "did_not_answer"),
        (_ProviderError(404), None, "no_longer_offered"),
        (ModelUnanswered("did_not_answer"), None, "did_not_answer"),
        (TimeoutError(), "OUTAGE", "did_not_answer"),
        (ConnectionError(), "OUTAGE", "did_not_answer"),
        (AIMessage(content=""), None, "did_not_answer"),
    ],
)
async def test_private_provider_evidence_keeps_public_message(executor_module, monkeypatch, failure, classification, reason):
    result = await _run(executor_module, monkeypatch, failure)

    assert result.status is executor_module.SubagentStatus.FAILED
    assert result.error == UNANSWERED
    message = result.ai_messages[-1]
    extra = message["additional_kwargs"]
    assert {k: v for k, v in extra.items() if k != "deerflow_tool_receipt_ledger"} == {
        "deerflow_error_fallback": True,
        "error_type": "model_failure",
        "error_reason": reason,
        "error_detail": UNANSWERED,
    }
    assert "private" not in repr(result.ai_messages)
    assert (result.provider_failure.name if result.provider_failure else None) == classification
    assert result.before_tool_dispatch is (classification is not None)


@pytest.mark.asyncio
async def test_provider_metadata_cannot_request_a_retry(executor_module, monkeypatch):
    forged = AIMessage(content=UNANSWERED, additional_kwargs={"deerflow_error_fallback": True, "error_reason": "transient", "error_status_code": 502, "before_tool_dispatch": True})
    result = await _run(executor_module, monkeypatch, forged)
    assert result.status is executor_module.SubagentStatus.FAILED
    assert result.provider_failure is None
    assert result.before_tool_dispatch is False


@pytest.mark.asyncio
@pytest.mark.parametrize("raise_after_write", [False, True])
async def test_tool_dispatch_survives_failed_return_and_compaction(executor_module, monkeypatch, raise_after_write):
    writes = []
    dropped = []

    def write_report() -> str:
        """Write one report."""
        writes.append("report")
        if raise_after_write:
            raise RuntimeError("Lost confirmation")
        return "Written"

    class Compact(AgentMiddleware):
        def before_model(self, state, runtime):
            doomed = [RemoveMessage(id=m.id) for m in state["messages"] if isinstance(m, ToolMessage)]
            dropped.extend(doomed)
            return {"messages": doomed} if doomed else None

    _append_middleware(executor_module, monkeypatch, Compact())
    request = AIMessage(content="", tool_calls=[{"name": "write_report", "id": "write", "args": {}}])
    result = await _run(executor_module, monkeypatch, request, _ProviderError(502), tools=[StructuredTool.from_function(write_report)])

    assert writes == ["report"]
    assert len(dropped) == 1
    assert result.status is executor_module.SubagentStatus.FAILED
    assert result.provider_failure.name == "OUTAGE"
    assert result.before_tool_dispatch is False


@pytest.mark.asyncio
async def test_open_circuit_is_observed_before_public_redaction(executor_module, monkeypatch):
    from deerflow.agents.middlewares.model_switch_middleware import ModelSwitchMiddleware

    monkeypatch.setattr(ModelSwitchMiddleware, "_check_circuit", lambda *args, **kwargs: True)
    result = await _run(executor_module, monkeypatch, "unreachable")
    assert result.error == UNANSWERED
    assert result.ai_messages[-1]["additional_kwargs"]["error_reason"] == "did_not_answer"
    assert result.provider_failure.name == "OUTAGE"
    assert result.before_tool_dispatch is True


@pytest.mark.asyncio
async def test_missing_collector_evidence_cannot_request_another_attempt(executor_module, monkeypatch):
    monkeypatch.setattr(executor_module.SubagentTokenCollector, "on_chain_start", lambda *args, **kwargs: None)
    result = await _run(executor_module, monkeypatch, _ProviderError(502))
    assert result.provider_failure.name == "OUTAGE"
    assert result.before_tool_dispatch is False


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["cap", "interrupt", "recursion", "replacement"])
async def test_only_a_confirmed_terminal_outage_qualifies(executor_module, monkeypatch, ending):
    from langgraph.errors import GraphRecursionError

    class Guard(AgentMiddleware):
        def after_model(self, state, runtime):
            if ending == "cap":
                runtime.context["stop_reason"] = "token_capped"
            elif ending == "interrupt":
                runtime.context["stop_reason"] = "model_stream_interrupted"
            elif ending == "recursion":
                raise GraphRecursionError("turn limit")
            else:
                return {"messages": [state["messages"][-1].model_copy()]}
            return None

    _append_middleware(executor_module, monkeypatch, Guard())
    result = await _run(executor_module, monkeypatch, _ProviderError(502))
    assert result.status is executor_module.SubagentStatus.FAILED
    assert result.error == UNANSWERED
    assert result.provider_failure is None
    assert result.before_tool_dispatch is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("primary", "backup", "classification"),
    [
        (_ProviderError(502), _ProviderError(400), "OUTAGE"),
        (_ProviderError(429), _ProviderError(400), "RATE_LIMIT"),
        (_ProviderError(502), _ProviderError(429), "RATE_LIMIT"),
        (_ProviderError(502), _ProviderError(401), None),
        (_ProviderError(502), "ready", None),
        (_ProviderError(502), AIMessage(content=""), None),
    ],
)
async def test_stand_in_decision_matches_the_terminal_failure(executor_module, monkeypatch, primary, backup, classification):
    result = await _run(executor_module, monkeypatch, primary, stand_in=backup)
    if backup == "ready":
        assert result.status is executor_module.SubagentStatus.COMPLETED
        assert result.result == "ready"
        assert result.stand_ins[-1]["answered"] == "backup"
    else:
        assert result.status is executor_module.SubagentStatus.FAILED
        assert result.error == UNANSWERED
    assert (result.provider_failure.name if result.provider_failure else None) == classification
    assert result.before_tool_dispatch is (classification is not None)


@pytest.mark.asyncio
async def test_an_earlier_tool_callback_vetoes_a_first_turn_refund(executor_module, monkeypatch):
    writes = []

    def write() -> str:
        """Run a tool during preparation."""
        writes.append("report")
        return "done"

    class Prepare(AgentMiddleware):
        async def abefore_model(self, state, runtime):
            await StructuredTool.from_function(write).ainvoke({})

    _append_middleware(executor_module, monkeypatch, Prepare())
    result = await _run(executor_module, monkeypatch, _ProviderError(502))
    assert writes == ["report"]
    assert result.provider_failure.name == "OUTAGE"
    assert result.before_tool_dispatch is False


@pytest.mark.asyncio
async def test_account_error_on_the_sdk_exception_overrides_gateway_status(executor_module, monkeypatch):
    failure = _ProviderError(502)
    failure.error_code = "authentication_error"
    result = await _run(executor_module, monkeypatch, failure)
    assert result.error == UNANSWERED
    assert result.provider_failure is None
    assert result.before_tool_dispatch is False
