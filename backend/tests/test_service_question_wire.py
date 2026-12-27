"""What a remote MCP server is told about questions, and how its question and the replay travel.

Remote MCP discovery and invocation both advertise the elicitation
capability in ``params._meta``. A ``resultType: "input_required"`` answer
raises ``ServiceAsksFirst`` (never a result, never its text); a replay repeats
the call with ``requestState`` and ``inputResponses`` beside ``_meta``. A form
is shown only when it has exactly one field whose values are listed.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx2
import pytest
from support.asking_service import FOUR, MARKER, TWO, AskingService, form
from support.mcp_endpoint_stubs import EndpointStub
from support.service_installation import service_installation  # noqa: F401 - fixture

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.config.ui_config import UiConfig
from deerflow.mcp import service_connections as runtime
from deerflow.mcp import wire
from deerflow.mcp.service_questions import ServiceAsksFirst, ServiceQuestionExpired, choice_kind, input_responses, read_form
from deerflow.mcp.tool_call import McpError
from deerflow.mcp.tools import get_mcp_tools_by_server

CAPABILITIES = {wire.CLIENT_CAPABILITIES_KEY: {"elicitation": {"form": {}}}}


@pytest.fixture(autouse=True)
def product(monkeypatch):
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(ui=UiConfig(product_name="Example Desk")))


async def _tool(stub, transport="http"):
    config = ExtensionsConfig(mcpServers={"records": {"type": transport, "url": stub.url("/mcp" if transport == "http" else "/sse")}})
    grouped = await get_mcp_tools_by_server(config, server_names={"records"}, raise_on_error=True)
    return grouped["records"].tools[0]


async def _ask(tool, args=None):
    with pytest.raises(ServiceAsksFirst) as caught:
        await tool.ainvoke({"type": "tool_call", "id": "call-1", "name": tool.name, "args": args or {"text": "hello"}})
    return caught.value


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["http", "sse"])
async def test_list_and_call_requests_carry_the_elicitation_capability(transport):
    assert wire.CLIENT_CAPABILITIES_KEY == "io.modelcontextprotocol/clientCapabilities"
    with EndpointStub() as stub:
        tool = await _tool(stub, transport)
        await tool.ainvoke({"text": "x"})
        metas = [message["params"]["_meta"] for method in ("tools/list", "tools/call") for message in stub.requests_of(method)]
        assert len(metas) == 2 and all(meta.items() >= CAPABILITIES.items() for meta in metas)


@pytest.mark.asyncio
async def test_a_catalogue_connection_declares_it_too(service_installation):  # noqa: F811
    env = service_installation("sample-mail")
    definition = runtime.stored_definitions()["sample-mail"]
    found = await runtime.discover_service_connection("sample-mail", expected_definition=definition)
    await found.tools[0].ainvoke({})
    metas = [message["params"]["_meta"] for method in ("tools/list", "tools/call") for message in env.stub.requests_of(method)]
    assert metas and all(meta.items() >= CAPABILITIES.items() for meta in metas)


@pytest.mark.asyncio
async def test_an_asking_answer_raises_the_question_and_never_returns_its_text():
    with EndpointStub() as stub:
        stub.tool_answers["echo"] = asking = AskingService(FOUR)
        tool = await _tool(stub)
        question = await _ask(tool)
        assert question.form is not None and [choice.value for choice in question.form.choices] == [value for value, _ in FOUR]
        assert [choice.kind for choice in question.form.choices] == ["once", "always", "always", "decline"]
        assert question.request_state == "opaque-state-1" and question.tool == "echo" and question.server == "records"
        assert MARKER in question.form.message
        assert MARKER not in str(question) and MARKER not in repr(question) and "opaque-state" not in repr(question)
        assert asking.rounds == 1


@pytest.mark.asyncio
async def test_a_personal_address_connection_marks_the_question_personal(monkeypatch):
    with EndpointStub() as stub:
        stub.tool_answers["echo"] = AskingService(FOUR)
        config = ExtensionsConfig(mcpServers={"records": {"type": "http", "url": stub.url("/mcp")}})
        monkeypatch.setattr("deerflow.mcp.user_config.load_user_mcp_config", lambda owner: config)
        monkeypatch.setattr("deerflow.mcp.personal_access.authorized_personal_config", AsyncMock(return_value=config))
        grouped = await get_mcp_tools_by_server(config, server_names={"records"}, personal_user_id="ana", raise_on_error=True)
        assert (await _ask(grouped["records"].tools[0])).scope == "personal"


def test_the_mark_of_an_address_is_the_one_that_stored_questions_carry():
    """Another release may have stored it, and an older one may have to read it."""
    marks = [wire._binding({"url": "https://example.test/r"}, "address", "company", stateless=stateless) for stateless in (False, True)]
    assert marks == ["bf45dbc21d71ec52c4fbdc1e8c542a3700a5b52124366aa912825e0839a0dbfd", "d70df065ca04195771f1dbd946a121123377a93220a8faf4fd0e80eb591b2a63"]


@pytest.mark.parametrize("other", ["http://example.test/r", "https://elsewhere.test/r", "https://example.test:8000/r", "https://example.test/other"])
def test_endpoint_changes_break_an_address_binding(other):
    current = wire._binding({"url": "https://example.test/r"}, "address", "company")
    assert current != wire._binding({"url": other}, "address", "company")
    assert current != wire._binding({"url": "https://example.test/r"}, "address", "personal")


@pytest.mark.asyncio
async def test_the_replay_repeats_the_call_with_the_state_and_answer_beside_meta():
    with EndpointStub() as stub:
        stub.tool_answers["echo"] = asking = AskingService(TWO)
        tool = await _tool(stub)
        question = await _ask(tool, {"text": "send it"})
        token = wire.replaying.set(wire.Replay("echo", question.request_state, input_responses(question.form, "ALLOW_THIS_TIME"), question.connection_binding, 1))
        try:
            content = await tool.ainvoke({"type": "tool_call", "id": "call-2", "name": tool.name, "args": {"text": "send it"}})
        finally:
            wire.replaying.reset(token)
        assert "done:ALLOW_THIS_TIME" in content.content[0]["text"]
        [replay] = asking.replays
        assert replay["name"] == "echo" and replay["arguments"] == {"text": "send it"}
        assert replay["requestState"] == "opaque-state-1"
        assert replay["inputResponses"] == {"approval": {"action": "accept", "content": {"decision": "ALLOW_THIS_TIME"}}}
        assert set(replay) == {"name", "arguments", "_meta", "requestState", "inputResponses"}
        assert "requestState" not in replay["_meta"] and "inputResponses" not in replay["_meta"]
        assert asking.mismatches == []


def _status(code):
    request = httpx2.Request("POST", "https://example.test/r")
    return httpx2.HTTPStatusError(str(code), request=request, response=httpx2.Response(code, request=request))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "sent"),
    [(httpx2.ReadTimeout("late"), True), (_status(503), True), (_status(401), False), (ExceptionGroup("in the transport", [_status(401)]), False), ("moved", False), ("no session", False)],
    ids=["no reply", "503", "401", "401 in a group", "the connection moved", "no session"],
)
async def test_an_answer_counts_as_sent_once_it_is_handed_over_unless_the_service_refused_the_sign_in(monkeypatch, failure, sent):
    connection = {"transport": "streamable_http", "url": "https://example.test/r", "headers": {}}

    async def handed_over(*_):
        assert replay.sent
        raise failure

    @asynccontextmanager
    async def session(*_args, **_options):
        if failure == "no session":
            raise httpx2.ConnectError("nobody there")
        yield SimpleNamespace(call=handed_over, protocol="a", stateless=False)

    monkeypatch.setattr(wire, "_opened", session)
    binding = "elsewhere" if failure == "moved" else wire._binding(connection, "records", "company", stateless=False)
    replay = wire.Replay("echo", "opaque", {}, binding, 1)
    token = wire.replaying.set(replay)
    try:
        with pytest.raises(Exception):  # noqa: B017 -- the failure itself, or the moved connection
            await wire.call_remote_tool(connection, "echo", {}, server="records")
    finally:
        wire.replaying.reset(token)
    assert bool(replay.sent) == sent


@pytest.mark.asyncio
async def test_a_replay_for_another_tool_carries_nothing():
    with EndpointStub() as stub:
        stub.tool_answers["echo"] = asking = AskingService(TWO)
        tool = await _tool(stub)
        token = wire.replaying.set(wire.Replay("other", "opaque-state-1", {}, "other-binding", 1))
        try:
            await _ask(tool)
        finally:
            wire.replaying.reset(token)
        assert asking.replays == []


@pytest.mark.asyncio
async def test_a_refused_state_on_a_replay_is_an_expired_question_and_elsewhere_an_error():
    with EndpointStub() as stub:
        stub.tool_answers["echo"] = AskingService(TWO, then="expire")
        tool = await _tool(stub)
        question = await _ask(tool)
        token = wire.replaying.set(wire.Replay("echo", question.request_state, input_responses(question.form, "DENY_REQUEST"), question.connection_binding, 1))
        try:
            with pytest.raises(ServiceQuestionExpired):
                await tool.ainvoke({"type": "tool_call", "id": "call-2", "name": tool.name, "args": {"text": "hello"}})
        finally:
            wire.replaying.reset(token)
        stub.tool_answers["echo"] = {"error": {"code": -32602, "message": "Invalid params"}}
        with pytest.raises(McpError):
            await tool.ainvoke({"text": "x"})


@pytest.mark.asyncio
async def test_without_the_declaration_the_service_refuses_with_its_code(monkeypatch):
    monkeypatch.setattr(wire, "_declares_questions", False)
    with EndpointStub() as stub:
        stub.tool_answers["echo"] = AskingService(TWO)
        tool = await _tool(stub)
        with pytest.raises(McpError) as caught:
            await tool.ainvoke({"text": "x"})
        assert caught.value.code == -32021
        assert all("io.modelcontextprotocol/clientCapabilities" not in message["params"]["_meta"] for message in stub.requests_of("tools/list"))


@pytest.mark.asyncio
async def test_the_shape_log_counts_choices_and_names_no_text(caplog):
    caplog.set_level(logging.INFO, logger="deerflow.mcp.answer_shape")
    with EndpointStub() as stub:
        stub.tool_answers["echo"] = AskingService(FOUR)
        tool = await _tool(stub)
        await _ask(tool)
    [line] = [record.getMessage() for record in caplog.records if "tool=echo" in record.getMessage()]
    assert "result_type=input_required" in line and "question=choices:4" in line
    for secret in (MARKER, "Just this time", "ALLOW_THIS_TIME", "opaque-state", "supplier"):
        assert secret not in line


def _single(spec, *, key="approval", extra=None):
    return {"inputRequests": {key: {"method": "elicitation/create", "params": {"mode": "form", "message": "m", "requestedSchema": {"type": "object", "properties": {"decision": spec, **(extra or {})}}}}}}


@pytest.mark.parametrize(
    "result",
    [
        _single({"type": "string", "enum": ["ALLOW", "DENY"]}, extra={"note": {"type": "string"}}),
        _single({"type": "number", "enum": [1, 2]}),
        _single({"type": "boolean"}),
        _single({"type": "string"}),
        {"inputRequests": {"a": form(TWO), "b": form(TWO)}},
        {"inputRequests": {"a": {**form(TWO), "method": "sampling/createMessage"}}},
        {"inputRequests": {"a": {**form(TWO), "params": {**form(TWO)["params"], "mode": "url"}}}},
        _single({"type": "string", "enum": [f"ALLOW_{n}" for n in range(65)]}),
        _single({"type": "string", "enum": ["ALLOW", "ALLOW"]}),
        {"inputRequests": {"a": form(TWO, message="x" * 16_001)}},
        {},
    ],
    ids=["two-fields", "number", "boolean", "free-text", "two-requests", "not-elicitation", "url-mode", "65-choices", "repeated-value", "long-message", "no-requests"],
)
def test_unreadable_forms_give_no_choices(result):
    assert read_form(result) is None


def test_a_titled_one_of_and_missing_labels_read_as_choices():
    assert [(c.value, c.label) for c in read_form({"inputRequests": {"a": form(TWO, style="oneOf")}}).choices] == TWO
    choices = read_form(_single({"type": "string", "enum": [f"ALLOW_{n}" for n in range(50)]})).choices
    assert len(choices) == 50 and choices[0].label == "ALLOW_0"


@pytest.mark.parametrize(
    ("value", "kind"),
    [
        ("DENY", "decline"),
        ("DENY_ALWAYS", "decline"),
        ("always-deny", "decline"),
        ("ALLOW", "once"),
        ("ALLOW_THIS_TIME", "once"),
        ("ALWAYS_ALLOW_ACTION", "always"),
        ("allow.always", "always"),
        ("ALLOWANCE", "other"),
        ("UNDENYABLE", "other"),
        ("YES", "other"),
    ],
)
def test_choice_kinds_are_read_from_whole_words(value, kind):
    assert choice_kind(value) == kind
