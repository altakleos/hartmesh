"""The AI answers "who can see this?" from the page of the person who asks, and from nothing else."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import text
from starlette.datastructures import URL
from test_ai_models_routes import _person, admin, app, gateway, rows  # noqa: F401 - fixtures
from test_company_model_keys import catalogue as catalogue
from test_company_model_keys import remote as remote
from test_lead_agent_model_resolution import lead_agent_module
from test_lead_agent_model_resolution import model_control_assembly as model_control_assembly

from app.gateway import company_connection_runs, who_can_see_here
from app.gateway.conversation_snapshots import MANIFEST_SOURCE
from app.gateway.who_can_see import Here, in_words
from deerflow.config import where_text_goes
from deerflow.config.app_config import get_app_config
from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.config.ui_config import product_name
from deerflow.constants import WHO_CAN_SEE_CONTEXT_KEY
from deerflow.mcp import user_config
from deerflow.models.run_findings import findings_for, release_findings
from deerflow.persistence.agent_instances.model import AgentConversationRow
from deerflow.persistence.channel_connections.model import ChannelConnectionRow, ChannelConversationRow
from deerflow.persistence.channel_thread_bindings.model import ChannelThreadBindingRow
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.shared_publications.model import SharedPublicationRow
from deerflow.persistence.thread_meta import make_thread_store
from deerflow.persistence.thread_shares.model import ThreadShareRow
from deerflow.tools.builtins.who_can_see_tool import NAME, WHO_CAN_SEE_PROMPT, who_can_see_tool

SLATE = {"kind": "im_channel", "provider": "slate"}


@pytest.fixture
def opened(monkeypatch):
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)


# ── what the tool returns ─────────────────────────────────────────────────────


async def asked(read, about="models", *, channel=None, run_id=None):
    tool = who_can_see_tool(read, model="Slim", channel=channel)
    return await tool.coroutine(runtime=SimpleNamespace(context={"run_id": run_id}), about=about)


@pytest.mark.asyncio
async def test_all_of_it_comes_back_with_a_button_to_the_part_that_was_asked_about():
    async def read(model, answered):
        return f"The facts. {model} {answered}"

    models, button = await asked(read)
    people, other = await asked(read, "people")
    assert models == people and models.startswith("The facts. Slim None")
    assert (button, other) == ({"who_can_see": {"part": "models"}}, {"who_can_see": {"part": "people"}})


@pytest.mark.asyncio
async def test_in_a_chat_app_it_says_where_the_page_is():
    async def read(model, answered):
        return "The facts."

    told, button = await asked(read, channel="slate")
    assert button is None
    assert "No button can be shown" in told and "end your answer with it" in told


@pytest.mark.asyncio
async def test_the_model_that_answers_in_place_of_the_one_set_is_named():
    seen = []

    async def read(model, answered):
        seen.append((model, answered))
        return ""

    findings = findings_for("run-who")
    try:
        findings.answered_by("m1", "bold", "Bold", None, "company", subagent=False)
        findings.answered_by("m2", "deep", "Deep", None, "company", subagent=True)
        await asked(read, run_id="run-who")
    finally:
        release_findings("run-who")
    assert seen == [("Slim", "Bold")]


@pytest.mark.asyncio
async def test_what_cannot_be_read_is_said_and_not_made_up():
    async def read(model, answered):
        raise RuntimeError("the secret reason")

    told, button = await asked(read)
    assert "could not be read right now" in told and "secret" not in told
    assert button == {"who_can_see": {"part": "models"}}


# ── who reads what ────────────────────────────────────────────────────────────


def request_of(app, role="user"):  # noqa: F811
    return SimpleNamespace(app=app, state=SimpleNamespace(user=SimpleNamespace(id="ann", system_role=role), auth_source="session"))


@pytest.fixture
def bound(app, admin, opened, monkeypatch):  # noqa: F811
    """Binds for one kind of chat and reads what the AI would read there."""
    config = get_app_config()
    policy = config.model_policy if isinstance(config.model_policy, dict) else {}
    monkeypatch.setattr(config, "model_policy", {**policy, "included": {"en": "Everyday use is included.", "zh": "包含日常使用。"}})
    monkeypatch.setattr(who_can_see_here, "get_app_config", lambda: config)
    monkeypatch.setattr(who_can_see_here, "_provider_label", lambda config: "Hostwell")

    server = {"type": "http", "url": "https://crm.test/mcp"}
    monkeypatch.setattr(ExtensionsConfig, "from_file", classmethod(lambda cls, *args: ExtensionsConfig.model_validate({"mcpServers": {"crm": server}})))
    monkeypatch.setattr(user_config, "read_user_mcp_config", lambda user: {"mcpServers": {"her-ledger": server} if user == "ann" else {}})
    app.state.thread_store = make_thread_store(get_session_factory(), None)
    asyncio.run(app.state.thread_store.create("own", user_id="ann"))

    def bind(*, role="user", browser=True, origin=None, alone=True, locale="en-US", user_id="ann", chat="own"):
        monkeypatch.setattr(company_connection_runs, "admitted_web_chat_request", lambda request: browser)
        return who_can_see_here.bind_for_the_ai(request_of(app, role), config, user_id, thread_id=chat, origin=origin, alone=alone, locale=locale)

    return bind


def test_a_switch_is_in_the_next_answer(app, admin, bound, monkeypatch):  # noqa: F811
    """On a page somebody has open, at its next load; in a chat already running, at the next question."""
    person = _person(app)
    read = bound()
    # Read anew as in the product: the fixture holds one configuration still.
    monkeypatch.setattr(who_can_see_here, "get_app_config", get_app_config)
    last = rows(admin)[-1]
    shown = next(model for model in admin.get("/api/models").json()["models"] if model["name"] == last)
    name = shown.get("display_name") or last

    def page() -> str:
        parts = person.get("/api/who-can-see").json()["parts"]
        return str([dict(company["facts"]).get("Runs") for part in parts for block in part["blocks"] for company in block.get("companies", ())])

    def answer() -> str:
        return asyncio.run(read("Slim", None))

    assert name in page() and name in answer()
    for on in (False, True):
        assert admin.put("/api/ai-models/switch", json={"name": last, "on": on}).status_code == 200
        assert (name in page()) is on
        assert (name in answer()) is on


@pytest.mark.asyncio
async def test_only_an_administrator_whose_chat_nobody_else_reads_gets_the_providers_name(app, bound):  # noqa: F811
    own = await bound(role="admin")("Slim", None)
    assert "Hostwell" in own and "Everyday use is included." in own
    for kind in (
        {"role": "user"},
        {"role": "admin", "alone": False},
        {"role": "admin", "browser": False, "origin": SLATE},
    ):
        told = await bound(**kind)("Slim", None)
        assert "Hostwell" not in told and "is included" not in told, kind
        assert "The IT company that runs" in told, kind


async def add(*rows):
    async with get_session_factory()() as db:
        await db.execute(text("PRAGMA foreign_keys=OFF"))
        for row in rows:
            db.add(row)
            await db.flush()
        await db.commit()
        await db.execute(text("PRAGMA foreign_keys=ON"))


def link_of(chat, **more):
    now = datetime.now(UTC)
    return ThreadShareRow(share_id=chat, token_hash=chat, thread_id=chat, owner_id="ann", checkpoint_id="c", seq=1, snapshot={}, created_at=now, expires_at=now + timedelta(days=1), **more)


def shared(chat, path=MANIFEST_SOURCE, **more):
    return SharedPublicationRow(publication_id=chat, path=chat, size=1, sha256="0", published_by="ann", from_thread_id=chat, from_path=path, **more)


GONE = datetime(2026, 1, 1, tzinfo=UTC)
CHANNEL = {"channel_source": {"type": "im_channel", "provider": "slate"}}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("owner", "metadata", "rows", "alone"),
    [
        ("ann", {}, lambda: [], True),
        ("ben", {}, lambda: [], False),
        (None, {}, lambda: [], False),
        # Bridged from a group chat that is still active.
        ("ann", CHANNEL, lambda: [], False),
        ("ann", {}, lambda: [ChannelThreadBindingRow(key="k", channel_name="slate", chat_id="c", thread_id="chat", created_at=1, updated_at=1)], False),
        (
            "ann",
            {},
            lambda: [
                ChannelConnectionRow(id="line", owner_user_id="ann", provider="slate", status="connected"),
                ChannelConversationRow(id="talk", connection_id="line", owner_user_id="ann", provider="slate", external_conversation_id="c", thread_id="chat"),
            ],
            False,
        ),
        ("ann", {}, lambda: [AgentConversationRow(thread_id="chat", instance_id="synth", requester_id="ann", creation_id="c", kind="conversation")], False),
        ("ann", {}, lambda: [shared("chat")], False),
        ("ann", {}, lambda: [shared("chat", removed_at=GONE)], True),
        # A file of the chat, shared by itself.
        ("ann", {}, lambda: [shared("chat", path="/mnt/user-data/outputs/a.txt")], True),
        ("ann", {}, lambda: [link_of("chat")], False),
        ("ann", {}, lambda: [link_of("chat", revoked_at=GONE)], True),
    ],
)
async def test_the_provider_is_named_in_an_administrators_private_chat_only(app, bound, owner, metadata, rows, alone):  # noqa: F811
    await app.state.thread_store.create("chat", user_id=owner, metadata=metadata)
    await add(*rows())
    told = await bound(role="admin", chat="chat")("Slim", None)
    assert ("Hostwell" in told, "Everyday use is included." in told, "her-ledger" in told) == (alone, alone, alone)
    assert "crm" in told and ("# Not said here" in told) is not alone


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["user", "admin"])
async def test_ones_own_services_are_named_only_where_nobody_else_reads(app, bound, role):  # noqa: F811
    assert "her-ledger" in await bound(role=role)("Slim", None)
    for kind in ({"alone": False}, {"browser": False, "origin": SLATE}, {"chat": "missing"}):
        told = await bound(role=role, **kind)("Slim", None)
        assert "her-ledger" not in told and "crm" in told, kind


def section(told: str, title: str) -> str:
    return told.partition(f"# {title}\n")[2].partition("\n# ")[0]


@pytest.mark.asyncio
async def test_the_model_facts_do_not_depend_on_who_is_asking_or_who_else_is_there(app, bound):  # noqa: F811
    await app.state.thread_store.create("people", user_id="ben")
    await app.state.thread_store.create("synth", user_id="ann")
    await add(AgentConversationRow(thread_id="synth", instance_id="synth", requester_id="ann", creation_id="c", kind="conversation"))
    # Alone, in a synth's chat and in a colleague's; "Bold" stands where another model answers.
    told = [await bound(**kind)(model, None) for kind, model in (({}, "Slim"), ({}, "Bold"), ({"chat": "synth", "alone": False}, "Slim"), ({"chat": "people"}, "Slim"))]
    models = {section(answer, "The AI models") for answer in told}
    assert len(models) == 1 and "Trains AI with it" in models.pop()
    assert [section(answer, "The model in use").strip() for answer in told] == ["Slim", "Bold", "Slim", "Slim"]


@pytest.mark.asyncio
async def test_a_custom_agent_with_its_own_model_reads_the_same_facts(app, bound, model_control_assembly, monkeypatch):  # noqa: F811
    """The agent is set up on disk and assembled as for a run; the tool it gets is the one called."""
    from deerflow.config.agents_config import load_agent_config
    from deerflow.config.paths import get_paths

    home = get_paths().user_agent_dir("ann", "stocktaker")
    home.mkdir(parents=True)
    plain = bound()
    config = who_can_see_here.get_app_config()
    own = [row.name for row in config.models][-1]
    (home / "config.yaml").write_text(f"name: stocktaker\nmodel: {own}\n", encoding="utf-8")
    monkeypatch.setattr(lead_agent_module, "load_agent_config", load_agent_config)
    compiled = lead_agent_module._make_lead_agent({"context": {"user_id": "ann", "agent_name": "stocktaker", WHO_CAN_SEE_CONTEXT_KEY: plain}}, app_config=config)
    tool = next(tool for tool in compiled["tools"] if tool.name == NAME)
    told, _ = await tool.coroutine(runtime=SimpleNamespace(context={}), about="models")
    ordinary = await plain("Slim", None)
    assert section(told, "The AI models") == section(ordinary, "The AI models")
    named = config.get_model_config(own)
    assert section(told, "The model in use").strip() == (named.display_name or own) != "Slim"


@pytest.mark.asyncio
@pytest.mark.parametrize("read_by_others", ["a link to the chat", "a shared synth"])
async def test_the_provider_stays_unnamed_in_tool_output_and_memory_of_a_shared_chat(app, bound, read_by_others):  # noqa: F811
    """An administrator asks; what the call leaves in the chat, and what memory is made of."""
    from langgraph.graph import START, MessagesState, StateGraph
    from langgraph.prebuilt import ToolNode

    from deerflow.agents.memory.backends.deermem.deermem.core.message_processing import filter_messages_for_memory

    if read_by_others == "a link to the chat":
        await add(link_of("own"))
        read = bound(role="admin")
    else:
        await app.state.thread_store.create("synth", user_id="ann")
        await add(AgentConversationRow(thread_id="synth", instance_id="synth", requester_id="ann", creation_id="c", kind="conversation"))
        read = bound(role="admin", chat="synth", alone=False)
    graph = StateGraph(MessagesState, context_schema=dict)
    graph.add_node("tools", ToolNode([who_can_see_tool(read, model="Slim", channel=None)]))
    graph.add_edge(START, "tools")
    call = {"type": "tool_call", "name": NAME, "args": {"about": "models"}, "id": "call"}
    asked_of = [HumanMessage("Who reads this?"), AIMessage("", tool_calls=[call])]
    messages = (await graph.compile().ainvoke({"messages": asked_of}, context={"run_id": "run-1"}))["messages"]
    result = messages[-1]
    assert "The IT company that runs" in result.content and "Hostwell" not in result.content + str(result.artifact)
    remembered = filter_messages_for_memory([*messages, AIMessage("The IT company that runs your company's server can.")])
    assert [message.type for message in remembered] == ["human", "ai"]
    assert "Hostwell" not in str([message.content for message in remembered])


@pytest.mark.asyncio
async def test_a_chat_that_cannot_be_looked_at_counts_as_read_by_others(app, bound, monkeypatch):  # noqa: F811
    async def broken(*args, **kwargs):
        raise RuntimeError("away")

    monkeypatch.setattr(app.state.thread_store, "get", broken)
    told = await bound(role="admin")("Slim", None)
    assert "# Your chats" in told and "Hostwell" not in told and "her-ledger" not in told


@pytest.mark.asyncio
async def test_a_chat_is_looked_at_again_at_each_question(app, bound):  # noqa: F811
    read = bound(role="admin")
    assert "Hostwell" in await read("Slim", None)
    await add(shared("own"))
    assert "Hostwell" not in await read("Slim", None)
    # A chat nobody has a record of isn't taken to be private.
    assert "Hostwell" not in await bound(role="admin", chat="missing")("Slim", None)


@pytest.mark.asyncio
async def test_in_a_chat_app_the_place_of_the_page_is_told_in_the_readers_language(app, bound):  # noqa: F811
    product = product_name(get_app_config())
    english = await bound(browser=False, origin=SLATE)("Slim", None)
    assert f'You find this in {product} on the web, under Settings, "Who can see what".' in english
    chinese = await bound(browser=False, origin=SLATE, locale="zh-CN")("Slim", None)
    assert f"你可以在网页版 {product} 的“设置 > 谁能看到什么”中找到这些内容。" in chinese
    assert "on the web, under Settings" not in chinese
    assert "谁能看到什么”中找到" not in await bound(locale="zh-CN")("Slim", None)


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["user", "admin"])
async def test_the_ai_reads_the_very_page(app, bound, role):  # noqa: F811
    told = await bound(role=role)("Slim", None)
    page = await who_can_see_here.parts(app, administrator=role == "admin", language="en", user_id="ann", listens=False)
    assert told.startswith(in_words(page, speaking=True))
    assert "# The model in use\nSlim" in told
    assert "never answer yes" in told


@pytest.mark.asyncio
async def test_a_stand_in_and_the_readers_language(app, bound):  # noqa: F811
    told = await bound(locale="zh-CN")("Slim", "Bold")
    assert "# 你的对话" in told
    assert "This chat is set to Slim. Bold answers right now" in told
    # Without the language of a page, the one the person chose there, or the one set for chat apps.
    assert "# Your chats" in await bound(locale=None, browser=False, origin=SLATE)("Slim", None)


@pytest.mark.asyncio
async def test_dictation_of_the_browser_is_told_only_to_who_writes_in_one(app, bound):  # noqa: F811
    assert "- Speaking:" in await bound()("Slim", None)
    assert "- Speaking:" not in await bound(browser=False, origin=SLATE)("Slim", None)


def test_no_other_run_can_read_it(bound, monkeypatch):
    assert bound(browser=False) is None
    assert bound(browser=False, origin={"kind": "github", "provider": "github"}) is None
    assert bound(user_id=None) is None
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", False)
    assert bound() is None


def test_a_company_that_is_the_provider_has_no_name_in_the_rules_of_a_colleague():
    from app.gateway.who_can_see import rules

    here = Here(product="Quill", provider="Hostwell")
    assert "Hostwell" in rules(here, administrator=True)
    assert "Hostwell" not in rules(here, administrator=False)


@pytest.mark.asyncio
@pytest.mark.parametrize(("locale", "sentence"), [("en-US", 'on the web, under Settings, "Who can see what".'), ("zh-CN", "的“设置 > 谁能看到什么”中找到这些内容。")])
async def test_a_failure_in_a_chat_app_still_says_where_the_page_is(app, bound, monkeypatch, locale, sentence):  # noqa: F811
    async def broken(*args, **kwargs):
        raise RuntimeError("the secret reason")

    monkeypatch.setattr(who_can_see_here, "read", broken)
    told, button = await asked(bound(browser=False, origin=SLATE, locale=locale), channel="slate")
    assert "could not be read right now" in told and sentence in told and "secret" not in told and button is None
    told, button = await asked(bound(locale=locale))
    assert "could not be read right now" in told and sentence not in told and button == {"who_can_see": {"part": "models"}}


# ── the runs that have the tool ───────────────────────────────────────────────


async def nothing(model, answered):
    return ""


@pytest.mark.parametrize(
    "context,offered",
    [
        ({}, True),
        ({"channel_name": "slate"}, True),
        ({"agent_name": "researcher"}, True),
        ({"is_subagent": True}, False),
        ({"is_bootstrap": True}, False),
        ({WHO_CAN_SEE_CONTEXT_KEY: None}, False),
        ({WHO_CAN_SEE_CONTEXT_KEY: "from a client"}, False),
    ],
)
def test_the_tool_and_its_lines_come_together(model_control_assembly, monkeypatch, context, offered):
    from deerflow.config.agents_config import AgentConfig

    config, *_ = model_control_assembly
    # An agent with connections of its own has it, too.
    monkeypatch.setattr(lead_agent_module, "load_agent_config", lambda *args, **kwargs: AgentConfig(name="researcher", mcp_plugins=[]))
    compiled = lead_agent_module._make_lead_agent({"context": {"user_id": "ann", WHO_CAN_SEE_CONTEXT_KEY: nothing, **context}}, app_config=config)
    assert (NAME in [tool.name for tool in compiled["tools"]]) is offered
    assert (WHO_CAN_SEE_PROMPT in compiled["system_prompt"]) is offered


@pytest.mark.parametrize("context", [{}, {"channel_name": "slate"}, {"is_plan_mode": True, "subagent_enabled": True}])
def test_the_tool_and_its_lines_are_all_that_an_assistant_gets_in_addition(model_control_assembly, context):
    config, *_ = model_control_assembly

    def compiled(**more):
        return lead_agent_module._make_lead_agent({"context": {"user_id": "ann", **context, **more}}, app_config=config)

    before, after = compiled(), compiled(**{WHO_CAN_SEE_CONTEXT_KEY: nothing})
    assert after["system_prompt"].count(WHO_CAN_SEE_PROMPT) == 1
    assert after["system_prompt"].replace(WHO_CAN_SEE_PROMPT, "") == before["system_prompt"]
    assert [tool.name for tool in after["tools"] if tool.name != NAME] == [tool.name for tool in before["tools"]]


def test_a_role_that_is_denied_the_tool_is_not_told_of_it(model_control_assembly):
    from deerflow.config.authorization_config import AuthorizationConfig

    config, *_ = model_control_assembly
    roles = {"user": {"models": {"allow": "*"}, "tools": {"allow": "*", "deny": [NAME]}}}
    config.authorization = AuthorizationConfig.model_validate({"enabled": True, "provider": {"use": "deerflow.authz.rbac:RbacAuthorizationProvider", "config": {"roles": roles}}})
    compiled = lead_agent_module._make_lead_agent({"context": {"user_id": "ann", "user_role": "user", WHO_CAN_SEE_CONTEXT_KEY: nothing}}, app_config=config)
    assert NAME not in [tool.name for tool in compiled["tools"]] and WHO_CAN_SEE_PROMPT not in compiled["system_prompt"]


@pytest.mark.parametrize("access", ["owner", "shared"])
def test_a_synth_has_it_and_may_call_it(monkeypatch, access):
    from test_agent_assembly_descriptor import TestLeadAgentAssembly
    from test_agent_execution_runtime import execution

    from deerflow.agent_instances.contract import AgentInstance
    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY

    config = TestLeadAgentAssembly._isolate_from_the_ambient_config(monkeypatch)
    synth = execution()
    synth = replace(synth, instance=AgentInstance(**vars(synth.instance), access=access))
    context = {AGENT_EXECUTION_CONTEXT_KEY: synth, WHO_CAN_SEE_CONTEXT_KEY: nothing}
    graph = lead_agent_module.assemble_lead_agent({"context": context, "configurable": {"thread_id": "chat"}}, app_config=config).graph
    assert NAME in {tool.name for tool in graph["tools"]}
    assert NAME in graph["middleware"][0].allowed_tool_names


@pytest.mark.asyncio
@pytest.mark.parametrize("ready", [True, False])
async def test_a_run_of_a_person_gets_the_reader_and_a_client_can_not_send_one(monkeypatch, ready):
    from test_gateway_services import _make_start_run_persistence_context

    from app.gateway import services
    from app.gateway.authz import AuthContext
    from app.gateway.routers.thread_runs import RunCreateRequest

    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", ready)
    monkeypatch.setattr(company_connection_runs, "admitted_web_chat_request", lambda request: True)
    from test_agent_runtime_admission import run_model

    from deerflow.config.app_config import AppConfig, set_app_config
    from deerflow.runtime.user_context import reset_current_user, set_current_user

    set_app_config(AppConfig.model_validate({"models": [run_model()], "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}}))
    request, _, _ = _make_start_run_persistence_context()
    request.state.user = SimpleNamespace(id="ann", system_role="user", role="user")
    request.state.auth = AuthContext(request.state.user, ["runs:create", "runs:read"])
    request.state.auth_source = "session"
    request.url = URL("https://quill.test/api/threads/current/runs")
    captured = []

    async def run_agent(*args, **kwargs):
        captured.append(kwargs)

    monkeypatch.setattr(services, "run_agent", run_agent)
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *_: object())
    current = set_current_user(request.state.user)
    sent = {WHO_CAN_SEE_CONTEXT_KEY: "forged"}
    try:
        body = RunCreateRequest(input={"messages": [{"role": "user", "content": "Who reads this?"}]}, context=sent, config={"context": sent, "configurable": sent})
        record = await services.start_run(body, "current", request)
        await record.task
    finally:
        reset_current_user(current)
    assert "forged" not in json.dumps(captured[0]["config"], default=str)
    assert callable(captured[0]["ctx"].who_can_see) is ready


def test_the_worker_hands_it_to_the_run_and_takes_none_from_a_caller():
    from deerflow.runtime.runs.worker import _build_runtime_context, _release_run_scoped_references

    assert WHO_CAN_SEE_CONTEXT_KEY not in _build_runtime_context("chat", "run", {WHO_CAN_SEE_CONTEXT_KEY: "forged"})
    context = _build_runtime_context("chat", "run", {}, who_can_see=nothing)
    assert context[WHO_CAN_SEE_CONTEXT_KEY] is nothing
    config = {"configurable": {WHO_CAN_SEE_CONTEXT_KEY: nothing}, "context": context}
    _release_run_scoped_references([config], context, None)
    assert WHO_CAN_SEE_CONTEXT_KEY not in context and WHO_CAN_SEE_CONTEXT_KEY not in config["configurable"]


# ── what the model reads and the page gets, through a real tool call ──────────


@pytest.mark.asyncio
async def test_a_call_of_the_model_gets_the_facts_and_the_button():
    from langgraph.graph import START, MessagesState, StateGraph
    from langgraph.prebuilt import ToolNode

    async def read(model, answered):
        return "The facts."

    graph = StateGraph(MessagesState, context_schema=dict)
    graph.add_node("tools", ToolNode([who_can_see_tool(read, model="Slim", channel=None)]))
    graph.add_edge(START, "tools")
    call = {"type": "tool_call", "name": NAME, "args": {"about": "models"}, "id": "call"}
    done = await graph.compile().ainvoke({"messages": [AIMessage("", tool_calls=[call])]}, context={"run_id": "run-1"})
    answer = done["messages"][-1]
    assert answer.content.startswith("The facts.") and answer.artifact == {"who_can_see": {"part": "models"}}
