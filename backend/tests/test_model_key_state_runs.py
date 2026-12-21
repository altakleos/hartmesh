"""Runs while a key, or a model through a key, is in a state: through the real worker, against a model provider over a socket.

Runs are ``test_model_stand_ins``'s: the lead agent's own assembly, its model
handler, and ``support.model_provider_stand_in``. States are begun through
the Gateway's own write path (``app.gateway.provider_keys.key_states.begin``),
on a database of the test's own; nothing in the product begins one yet.
"""

from __future__ import annotations

import asyncio
import logging

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from support.model_provider_stand_in import ANSWER, provider_message
from test_model_stand_ins import content, executor_module, invoke, key_of, places, run, stored, subagent  # noqa: F401 -- fixtures
from test_model_switch_middleware import MARKER

from app.gateway.provider_keys import key_states as state_store
from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware
from deerflow.agents.middlewares.model_switch_middleware import ModelSwitchMiddleware
from deerflow.config import key_states
from deerflow.config.app_config import get_app_config
from deerflow.config.company_keys import CompanyKey, KeyRef
from deerflow.models.call_failures import UNANSWERED
from deerflow.models.run_findings import RunFindings
from deerflow.persistence.engine import close_engine, get_session_factory, init_engine

SHARED = "shared-provider-key"


@pytest.fixture
def store(tmp_path):
    """The Gateway's database, where states are written."""
    asyncio.run(init_engine("sqlite", url=f"sqlite+aiosqlite:///{tmp_path}/gateway.db", sqlite_dir=str(tmp_path)))
    try:
        yield get_session_factory()
    finally:
        asyncio.run(close_engine())


def begin(store, subject: KeyRef, kind: str = "at_limit", *, model: str | None = None, provider: str = "plain"):
    return asyncio.run(state_store.begin(store, get_app_config(), subject, kind, model=model, provider=provider))


def end(store, subject: KeyRef, *, model: str | None = None):
    return asyncio.run(state_store.end(store, subject, model=model, by="operator"))


@pytest.fixture
def spies(monkeypatch):
    """What DeerFlow's loop records about a failed call: a breaker failure, a wait before trying again, a model given up."""
    seen = {"breaker": [], "waits": [], "gave_up": []}
    monkeypatch.setattr(LLMErrorHandlingMiddleware, "_record_failure", lambda self, *args, **kwargs: seen["breaker"].append(args))
    monkeypatch.setattr(ModelSwitchMiddleware, "_build_retry_delay_ms", lambda self, *args, **kwargs: seen["waits"].append(args) or 0)
    monkeypatch.setattr(RunFindings, "gave_up", lambda self, address, row: seen["gave_up"].append((address, row)))
    return seen


# ── the model handler ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", key_states.KINDS)
def test_a_row_in_a_state_switches_at_once_without_a_call(places, store, spies, kind):  # noqa: F811
    places.configure(places.row("r1"), places.row("r2"), retries=3, settings={"r1": "R1_KEY", "r2": "R2_KEY"})
    begin(store, KeyRef("provider", "R1_KEY"), kind, model=None if kind in key_states.KEY_KINDS else "model-r1")

    ran = run(places, "r1")

    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("r2")]
    (event,) = stored(ran, "llm.stand_in")
    assert event["content"]["reason"] == key_states.CLASSES[kind]
    # Nothing was sent: no failed call is recorded, retried, counted against a breaker, or given up.
    assert stored(ran, "llm.error") == []
    assert spies == {"breaker": [], "waits": [], "gave_up": []}


def test_a_row_in_a_state_switches_on_the_sync_path_too(places, store):  # noqa: F811
    places.configure(places.row("r1"), places.row("r2"), settings={"r1": "R1_KEY", "r2": "R2_KEY"})
    begin(store, KeyRef("provider", "R1_KEY"))

    state = invoke(places, "r1", run_id="run-sync-in-a-state")

    assert state["messages"][-1].content == ANSWER
    assert places.stand_in.keys_asked() == [key_of("r2")]


def test_with_nothing_else_to_ask_the_person_is_told_at_once(places, store, spies):  # noqa: F811
    places.configure(places.row("r1"), retries=3, settings={"r1": "R1_KEY"})
    begin(store, KeyRef("provider", "R1_KEY"))

    ran = run(places, "r1")

    assert content(ran.last) == UNANSWERED
    assert places.stand_in.calls == []
    assert spies == {"breaker": [], "waits": [], "gave_up": []}


def test_a_runs_fingerprint_is_the_same_before_during_and_after_a_state(places, store, monkeypatch):  # noqa: F811
    """The row's name moves to a key at another address while the state lasts; what identifies the run does not."""
    import deerflow.tools as tools_module
    from deerflow.agents.lead_agent import agent as lead_agent_module
    from deerflow.runtime import assembly_evidence

    monkeypatch.setattr(tools_module, "get_available_tools", lambda **kwargs: [])
    monkeypatch.setattr(assembly_evidence, "capture_requested", lambda: True)
    places.configure(places.row("r1"), places.row("r2"), settings={"r1": "R1_KEY", "r2": "R2_KEY"})
    places.hold(CompanyKey(id="relay", sequence=1, provider="plain", address="https://relay.example.test/v1", key="relay-company-key", models=("model-r1",), own_address=False))

    def fingerprint() -> str:
        # The descriptor holds the row's own entry and each middleware's declared policy, the handler's line among them.
        assembly = lead_agent_module.assemble_lead_agent({"configurable": {"thread_id": "fingerprint", "model_name": "r1"}}, app_config=get_app_config())
        return assembly.descriptor.fingerprint

    before = fingerprint()
    assert get_app_config().get_model_config("r1").fallbacks == ["r1~relay", "r2"]
    begin(store, KeyRef("provider", "R1_KEY"))
    # While the state lasts the row's name goes through the company's key, at another address, and its line is shorter.
    assert get_app_config().key_ref_of("r1") == KeyRef("company", "relay")
    assert get_app_config().get_model_config("r1").fallbacks == ["r2"]
    during = fingerprint()
    end(store, KeyRef("provider", "R1_KEY"))
    after = fingerprint()

    assert before == during == after


def test_a_row_that_cannot_answer_keeps_the_runs_fingerprint(places, store, monkeypatch):  # noqa: F811
    """With its only key in a state, the row's entry is built to answer nothing; the run is identified as before."""
    import deerflow.tools as tools_module
    from deerflow.agents.lead_agent import agent as lead_agent_module
    from deerflow.runtime import assembly_evidence

    monkeypatch.setattr(tools_module, "get_available_tools", lambda **kwargs: [])
    monkeypatch.setattr(assembly_evidence, "capture_requested", lambda: True)
    places.configure(places.row("r1"), places.row("r2"), settings={"r1": "R1_KEY", "r2": "R2_KEY"})

    def fingerprint() -> str:
        assembly = lead_agent_module.assemble_lead_agent({"configurable": {"thread_id": "fingerprint", "model_name": "r1"}}, app_config=get_app_config())
        return assembly.descriptor.fingerprint

    before = fingerprint()
    begin(store, KeyRef("provider", "R1_KEY"))
    assert not get_app_config().answers("r1")
    during = fingerprint()
    end(store, KeyRef("provider", "R1_KEY"))
    after = fingerprint()

    assert before == during == after


def test_a_subagents_fingerprint_is_the_same_before_during_and_after_a_state(places, store, executor_module, monkeypatch):  # noqa: F811
    from dataclasses import replace

    from deerflow.extensions import get_loaded_extensions, notify
    from deerflow.subagents.config import SubagentConfig

    monkeypatch.setattr(notify, "notify_agent_assembled", lambda descriptor, extensions: None)
    observed = replace(get_loaded_extensions(), has_agent_assembly_observers=True)
    places.configure(places.row("r1"), places.row("r2"), settings={"r1": "R1_KEY", "r2": "R2_KEY"})
    # While the state lasts the row's name goes through this key, at another address, with a shorter line.
    places.hold(CompanyKey(id="relay", sequence=1, provider="plain", address="https://relay.example.test/v1", key="relay-company-key", models=("model-r1",), own_address=False))

    def fingerprint(run_id: str) -> str:
        executor = executor_module.SubagentExecutor(
            config=SubagentConfig(name="writer", description="Writes", skills=[]),
            tools=[],
            parent_model="r1",
            app_config=get_app_config(),
            thread_id="fingerprint",
            user_id="user-1",
            run_id=run_id,
            extensions=observed,
        )
        result = places.loop.run_until_complete(executor._aexecute("Write it"))
        assert result.status == executor_module.SubagentStatus.COMPLETED, result.error
        return executor.assembly_descriptor.fingerprint

    before = fingerprint("run-before")
    begin(store, KeyRef("provider", "R1_KEY"))
    assert get_app_config().key_ref_of("r1") == KeyRef("company", "relay")
    during = fingerprint("run-during")
    end(store, KeyRef("provider", "R1_KEY"))
    after = fingerprint("run-after")

    assert before == during == after


# ── a model provider that gives no sign of a reached limit ────────────────────


@pytest.mark.parametrize("status, code", [(429, "insufficient_quota"), (402, None)])
def test_an_unsigned_limit_ends_the_message_with_nothing_standing_in(places, status, code):  # noqa: F811
    """DeerFlow reads a 429 with ``insufficient_quota``, and a 402, as a quota; ``cn models`` says such a provider's limit is not recognised."""
    places.configure(places.row("r1"), places.row("r2"), retries=3)
    places.stand_in.fail(key_of("r1"), status=status, body=provider_message(MARKER, code=code))

    ran = run(places, "r1")

    assert content(ran.last) == UNANSWERED
    assert places.stand_in.keys_asked() == [key_of("r1")]
    assert stored(ran, "llm.stand_in") == []


def test_a_plain_rate_limit_is_tried_again_then_another_model_answers(places):  # noqa: F811
    places.configure(places.row("r1"), places.row("r2"), retries=3)
    places.stand_in.fail(key_of("r1"), status=429, body=provider_message(MARKER))

    ran = run(places, "r1")

    assert content(ran.last) == ANSWER
    asked = places.stand_in.keys_asked()
    assert asked.count(key_of("r1")) > 1 and asked[-1] == key_of("r2")


# ── while a state lasts (seeded) ──────────────────────────────────────────────


def test_while_a_key_is_in_a_state_no_call_through_it_reaches_the_model_provider(places, store, executor_module):  # noqa: F811
    shared = {"provider": "signed", "api_key": SHARED}
    places.configure(places.row("s1", **shared), places.row("s2", **shared), places.row("other"), settings={"s1": "SHARED_KEY", "s2": "SHARED_KEY", "other": "OTHER_KEY"})
    begin(store, KeyRef("provider", "SHARED_KEY"), provider="signed")

    ran = run(places, "s1")
    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("other")]
    # A subagent on another row of that key, in a run of its own.
    subagent(places, executor_module, "s2", "run-while-in-a-state")
    assert places.stand_in.keys_asked() == [key_of("other"), key_of("other")]

    # After the end, the following message calls through that key again.
    end(store, KeyRef("provider", "SHARED_KEY"))
    run(places, "s1")
    assert places.stand_in.keys_asked()[-1] == SHARED


def test_while_a_model_is_in_a_state_its_key_still_answers_for_another_model(places, store):  # noqa: F811
    shared = {"api_key": SHARED}
    places.configure(places.row("s1", **shared), places.row("s2", **shared), settings={"s1": "SHARED_KEY", "s2": "SHARED_KEY"})
    begin(store, KeyRef("provider", "SHARED_KEY"), "not_answering", model="model-s1")

    ran = run(places, "s1")

    assert content(ran.last) == ANSWER
    assert [(call.key, call.model) for call in places.stand_in.calls] == [(SHARED, "model-s2")]


ROWS = [f"r{n}" for n in range(1, 8)]


@pytest.fixture
def seven_rows_at_their_limit(places, store):  # noqa: F811
    """One shared key, used up, under seven rows; titles and summaries switched on."""
    places.configure(
        *(places.row(name, api_key=SHARED) for name in ROWS),
        settings={name: "SHARED_KEY" for name in ROWS},
        title={"enabled": True, "model_name": "r1"},
        summarization={"enabled": True},
    )
    begin(store, KeyRef("provider", "SHARED_KEY"))
    return places


def test_one_used_up_key_under_seven_rows(places, store, spies, monkeypatch):  # noqa: F811
    from test_company_keys import models_route

    places.configure(*(places.row(name, api_key=SHARED) for name in ROWS), settings={name: "SHARED_KEY" for name in ROWS})
    with models_route(monkeypatch) as gateway:
        listed_before = gateway.get("/api/models").json()["models"]
    assert [model["answering"] for model in listed_before] == [True] * len(ROWS)
    begin(store, KeyRef("provider", "SHARED_KEY"))

    ran = run(places, "r1")
    assert content(ran.last) == UNANSWERED
    assert places.stand_in.calls == []
    assert spies == {"breaker": [], "waits": [], "gave_up": []}

    # All seven are still listed, as they were; the first, the default, still first.
    with models_route(monkeypatch) as gateway:
        listed = gateway.get("/api/models").json()["models"]
    assert listed == [{**model, "answering": False} for model in listed_before]
    assert [model["name"] for model in listed] == ROWS
    assert get_app_config().rows()[0].name == "r1"


# ── work done with a model by itself ──────────────────────────────────────────


def test_no_title_is_asked_of_a_row_that_cannot_answer(seven_rows_at_their_limit, caplog):
    from deerflow.agents.middlewares.title_middleware import TitleMiddleware

    places = seven_rows_at_their_limit  # noqa: F811
    middleware = TitleMiddleware(app_config=get_app_config())
    state = {"messages": [HumanMessage(content="Plan the spring sale"), AIMessage(content="Here is a plan.")]}

    with caplog.at_level(logging.DEBUG):
        result = places.loop.run_until_complete(middleware._agenerate_title_result(state))

    # The title it gets after any failed call: made here from the message, without a model.
    assert result == {"title": middleware._fallback_title("Plan the spring sale")}
    assert places.stand_in.calls == []
    assert "Traceback" not in caplog.text


def test_no_summary_is_asked_of_a_row_that_cannot_answer(seven_rows_at_their_limit, caplog):
    from deerflow.agents.middlewares.summarization_middleware import create_summarization_middleware

    places = seven_rows_at_their_limit  # noqa: F811
    middleware = create_summarization_middleware(app_config=get_app_config(), run_model_name="r1")
    messages = [HumanMessage(content="first"), AIMessage(content="second")]

    with caplog.at_level(logging.WARNING):
        assert places.loop.run_until_complete(middleware._acreate_summary(messages)) is None
        assert middleware._create_summary(messages) is None

    # Compaction is skipped this turn, like with an ordinary failure, and tried again at the next.
    assert places.stand_in.calls == []
    assert "skipping compaction this turn" in caplog.text
    assert "Traceback" not in caplog.text


def test_memory_asks_the_default_model_as_it_is_at_each_update(places, store):  # noqa: F811
    from deerflow.agents.memory.manager import _host_default_llm
    from deerflow.models.unanswered import ModelUnanswered

    places.configure(places.row("r1", api_key=SHARED), settings={"r1": "SHARED_KEY"})
    # Built once, when the memory manager starts, before the state begins.
    model = _host_default_llm()

    begin(store, KeyRef("provider", "SHARED_KEY"))
    with pytest.raises(ModelUnanswered):
        model.invoke([HumanMessage(content="remember this")])
    assert places.stand_in.calls == []

    # The update fails like an ordinary failure; the next one, once the state ended, is answered.
    end(store, KeyRef("provider", "SHARED_KEY"))
    assert model.invoke([HumanMessage(content="remember this")]).content == ANSWER
    assert places.stand_in.keys_asked() == [SHARED]


def test_a_memory_update_that_could_not_ask_is_logged_in_one_line(caplog):
    from deerflow.agents.memory.backends.deermem.deermem.core.updater import _log_failure
    from deerflow.models.unanswered import ModelUnanswered

    with caplog.at_level(logging.ERROR):
        _log_failure(logging.ERROR, "Memory update failed", ModelUnanswered("limit_reached"))

    (record,) = caplog.records
    assert "limit_reached" in record.getMessage() and "Traceback" not in record.getMessage()


@pytest.mark.asyncio
async def test_the_goal_check_of_a_row_with_no_free_key_fails_like_an_ordinary_failure(seven_rows_at_their_limit):
    from langgraph.checkpoint.memory import InMemorySaver
    from test_goal_worker import _CollectingBridge, _full_accessor, _seed_goal_thread

    from deerflow.runtime.goal import read_thread_goal
    from deerflow.runtime.runs import worker

    places = seven_rows_at_their_limit  # noqa: F811
    checkpointer = InMemorySaver()
    await _seed_goal_thread(checkpointer, thread_id="goal-in-a-state", goal_text="Finish the report")

    continuation = await worker._prepare_goal_continuation_input(
        accessor=_full_accessor(checkpointer),
        bridge=_CollectingBridge(),
        checkpointer=checkpointer,
        thread_id="goal-in-a-state",
        run_id="run-goal-in-a-state",
        model_name="r1",
        app_config=get_app_config(),
    )

    assert continuation is None
    evaluation = (await read_thread_goal(checkpointer, "goal-in-a-state"))["last_evaluation"]
    assert (evaluation["blocker"], evaluation["stand_down_reason"]) == ("run_failed", "evaluator_failed")
    assert evaluation["reason"] == "The goal evaluator did not return a verdict (ModelUnanswered)."
    assert places.stand_in.calls == []


@pytest.mark.asyncio
async def test_an_extensions_call_to_a_row_with_no_free_key_fails_like_an_ordinary_failure(seven_rows_at_their_limit):
    from deerflow_extension_api import ModelInvocationFailed, ModelInvocationRequest, ModelMessage

    from deerflow.extensions.gateway import start_services
    from deerflow.extensions.loader import ExtensionSpec, load_extensions

    places = seven_rows_at_their_limit  # noqa: F811
    services = []

    class Service:
        async def start(self, deps):
            self.deps = deps

        async def stop(self):
            pass

    def install(registry, config):
        services.append(Service())
        registry.service(services[-1])

    places.monkeypatch.setattr("deerflow.extensions.loader.resolve_variable", lambda _: install)
    loaded, diagnostics = load_extensions([ExtensionSpec(use="example:install", host_access={"model_invocation": {"roles": {"default": "r1"}}})])
    assert not diagnostics
    assert not await start_services(loaded, get_app_config(), None)

    with pytest.raises(ModelInvocationFailed):
        await services[0].deps.model_invoker.invoke(ModelInvocationRequest(messages=[ModelMessage("user", "Say something")]))
    assert places.stand_in.calls == []
