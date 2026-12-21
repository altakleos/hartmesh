"""Track fallback events across responses after a saved selection disappears.

Runs go through the real worker and the lead agent's own assembly, against
the loopback model provider of ``test_model_stand_ins``; rows are switched off
and the default chosen as the Gateway holds them (``test_model_choices.hold``).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from langchain.agents import create_agent
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from support.model_provider_stand_in import ANSWER, provider_message
from test_model_choices import hold
from test_model_stand_ins import THREAD, content, key_of, stored
from test_model_stand_ins import places as places
from test_model_switch_middleware import LIMIT_SIGN, MARKER
from test_worker_stream_subgraph_namespace import _RecordingStreamBridge

from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware
from deerflow.config.agents_config import AgentConfig
from deerflow.config.app_config import get_app_config
from deerflow.runtime import RunManager
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.runtime.runs import worker


def run(places, name: str | None, *, text="hello", tools=(), context: dict | None = None, keep: type | None = None, told=False):
    """One run through the worker and the lead agent's assembly, keeping its model handler (and *keep*, inside it)."""
    import deerflow.tools as tools_module
    from deerflow.agents.lead_agent import agent as lead_agent_module

    built: dict = {}
    places.monkeypatch.setattr(tools_module, "get_available_tools", lambda **kwargs: [])
    places.monkeypatch.setattr(lead_agent_module, "create_agent", lambda **kwargs: built.update(kwargs) or kwargs)

    def factory(config):
        lead_agent_module._make_lead_agent(config, app_config=get_app_config())
        kept = [middleware for middleware in built["middleware"] if isinstance(middleware, LLMErrorHandlingMiddleware) or (keep is not None and isinstance(middleware, keep))]
        return create_agent(model=built["model"], tools=list(tools), middleware=kept, context_schema=dict)

    bridge = _RecordingStreamBridge()
    events = MemoryRunEventStore()
    configurable = {"thread_id": THREAD, **({"model_name": name} if name else {}), **(context or {})}

    async def go():
        manager = RunManager()
        record = await manager.create(THREAD)
        await worker.run_agent(
            bridge,
            manager,
            record,
            ctx=worker.RunContext(checkpointer=InMemorySaver(), event_store=events, **({"choice_announced": True} if told else {})),
            agent_factory=factory,
            graph_input={"messages": [HumanMessage(content=text)]},
            config={"configurable": configurable},
            stream_modes=["values", "custom"],
            stream_subgraphs=False,
        )
        return record

    record = places.loop.run_until_complete(asyncio.wait_for(go(), 60))
    values = [payload for event, payload in bridge.published if event == "values"]
    last = values[-1]["messages"][-1] if values else None
    stored_events = places.loop.run_until_complete(events.list_events(THREAD, record.run_id))
    return SimpleNamespace(record=record, status=record.status, published=bridge.published, stored=stored_events, last=last)


def _rows(places, *, default_provider: str = "plain"):
    return places.configure(places.row("default", provider=default_provider), places.row("asked"), places.row("third"))


def _event(ran) -> dict:
    (record,) = stored(ran, "llm.stand_in")
    return record["content"]


def test_disabled_selection_reports_substitute(places):
    _rows(places)
    hold(off=["asked"])

    ran = run(places, "asked")

    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("default")]
    assert _event(ran) == {
        "asked": "Asked Model",
        "asked_row": "asked",
        "line": {"asked": "Asked Model", "answered": "Default Model", "kind": "no_longer_offered"},
        "answered": "Default Model",
        "not_offered": True,
        "reason": "no_longer_offered",
        "default": "Default Model",
        "default_row": "default",
        "message_id": ran.last["id"],
    }


def test_deleted_selection_reports_substitute(places):
    _rows(places)

    ran = run(places, "retired-model")

    assert content(ran.last) == ANSWER
    event = _event(ran)
    # A name no row ever carried is not shown back as a model's name.
    assert "line" not in event
    assert event["asked"] is None and event["asked_row"] == "retired-model"
    assert event["answered"] == "Default Model" and event["not_offered"] is True and event["reason"] == "no_longer_offered"
    assert "default_reason" not in event


def test_second_turn_uses_effective_default(places):
    _rows(places, default_provider="signed")
    hold(off=["asked"])
    assert "line" not in _event(run(places, "asked", told=True))
    places.stand_in.fail(key_of("default"), **LIMIT_SIGN)
    event = _event(run(places, "asked", told=True))
    assert event["line"] == {"kind": "other_model", "asked": "Default Model", "answered": event["answered"]}


def test_substitution_identifies_failed_default(places):
    _rows(places, default_provider="signed")
    hold(off=["asked"])
    places.stand_in.fail(key_of("default"), **LIMIT_SIGN)

    ran = run(places, "asked")

    assert content(ran.last) == ANSWER
    event = _event(ran)
    assert event["line"] == {"asked": "Asked Model", "answered": event["answered"], "kind": "no_longer_offered"}
    assert event["answered"] != "Default Model" and event["default_row"] == "default"
    assert event["default_reason"] == "limit_reached" and event["reason"] == "no_longer_offered"


def test_offered_row_answering_itself_emits_nothing(places):
    _rows(places)
    ran = run(places, "asked")
    assert content(ran.last) == ANSWER and stored(ran, "llm.stand_in") == []


def test_substitution_uses_current_preference(places):
    _rows(places)
    hold(off=["asked"])
    assert _event(run(places, "asked"))["default_row"] == "default"

    hold(off=["asked"], default="third")
    event = _event(run(places, "asked"))
    assert (event["default"], event["default_row"], event["answered"]) == ("Third Model", "third", "Third Model")


def test_substitution_repeats_for_each_answer(places):
    from langchain_core.tools import tool

    @tool
    def look() -> str:
        """Look something up."""
        return "looked"

    _rows(places)
    hold(off=["asked"])
    places.stand_in.answer(key_of("default"), tool="look")

    ran = run(places, "asked", tools=[look])

    events = stored(ran, "llm.stand_in")
    assert len(events) == 2 and len({event["content"]["message_id"] for event in events}) == 2
    assert all(event["content"]["not_offered"] is True for event in events)
    assert ["line" in e["content"] for e in events] == [True, False]


@pytest.mark.parametrize("agent_model", ["asked", "retired-model"])
def test_unavailable_agent_preference_reports_substitute(places, agent_model):
    from deerflow.agents.lead_agent import agent as lead_agent_module

    _rows(places)
    hold(off=["asked"])
    places.monkeypatch.setattr(lead_agent_module, "load_agent_config", lambda *args, **kwargs: AgentConfig(name="keeper", model=agent_model))

    ran = run(places, None, context={"agent_name": "keeper"})

    assert content(ran.last) == ANSWER
    event = _event(ran)
    assert ("line" in event) == (agent_model == "asked")
    assert event["asked_row"] == agent_model and event["answered"] == "Default Model" and event["not_offered"] is True


def test_agent_chat_pick_not_offered_falls_to_the_agents_own_model(places):
    from deerflow.agents.lead_agent import agent as lead_agent_module

    _rows(places)
    hold(off=["asked"])
    places.monkeypatch.setattr(lead_agent_module, "load_agent_config", lambda *args, **kwargs: AgentConfig(name="keeper", model="third"))

    ran = run(places, "asked", context={"agent_name": "keeper"})

    assert places.stand_in.keys_asked() == [key_of("third")]
    event = _event(ran)
    # The agent-specific default takes precedence over the global setting.
    assert (event["answered"], event["default"], event["default_row"]) == ("Third Model", "Third Model", "third")


def test_substitution_obeys_reader_model_permissions(places):
    from deerflow.agents.lead_agent import agent as lead_agent_module

    _rows(places)
    hold(off=["asked"])
    real = lead_agent_module._authorize_model_name
    places.monkeypatch.setattr(lead_agent_module, "_authorize_model_name", lambda name, **kwargs: "third" if name == "default" else real(name, **kwargs))

    ran = run(places, "asked")

    assert places.stand_in.keys_asked() == [key_of("third")]
    event = _event(ran)
    assert (event["answered"], event["default"], event["default_row"]) == ("Third Model", "Third Model", "third")


def test_text_only_substitute_reports_omitted_images(places):
    from deerflow.agents.middlewares.model_content_compatibility_middleware import ModelContentCompatibilityMiddleware

    places.configure(places.row("default", supports_vision=False), places.row("asked", provider="signed", supports_vision=True), places.row("third"))
    places.stand_in.fail(key_of("asked"), **LIMIT_SIGN)
    picture = [{"type": "text", "text": "What is in this picture?"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}]

    ran = run(places, "asked", text=picture, keep=ModelContentCompatibilityMiddleware)

    event = _event(ran)
    assert event["answered"] == "Default Model" and event["pictures_left_out"] is True
    assert event["line"]["kind"] == "other_model_without_pictures"
    assert "not_offered" not in event
    # Without a picture, nothing was left out.
    places.stand_in.calls.clear()
    assert "pictures_left_out" not in _event(run(places, "asked", keep=ModelContentCompatibilityMiddleware))


def test_stand_in_with_vision_keeps_pictures(places):
    from deerflow.agents.middlewares.model_content_compatibility_middleware import ModelContentCompatibilityMiddleware

    places.configure(places.row("default", supports_vision=True), places.row("asked", provider="signed", supports_vision=True))
    places.stand_in.fail(key_of("asked"), **LIMIT_SIGN)
    picture = [{"type": "text", "text": "What is in this picture?"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}]
    assert "pictures_left_out" not in _event(run(places, "asked", text=picture, keep=ModelContentCompatibilityMiddleware))


def test_default_failure_with_plain_error_names_did_not_answer(places):
    _rows(places)
    hold(off=["asked"])
    places.stand_in.fail(key_of("default"), status=503, body=provider_message(MARKER))
    event = _event(run(places, "asked"))
    assert event["default_reason"] == "did_not_answer"
