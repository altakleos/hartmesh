"""A check of a model sends nothing to LangSmith.

The checks run outside any traced graph and pass no callbacks, so LangChain
would add its own tracer, which sends a failed call's error text as it is.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import langsmith
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import HumanMessage
from langsmith import utils as langsmith_utils

ADDRESS = "https://models.example.com/v1?key=SyntheticKey"


class _Refusing(GenericFakeChatModel):
    def _generate(self, *args, **kwargs):
        raise ValueError(f"refused {ADDRESS}")

    async def _astream(self, *args, **kwargs):
        raise ValueError(f"refused {ADDRESS}")
        yield


@pytest.fixture
def langsmith_client(monkeypatch):
    client = MagicMock(spec=langsmith.Client)
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    langsmith_utils.get_env_var.cache_clear()
    monkeypatch.setattr("langchain_core.tracers.langchain.get_client", lambda: client)
    yield client
    monkeypatch.undo()
    langsmith_utils.get_env_var.cache_clear()


def _model() -> _Refusing:
    return _Refusing(messages=iter([]))


def test_the_probe_of_a_key_is_not_traced(monkeypatch, langsmith_client) -> None:
    from app.gateway.provider_keys import probe

    monkeypatch.setattr(probe, "_build_client", lambda entry, key: _model())

    asyncio.run(probe.probe_model({}, "key"))

    assert langsmith_client.mock_calls == []
    # The fixture's tracing is real: the same call outside the probe is sent.
    with pytest.raises(ValueError):
        asyncio.run(_model().ainvoke([HumanMessage(content="ping")], config={"callbacks": []}))
    assert langsmith_client.mock_calls != []


def test_the_check_of_a_stored_key_is_not_traced(monkeypatch, langsmith_client) -> None:
    from app.gateway.provider_keys import model_checks

    monkeypatch.setattr(model_checks, "_client", lambda target, key: (_model(), None))
    monkeypatch.setattr(model_checks, "_log", lambda target, outcome: None)

    outcome = asyncio.run(model_checks.send(SimpleNamespace(config=None, entry="m")))

    assert outcome.works is False
    assert langsmith_client.mock_calls == []


def test_the_test_of_a_managed_model_is_not_traced(monkeypatch, langsmith_client) -> None:
    from app.gateway.routers import managed_models

    monkeypatch.setattr(managed_models, "require_admin_user", AsyncMock())
    monkeypatch.setattr(managed_models, "_build_probe", lambda body: _model())

    answer = asyncio.run(managed_models.test_model(MagicMock(), MagicMock()))

    assert answer == {"ok": False, "message": "connection_failed"}
    assert langsmith_client.mock_calls == []
