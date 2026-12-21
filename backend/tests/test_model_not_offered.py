"""Admission, fallback and discovery for unavailable models.

Each configuration is the product's own ``get_app_config()`` over a
configuration file (``test_company_keys``' lists), with switches and keys held
as the Gateway holds them (``test_model_choices.hold``).
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from test_company_keys import key, lists  # noqa: F401 - fixture
from test_model_choices import ROWS, hold
from test_move_saved_keys import install  # noqa: F401 - fixture

from deerflow.config.app_config import get_app_config

NO_MODEL = {"message": "No AI model is set up here yet. Ask an administrator.", "code": "no_model"}


async def _start(context: dict, *, config=None):
    """Start a run with *context* as a person's session does; the run's id, or the refusal."""
    from test_gateway_services import _make_start_run_request

    from app.gateway.run_models import RunCreateRequest
    from app.gateway.services import start_run
    from deerflow.runtime import RunManager
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    manager = RunManager(store=MemoryRunStore())
    request = _make_start_run_request(manager, auth_source="session")
    body = RunCreateRequest(input={"messages": [{"role": "user", "content": "hello"}]}, context=context, config=config)
    with patch("app.gateway.services.resolve_agent_factory", return_value=object()), patch("app.gateway.services.run_agent", new_callable=AsyncMock):
        try:
            record = await start_run(body, "thread-1", request)
        except HTTPException as refused:
            assert await manager.list_by_thread("thread-1") == [], "a refused start created a run"
            return refused
    return record


# ── admission ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [1, True, ["small"], {"name": "small"}, [], {}])
async def test_invalid_model_name_refused_before_run(lists, name):  # noqa: F811
    hold()
    refused = await _start({"model_name": name})
    assert isinstance(refused, HTTPException)
    assert refused.status_code == 400


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["large", "retired-model"])
async def test_plain_model_name_not_offered_is_admitted(lists, name):  # noqa: F811
    hold(off=["large"])
    started = await _start({"model_name": name})
    assert not isinstance(started, HTTPException), started.detail


@pytest.mark.asyncio
async def test_explicit_unavailable_choice_returns_structured_refusal(lists):  # noqa: F811
    hold(off=["large"])
    answers = []
    for name in ("large", "retired-model"):
        refused = await _start({"model_name": name, "model_selection_requested": name})
        assert isinstance(refused, HTTPException)
        answers.append((refused.status_code, refused.detail))
    # Switched off and gone read the same, so nobody learns that a model was switched off.
    assert answers[0] == answers[1]
    assert answers[0][0] == 400 and answers[0][1]["code"] == "not_offered" and answers[0][1]["message"]
    assert "large" not in answers[0][1]["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("section", ["context", "configurable"])
@pytest.mark.parametrize("field", ["model_name", "model"])
async def test_config_model_uses_the_same_admission_rules(lists, section, field):  # noqa: F811
    lists.hold(key("one", 1, "gpt-4.1", first=True))
    entry = next(model.name for model in get_app_config().models if model.name not in ROWS)
    for value in (entry, "x" * 256, "invalid\nmodel", ["small"]):
        refused = await _start({}, config={section: {field: value}})
        assert isinstance(refused, HTTPException) and refused.status_code == 400
    started = await _start({}, config={section: {field: "retired-model"}})
    assert not isinstance(started, HTTPException), started.detail


@pytest.mark.asyncio
async def test_private_provider_entry_cannot_start_run(lists):  # noqa: F811
    lists.hold(key("one", 1, "gpt-4.1", first=True))
    entry = next(model.name for model in get_app_config().models if model.name not in ROWS)
    refused = await _start({"model_name": entry})
    assert isinstance(refused, HTTPException) and refused.status_code == 400


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["x" * 256, "retired\nmodel", "retired\x00model", "retired\x7fmodel"])
async def test_invalid_selection_length_and_control_characters(lists, name):  # noqa: F811
    refused = await _start({"model_name": name})
    assert isinstance(refused, HTTPException) and refused.status_code == 400


@pytest.mark.asyncio
async def test_model_name_at_the_bound_is_admitted(lists):  # noqa: F811
    started = await _start({"model_name": "x" * 255})
    assert not isinstance(started, HTTPException), started.detail


@pytest.mark.asyncio
@pytest.mark.parametrize("context", [{}, {"model_name": "large"}, {"model_name": "large", "model_selection_requested": "large"}])
async def test_empty_catalogue_prevents_run_creation(lists, context):  # noqa: F811
    hold(off=ROWS)
    assert get_app_config().rows() == []
    refused = await _start(context)
    assert isinstance(refused, HTTPException)
    assert (refused.status_code, refused.detail) == (409, NO_MODEL)


@pytest.mark.asyncio
async def test_scheduled_launch_with_empty_rows_fails_with_no_model_code(lists):  # noqa: F811
    from test_gateway_services import _make_start_run_request

    from app.gateway.services import launch_scheduled_thread_run
    from app.scheduler.service import ScheduledTaskService
    from deerflow.runtime import RunManager
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    hold(off=ROWS)
    manager = RunManager(store=MemoryRunStore())
    request = _make_start_run_request(manager)
    with pytest.raises(HTTPException) as refused:
        await launch_scheduled_thread_run(thread_id="thread-1", assistant_id="lead_agent", prompt="Weekly summary", app=request.app, owner_user_id="user-1")
    assert (refused.value.status_code, refused.value.detail) == (409, NO_MODEL)
    # Not the busy-thread conflict the scheduler queues again: the occurrence fails with the refusal.
    assert not ScheduledTaskService._is_overlap_conflict(refused.value)
    assert "no_model" in str(refused.value)
    assert await manager.list_by_thread("thread-1") == []


@pytest.mark.parametrize("cause", ["removed", "unticked", "unreadable"])
def test_last_key_loss_prevents_run_creation(install, cause):  # noqa: F811
    """Exercise three ways to lose the sole available model before admission."""
    import asyncio

    from test_model_choice_store import add_key, names, remove, select_models

    from app.gateway.provider_keys.cipher import WRAPPING_KEY_ENV

    install.start()
    one = add_key("deepseek-v4-pro")
    assert len(names()) == 1
    if cause == "removed":
        remove(install, one, last_model=True)
    elif cause == "unticked":
        select_models(install, one, last_model=True)
    else:
        install.monkeypatch.delenv(WRAPPING_KEY_ENV)
        install.start()
    assert names() == []
    refused = asyncio.run(_start({}))
    assert isinstance(refused, HTTPException) and (refused.status_code, refused.detail) == (409, NO_MODEL)


# ── the routes that read the rows ─────────────────────────────────────────────

PERSON_KEYS = {"name", "model", "display_name", "description", "default", "supports_thinking", "answering", "supports_reasoning_effort", "reasoning"}


@pytest.fixture
def reader(lists, monkeypatch):  # noqa: F811
    """The models and suggestions routes for a signed-in reader: a person or an administrator, whose role may be denied rows."""
    from types import SimpleNamespace

    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient

    from app.gateway import authz
    from app.gateway.deps import get_config
    from app.gateway.routers import models as models_router
    from app.gateway.routers import suggestions
    from deerflow.authz.rbac import RbacAuthorizationProvider
    from deerflow.config.authorization_config import AuthorizationConfig
    from deerflow.utils import oneshot_llm

    state = SimpleNamespace(admin=False, deny=[], built=[])
    user = SimpleNamespace(id="user-123", system_role="user", oauth_provider=None, oauth_id=None)
    monkeypatch.setattr(authz, "_get_route_authorization_config", lambda: AuthorizationConfig(enabled=True, fail_closed=True))
    monkeypatch.setattr(authz, "_get_cached_route_provider", lambda _config: RbacAuthorizationProvider(roles={"user": {"models": {"allow": "*", "deny": state.deny}}}))
    monkeypatch.setattr(models_router, "is_admin_user", AsyncMock(side_effect=lambda request: state.admin))

    def create_model(**kwargs):
        state.built.append(kwargs["name"])
        return SimpleNamespace(ainvoke=AsyncMock(return_value=SimpleNamespace(content='["What next?"]')))

    monkeypatch.setattr(oneshot_llm, "create_chat_model", create_model)
    app = FastAPI()

    @app.middleware("http")
    async def authenticate(request: Request, call_next):
        request.state.user = user
        request.state.auth_source = "session"
        request.state.auth = authz.AuthContext(user, ["threads:read", "runs:create"])
        return await call_next(request)

    app.state.thread_store = SimpleNamespace(check_access=AsyncMock(return_value=True))
    app.dependency_overrides[get_config] = get_app_config
    app.dependency_overrides[models_router.get_config] = get_app_config
    app.include_router(models_router.router)
    app.include_router(suggestions.router)
    with TestClient(app) as client:
        state.client = client
        yield state


def _listed(reader) -> list[dict]:
    answer = reader.client.get("/api/models")
    assert answer.status_code == 200, answer.text
    return answer.json()["models"]


def test_catalogue_marks_availability_and_preference(reader, monkeypatch):
    hold(default="small")
    listed = _listed(reader)
    assert [row["name"] for row in listed if row["default"]] == ["small"]
    assert all(row["answering"] is True for row in listed)
    # A row with no key that can be asked now is not answering.
    from deerflow.config.app_config import AppConfig

    real = AppConfig.answers
    monkeypatch.setattr(AppConfig, "answers", lambda self, row: row != "large" and real(self, row))
    assert {row["name"]: row["answering"] for row in _listed(reader)} == {"small": True, "large": False, "large-precise": True}


def test_models_response_default_is_the_readers_own(reader):
    hold(default="small")
    reader.deny = ["small"]
    listed = _listed(reader)
    assert "small" not in [row["name"] for row in listed]
    # The default denied, the first row the reader may use answers them.
    assert [row["name"] for row in listed if row["default"]] == ["large"]
    reader.deny = ROWS
    assert _listed(reader) == []


def test_denied_default_uses_the_same_order_as_a_run(reader, monkeypatch):
    from deerflow.authz.rbac import RbacAuthorizationProvider

    hold(default="large-precise")
    reader.deny = ["large-precise"]
    monkeypatch.setattr(RbacAuthorizationProvider, "filter_resources", lambda *args: ["small", "large"])
    listed = _listed(reader)
    assert [row["name"] for row in listed if row["default"]] == ["small"]
    assert [row["name"] for row in listed] == ["small", "large"]
    assert _suggest(reader).status_code == 200
    assert reader.built == ["small"]


@pytest.mark.parametrize("reason", ["key_refused", "limit_reached"])
def test_catalogue_uses_the_selection_name_for_members(reader, monkeypatch, reason):
    from deerflow.config.app_config import AppConfig

    monkeypatch.setattr(AppConfig, "state_of", lambda self, name: reason)
    monkeypatch.setattr(AppConfig, "row_model_id", lambda self, name: "remote/" + name)
    for admin in (False, True):
        reader.admin = admin
        rows = _listed(reader)
        assert rows
        for item in [*rows, reader.client.get("/api/models/large").json()]:
            assert item["model"] == ("remote/" + item["name"] if admin else item["name"])
            assert item["answering"] is False
            assert reason not in repr(item)


def test_catalogue_exposes_exact_reader_fields(reader):
    person = _listed(reader)
    assert person and all(set(row) == PERSON_KEYS for row in person)
    assert reader.client.get("/api/models/large").json().keys() == PERSON_KEYS
    reader.admin = True
    admin = _listed(reader)
    assert all(set(row) == PERSON_KEYS | {"provider"} for row in admin)
    assert set(reader.client.get("/api/models/large").json()) == PERSON_KEYS | {"provider"}


def test_provider_prefix_in_model_identifier_survives_listing(reader, lists):  # noqa: F811
    lists.hold(key("one", 1, "gpt-4.1-nano"))
    names = [row["name"] for row in _listed(reader)]
    assert "openai:gpt-4.1-nano" in names


def _suggest(reader, **body):
    return reader.client.post("/api/threads/thread-1/suggestions", json={"messages": [{"role": "user", "content": "Hello"}], **body})


@pytest.mark.parametrize("asked", [None, "large", "retired-model"])
def test_suggestions_without_an_offered_model_use_the_readers_own_default(reader, asked):
    hold(off=["large"] if asked == "large" else [], default="large-precise")
    reader.deny = ["large-precise"]
    answer = _suggest(reader, **({"model_name": asked} if asked else {}))
    assert answer.status_code == 200, answer.text
    # The deployment's default is denied to this reader: their own default answers, never a 403.
    assert reader.built == (["small"] if asked == "large" else ["large"])


def test_suggestions_with_an_offered_model_denied_is_refused(reader):
    reader.deny = ["small"]
    assert _suggest(reader, model_name="small").status_code == 403
    assert reader.built == []


@pytest.mark.parametrize(
    ("body", "expected"),
    [({}, "large"), ({"model_name": "retired-model"}, "large"), ({"model_name": "small"}, "small"), ({"model_name": "retired-model", "agent_name": "keeper"}, "small"), ({"agent_name": "keeper"}, "small")],
)
def test_compaction_model_is_the_readers_own_default_checked_as_a_runs(reader, monkeypatch, body, expected):
    """Manual compaction enforces model permissions even when the agent picks the model."""
    import asyncio
    from types import SimpleNamespace

    from app.gateway.routers import threads

    monkeypatch.setattr(threads, "get_config", get_app_config)
    monkeypatch.setattr(threads, "get_optional_user_from_request", AsyncMock(return_value=SimpleNamespace(id="user-123", system_role="user", oauth_provider=None, oauth_id=None)))
    request = SimpleNamespace(state=SimpleNamespace(auth_source="session"), headers={})
    hold(default="large-precise")
    reader.deny = ["large-precise"]
    resolved = "small" if body.get("agent_name") or body.get("model_name") == "small" else "large-precise"
    assert asyncio.run(threads._compaction_model(request, threads.ThreadCompactRequest(**body), resolved, get_app_config())) == expected
    reader.deny = ["large-precise", "small"]
    if body.get("model_name") == "small":
        with pytest.raises(HTTPException) as refused:
            asyncio.run(threads._compaction_model(request, threads.ThreadCompactRequest(**body), resolved, get_app_config()))
        assert refused.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize(("agent_model", "expected"), [(None, "large"), ("retired", "large"), ("large-precise", "large"), ("small", "small")])
async def test_manual_compaction_checks_even_the_checkpoints_agent(reader, monkeypatch, agent_model, expected):
    from contextlib import nullcontext
    from inspect import unwrap
    from types import SimpleNamespace

    from app.gateway import agent_conversations
    from app.gateway.routers import threads
    from deerflow.runtime import context_compaction
    from deerflow.runtime.context_keys import CHECKPOINT_AGENT_NAME_METADATA_KEY

    hold(default="large-precise")
    reader.deny = ["large-precise"]
    snapshot = SimpleNamespace(config={"configurable": {"checkpoint_id": "1"}}, metadata={CHECKPOINT_AGENT_NAME_METADATA_KEY: "keeper"}, values={})
    accessor = SimpleNamespace(aget=AsyncMock(return_value=snapshot), aget_tuple=AsyncMock(return_value=SimpleNamespace(checkpoint={})))
    monkeypatch.setattr(threads, "build_checkpoint_state_mutation_accessor", lambda *a, **kw: (accessor, {}))
    monkeypatch.setattr(threads, "reserve_checkpoint_write", lambda *a, **kw: nullcontext())
    monkeypatch.setattr(agent_conversations, "execution_for_run", AsyncMock(return_value=None))
    monkeypatch.setattr(threads, "get_config", get_app_config)
    monkeypatch.setattr(threads, "get_optional_user_from_request", AsyncMock(return_value=SimpleNamespace(id="user-123", system_role="user", oauth_provider=None, oauth_id=None)))
    monkeypatch.setattr(context_compaction, "_safe_load_agent_config", lambda *_: SimpleNamespace(model=agent_model))
    monkeypatch.setattr(context_compaction, "_create_compaction_middleware", lambda **kwargs: reader.built.append(kwargs["run_model_name"]))
    request = SimpleNamespace(state=SimpleNamespace(auth_source="session"), headers={})
    for body in ({}, {"agent_name": "keeper", "model_name": "retired"}):
        await unwrap(threads.compact_thread)("t", threads.ThreadCompactRequest(**body), request)
        assert reader.built[-1] == expected


# ── system overrides ──────────────────────────────────────


class _Over:
    """The configuration with some sections replaced, as a test's override."""

    def __init__(self, config, **sections):
        self._config = config
        self.__dict__.update(sections)

    def __getattr__(self, name):
        return getattr(self._config, name)


def test_offered_or_default(lists):  # noqa: F811
    from deerflow.models import offered_or_default

    hold(off=["large"])
    config = get_app_config()
    assert offered_or_default(config, "small") == "small"
    assert offered_or_default(config, "large") is None
    assert offered_or_default(config, "retired-model") is None
    assert offered_or_default(config, None) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("worker", ["title", "summarization", "one-shot"])
@pytest.mark.parametrize("configured", ["large", "retired-model"])
async def test_configured_system_model_off_uses_default(lists, monkeypatch, worker, configured):  # noqa: F811
    """An unavailable system override must not interrupt background work."""
    from unittest.mock import MagicMock

    from langchain_core.messages import AIMessage, HumanMessage

    from deerflow.agents.middlewares import summarization_middleware, title_middleware
    from deerflow.config.summarization_config import SummarizationConfig
    from deerflow.config.title_config import TitleConfig
    from deerflow.utils import oneshot_llm

    hold(off=["large"])
    config = get_app_config()
    asked = []

    def create_model(name=None, **_):
        asked.append(name)
        model = MagicMock()
        model.with_config.return_value = model
        model.ainvoke = AsyncMock(return_value=AIMessage(content="A title"))
        return model

    for module in (title_middleware, summarization_middleware, oneshot_llm):
        monkeypatch.setattr(module, "create_chat_model", create_model)
    if worker == "title":
        middleware = title_middleware.TitleMiddleware(app_config=config, title_config=TitleConfig(model_name=configured))
        state = {"messages": [HumanMessage(content="My question"), AIMessage(content="An answer")]}
        assert await middleware.aafter_agent(state, MagicMock()) == {"title": "A title"}
        assert asked == [None]
    elif worker == "summarization":
        middleware = summarization_middleware.create_summarization_middleware(app_config=_Over(config, summarization=SummarizationConfig(enabled=True, model_name=configured)), run_model_name="small")
        assert middleware is not None and middleware._configured_summary_model_name is None
        assert configured not in asked
    else:
        assert await oneshot_llm.run_oneshot_llm(system_instruction="s", user_content="u", run_name="t", app_config=config, model_name=configured) == "A title"
        assert asked == [None]


def test_browser_omits_explicit_selection_flag():
    source = Path(__file__).resolve().parents[2] / "frontend-hm" / "src"
    assert source.is_dir()
    sending = [str(path) for path in source.rglob("*") if path.suffix in {".ts", ".tsx", ".js", ".jsx"} and "model_selection_requested" in path.read_text(encoding="utf-8")]
    assert sending == []
