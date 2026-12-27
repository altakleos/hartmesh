"""Which model and thinking time a run gets from what its person chose for the chat, and ``/model`` in a chat app."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio
from _channel_execution_test_support import gateway_environment as gateway_environment
from fastapi import FastAPI
from test_company_keys import key, lists  # noqa: F401 - fixture
from test_gateway_channel_execution_admission import body as publication_body
from test_gateway_channel_execution_admission import launched
from test_gateway_services import _make_start_run_request
from test_model_choices import AT, ROWS, hold
from test_move_saved_keys import install  # noqa: F401 - fixture

from app.gateway import chat_model_choice, services
from app.gateway.internal_auth import INTERNAL_OWNER_USER_ID_HEADER_NAME, get_internal_user
from app.gateway.run_models import RunCreateRequest
from deerflow.config import key_states, where_text_goes
from deerflow.config.app_config import get_app_config
from deerflow.persistence.thread_model_choices import NOTHING, Choice, Holding
from deerflow.runtime import RunManager
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.runtime.user_context import reset_current_user, set_current_user

CHAT = "thread-1"
THINKING = ("mode", "thinking_enabled", "is_plan_mode", "subagent_enabled", "reasoning_effort")
ULTRA = {"mode": "ultra", "thinking_enabled": True, "is_plan_mode": True, "subagent_enabled": True, "reasoning_effort": "high"}
# What a chat app sends of its own with every message.
FROM_CHAT_APP = {"channel_name": "slack", "thinking_enabled": True, "is_plan_mode": False, "subagent_enabled": False}


class Kept:
    """What the server keeps, by chat and person."""

    def __init__(self, *, new_chats=None, begins=False, **rows):
        self.new_chats, self.begins = new_chats, begins
        self.rows = {(CHAT, person): choice for person, choice in rows.items()}
        self.asked = []

    async def get(self, thread_id, user_id):
        self.asked.append((thread_id, user_id))
        return self.rows.get((thread_id, user_id))

    async def holding(self, thread_id, user_id):
        choice = await self.get(thread_id, user_id)
        return Holding(choice if choice is not None or not self.begins else self.new_chats, choice is None and self.begins)

    async def keep(self, thread_id, user_id, choice):
        self.rows[thread_id, user_id] = choice
        return True

    async def settle(self, thread_id, user_id, choice):
        self.rows.setdefault((thread_id, user_id), choice)


@pytest.fixture
def opened(monkeypatch):
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)


async def ran(kept, context=None, *, config=None, source="session", person="ann", then=None):
    """The configuration that the run of *person* gets."""
    manager = RunManager(store=MemoryRunStore())
    internal = source == "internal"
    user = get_internal_user(owner_user_id=person) if internal else SimpleNamespace(id=person, system_role="user")
    request = _make_start_run_request(manager, auth_source=source, state_user=user, headers={INTERNAL_OWNER_USER_ID_HEADER_NAME: person} if internal else None)
    request.app.state.thread_model_choices = kept
    if then is not None:
        then(request)
    worker = AsyncMock()
    token = set_current_user(user)
    try:
        with patch("app.gateway.services.resolve_agent_factory", return_value=object()), patch("app.gateway.services.run_agent", worker):
            record = await services.start_run(RunCreateRequest(input={"messages": [{"role": "user", "content": "hello"}]}, context=context, config=config), CHAT, request)
            await record.task
    finally:
        reset_current_user(token)
    config = worker.call_args.kwargs["config"]
    assert {name: config["configurable"].get(name) for name in ("model_name", *THINKING)} == {name: config["context"].get(name) for name in ("model_name", *THINKING)}
    return config["context"]


def thinking(context):
    return {name: context[name] for name in THINKING if name in context}


@pytest.mark.asyncio
async def test_a_message_that_names_nothing_gets_what_its_person_chose(lists, opened):  # noqa: F811
    context = await ran(Kept(ann=Choice("large", "ultra"), ben=Choice("small", "flash")))
    assert (context["model_name"], thinking(context)) == ("large", ULTRA)
    context = await ran(Kept(ann=Choice("large", "ultra"), ben=Choice("small", "flash")), person="ben")
    assert context["model_name"] == "small" and context["thinking_enabled"] is False
    assert (context["mode"], context["reasoning_effort"]) == ("flash", "minimal")


@pytest.mark.asyncio
@pytest.mark.parametrize("choice", [None, NOTHING])
async def test_without_a_choice_a_run_is_as_before(lists, opened, choice):  # noqa: F811
    context = await ran(Kept(ann=choice) if choice is not None else Kept())
    assert "model_name" not in context and thinking(context) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("said", [{"mode": "pro"}, {"model_name": "small"}, {"model_name": None}], ids=["the usual one", "another model", "the default"])
async def test_what_the_page_says_holds(lists, opened, said):  # noqa: F811
    """The page sends what its button names, so a choice that could not be saved can't answer instead."""
    kept = Kept(ann=Choice("large", "ultra"))
    context = await ran(kept, said)
    assert context.get("model_name") == said.get("model_name") and context.get("mode") == said.get("mode")
    assert kept.asked == []


def told(model_name=None, mode=None, **more):
    return {"model_choice": {"model_name": model_name, "mode": mode, **more}}


SMALL = Choice("small", None)
UNKNOWN = {"model_choice": {}}
USUAL = {"mode": "pro", "thinking_enabled": True, "is_plan_mode": False, "subagent_enabled": False, "reasoning_effort": "medium"}


@pytest.mark.asyncio
async def test_a_page_that_does_not_know_gets_what_is_kept_and_changes_nothing(lists, opened):  # noqa: F811
    kept = Kept(ann=Choice("large", "ultra"))
    context = await ran(kept, UNKNOWN)
    assert (context["model_name"], thinking(context)) == ("large", ULTRA)
    assert "model_choice" not in context
    # What this browser kept before is no answer where the server has one.
    assert (await ran(kept, told("small")))["model_name"] == "large"
    assert kept.rows == {(CHAT, "ann"): Choice("large", "ultra")}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kept", "context", "model", "row"),
    [
        (Kept(new_chats=Choice("large", None), begins=True), UNKNOWN, "large", Choice("large", None)),
        (Kept(new_chats=Choice("large", None), begins=True), told("small"), "large", Choice("large", None)),
        (Kept(new_chats=Choice("large", None)), told("small"), "small", SMALL),
        (Kept(new_chats=Choice("large", None)), UNKNOWN, None, NOTHING),
        (Kept(begins=True), told("small"), "small", SMALL),
    ],
    ids=["a chat begins", "the setting is over the browser's copy", "not handed over yet", "nobody said anything", "begins, not handed over"],
)
async def test_what_holds_for_a_page_that_does_not_know_and_no_row(lists, opened, kept, context, model, row):  # noqa: F811
    run = await ran(kept, context)
    assert (run.get("model_name"), thinking(run)) == (model, USUAL)
    assert kept.rows == {(CHAT, "ann"): row}


@pytest.mark.asyncio
async def test_the_initial_values_are_ignored_for_an_agent_with_a_fixed_model(lists, opened, monkeypatch):  # noqa: F811
    monkeypatch.setattr(chat_model_choice, "load_agent_config", lambda name, user_id: SimpleNamespace(model="small"))
    config = {"configurable": {"agent_name": "helper"}}
    kept = Kept(new_chats=Choice("large", "ultra"), begins=True)
    app = SimpleNamespace(state=SimpleNamespace(thread_model_choices=kept))
    left = await chat_model_choice.apply(app, config, app_config=get_app_config(), thread_id=CHAT, person="ann", auth_source="session", origin=None, channel=None, told={"model_name": "large", "mode": None})
    assert left == (NOTHING, False)
    assert "model_name" not in config["context"] and thinking(config["context"]) == USUAL


@pytest.mark.asyncio
async def test_an_effort_that_was_chosen_holds_and_the_rest_is_filled_in(lists, opened):  # noqa: F811
    context = await ran(Kept(ann=Choice("large", "ultra")), {**UNKNOWN, "reasoning_effort": "low"})
    assert thinking(context) == {**ULTRA, "reasoning_effort": "low"}
    assert context["mode_default_fields"] == ["thinking_enabled"]


@pytest.mark.asyncio
async def test_only_the_persons_own_word_is_written_over_what_is_kept(lists, opened):  # noqa: F811
    kept = Kept(ann=Choice("large", None))
    assert (await ran(kept, {"model_name": "small", "mode": "pro", **told("small")}))["model_name"] == "small"
    assert kept.rows[CHAT, "ann"] == Choice("large", None)
    await ran(kept, {"model_name": "small", "mode": "pro", **told("small", chosen=True)})
    assert kept.rows[CHAT, "ann"] == SMALL


@pytest.mark.asyncio
async def test_an_outdated_tab_fills_an_empty_record(lists, opened):  # noqa: F811
    """Its script predates the feature and names local values every time."""
    kept = Kept()
    await ran(kept, {"model_name": "large", "mode": "pro", "thinking_enabled": True})
    await ran(kept, {"mode": "pro"})
    assert kept.rows == {(CHAT, "ann"): Choice("large", None)}


@pytest.mark.asyncio
@pytest.mark.parametrize(("thinks", "mode"), [(True, "flash"), (False, None)])
async def test_quick_is_a_choice_only_where_the_model_can_do_otherwise(lists, opened, monkeypatch, thinks, mode):  # noqa: F811
    for model in get_app_config().models:
        monkeypatch.setattr(model, "supports_thinking", thinks)
    for context in ({"model_name": "large", "mode": "flash"}, {"model_name": "large", "mode": "flash", **told("large", "flash")}, told("large", "flash")):
        kept = Kept()
        await ran(kept, context)
        assert kept.rows == {(CHAT, "ann"): Choice("large", mode)}


@pytest.mark.asyncio
async def test_a_side_chat_leaves_nothing(lists, opened):  # noqa: F811
    kept = Kept()
    assert (await ran(kept, {"model_name": "large", "mode": "pro", **UNKNOWN}))["model_name"] == "large"
    assert kept.rows == {}


@pytest.mark.asyncio
async def test_what_cannot_be_kept_never_stops_the_message(lists, opened, monkeypatch, caplog):  # noqa: F811
    kept = Kept()
    monkeypatch.setattr(kept, "settle", AsyncMock(side_effect=RuntimeError("stand-in")))
    assert (await ran(kept, told("large")))["model_name"] == "large"
    assert "could not be kept" in caplog.text


@pytest.mark.asyncio
async def test_nonsense_beside_a_message_counts_as_nothing(lists, opened):  # noqa: F811
    for nonsense in ({"model_name": 7, "mode": None}, {"model_name": "a\nb", "mode": None}, {"model_name": "x" * 256, "mode": None}, {"model_name": "large", "mode": "sideways"}, {"model_name": "large"}):
        kept = Kept()
        assert "model_name" not in await ran(kept, {"model_choice": nonsense})
        assert kept.rows == {(CHAT, "ann"): NOTHING}


@pytest.mark.asyncio
@pytest.mark.parametrize("section", ["context", "configurable"])
async def test_a_model_in_the_configuration_of_the_request_holds(lists, opened, section):  # noqa: F811
    kept = Kept(ann=Choice("large", None))
    await ran(kept, config={section: {"model": "small"}})
    assert kept.asked == []


@pytest.mark.asyncio
async def test_a_program_that_says_only_how_long_to_think_keeps_that(lists, opened):  # noqa: F811
    context = await ran(Kept(ann=Choice("large", "ultra")), {"thinking_enabled": False})
    assert (context["model_name"], thinking(context)) == ("large", {"thinking_enabled": False})


@pytest.mark.asyncio
async def test_a_disabled_choice_survives_until_the_model_returns(lists, opened):  # noqa: F811
    from deerflow.agents.lead_agent.agent import _resolve_model_name

    kept = Kept(ann=Choice("large", None))
    hold(off=["large"])
    name = (await ran(kept))["model_name"]
    assert (name, _resolve_model_name(name)) == ("large", get_app_config().models[0].name) != ("large", "large")
    hold()
    assert _resolve_model_name((await ran(kept))["model_name"]) == "large"


@pytest.mark.asyncio
async def test_a_choice_of_a_model_that_cannot_answer_now_is_kept_before_and_after_the_chat_has_one(lists, opened):  # noqa: F811
    config = get_app_config()
    refused = key_states.KeyState(config.key_ref_of("large"), config.model_id_of("large"), "refused", "openai", AT, 60, AT)
    key_states.forget_states()
    assert key_states.hold_states([refused], version=1)
    try:
        assert not get_app_config().answers("large") and get_app_config().answers("small")
        # Before the chat has one: it begins with what new chats start with. After: with its own.
        kept = Kept(new_chats=Choice("large", None), begins=True)
        for _ in range(2):
            assert (await ran(kept, UNKNOWN))["model_name"] == "large"
            assert kept.rows == {(CHAT, "ann"): Choice("large", None)}
    finally:
        key_states.forget_states()


@pytest.mark.asyncio
async def test_a_choice_never_stops_a_message(lists, opened):  # noqa: F811
    """Asked for by a request, the entry of a single key is refused. A kept name that became one is no choice."""
    lists.hold(key("one", 1, get_app_config().get_row_config("large").model, first=True))
    entry = next(model.name for model in get_app_config().models if model.name not in ROWS)
    context = await ran(Kept(ann=Choice(entry, "flash")))
    assert "model_name" not in context and context["mode"] == "flash"


@pytest.mark.asyncio
@pytest.mark.parametrize("choice", [Choice("large", None), Choice("large", "ultra"), Choice(None, "ultra")])
async def test_in_a_chat_app_the_choice_wins_over_what_is_configured(lists, opened, choice):  # noqa: F811
    configured = {"configurable": {"model_name": "small", "checkpoint_ns": ""}, "context": {"model_name": "small"}}
    context = await ran(Kept(ann=choice), {**FROM_CHAT_APP, "model_name": "small"}, config=configured, source="internal")
    assert context["model_name"] == (choice.model_name or "small")
    assert thinking(context) == (ULTRA if choice.mode else {name: FROM_CHAT_APP[name] for name in THINKING if name in FROM_CHAT_APP})


@pytest.mark.asyncio
async def test_a_run_that_nobody_wrote_never_looks(lists, opened):  # noqa: F811
    kept = Kept(ann=Choice("large", "ultra"))
    # A run of the product's own, such as a goal that goes on.
    assert "model_name" not in await ran(kept, source="internal")
    # A key of a program.
    assert "model_name" not in await ran(kept, source="pat")

    def from_an_extension(request):
        request.state.run_origin = {"kind": "extension"}

    assert "model_name" not in await ran(kept, then=from_an_extension)
    # A scheduled task.
    manager, worker = RunManager(store=MemoryRunStore()), AsyncMock()
    request = _make_start_run_request(manager)
    request.app.state.thread_model_choices = kept
    with patch("app.gateway.services.resolve_agent_factory", return_value=object()), patch("app.gateway.services.run_agent", worker):
        started = await services.launch_scheduled_thread_run(thread_id=CHAT, assistant_id="lead_agent", prompt="Weekly summary", app=request.app, owner_user_id="ann")
        await (await manager.get(started["run_id"])).task
    assert "model_name" not in worker.call_args.kwargs["config"]["context"]
    assert kept.asked == []


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["session", "internal"])
async def test_while_closed_no_run_looks(lists, monkeypatch, source):  # noqa: F811
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", False)
    kept = Kept(ann=Choice("large", "ultra"))
    context = await ran(kept, dict(FROM_CHAT_APP), source=source)
    assert "model_name" not in context and "mode" not in context and kept.asked == []


@pytest.mark.asyncio
async def test_a_telegram_message_gets_what_its_owner_chose_in_the_browser(gateway_environment, opened):
    e = gateway_environment
    e.request.app.state.thread_model_choices = SimpleNamespace(get=AsyncMock(return_value=Choice("another", "flash")))
    record = await launched(e, publication_body(context={**FROM_CHAT_APP, "channel_name": "telegram"}))
    e.request.app.state.thread_model_choices.get.assert_awaited_once_with(e.thread_id, e.owner_id)
    context = e.worker_inputs[0]["config"]["context"]
    assert (context["model_name"], context["mode"], context["thinking_enabled"]) == ("another", "flash", False)
    # A second attempt of the same message is answered with the same run, whatever was chosen in between.
    e.request.app.state.thread_model_choices.get.return_value = Choice("small", None)
    again = await launched(e, publication_body(context={**FROM_CHAT_APP, "channel_name": "telegram"}))
    assert again.run_id == record.run_id and len(e.worker_inputs) == 1


# ── /model ────────────────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def slack(tmp_path, monkeypatch, opened):
    """A channel manager that reaches the real routes, as its internal caller for *ann*."""
    from app.channels import manager as module
    from app.channels.message_bus import InboundMessage, InboundMessageType, MessageBus
    from app.channels.store import JsonChannelStore
    from app.gateway.routers import chat_model_choice

    kept = Kept()
    app = FastAPI()
    app.state.thread_model_choices = kept
    app.state.thread_store = SimpleNamespace(check_access=AsyncMock(side_effect=lambda thread, person, **_: person == "ann"))

    @app.middleware("http")
    async def signed_in(request, call_next):
        person = request.headers.get(INTERNAL_OWNER_USER_ID_HEADER_NAME)
        request.state.user = user = get_internal_user(owner_user_id=person)
        request.state.auth_source = "internal"
        token = set_current_user(user)
        try:
            return await call_next(request)
        finally:
            reset_current_user(token)

    @app.get("/api/models")
    async def models():
        return {"models": [{"name": "small"}, {"name": "large"}]}

    app.include_router(chat_model_choice.router)
    monkeypatch.setattr(module, "_make_gateway_client", lambda *_: httpx.AsyncClient(transport=httpx.ASGITransport(app=app)))
    store = JsonChannelStore(path=tmp_path / "store.json")
    await store.set_thread_id("slack", "C1", CHAT)
    manager = module.ChannelManager(bus=MessageBus(), store=store)
    # The conversation's metadata is neither read nor written for a model any more.
    manager._client = SimpleNamespace(threads=SimpleNamespace(get=AsyncMock(side_effect=AssertionError), update=AsyncMock(side_effect=AssertionError)))
    msg = InboundMessage(channel_name="slack", chat_id="C1", user_id="U1", text="/model", msg_type=InboundMessageType.COMMAND, owner_user_id="ann")
    return SimpleNamespace(manager=manager, msg=msg, kept=kept, app=app)


async def said(slack, words):
    return await slack.manager._handle_model_command(slack.msg, words)


@pytest.mark.asyncio
async def test_the_command_and_the_browser_choose_the_same(slack):
    slack.kept.rows[CHAT, "ann"] = Choice("small", "ultra")
    assert await said(slack, "") == "Current model: small (pinned for this conversation). Use /model default to reset."
    assert (await said(slack, "large")).startswith("Model 'large' selected.")
    assert slack.kept.rows == {(CHAT, "ann"): Choice("large", "ultra")}
    # What is chosen in the browser counts here at once: there is no copy.
    slack.kept.rows[CHAT, "ann"] = Choice("small", None)
    assert "Current model: small" in await said(slack, "")
    assert (await said(slack, "default")).startswith("Model selection reset.")
    assert slack.kept.rows == {(CHAT, "ann"): NOTHING}
    assert slack.manager._thread_model_names == {}


@pytest.mark.asyncio
async def test_the_command_says_when_a_choice_could_not_be_saved(slack, monkeypatch):
    monkeypatch.setattr(slack.kept, "keep", AsyncMock(return_value=False))
    assert await said(slack, "large") == "Failed to save the model selection."
    assert await said(slack, "default") == "Failed to reset the model selection."


@pytest.mark.asyncio
async def test_a_chat_app_has_no_word_on_new_chats(slack):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=slack.app), base_url="http://test", headers={INTERNAL_OWNER_USER_ID_HEADER_NAME: "ann"}) as client:
        assert (await client.get(f"/api/threads/{CHAT}/model-choice")).status_code == 200
        assert (await client.get("/api/model-choices/new-chats")).status_code == 403
        assert (await client.post("/api/model-choices/from-browser", json={"chats": {}, "general": {"model_name": None, "mode": None}})).status_code == 403
