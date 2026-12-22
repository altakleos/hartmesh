"""With LangSmith on, a call outside a traced graph is sent by our tracer, never by LangChain's plain one.

LangChain adds its own tracer to a run that carries none, and that one sends a
failed call's error text as it is.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import langsmith
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langsmith import utils as langsmith_utils

from deerflow.config.tracing_config import reset_tracing_config

ADDRESS = "https://models.example.com/v1?key=SyntheticKey"


class _Refusing(GenericFakeChatModel):
    def _generate(self, *args, **kwargs):
        raise ValueError(f"refused {ADDRESS}")


@pytest.fixture
def langsmith_client(monkeypatch):
    client = MagicMock(spec=langsmith.Client)
    for name in ("LANGFUSE_TRACING", "MONOCLE_TRACING"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "synthetic")
    langsmith_utils.get_env_var.cache_clear()
    reset_tracing_config()
    monkeypatch.setattr("langchain_core.tracers.langchain.get_client", lambda: client)
    yield client
    monkeypatch.undo()
    langsmith_utils.get_env_var.cache_clear()
    reset_tracing_config()


def _sent_errors(client: MagicMock) -> list[str]:
    return [call.kwargs["error"] for call in client.method_calls if call.kwargs.get("error")]


def test_manual_compaction_sends_a_clean_error_once(monkeypatch, langsmith_client) -> None:
    from deerflow.agents.middlewares import summarization_middleware
    from deerflow.agents.middlewares.summarization_middleware import SummaryGenerationError
    from deerflow.config.app_config import AppConfig
    from deerflow.config.model_config import ModelConfig
    from deerflow.config.summarization_config import SummarizationConfig
    from deerflow.runtime.context_compaction import _create_compaction_middleware
    from deerflow.tracing import build_tracing_callbacks

    def build(*, attach_tracing: bool = True, **_kwargs) -> _Refusing:
        return _Refusing(messages=iter([]), callbacks=build_tracing_callbacks() if attach_tracing else None)

    monkeypatch.setattr(summarization_middleware, "create_chat_model", build)
    config = AppConfig(
        sandbox={"use": "deerflow.sandbox.local:LocalSandboxProvider"},
        models=[ModelConfig(name=name, display_name=name, use="langchain_openai:ChatOpenAI", model=name) for name in ("run", "summary")],
        summarization=SummarizationConfig(enabled=True, model_name="summary"),
    )
    messages = [message for n in range(20) for message in (HumanMessage(content=f"question {n}", id=f"h{n}"), AIMessage(content=f"answer {n}", id=f"a{n}"))]
    middleware = _create_compaction_middleware(app_config=config, keep=("messages", 2), run_model_name="run", skip_memory_flush=True, trace_metadata={"langfuse_session_id": "t"})

    with pytest.raises(SummaryGenerationError):
        asyncio.run(middleware.acompact_state({"messages": messages}, SimpleNamespace(context={"thread_id": "t"}), force=True, raise_on_failure=True))

    errors = _sent_errors(langsmith_client)
    # The summary model, then the run's own: each sent once.
    assert len(errors) == 2
    assert all("https://models.example.com/<redacted>" in error and "SyntheticKey" not in error for error in errors)
    metadata = [call.kwargs["extra"]["metadata"] for call in langsmith_client.create_run.call_args_list]
    assert [(item["langfuse_session_id"], item["langfuse_tags"]) for item in metadata] == [("t", ["model:summary"]), ("t", ["model:run"])]


def test_a_memory_model_of_its_own_sends_a_clean_error_once(langsmith_client) -> None:
    from deerflow.agents.memory.manager import LangfuseMemoryCallbacks

    invoke_config: dict = {"run_name": "memory_agent"}
    LangfuseMemoryCallbacks().on_memory_llm_call(invoke_config, thread_id="t", user_id="u", trace_id=None, model_name="memory-model")
    with pytest.raises(ValueError):
        _Refusing(messages=iter([])).invoke("hi", config=invoke_config)

    [error] = _sent_errors(langsmith_client)
    assert "https://models.example.com/<redacted>" in error and "SyntheticKey" not in error
