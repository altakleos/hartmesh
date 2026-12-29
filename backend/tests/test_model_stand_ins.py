"""Another model answers when the one asked cannot: through a real run, against model providers over a socket.

Each run goes through the real worker, stream bridge and run event store, and
builds its graph through the lead agent's own assembly (``_make_lead_agent``):
the model asked, its line of stand-ins and the model handler are the ones a
run builds. The graph keeps only that handler of the lead agent's middlewares,
so every call the model provider counts is one the handler made. The model
provider is ``support.model_provider_stand_in``, a loopback server; a far
row is reached through another host name for the same server.

The model providers are the two of ``test_model_switch_middleware``:
``signed`` gives a sign for each of ``no_longer_offered``, ``key_refused``
and ``limit_reached``; ``plain`` gives none.
"""

from __future__ import annotations

import asyncio
import itertools
from types import SimpleNamespace

import pytest
import yaml
from langchain.agents import create_agent
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from support.model_provider_stand_in import ANSWER, ModelProviderStandIn, provider_message
from test_model_switch_middleware import LIMIT_SIGN, MARKER, REFUSAL_SIGN, pack
from test_worker_stream_subgraph_namespace import _RecordingStreamBridge

from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware
from deerflow.config import company_keys
from deerflow.config.app_config import get_app_config, reset_app_config
from deerflow.config.company_keys import CompanyKey
from deerflow.config.model_provider_catalog import load_providers
from deerflow.models.call_failures import UNANSWERED
from deerflow.models.factory import create_chat_model
from deerflow.runtime import RunManager
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.runtime.runs import worker
from deerflow.runtime.runs.schemas import RunStatus

THREAD = "thread-stand-ins"
_AMBIENT = (
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_API_BASE",
    "OPENAI_PROXY",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_BASE_URL",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)


def key_of(name: str) -> str:
    return f"provider-key-of-{name}"


@pytest.fixture
def places(tmp_path, monkeypatch):
    """Rows written to a configuration file as the test says, the model providers held, and the stand-in they call."""
    from deerflow.agents.lead_agent import agent as lead_agent_module
    from deerflow.config import managed_models
    from deerflow.config.extensions_config import reset_extensions_config

    home = tmp_path / "home"
    home.mkdir()
    path = tmp_path / "config.yaml"
    extensions = tmp_path / "extensions_config.json"
    extensions.write_text('{"mcpServers": {}, "skills": {}}', encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_HOME", str(home))
    monkeypatch.setenv("DEER_FLOW_CONFIG_PATH", str(path))
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(extensions))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    for name in (*_AMBIENT, "DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", "DEER_FLOW_PRIVATE_ENDPOINTS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(managed_models, "_cache", None)
    monkeypatch.setattr(lead_agent_module, "build_tracing_callbacks", lambda: [])
    providers = load_providers(pack(tmp_path / "pack")).providers
    versions = itertools.count(1)

    with ModelProviderStandIn() as stand_in:

        def row(name: str, *, provider: str = "plain", host: str = "127.0.0.1", max_retries: int = 0, timeout: float = 5, **extra) -> dict:
            return {
                "name": name,
                "display_name": f"{name.title()} Model",
                "model_provider": provider,
                "use": "langchain_openai:ChatOpenAI",
                "model": f"model-{name}",
                "base_url": stand_in.base_url(host=host),
                "api_key": key_of(name),
                "max_retries": max_retries,
                "timeout": timeout,
                **extra,
            }

        def configure(*rows: dict, retries: int = 1, settings: dict[str, str] | None = None, **more: dict):
            """Write *rows*; *settings* names the setting each row's key is read from, as the rendered lists do; *more* adds sections."""
            document = {
                "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
                "summarization": {"enabled": False},
                "llm_call": {"retry_max_attempts": retries, "retry_base_delay_ms": 0, "retry_cap_delay_ms": 0, "burst_retry_base_delay_ms": 0},
                "models": list(rows),
                "model_policy": {"rows": [{"name": name, "setting": setting} for name, setting in (settings or {}).items()]},
                **more,
            }
            path.write_text(yaml.safe_dump(document), encoding="utf-8")
            reset_app_config()
            reset_extensions_config()
            assert company_keys.hold((), providers, version=next(versions))
            return get_app_config()

        def hold(*keys: CompanyKey):
            assert company_keys.hold(keys, providers, version=next(versions))
            return get_app_config()

        # One event loop for every run of a test, as in the Gateway: the clients keep their connections to it.
        loop = asyncio.new_event_loop()
        try:
            yield SimpleNamespace(stand_in=stand_in, row=row, configure=configure, hold=hold, monkeypatch=monkeypatch, loop=loop)
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.wait(pending))
            loop.close()
    company_keys.forget()
    reset_app_config()
    reset_extensions_config()


def lead_graph(monkeypatch, tools=()):
    """The graph a run builds through the lead agent's assembly, keeping its model, its stand-ins and its model handler."""
    import deerflow.tools as tools_module
    from deerflow.agents.lead_agent import agent as lead_agent_module

    built: dict = {}
    monkeypatch.setattr(tools_module, "get_available_tools", lambda **kwargs: [])
    monkeypatch.setattr(lead_agent_module, "create_agent", lambda **kwargs: built.update(kwargs) or kwargs)

    def factory(config):
        lead_agent_module._make_lead_agent(config, app_config=get_app_config())
        (handler,) = [middleware for middleware in built["middleware"] if isinstance(middleware, LLMErrorHandlingMiddleware)]
        return create_agent(model=built["model"], tools=list(tools), middleware=[handler], context_schema=dict)

    return factory


def run(places, name: str, *, text: str = "hello", tools=(), within: float = 60, stream=False):
    """One run of *name* through the worker, failed past *within* seconds; what it published and stored."""
    bridge = _RecordingStreamBridge()
    events = MemoryRunEventStore()
    factory = lead_graph(places.monkeypatch, tools)

    async def go():
        manager = RunManager()
        record = await manager.create(THREAD)
        await worker.run_agent(
            bridge,
            manager,
            record,
            ctx=worker.RunContext(checkpointer=InMemorySaver(), event_store=events),
            agent_factory=factory,
            graph_input={"messages": [HumanMessage(content=text)]},
            config={"configurable": {"thread_id": THREAD, "model_name": name}},
            stream_modes=["values", "custom", "messages-tuple"] if stream else ["values", "custom"],
            stream_subgraphs=False,
        )
        return record

    record = places.loop.run_until_complete(asyncio.wait_for(go(), within))
    values = [payload for event, payload in bridge.published if event == "values"]
    last = values[-1]["messages"][-1] if values else None
    stored_events = places.loop.run_until_complete(events.list_events(THREAD, record.run_id))
    return SimpleNamespace(record=record, status=record.status, published=bridge.published, events=events, stored=stored_events, last=last)


def content(message) -> str:
    return message["content"] if isinstance(message, dict) else message.content


def streamed(ran, kind: str) -> list[dict]:
    return [payload for event, payload in ran.published if event == "custom" and payload.get("type") == kind]


def stored(ran, kind: str) -> list[dict]:
    return [event for event in ran.stored if event["event_type"] == kind]


def answers(ran) -> list[dict]:
    """The assistant messages of the run's last state that carry text."""
    values = [payload for event, payload in ran.published if event == "values"]
    return [message for message in values[-1]["messages"] if message.get("type") == "ai" and message.get("content")]


# --- The client's own retries ------------------------------------------------


def test_with_a_stand_in_the_clients_own_retries_are_off(places):
    places.configure(places.row("signed", provider="signed", max_retries=2), places.row("plain", max_retries=2))
    places.stand_in.fail(key_of("signed"), **LIMIT_SIGN)

    ran = run(places, "signed")

    assert ran.status == RunStatus.success
    assert content(ran.last) == ANSWER
    # The sign is seen once, not once more for each retry the client would make; the stand-in answers.
    assert places.stand_in.keys_asked() == [key_of("signed"), key_of("plain")]


def test_a_lone_row_is_built_with_the_retries_its_client_was_given(places):
    places.configure(places.row("plain", max_retries=2))
    places.stand_in.fail(key_of("plain"), status=500, body=provider_message(MARKER), headers={"retry-after-ms": "1"})

    ran = run(places, "plain")

    assert content(ran.last) == UNANSWERED
    # One call and the client's own two retries.
    assert places.stand_in.keys_asked() == [key_of("plain")] * 3


@pytest.mark.parametrize(
    ("use", "settings", "calls_kept"),
    [
        ("langchain_anthropic:ChatAnthropic", {"max_retries": 2}, 3),
        ("langchain_google_genai:ChatGoogleGenerativeAI", {}, None),
    ],
    ids=["anthropic", "google"],
)
def test_each_family_makes_one_call_with_its_clients_retries_off(places, use, settings, calls_kept):
    entry = {name: value for name, value in places.row("other").items() if name not in ("max_retries", "timeout")}
    config = places.configure({**entry, "use": use, **settings})
    places.stand_in.fail(key_of("other"), status=500, body=provider_message(MARKER), headers={"retry-after-ms": "1", "retry-after": "0"})

    off = create_chat_model("other", app_config=config, attach_tracing=False, client_retries=False)
    with pytest.raises(Exception):
        off.invoke("hello")
    assert places.stand_in.keys_asked() == [key_of("other")]

    kept = create_chat_model("other", app_config=config, attach_tracing=False)
    if calls_kept is None:
        # Google's client counts attempts, the first included: six unless told.
        assert (kept.max_retries, off.max_retries) == (6, 1)
        return
    places.stand_in.calls.clear()
    with pytest.raises(Exception):
        kept.invoke("hello")
    assert places.stand_in.keys_asked() == [key_of("other")] * calls_kept


def test_a_class_with_its_own_retry_loop_makes_one_attempt_of_it(places, tmp_path):
    """``ClaudeChatModel`` and ``CodexChatModel`` retry inside themselves, honouring Retry-After up to a day."""
    import json

    from deerflow.models import openai_codex_provider

    auth = tmp_path / "codex-auth.json"
    auth.write_text(json.dumps({"access_token": "provider-key-of-codex", "account_id": "account-for-tests"}), encoding="utf-8")
    places.monkeypatch.setenv("CODEX_AUTH_PATH", str(auth))
    places.monkeypatch.setattr(openai_codex_provider, "CODEX_BASE_URL", places.stand_in.base_url())
    claude = {**places.row("claude"), "use": "deerflow.models.claude_provider:ClaudeChatModel", "retry_max_attempts": 3, "enable_prompt_caching": False}
    codex = {"name": "codex", "display_name": "Codex Model", "model_provider": "plain", "use": "deerflow.models.openai_codex_provider:CodexChatModel", "model": "model-codex", "retry_max_attempts": 3}
    config = places.configure(claude, codex)
    for key in (key_of("claude"), key_of("codex")):
        places.stand_in.fail(key, status=500, body=provider_message(MARKER), headers={"retry-after-ms": "1", "retry-after": "0"})

    for name in ("claude", "codex"):
        off = create_chat_model(name, app_config=config, attach_tracing=False, client_retries=False)
        kept = create_chat_model(name, app_config=config, attach_tracing=False)
        assert (off.retry_max_attempts, kept.retry_max_attempts) == (1, 3)
        places.stand_in.calls.clear()
        with pytest.raises(Exception):
            off.invoke("hello")
        assert places.stand_in.keys_asked() == [key_of(name)]
        places.stand_in.calls.clear()
        with pytest.raises(Exception):
            kept.invoke("hello")
        assert places.stand_in.keys_asked() == [key_of(name)] * 3


# --- Another model answers, and a person can see it ---------------------------


def assert_names_nothing_inside(event, places) -> None:
    """The event holds display names: no entry, key, model provider or address."""
    told = repr(event)
    assert "~" not in told
    assert "provider-key-of-" not in told and "-company-secret" not in told
    assert "'plain'" not in told and "'signed'" not in told
    assert places.stand_in.address.split(":")[0] not in told and "localhost" not in told


@pytest.mark.parametrize("pieces, exhausted", [(1, False), (5, False), (5, True)])
def test_retire_interrupted_response(places, monkeypatch, pieces, exhausted):
    from langchain_core.messages import AIMessageChunk
    from langchain_core.outputs import ChatGenerationChunk
    from langchain_openai import ChatOpenAI

    real = ChatOpenAI._astream

    async def broken(self, *args, **kwargs):
        if exhausted or self.model_name == "model-early":
            for _ in range(pieces):
                yield ChatGenerationChunk(message=AIMessageChunk(id="partial", content="stray detail"))
            raise TimeoutError("no more chunks")
        async for chunk in real(self, *args, **kwargs):
            yield chunk

    monkeypatch.setattr(ChatOpenAI, "_astream", broken)
    places.configure(places.row("early", streaming=True), places.row("alternate", streaming=True))
    ran = run(places, "early", stream=True)
    if exhausted:
        assert ran.status == RunStatus.error
        withdrawn = streamed(ran, "llm.withdrawn")
        assert len(withdrawn) >= 2 and all(event["withdrawn"] == ["partial"] for event in withdrawn)
        assert "stray detail" not in str(stored(ran, "llm.ai.response"))
        return
    assert content(ran.last) == ANSWER
    assert streamed(ran, "llm.withdrawn") == [{"type": "llm.withdrawn", "withdrawn": ["partial"]}]
    assert [event["content"]["id"] for event in stored(ran, "llm.ai.response")] == [ran.last["id"]]


def test_another_model_answers_and_the_run_says_which(places):
    places.configure(places.row("default"), places.row("asked", provider="signed"), places.row("third"))
    places.stand_in.fail(key_of("asked"), **LIMIT_SIGN)

    ran = run(places, "asked")

    assert content(ran.last) == ANSWER
    # The default stands first in the asked model's line.
    assert places.stand_in.keys_asked() == [key_of("asked"), key_of("default")]
    (event,) = streamed(ran, "llm.stand_in")
    (record,) = stored(ran, "llm.stand_in")
    assert record["category"] == "trace"
    assert record["content"] == {key: event[key] for key in ("asked", "asked_row", "answered", "reason", "message_id", "line")}
    assert record["content"] == {
        "asked": "Asked Model",
        "asked_row": "asked",
        "answered": "Default Model",
        "reason": "limit_reached",
        "message_id": ran.last["id"],
        "line": {"kind": "other_model", "asked": "Asked Model", "answered": "Default Model"},
    }
    assert ran.last["id"]
    assert_names_nothing_inside(record, places)
    assert_names_nothing_inside(event, places)

    # Next the default fails as well: the third row answers.
    places.stand_in.calls.clear()
    places.stand_in.fail(key_of("default"), status=503, body=provider_message(MARKER))
    ran = run(places, "asked")
    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("asked"), key_of("default"), key_of("third")]
    (record,) = stored(ran, "llm.stand_in")
    assert record["content"]["answered"] == "Third Model" and record["content"]["reason"] == "limit_reached"


def listed_to(ran, role: str) -> list[dict]:
    """The run's events as the Gateway's event list gives them to a signed-in person of *role*."""
    from uuid import uuid4

    from _router_auth_helpers import make_authed_test_app
    from fastapi.testclient import TestClient

    from app.gateway.auth.models import User
    from app.gateway.routers import thread_runs

    app = make_authed_test_app(user_factory=lambda: User(email="person@example.com", password_hash="x", system_role=role, id=uuid4()))
    app.include_router(thread_runs.router)
    app.state.run_event_store = ran.events
    with TestClient(app) as client:
        return client.get(f"/api/threads/{THREAD}/runs/{ran.record.run_id}/events").json()


def test_a_reply_by_the_same_model_on_its_second_key_leaves_the_person_nothing_of_the_first(places, caplog):
    places.configure(places.row("asked", provider="signed"), places.row("other"))
    places.hold(CompanyKey(id="co", sequence=1, provider="signed", address="https://api.openai.com/v1", key="co-company-secret", models=("model-asked",)))
    places.stand_in.fail(key_of("asked"), **LIMIT_SIGN)

    with caplog.at_level("WARNING", logger="deerflow.agents.middlewares.model_switch_middleware"):
        ran = run(places, "asked")

    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("asked"), "co-company-secret"]
    assert streamed(ran, "llm.stand_in") == [] and stored(ran, "llm.stand_in") == []
    # The person's list of the run's events holds nothing of the key that failed.
    told = listed_to(ran, "user")
    assert [event for event in told if event["event_type"] == "llm.error"] == []
    assert "limit_reached" not in repr(told) and "'signed'" not in repr(told)
    # The journal keeps the failure, the administrator reads it, and the log has it.
    (failure,) = stored(ran, "llm.error")
    assert failure["content"] == "limit_reached"
    assert [event["event_type"] for event in listed_to(ran, "admin")].count("llm.error") == 1
    assert any(record.getMessage().startswith("Model call to asked failed") for record in caplog.records)


def test_a_lone_keys_failure_before_a_stand_in_stays_in_the_persons_list(places):
    places.configure(places.row("asked", provider="signed"), places.row("other"))
    places.stand_in.fail(key_of("asked"), **LIMIT_SIGN)

    ran = run(places, "asked")

    assert content(ran.last) == ANSWER and stored(ran, "llm.stand_in")
    # Both readers see the attempt. Only the operator sees the diagnosis.
    told = [event for event in listed_to(ran, "user") if event["event_type"] == "llm.error"]
    assert [event["content"] for event in told] == ["did_not_answer"]
    assert [event["content"] for event in listed_to(ran, "admin") if event["event_type"] == "llm.error"] == ["limit_reached"]


def test_of_two_keys_that_failed_only_the_last_of_the_model_is_left_to_the_person(places):
    places.configure(places.row("asked", provider="signed"), places.row("other"))
    places.hold(CompanyKey(id="co", sequence=1, provider="signed", address="https://api.openai.com/v1", key="co-company-secret", models=("model-asked",)))
    places.stand_in.fail(key_of("asked"), **LIMIT_SIGN)
    places.stand_in.fail("co-company-secret", **LIMIT_SIGN)

    ran = run(places, "asked")

    assert places.stand_in.keys_asked() == [key_of("asked"), "co-company-secret", key_of("other")]
    # Each failure is decided when it is written: the first had the model's next key behind it.
    assert len(stored(ran, "llm.error")) == 2
    assert [event["event_type"] for event in listed_to(ran, "user")].count("llm.error") == 1
    assert [event["event_type"] for event in listed_to(ran, "admin")].count("llm.error") == 2


def test_a_stand_in_answered_through_its_second_key_leaves_the_person_nothing_of_its_first(places):
    places.configure(places.row("asked", provider="signed"), places.row("other", provider="signed"))
    places.hold(CompanyKey(id="co", sequence=1, provider="signed", address="https://api.openai.com/v1", key="co-company-secret", models=("model-other",)))
    places.stand_in.fail(key_of("asked"), **LIMIT_SIGN)
    places.stand_in.fail(key_of("other"), **LIMIT_SIGN)

    ran = run(places, "asked")

    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("asked"), key_of("other"), "co-company-secret"]
    # The person reads why the model asked did not answer, and nothing of the stand-in's key before its next one.
    assert len(stored(ran, "llm.error")) == 2
    assert [event["event_type"] for event in listed_to(ran, "user")].count("llm.error") == 1
    assert [event["event_type"] for event in listed_to(ran, "admin")].count("llm.error") == 2


def test_an_answer_without_an_id_is_given_one_for_the_event(places):
    from langchain.agents.middleware.types import ModelResponse
    from langchain_core.messages import AIMessage

    from deerflow.agents.middlewares.model_switch_middleware import ModelSwitchMiddleware

    config = places.configure(places.row("asked", provider="signed"), places.row("other"))
    handler = ModelSwitchMiddleware(app_config=config, primary_model_name="asked", fallback_models=[SimpleNamespace(name="other", model=object())])
    reply = AIMessage(content=ANSWER)
    assert not reply.id

    event = handler._switch_stand_in_event(SimpleNamespace(runtime=None), ModelResponse(result=[reply]), (0, "other"))

    assert event["answered"] == "Other Model"
    assert reply.id and event["message_id"] == reply.id


def test_the_active_place_is_sticky_across_tool_turns(places):
    from langchain_core.tools import tool

    @tool
    def look() -> str:
        """Look something up."""
        return "looked"

    places.configure(places.row("asked", provider="signed"), places.row("other"))
    places.stand_in.fail(key_of("asked"), **LIMIT_SIGN)
    places.stand_in.answer(key_of("other"), tool="look")

    ran = run(places, "asked", tools=[look])

    assert content(ran.last) == ANSWER
    # The key at its limit is not asked again in the run: the model after the tool's result is the stand-in.
    assert places.stand_in.keys_asked() == [key_of("asked"), key_of("other"), key_of("other")]
    # Each answer by the stand-in is named, by its own message.
    events = stored(ran, "llm.stand_in")
    assert len(events) == 2 and len({event["content"]["message_id"] for event in events}) == 2


def test_a_later_calls_rejection_keeps_the_class_of_the_asked_models_own_provider_not_a_joined_key(places, tmp_path):
    from langchain_core.tools import tool

    @tool
    def look() -> str:
        """Look something up."""
        return "looked"

    places.configure(places.row("asked", provider="signed"), places.row("other"))
    providers = load_providers(pack(tmp_path / "joined-pack")).providers
    plain = providers["plain"].model_copy(update={"same_as": {"asked-alt": "signed:model-asked"}})
    joined = CompanyKey(id="co-plain", sequence=1, provider="plain", address=places.stand_in.base_url(), key="co-plain-company-secret", models=("asked-alt",), own_address=False)
    assert company_keys.hold((joined,), {**providers, "plain": plain}, version=990)
    # The model's own key reaches its limit; the joined key, another company's and so a stand-in's, is refused.
    places.stand_in.fail(key_of("asked"), **LIMIT_SIGN)
    places.stand_in.fail("co-plain-company-secret", status=401, body=provider_message(MARKER, code="invalid_api_key"))
    places.stand_in.answer(key_of("other"), tool="look", times=1)
    places.stand_in.fail(key_of("other"), status=400, body=provider_message(MARKER, code="bad_request"))

    ran = run(places, "asked", tools=[look])

    assert places.stand_in.keys_asked() == [key_of("asked"), "co-plain-company-secret", key_of("other"), key_of("other")]
    # As in one call: the class is the one the asked model's own provider gave, not the joined key's.
    assert (content(ran.last), ran.last["additional_kwargs"]["error_reason"]) == (UNANSWERED, "limit_reached")


def test_a_stand_ins_rejection_in_a_later_call_keeps_the_class_the_asked_model_left_with(places):
    from langchain_core.tools import tool

    @tool
    def look() -> str:
        """Look something up."""
        return "looked"

    places.configure(places.row("asked", provider="signed"), places.row("other", provider="signed"))
    places.stand_in.fail(key_of("asked"), **LIMIT_SIGN)
    places.stand_in.answer(key_of("other"), tool="look", times=1)
    places.stand_in.fail(key_of("other"), status=400, body=provider_message(MARKER, code="bad_request"))

    ran = run(places, "asked", tools=[look])

    # After the tool's result the run calls the stand-in, which rejects: no model is named, and the
    # message and the run carry what the asked model left with, its limit.
    assert places.stand_in.keys_asked() == [key_of("asked"), key_of("other"), key_of("other")]
    assert (content(ran.last), ran.last["additional_kwargs"]["error_reason"]) == (UNANSWERED, "limit_reached")
    assert [event["content"] for event in stored(ran, "run.error")] == ["limit_reached"]
    assert getattr(ran.record, "stop_reason", None) == "model_refused"


@pytest.mark.parametrize("status", [400, 413, 422])
def test_a_rejection_by_another_model_asks_the_next(places, status):
    places.configure(places.row("asked", provider="signed"), places.row("second"), places.row("third"))
    places.stand_in.fail(key_of("asked"), **LIMIT_SIGN)
    places.stand_in.fail(key_of("second"), status=status, body=provider_message(MARKER, code="bad_request"))

    ran = run(places, "asked")

    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("asked"), key_of("second"), key_of("third")]

    # The third model refuses the message as well. The model asked reached its limit and did not refuse
    # it, so no model is named: the reply says no model can answer, with the asked model's class.
    places.stand_in.calls.clear()
    places.stand_in.fail(key_of("third"), status=422, body=provider_message(MARKER, code="bad_request"))
    ran = run(places, "asked")
    assert (content(ran.last), ran.last["additional_kwargs"]["error_reason"]) == (UNANSWERED, "limit_reached")
    assert places.stand_in.keys_asked() == [key_of("asked"), key_of("second"), key_of("third")]


# --- Keys and addresses across a line -----------------------------------------------


@pytest.mark.parametrize("sign", ["limit", "signed-403", "plain-401"])
def test_a_key_found_unusable_is_not_called_again_through_any_row(places, monkeypatch, sign):
    provider = "plain" if sign == "plain-401" else "signed"
    shared = [places.row(f"r{n}", provider=provider, api_key="shared-provider-key") for n in range(1, 10)]
    settings = {f"r{n}": "SHARED_KEY" for n in range(1, 10)}
    places.configure(*shared, places.row("other"), settings={**settings, "other": "OTHER_KEY"})
    failure = {"limit": LIMIT_SIGN, "signed-403": REFUSAL_SIGN, "plain-401": {"status": 401, "body": provider_message(MARKER, code="invalid_api_key")}}[sign]
    places.stand_in.fail("shared-provider-key", **failure)

    ran = run(places, "r1")

    assert content(ran.last) == ANSWER
    # The key is called once; the eight other rows that carry it are not called at all.
    assert places.stand_in.keys_asked() == ["shared-provider-key", key_of("other")]
    if sign != "limit":
        return

    # When _may_stand_in refuses the other key's first row, its second row carries that key.
    from deerflow.config import company_keys as merge

    places.configure(*shared, places.row("other"), places.row("other-two", api_key=key_of("other")), settings={**settings, "other": "OTHER_KEY", "other-two": "OTHER_KEY"})
    offered = merge._may_stand_in
    monkeypatch.setattr(merge, "_may_stand_in", lambda config, entry: entry != "other" and offered(config, entry))
    places.hold()
    places.stand_in.calls.clear()
    ran = run(places, "r1")
    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == ["shared-provider-key", key_of("other")]
    assert [call.model for call in places.stand_in.calls] == ["model-r1", "model-other-two"]


def test_a_crowded_address_caps_later_places_at_one_attempt(places):
    places.configure(places.row("first"), places.row("second"), places.row("third"), places.row("fourth"), places.row("far", host="localhost"), retries=3)
    for name in ("first", "second", "third", "fourth"):
        places.stand_in.fail(key_of(name), status=503, body=provider_message(MARKER))

    ran = run(places, "first")

    assert content(ran.last) == ANSWER
    # DeerFlow's three attempts for the first two; once for each other model at that address;
    # then the far row answers.
    assert places.stand_in.keys() == {key_of("first"): 3, key_of("second"): 3, key_of("third"): 1, key_of("fourth"): 1, key_of("far"): 1}
    assert places.stand_in.addresses()[f"localhost:{places.stand_in.address.split(':')[1]}"] == 1


def test_two_keys_of_one_row_count_once_at_a_crowded_address(places):
    # The first row has a second key there: when both give up, that is one model, not two.
    places.configure(places.row("first"), places.row("second"), places.row("third"), places.row("far", host="localhost"), retries=3)
    places.hold(CompanyKey(id="co", sequence=1, provider="plain", address="https://api.openai.com/v1", key="co-company-secret", models=("model-first",)))
    for key in (key_of("first"), "co-company-secret", key_of("second"), key_of("third")):
        places.stand_in.fail(key, status=503, body=provider_message(MARKER))

    ran = run(places, "first")

    assert content(ran.last) == ANSWER
    # Both keys of the first row are one model given up, so the second row still gets DeerFlow's
    # three attempts; after it two models have given up there, so the third is tried once; the far row answers.
    assert places.stand_in.keys() == {key_of("first"): 3, "co-company-secret": 3, key_of("second"): 3, key_of("third"): 1, key_of("far"): 1}


def test_a_place_passed_over_for_its_open_circuit_is_not_counted_at_its_address(places):
    """DeerFlow moves past a stand-in whose circuit is open without calling it: that model did not fail there."""
    rows = [places.row(name) for name in ("first", "second", "third", "fourth")]
    places.configure(*rows, places.row("far", host="localhost"), retries=3, circuit_breaker={"failure_threshold": 1, "recovery_timeout_sec": 600})
    for name in ("first", "third", "fourth"):
        places.stand_in.fail(key_of(name), status=503, body=provider_message(MARKER))
    opened: list[LLMErrorHandlingMiddleware] = []
    original = LLMErrorHandlingMiddleware.__init__

    def keep(self, *args, **kwargs):
        original(self, *args, **kwargs)
        # The second row's circuit opened by an earlier failure in this process.
        self._record_failure("second")
        opened.append(self)

    places.monkeypatch.setattr(LLMErrorHandlingMiddleware, "__init__", keep)

    ran = run(places, "first")

    assert opened
    assert content(ran.last) == ANSWER
    # Only the first and the third gave up at the shared address before the fourth: the third keeps DeerFlow's attempts.
    assert places.stand_in.keys() == {key_of("first"): 3, key_of("third"): 3, key_of("fourth"): 1, key_of("far"): 1}


# --- Silence and waits -----------------------------------------------------------


@pytest.fixture
def quick(monkeypatch):
    """The limit for an answer's first piece, shrunk so a test waits a fraction of a second."""
    from deerflow.agents.middlewares import model_switch_middleware

    monkeypatch.setattr(model_switch_middleware, "FIRST_PIECE_SECONDS", 0.3)
    return 0.3


def test_silence_gives_one_attempt_and_later_places_the_first_piece_limit(places, quick):
    # Every client is given max_retries=2; r1 and the last row time out quickly, the middle rows slowly.
    rows = [places.row("r1", timeout=0.5, max_retries=2), places.row("r2", timeout=5, max_retries=2), places.row("r3", timeout=5, max_retries=2), places.row("r4", timeout=1, max_retries=2)]
    places.configure(*rows, retries=3)
    places.stand_in.silent()

    ran = run(places, "r1")

    assert content(ran.last) == UNANSWERED
    # One call for the first row and one for each after it: no client retries, no DeerFlow retries.
    assert places.stand_in.keys() == {key_of(f"r{n}"): 1 for n in range(1, 5)}
    calls = places.stand_in.calls
    # The middle places waited for a first piece, not for their own limit; the last, with nothing behind it, for its own.
    assert all(later.at - earlier.at < 2.5 for earlier, later in itertools.pairwise(calls))
    assert calls[-1].at - calls[0].at < 4


class Events:
    """The custom events and the answer pieces a synchronous run's callbacks see."""

    def __init__(self):
        from langchain_core.callbacks import BaseCallbackHandler

        seen: list[tuple[str, dict]] = []
        tokens: list[str] = []

        class Handler(BaseCallbackHandler):
            def on_custom_event(self, name, data, **kwargs):
                seen.append((name, data))

            def on_llm_new_token(self, token, **kwargs):
                tokens.append(token)

        self.seen, self.tokens, self.handler = seen, tokens, Handler()


def invoke(places, name: str, *, run_id: str, callbacks=()):
    """One synchronous run of *name*, outside the worker: the graph's own ``invoke``."""
    graph = lead_graph(places.monkeypatch)({"configurable": {"thread_id": THREAD, "model_name": name}})
    return graph.invoke({"messages": [HumanMessage(content="hello")]}, {"callbacks": list(callbacks)}, context={"thread_id": THREAD, "run_id": run_id})


def google_row(places, name: str) -> dict:
    """A row whose client is Google's, at the stand-in's address."""
    entry = {field: value for field, value in places.row(name).items() if field not in ("max_retries", "timeout")}
    return {**entry, "use": "langchain_google_genai:ChatGoogleGenerativeAI"}


def test_after_silence_a_place_must_start_its_answer_within_the_limit(places, quick):
    places.configure(places.row("r1", timeout=0.5), places.row("thinking", timeout=5), places.row("prompt", timeout=5))
    places.stand_in.silent(key_of("r1"))
    # A reasoning model before its first piece: the headers come at once, the first piece after a second.
    places.stand_in.answer(key_of("thinking"), first_after=1.0)

    ran = run(places, "r1")

    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("r1"), key_of("thinking"), key_of("prompt")]
    # The middle place was asked for a stream, to be watched; the last, with nothing behind it, as its row is set.
    assert [call.stream for call in places.stand_in.calls] == [False, True, False]
    (event,) = stored(ran, "llm.stand_in")
    assert event["content"]["answered"] == "Prompt Model" and event["content"]["reason"] == "did_not_answer"


def slow_start(places, key: str, *, tool: str | None = None) -> None:
    """*key* says nothing to its first call (with *tool*, calls it at once next); later calls start their answer after 0.8 s."""
    places.stand_in.silent(key, times=1)
    if tool:
        places.stand_in.answer(key, tool=tool, times=1)
    places.stand_in.answer(key, first_after=0.8)


@pytest.mark.parametrize("setting", ["", "streaming"])
def test_with_no_place_left_a_retry_after_silence_has_its_rows_own_limit(places, quick, setting):
    places.configure(places.row("alone", timeout=1.5, **({"streaming": True} if setting else {})), retries=2)
    slow_start(places, key_of("alone"))

    ran = run(places, "alone")

    # The second attempt has nothing behind it, so it is not cut at the first piece limit.
    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("alone")] * 2


def test_with_no_place_left_a_retry_after_silence_has_its_rows_own_limit_on_the_sync_path(places, quick):
    places.configure(places.row("alone", timeout=1.5), retries=2)
    slow_start(places, key_of("alone"))

    state = invoke(places, "alone", run_id="run-alone-sync")

    assert state["messages"][-1].content == ANSWER
    assert places.stand_in.keys_asked() == [key_of("alone")] * 2


def test_a_final_stand_in_behind_a_silent_row_has_its_rows_own_limit(places, quick):
    places.configure(places.row("r1", timeout=0.5), places.row("r2", timeout=5), retries=1)
    places.stand_in.silent(key_of("r1"))
    places.stand_in.answer(key_of("r2"), first_after=0.8)

    ran = run(places, "r1")

    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("r1"), key_of("r2")]


def test_a_later_turn_of_a_lone_row_after_silence_has_its_rows_own_limit(places, quick):
    from langchain_core.tools import tool

    @tool
    def look() -> str:
        """Look something up."""
        return "looked"

    places.configure(places.row("alone", timeout=1.5), retries=2)
    slow_start(places, key_of("alone"), tool="look")

    ran = run(places, "alone", tools=[look])

    # Silent, then a tool call at once, then after the tool's result an answer that starts at 0.8 s.
    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("alone")] * 3


@pytest.mark.parametrize("path", ["async", "sync"])
def test_a_wait_for_a_pacing_slot_is_not_counted_as_silence(places, quick, path):
    import uuid

    paced = {"requests_per_minute": 60, "group": f"paced-{uuid.uuid4().hex[:8]}"}
    places.configure(places.row("r1", timeout=0.5, request_admission=paced), places.row("r2", timeout=5, request_admission=paced), places.row("r3", timeout=5))
    places.stand_in.silent(key_of("r1"))

    if path == "async":
        answered = run(places, "r1").last
    else:
        answered = invoke(places, "r1", run_id=f"run-paced-{uuid.uuid4().hex[:8]}")["messages"][-1]

    # r2 waits about half a second for its slot after r1's call ends: its 0.3 s start at the first piece
    # comes after that, so r2 is called and answers at once.
    assert content(answered) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("r1"), key_of("r2")]
    first, second = places.stand_in.calls
    assert second.at - first.at >= 0.9


def test_an_opening_chunk_without_content_does_not_count_as_a_start(places, quick):
    places.configure(places.row("r1", timeout=0.5), places.row("opens", timeout=5), places.row("prompt", timeout=5))
    places.stand_in.silent(key_of("r1"))
    # The headers and a chunk with the role alone at once, as OpenAI's streams open; the text after a second.
    places.stand_in.answer(key_of("opens"), text="words too late", first_after=1.0, empty_first=True)

    ran = run(places, "r1")

    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("r1"), key_of("opens"), key_of("prompt")]


def test_a_piece_counts_as_a_start_only_when_it_carries_content():
    from langchain_core.messages import AIMessageChunk
    from langchain_core.outputs import ChatGenerationChunk

    from deerflow.agents.middlewares.model_switch_middleware import _carries_content

    def chunk(**fields):
        return ChatGenerationChunk(message=AIMessageChunk(**{"content": "", **fields}))

    assert not _carries_content(chunk())
    assert not _carries_content(chunk(content=[]))
    assert not _carries_content(chunk(content=[{"type": "text", "text": ""}]))
    assert not _carries_content(None)
    assert _carries_content(chunk(content="a"))
    assert _carries_content(chunk(content=[{"type": "text", "text": "a"}]))
    assert _carries_content(chunk(content=[{"type": "thinking", "thinking": "hm"}]))
    assert _carries_content(chunk(additional_kwargs={"reasoning_content": "hm"}))
    assert _carries_content(chunk(tool_call_chunks=[{"name": "look", "args": "", "id": "call-1", "index": 0}]))
    # A stream event: a message's start is not a piece; a block's delta with text, reasoning or data is.
    assert not _carries_content({"event": "message-start"})
    assert not _carries_content({"event": "content-block-delta", "delta": {"type": "text-delta", "text": ""}})
    assert _carries_content({"event": "content-block-delta", "delta": {"type": "text-delta", "text": "a"}})
    assert _carries_content({"event": "content-block-delta", "delta": {"type": "reasoning-delta", "reasoning": "hm"}})
    assert _carries_content({"event": "content-block-start", "content": {"type": "tool_call_chunk", "name": "look"}})


def test_after_silence_a_place_must_start_its_answer_within_the_limit_on_the_sync_path(places, quick):
    places.configure(places.row("r1", timeout=0.5), places.row("thinking", timeout=5), places.row("prompt", timeout=5))
    places.stand_in.silent(key_of("r1"))
    places.stand_in.answer(key_of("thinking"), first_after=1.0)
    events = Events()

    state = invoke(places, "r1", run_id="run-sync-silence", callbacks=[events.handler])

    assert state["messages"][-1].content == ANSWER
    assert places.stand_in.keys_asked() == [key_of("r1"), key_of("thinking"), key_of("prompt")]
    # The place cut off is known as that place: the answer is another model's.
    assert [(name, data["answered"]) for name, data in events.seen] == [("llm.stand_in", "Prompt Model")]


@pytest.mark.parametrize("family", ["openai", "google"])
def test_a_cut_off_call_is_recorded_as_silence(places, quick, family, caplog):
    slow = places.row("slow", timeout=5) if family == "openai" else google_row(places, "slow")
    places.configure(places.row("r1", timeout=0.5), slow, places.row("next", timeout=5))
    places.stand_in.silent(key_of("r1"))
    places.stand_in.answer(key_of("slow"), first_after=1.0)

    with caplog.at_level("WARNING", logger="deerflow.agents.middlewares.model_switch_middleware"):
        ran = run(places, "r1")

    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("r1"), key_of("slow"), key_of("next")]
    # The journal records the cut call as did_not_answer; the log calls it silence, the provider's
    # line, not a fault of the code (silence also logs its type and frames).
    assert [event["content"] for event in stored(ran, "llm.error")] == ["did_not_answer", "did_not_answer"]
    lines = [record.getMessage() for record in caplog.records if record.getMessage().startswith("Model call to slow")]
    assert len(lines) == 1 and lines[0].startswith("Model call to slow failed (no answer") and "The model provider said: nothing" in lines[0]


@pytest.mark.parametrize(
    ("family", "path"),
    [("openai", "async"), ("openai", "sync"), ("openai streaming", "async"), ("google", "async"), ("google", "sync")],
)
def test_a_pause_after_the_first_piece_does_not_cut_the_answer(places, quick, family, path):
    slow = {"openai": places.row("slow", timeout=5), "openai streaming": places.row("slow", timeout=5, streaming=True), "google": google_row(places, "slow")}[family]
    places.configure(places.row("r1", timeout=0.5), slow, places.row("next", timeout=5))
    places.stand_in.silent(key_of("r1"))
    # The first piece at once, then a pause three times the limit before the rest.
    places.stand_in.answer(key_of("slow"), gap_after_first=3 * quick)

    if path == "async":
        answer = content(run(places, "r1").last)
    else:
        answer = invoke(places, "r1", run_id="run-gap-after-first").get("messages")[-1].content

    assert answer == ANSWER
    assert places.stand_in.keys_asked() == [key_of("r1"), key_of("slow")]


def test_a_late_first_piece_after_the_cut_reaches_no_one(places, quick):
    # A spare row behind the one that answers, so that one is watched too and streams its answer.
    places.configure(places.row("r1", timeout=0.5), places.row("thinking", timeout=5), places.row("prompt", timeout=5), places.row("spare", timeout=5))
    places.stand_in.silent(key_of("r1"))
    places.stand_in.answer(key_of("thinking"), text="words too late", first_after=1.0)
    events = Events()

    state = invoke(places, "r1", run_id="run-late-piece", callbacks=[events.handler])
    # On the synchronous path, a call that was given up keeps running until a piece arrives; wait past that.
    import time

    time.sleep(1.5)

    assert state["messages"][-1].content == ANSWER
    assert "".join(events.tokens) == ANSWER
    assert all(message.content != "words too late" for message in state["messages"])


def test_sync_calls_still_running_after_their_cut_bound_the_watching(places, quick, monkeypatch):
    from deerflow.agents.middlewares import model_switch_middleware

    monkeypatch.setattr(model_switch_middleware, "MAX_CUT_SYNC_CALLS", 1, raising=False)
    rows = [places.row("r1", timeout=0.5), places.row("slow", timeout=5), places.row("later", timeout=5), places.row("prompt", timeout=5), places.row("spare", timeout=5)]
    places.configure(*rows)
    places.stand_in.silent(key_of("r1"))
    places.stand_in.answer(key_of("slow"), first_after=1.0)
    places.stand_in.answer(key_of("later"), text="later answer", first_after=1.0)

    state = invoke(places, "r1", run_id="run-cut-bound")

    # The slow call is cut but still runs in its thread when the next starts: at the bound, that one is not watched.
    assert state["messages"][-1].content == "later answer"
    assert places.stand_in.keys_asked() == [key_of("r1"), key_of("slow"), key_of("later")]


def test_a_client_that_sends_its_reply_whole_is_never_cut(tmp_path, monkeypatch):
    """Codex's client sends its whole answer at once: after a silence, it is not cut off before it."""
    import json

    from langchain_openai import ChatOpenAI

    from deerflow.agents.middlewares.model_switch_middleware import _streams
    from deerflow.models.openai_codex_provider import CodexChatModel

    auth = tmp_path / "auth.json"
    auth.write_text(json.dumps({"access_token": "codex-token-for-tests", "account_id": "account-for-tests"}), encoding="utf-8")
    monkeypatch.setenv("CODEX_AUTH_PATH", str(auth))
    openai = ChatOpenAI(model="model-x", api_key="provider-key-of-x", base_url="http://127.0.0.1:9/v1")

    assert _streams(openai, tools=False, async_api=True) and _streams(openai, tools=True, async_api=False)
    assert not _streams(CodexChatModel(model="model-x"), tools=False, async_api=True)
    assert not _streams(openai.model_copy(update={"disable_streaming": True}), tools=False, async_api=True)
    assert not _streams(openai.model_copy(update={"disable_streaming": "tool_calling"}), tools=True, async_api=True)


def test_the_first_piece_limit_stays_at_the_silent_address(places, quick):
    places.configure(places.row("r1", timeout=0.5), places.row("r2", timeout=5), places.row("far", host="localhost"))
    places.stand_in.silent(key_of("r1"))
    places.stand_in.silent(key_of("r2"))
    # At another address a slow first piece is waited for.
    places.stand_in.answer(key_of("far"), first_after=1.0)

    ran = run(places, "r1")

    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("r1"), key_of("r2"), key_of("far")]
    _, second, third = places.stand_in.calls
    assert third.address.startswith("localhost:")
    # The second row, at the silent address, was given the first piece limit and not its own five seconds.
    assert third.at - second.at < 2.5


@pytest.mark.parametrize("paced", [False, True], ids=["unpaced", "paced"])
def test_after_silence_a_text_only_stand_in_gets_no_image(places, quick, paced):
    """In the lead agent's own order of middlewares, the place called is the one whose capabilities apply, paced or not."""
    import uuid

    import deerflow.tools as tools_module
    from deerflow.agents.lead_agent import agent as lead_agent_module
    from deerflow.agents.middlewares.model_content_compatibility_middleware import ModelContentCompatibilityMiddleware

    pacing = {"request_admission": {"requests_per_minute": 60, "group": f"paced-{uuid.uuid4().hex[:8]}"}} if paced else {}
    # A spare row behind the text-only one, so that one is watched for its first piece.
    places.configure(places.row("r1", timeout=0.5, supports_vision=True, **pacing), places.row("text", timeout=5, supports_vision=False, **pacing), places.row("spare", timeout=5))
    places.stand_in.silent(key_of("r1"))
    built: dict = {}
    places.monkeypatch.setattr(tools_module, "get_available_tools", lambda **kwargs: [])
    places.monkeypatch.setattr(lead_agent_module, "create_agent", lambda **kwargs: built.update(kwargs) or kwargs)
    lead_agent_module._make_lead_agent({"configurable": {"thread_id": THREAD, "model_name": "r1"}}, app_config=get_app_config())
    kept = [middleware for middleware in built["middleware"] if isinstance(middleware, (LLMErrorHandlingMiddleware, ModelContentCompatibilityMiddleware))]
    assert isinstance(kept[0], LLMErrorHandlingMiddleware)
    graph = create_agent(model=built["model"], tools=[], middleware=kept, context_schema=dict)
    image = HumanMessage(content=[{"type": "text", "text": "look"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}])

    state = graph.invoke({"messages": [image]}, context={"thread_id": THREAD, "run_id": "run-vision-after-silence"})

    assert state["messages"][-1].content == ANSWER
    first, second = places.stand_in.calls
    assert (first.key, second.key) == (key_of("r1"), key_of("text"))
    assert "image_url" in repr(first.body["messages"]) and "image_url" not in repr(second.body["messages"])


def test_retry_after_over_long_wait_ms_ends_attempts_with_a_place_left(places):
    places.configure(places.row("asked"), places.row("other"), retries=3)
    # A 429 with no limit sign and no quota code, asking to be waited for an hour.
    places.stand_in.fail(key_of("asked"), status=429, body=provider_message(MARKER), headers={"Retry-After": "3600"})

    # Bounded: waiting out the hour fails the test instead of hanging it.
    ran = run(places, "asked", within=20)

    assert content(ran.last) == ANSWER
    first, second = places.stand_in.calls
    assert (first.key, second.key) == (key_of("asked"), key_of("other"))
    assert second.at - first.at < 10


def test_a_lone_row_waits_no_longer_than_last_wait_ms(places, monkeypatch):
    from deerflow.agents.middlewares import model_switch_middleware

    monkeypatch.setattr(model_switch_middleware, "LAST_WAIT_MS", 200)
    places.configure(places.row("alone"), retries=2)
    places.stand_in.fail(key_of("alone"), status=429, body=provider_message(MARKER), headers={"Retry-After": "3600"})

    ran = run(places, "alone", within=20)

    assert content(ran.last) == UNANSWERED
    first, second = places.stand_in.calls
    assert 0.2 <= second.at - first.at < 5


# --- What a run found -----------------------------------------------------------


def test_what_a_run_found_lasts_until_it_ends(places, monkeypatch):
    from deerflow.agents.middlewares import model_switch_middleware
    from deerflow.models import run_findings

    found = {}

    def recording(run, where=None):
        findings = run_findings.findings_for(run, where)
        found[run] = findings
        return findings

    monkeypatch.setattr(model_switch_middleware, "findings_for", recording)
    places.configure(places.row("asked", provider="signed"), places.row("other"))
    places.stand_in.fail(key_of("asked"), **LIMIT_SIGN)

    ran = run(places, "asked")

    assert content(ran.last) == ANSWER
    # The run learned that the key reached its limit; after the run, that is forgotten.
    assert list(found) == [ran.record.run_id]
    assert list(found[ran.record.run_id].keys.values()) == ["limit_reached"]
    assert ran.record.run_id not in run_findings.tracked_runs()


@pytest.fixture
def executor_module(monkeypatch):
    """The production subagent executor: the test configuration installs a stub of it."""
    import importlib.util
    import sys
    from pathlib import Path

    import deerflow.subagents as package

    spec = importlib.util.spec_from_file_location("_stand_in_subagent_executor", Path(package.__file__).with_name("executor.py"))
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    yield module
    module._shutdown_isolated_subagent_loop()


def subagent(places, executor_module, model: str, run_id: str):
    """A subagent of the run *run_id* on *model*, run to its end."""
    from deerflow.subagents.config import SubagentConfig

    executor = executor_module.SubagentExecutor(
        config=SubagentConfig(name="writer", description="Writes", skills=[]),
        tools=[],
        parent_model=model,
        app_config=get_app_config(),
        thread_id=THREAD,
        user_id="user-1",
        run_id=run_id,
    )
    result = places.loop.run_until_complete(executor._aexecute("Write it"))
    assert result.status == executor_module.SubagentStatus.COMPLETED, result.error
    return result


def test_a_subagent_reads_its_parents_findings_by_run_id(places, executor_module):
    shared = {"provider": "signed", "api_key": "shared-provider-key"}
    places.configure(places.row("s1", **shared), places.row("s2", **shared), places.row("other"), settings={"s1": "SHARED_KEY", "s2": "SHARED_KEY", "other": "OTHER_KEY"})
    places.stand_in.fail("shared-provider-key", **LIMIT_SIGN)

    # The run finds the key at its limit; another model answers it.
    state = invoke(places, "s1", run_id="run-with-subagent")
    assert state["messages"][-1].content == ANSWER
    assert places.stand_in.keys_asked() == ["shared-provider-key", key_of("other")]

    # A subagent of that run asks s2, which uses the same key.
    result = subagent(places, executor_module, "s2", "run-with-subagent")

    # The subagent sent nothing through the shared key: the server's log shows only the other key again.
    assert places.stand_in.keys_asked() == ["shared-provider-key", key_of("other"), key_of("other")]
    # It kept the event that another model answered, for its parent's run events.
    assert [{field: event[field] for field in ("asked", "answered", "reason")} for event in result.stand_ins] == [{"asked": "S2 Model", "answered": "Other Model", "reason": "limit_reached"}]
    assert result.stand_ins[0]["message_id"] == result.ai_messages[-1]["id"]
    assert result.stand_ins[0]["asked_row"] == "s2"
    assert "line" not in result.stand_ins[0]
    from deerflow.models.run_findings import findings_for

    findings = findings_for("run-with-subagent")
    assert [item["subagent"] for item in findings.answers] == [False, True]
    assert findings.answers[-1]["message_id"] == result.ai_messages[-1]["id"]
    assert findings.answers[-1]["row"] == "other"
    assert findings.stand_ins[-1]["subagent"] is True


def test_a_subagents_model_is_built_without_its_clients_retries_when_a_stand_in_may_answer(places, executor_module):
    places.configure(places.row("signed", provider="signed", max_retries=2), places.row("plain", max_retries=2))
    places.stand_in.fail(key_of("signed"), **LIMIT_SIGN)

    subagent(places, executor_module, "signed", "run-subagent-retries")

    # The sign is seen once: the client did not retry it before the handler asked the stand-in.
    assert places.stand_in.keys_asked() == [key_of("signed"), key_of("plain")]


def test_a_subagent_after_its_run_ended_leaves_no_findings_behind(places, executor_module):
    from deerflow.models import run_findings

    places.configure(places.row("signed", provider="signed"), places.row("plain"))
    places.stand_in.fail(key_of("signed"), **LIMIT_SIGN)
    run_findings.release_findings("run-ended")

    subagent(places, executor_module, "signed", "run-ended")

    # It still learned within its own call, so the stand-in answered; nothing is kept for the ended run.
    assert places.stand_in.keys_asked() == [key_of("signed"), key_of("plain")]
    assert "run-ended" not in run_findings.tracked_runs()


def test_findings_of_a_run_already_released_are_not_kept_again():
    from deerflow.models import run_findings

    run_findings.findings_for("run-released").found_key(("company", "k"), "limit_reached")
    run_findings.release_findings("run-released")

    late = run_findings.findings_for("run-released")

    assert late.keys == {}
    assert "run-released" not in run_findings.tracked_runs()


def test_a_run_whose_context_is_not_a_dict_remembers_within_its_model_call(places):
    """With a context object that holds no run id, a used-up key is still passed over later in that call."""
    from dataclasses import dataclass

    @dataclass
    class Context:
        thread_id: str = THREAD

    shared = {"provider": "signed", "api_key": "shared-provider-key"}
    places.configure(places.row("s1", **shared), places.row("s2", **shared), places.row("other"), settings={"s1": "SHARED_KEY", "s2": "SHARED_KEY", "other": "OTHER_KEY"})
    places.stand_in.fail("shared-provider-key", **LIMIT_SIGN)
    built: dict = {}
    import deerflow.tools as tools_module
    from deerflow.agents.lead_agent import agent as lead_agent_module

    places.monkeypatch.setattr(tools_module, "get_available_tools", lambda **kwargs: [])
    places.monkeypatch.setattr(lead_agent_module, "create_agent", lambda **kwargs: built.update(kwargs) or kwargs)
    lead_agent_module._make_lead_agent({"configurable": {"thread_id": THREAD, "model_name": "s1"}}, app_config=get_app_config())
    (handler,) = [middleware for middleware in built["middleware"] if isinstance(middleware, LLMErrorHandlingMiddleware)]
    graph = create_agent(model=built["model"], tools=[], middleware=[handler], context_schema=Context)

    state = graph.invoke({"messages": [HumanMessage(content="hello")]}, context=Context())

    assert state["messages"][-1].content == ANSWER
    assert places.stand_in.keys_asked() == ["shared-provider-key", key_of("other")]


def test_a_subagent_asking_a_row_its_run_found_silent_waits_only_for_a_first_piece(places, quick, executor_module):
    places.configure(places.row("r1", timeout=2.0), places.row("far", host="localhost", timeout=5))
    places.stand_in.silent(key_of("r1"))

    state = invoke(places, "r1", run_id="run-silent-subagent")
    assert state["messages"][-1].content == ANSWER

    subagent(places, executor_module, "r1", "run-silent-subagent")

    keys = [call.key for call in places.stand_in.calls]
    assert keys == [key_of("r1"), key_of("far"), key_of("r1"), key_of("far")]
    # The row asked is cut off at the first piece limit, not after its own two seconds.
    _, _, asked, far = places.stand_in.calls
    assert far.at - asked.at < 1.5


# --- Which rejection ends the message ---------------------------------------------


@pytest.mark.parametrize("status", [400, 413, 422])
def test_a_rejection_by_a_joined_key_of_another_company_asks_the_next(places, status):
    places.configure(places.row("asked", provider="signed", model="model-a"), places.row("other"))
    held = company_keys.held()
    # Another model provider whose catalogue says its relay-a is the signed provider's model-a,
    # reached at the stand-in (a copy, so the loopback address is not checked as a provider's own).
    relay = held.providers["signed"].model_copy(update={"id": "relay", "name": "Relay", "address": places.stand_in.base_url(), "signs": {}, "same_as": {"relay-a": "signed:model-a"}, "models": []})
    key = CompanyKey(id="relay-key", sequence=1, provider="relay", address=places.stand_in.base_url(), key="relay-company-secret", models=("relay-a",), first=True)
    assert company_keys.hold((key,), {**held.providers, "relay": relay}, version=10_000)
    config = get_app_config()
    assert config.get_model_config("asked").fallbacks[:2] == ["asked~provider", "other"]
    places.stand_in.fail("relay-company-secret", status=status, body=provider_message(MARKER, code="bad_request"))

    ran = run(places, "asked")

    # The rejection is a stand-in's: the row's own key at its own model provider is asked next, and answers.
    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == ["relay-company-secret", key_of("asked")]

    # A rejection through the row's own key at its own model provider ends the message.
    places.stand_in.calls.clear()
    places.stand_in.fail(key_of("asked"), status=status, body=provider_message(MARKER, code="bad_request"))
    ran = run(places, "asked")
    assert content(ran.last) == "Asked Model did not accept this message. Change it, choose another model, or start a new chat."
    assert places.stand_in.keys_asked() == ["relay-company-secret", key_of("asked")]


def test_a_row_whose_keys_all_fail_is_answered_by_the_default(places):
    places.configure(places.row("default"), places.row("asked", provider="signed"), places.row("third"))
    places.hold(
        CompanyKey(id="co-one", sequence=1, provider="signed", address="https://api.openai.com/v1", key="co-one-secret", models=("model-asked",)),
        CompanyKey(id="co-two", sequence=2, provider="signed", address="https://api.openai.com/v1", key="co-two-secret", models=("model-asked",)),
    )
    for key in (key_of("asked"), "co-one-secret", "co-two-secret"):
        places.stand_in.fail(key, **LIMIT_SIGN)

    ran = run(places, "asked")

    assert content(ran.last) == ANSWER
    # Every key of the row is asked once, then the default answers.
    assert places.stand_in.keys_asked() == [key_of("asked"), "co-one-secret", "co-two-secret", key_of("default")]
    (record,) = stored(ran, "llm.stand_in")
    assert record["content"]["asked"] == "Asked Model" and record["content"]["answered"] == "Default Model"
    assert record["content"]["reason"] == "limit_reached"


class DenySecond:
    """An authorization provider that lets a person use every model but ``second``."""

    name = "deny-second"

    def authorize(self, request):
        from deerflow.authz.provider import AuthzDecision

        return AuthzDecision(allow=not (request.resource == "model" and request.target == "second"))

    async def aauthorize(self, request):
        return self.authorize(request)

    def filter_resources(self, principal, resource_type, candidates):
        return [name for name in candidates if not (resource_type == "model" and name == "second")]


def test_a_row_denied_to_the_person_is_passed_over_in_the_line(places):
    places.configure(
        places.row("asked", provider="signed"),
        places.row("second"),
        places.row("third"),
        authorization={"enabled": True, "provider": {"use": f"{__name__}:DenySecond"}},
    )
    assert get_app_config().get_model_config("asked").fallbacks == ["second", "third"]
    places.stand_in.fail(key_of("asked"), **LIMIT_SIGN)

    ran = run(places, "asked")

    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked() == [key_of("asked"), key_of("third")]


# --- How long a run's findings are kept -------------------------------------------


def test_reading_a_runs_findings_never_drops_another_run(monkeypatch):
    from deerflow.models import run_findings

    monkeypatch.setattr(run_findings, "MAX_TRACKED_RUNS", 2)
    first = run_findings.findings_for("run-first")
    first.found_key(("company", "k"), "limit_reached")
    run_findings.findings_for("run-second")
    for _ in range(3):
        assert run_findings.findings_for("run-first") is first
    assert run_findings.tracked_runs() == ["run-first", "run-second"]

    # A new run pushes out the run that started longest ago, though it was read last.
    run_findings.findings_for("run-third")
    assert run_findings.tracked_runs() == ["run-second", "run-third"]


def test_a_run_in_a_model_call_keeps_its_findings_past_the_cap(monkeypatch):
    from deerflow.models import run_findings

    monkeypatch.setattr(run_findings, "MAX_TRACKED_RUNS", 1)
    oldest = run_findings.findings_for("run-oldest")
    with run_findings.reading("run-oldest"):
        run_findings.findings_for("run-newer")
        assert run_findings.findings_for("run-oldest") is oldest
        assert run_findings.tracked_runs() == ["run-oldest", "run-newer"]
    run_findings.findings_for("run-newest")
    assert run_findings.tracked_runs() == ["run-newest"]


@pytest.mark.parametrize("ending", ["error", "cancel"])
def test_a_run_that_fails_or_is_stopped_forgets_what_it_found(places, ending):
    from deerflow.models import run_findings

    async def go():
        manager = RunManager()
        record = await manager.create(THREAD)
        started = asyncio.Event()
        proceed = asyncio.Event()

        async def agent_run(*args, **kwargs):
            run_findings.findings_for(record.run_id).found_key(("company", "k"), "limit_reached")
            started.set()
            await proceed.wait()
            raise RuntimeError("the run failed")

        places.monkeypatch.setattr(worker, "_run_agent", agent_run)
        task = asyncio.ensure_future(worker.run_agent(_RecordingStreamBridge(), manager, record, ctx=worker.RunContext(checkpointer=InMemorySaver(), event_store=MemoryRunEventStore())))
        await started.wait()
        assert record.run_id in run_findings.tracked_runs()
        if ending == "cancel":
            task.cancel()
        else:
            proceed.set()
        with pytest.raises((RuntimeError, asyncio.CancelledError)):
            await task
        return record.run_id

    run_id = places.loop.run_until_complete(go())
    assert run_id not in run_findings.tracked_runs()
