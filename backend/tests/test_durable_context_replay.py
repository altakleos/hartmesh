"""Durable context stays request-local across model, checkpoint and API boundaries."""

import asyncio
from copy import deepcopy

import pytest
from _agent_e2e_helpers import FakeToolCallingModel
from fastapi import HTTPException
from langchain.agents import create_agent
from langchain.agents.middleware.types import ExtendedModelResponse, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command

from deerflow.agents.middlewares.durable_context_middleware import DurableContextMiddleware
from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware
from deerflow.agents.middlewares.model_response import last_ai_message
from deerflow.agents.thread_state import ThreadState
from deerflow.config.app_config import AppConfig, LlmCallConfig
from deerflow.config.sandbox_config import SandboxConfig
from deerflow.runtime.serialization import serialize


class RecordingModel(FakeToolCallingModel):
    received: list[list] = []

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.received.append(list(messages))
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        return self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


def _request_view(messages):
    return [(message.type, message.content) for message in messages]


@pytest.mark.parametrize("async_call", [False, True], ids=["sync", "async"])
def test_current_context_survives_error_handling_without_persisting_the_projection(async_call):
    model = RecordingModel(responses=[AIMessage(content="valid model reply")] * 3)
    app_config = AppConfig(sandbox=SandboxConfig(use="test"), llm_call=LlmCallConfig(retry_max_attempts=2, retry_base_delay_ms=1, retry_cap_delay_ms=1))
    agent = create_agent(
        model=model,
        tools=[],
        middleware=[LLMErrorHandlingMiddleware(app_config=app_config), DurableContextMiddleware()],
        state_schema=ThreadState,
    )
    inputs = {"messages": [HumanMessage(content="continue")], "summary_text": "existing summary"}

    result = asyncio.run(agent.ainvoke(inputs)) if async_call else agent.invoke(inputs)

    assert result["messages"][-1].content == "valid model reply"
    assert len(model.received) == 1
    assert "existing summary" in str(model.received[0])
    assert "durable_context_snapshot" not in result
    assert [message.content for message in result["messages"]] == ["continue", "valid model reply"]


@pytest.mark.parametrize("messages", [[AIMessage(content="reply")], [AIMessage(content="earlier"), HumanMessage(content="hidden"), AIMessage(content="latest")]])
def test_last_ai_message_reads_the_extended_response_without_losing_its_command(messages):
    response = ExtendedModelResponse(model_response=ModelResponse(result=messages), command=Command(update={"durable_context_snapshot": {"content": "snapshot"}}))

    assert last_ai_message(response) is messages[-1]
    assert response.command.update["durable_context_snapshot"] == {"content": "snapshot"}


@pytest.mark.parametrize("boundary", ["run", "state"])
def test_external_writers_cannot_set_the_durable_snapshot(boundary):
    from app.gateway.services import normalize_input, strip_server_owned_state_metadata

    transform = normalize_input if boundary == "run" else strip_server_owned_state_metadata
    with pytest.raises(HTTPException) as error:
        transform({"durable_context_snapshot": {"content": "synthetic caller data", "sections": {}}})

    assert error.value.status_code == 400
    assert "durable_context_snapshot" in error.value.detail
    assert "synthetic caller data" not in error.value.detail


@pytest.mark.parametrize("node", ["model", "DurableContextMiddleware.before_model"])
def test_updates_stream_filters_internal_channels_only_at_the_node_boundary(node):
    raw = {
        node: {"durable_context_snapshot": {"content": "checkpoint-only"}, "summary_text": "public summary", "payload": {"durable_context_snapshot": "ordinary application data"}, "messages": [AIMessage(content="public reply")]},
        "__interrupt__": ({"value": "approve", "id": "pause"},),
    }
    original = deepcopy(raw)

    result = serialize(raw, mode="updates")

    assert "durable_context_snapshot" not in result[node]
    assert result[node]["summary_text"] == "public summary"
    assert result[node]["payload"]["durable_context_snapshot"] == "ordinary application data"
    assert result[node]["messages"][0]["content"] == "public reply"
    assert result["__interrupt__"] == [{"value": "approve", "id": "pause"}]
    assert raw == original
