"""A remote service is spoken to in one form of the protocol: by handshake, or stateless.

The stand-ins take the handshake, the stateless form or either, and answer 400
to a request with parts of each, as services in use do. ``server/discover``
settles it once, and every path to a remote service goes by the outcome.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from importlib.metadata import version
from types import SimpleNamespace

import httpx
import pytest
from mcp.shared.exceptions import McpError
from support.asking_service import TWO, AskingService
from support.mcp_endpoint_stubs import STATELESS_VERSION, EndpointStub
from support.service_endpoint_stub import Reply
from support.service_installation import service_installation  # noqa: F401 - fixture

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.config.ui_config import UiConfig
from deerflow.mcp import remote_calls, stateless_http
from deerflow.mcp import service_connections as runtime
from deerflow.mcp.service_connections import http_status_of
from deerflow.mcp.service_questions import ServiceAsksFirst, input_responses
from deerflow.mcp.tools import get_mcp_tools_by_server
from deerflow.persistence.service_connections.model import ConnectionServiceRow

VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
FORMS = ["handshake", "both", "stateless"]


@pytest.fixture(autouse=True)
def product(monkeypatch):
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(ui=UiConfig(product_name="Example Desk")))


async def _tools(stub, transport="http", **more):
    definition = {"type": transport, "url": stub.url("/mcp" if transport == "http" else "/sse"), **more}
    grouped = await get_mcp_tools_by_server(ExtensionsConfig(mcpServers={"records": definition}), server_names={"records"}, raise_on_error=True)
    return grouped["records"].tools


def _methods(stub):
    return [json.loads(request.body).get("method") for request in stub.requests if request.method == "POST" and request.body[:1] == b"{"]


def _assert_no_request_mixes_the_forms(stub):
    for request in stub.requests:
        if request.method != "POST" or request.body[:1] != b"{":
            continue
        message = json.loads(request.body)
        named = ((message.get("params") or {}).get("_meta") or {}).get(VERSION_KEY)
        assert named in (None, STATELESS_VERSION), message
        assert (named is not None) == (request.headers.get("mcp-protocol-version") == STATELESS_VERSION), (message, request.headers)


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", FORMS)
async def test_a_service_of_each_form_lists_and_runs_its_tools(serves):
    with EndpointStub() as stub:
        stub.serves = serves
        tools = await _tools(stub)
        assert [tool.name for tool in tools] == ["records_echo"]
        content = await tools[0].ainvoke({"text": "hello"})
        assert [block["text"] for block in content] == ["echo:hello"]
        _assert_no_request_mixes_the_forms(stub)
        assert ("initialize" in _methods(stub)) == (serves == "handshake")
        assert _methods(stub).count("server/discover") == 1, "asked once, then remembered"
        assert _methods(stub).count("tools/call") == 1


@pytest.mark.asyncio
async def test_the_older_event_stream_transport_is_never_asked():
    with EndpointStub() as stub:
        tools = await _tools(stub, "sse")
        await tools[0].ainvoke({"text": "hello"})
        assert "server/discover" not in _methods(stub)
        _assert_no_request_mixes_the_forms(stub)


@pytest.mark.asyncio
async def test_a_stateless_request_says_everything_itself():
    with EndpointStub() as stub:
        stub.serves = "stateless"
        tools = await _tools(stub, headers={"X-Desk": "blue", "Mcp-Method": "something-else", "Content-Type": "text/plain"})
        arguments = {"text": "naïve ☕", "nested": {"keep": None, "list": [1, None]}, "nothing": None}
        tools[0].args_schema = {"type": "object", "properties": {}, "additionalProperties": True}
        await tools[0].ainvoke(arguments)
        [call] = stub.requests_of("tools/call")
        assert call["params"] == {
            "name": "echo",
            "arguments": arguments,
            "_meta": {
                VERSION_KEY: STATELESS_VERSION,
                "io.modelcontextprotocol/clientInfo": {"name": "Example Desk", "version": version("deerflow-harness")},
                "io.modelcontextprotocol/clientCapabilities": {"elicitation": {"form": {}}},
            },
        }
        sent = stub.requests[-1].headers
        assert {name: sent.get(name) for name in ("content-type", "mcp-method", "mcp-name", "x-desk")} == {"content-type": "application/json", "mcp-method": "tools/call", "mcp-name": "echo", "x-desk": "blue"}
        assert "mcp-session-id" not in sent


@pytest.mark.asyncio
async def test_a_client_without_questions_still_states_its_capabilities(monkeypatch):
    monkeypatch.setattr(remote_calls, "_declares_questions", False)
    with EndpointStub() as stub:
        stub.serves = "stateless"
        await _tools(stub)
        [listing] = stub.requests_of("tools/list")
        assert listing["params"]["_meta"]["io.modelcontextprotocol/clientCapabilities"] == {}


@pytest.mark.asyncio
async def test_a_streamed_answer_is_read_past_its_notifications():
    with EndpointStub() as stub:
        stub.serves, stub.stateless_media = "stateless", "sse"
        [tool] = await _tools(stub)
        content = await tool.ainvoke({"text": "hello"})
        assert [block["text"] for block in content] == ["echo:hello"]


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", FORMS)
@pytest.mark.parametrize("profile", ["sample-reach", "sample-mail"], ids=["typed-key", "sign-in"])
async def test_a_catalogue_connection_lists_calls_and_checks(service_installation, profile, serves):  # noqa: F811
    env = service_installation(profile)
    env.stub.serves = serves
    definition = runtime.stored_definitions()[profile]
    found = await runtime.discover_service_connection(profile, expected_definition=definition)
    assert found.reason is None and found.tools
    await found.tools[0].ainvoke({})
    checked = await runtime.probe_connection(env.id)
    assert checked["problem"] is None and checked["state"] == "connected" and checked["tool_count"]
    _assert_no_request_mixes_the_forms(env.stub)


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", FORMS)
async def test_a_key_is_checked_before_it_is_saved(service_installation, serves):  # noqa: F811
    env = service_installation("sample-reach")
    env.stub.serves = serves
    values = {field.name: (env.stub.key if field.secret else env.stub.location) for field in env.entry.key_fields}
    assert await runtime.probe_service_key("sample-reach", values)
    with pytest.raises(runtime.ServiceConnectionUnavailable) as refused:
        await runtime.probe_service_key("sample-reach", {name: "wrong" for name in values})
    assert refused.value.reason == "refused"


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", FORMS)
async def test_an_expired_sign_in_is_renewed_not_reconnected(service_installation, serves):  # noqa: F811
    env = service_installation("sample-mail")
    env.stub.serves = serves
    definition = runtime.stored_definitions()["sample-mail"]
    env.stub.authority.access.clear()
    found = await runtime.discover_service_connection("sample-mail", expected_definition=definition)
    assert found.reason is None and found.tools
    env.stub.authority.access.clear()
    await found.tools[0].ainvoke({})
    # The handshake meets the refusal before the call is sent; without one, the call itself does.
    assert _methods(env.stub).count("tools/call") == (1 if serves == "handshake" else 2)


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", FORMS)
async def test_a_question_is_asked_and_its_answer_goes_back(serves):
    with EndpointStub() as stub:
        stub.serves = serves
        stub.tool_answers["echo"] = asking = AskingService(TWO)
        [tool] = await _tools(stub)
        call = {"type": "tool_call", "id": "call-1", "name": tool.name, "args": {"text": "send it"}}
        with pytest.raises(ServiceAsksFirst) as asked:
            await tool.ainvoke(call)
        question = asked.value
        token = remote_calls.replaying.set(remote_calls.Replay("echo", question.request_state, input_responses(question.form, "ALLOW_THIS_TIME"), question.connection_binding, 1))
        try:
            answered = await tool.ainvoke(call)
        finally:
            remote_calls.replaying.reset(token)
        assert "done:ALLOW_THIS_TIME" in answered.content[0]["text"]
        [replay] = asking.replays
        assert replay["requestState"] == "opaque-state-1" and asking.mismatches == []
        _assert_no_request_mixes_the_forms(stub)


LISTED = {"result": {"supportedVersions": [STATELESS_VERSION]}}


def _error(code):
    return {"jsonrpc": "2.0", "error": {"code": code, "message": "No"}}


def _asked(stub):
    return _methods(stub).count("server/discover")


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(value=1000.0)
    monkeypatch.setattr(stateless_http.time, "monotonic", lambda: now.value)
    return now


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "kept"),
    [
        ((200, {"result": {"supportedVersions": ["2025-11-25"]}}), "long"),
        ((404, _error(-32601)), "long"),
        ((200, _error(-32601)), "long"),
        ((400, _error(-32022)), "long"),
        ((404, None), "long"),
        ((405, None), "long"),
        ((200, {"result": {}}), "short"),
        ((400, _error(-32600)), "short"),
        ((400, None), "short"),
        ((202, None), "short"),
        ((200, {"id": "another", **LISTED}), "short"),
        ((500, None), "short"),
        ((403, None), "short"),
        ((429, None), "short"),
        ((401, None), "short"),
    ],
)
async def test_without_a_clear_yes_the_handshake_is_used_and_asking_stays_rare(reply, kept, clock):
    with EndpointStub() as stub:
        stub.discover_reply = reply
        [tool] = await _tools(stub)
        await tool.ainvoke({"text": "hello"})
        await tool.ainvoke({"text": "hello"})
        assert _asked(stub) == 1
        clock.value += stateless_http.UNCLEAR_SECONDS + 1
        await tool.ainvoke({"text": "hello"})
        assert _asked(stub) == {"long": 1, "short": 2}[kept]
        clock.value += stateless_http.CLEAR_SECONDS + 1
        await tool.ainvoke({"text": "hello"})
        assert _asked(stub) == {"long": 2, "short": 3}[kept]
        assert _methods(stub).count("tools/call") == 4
        _assert_no_request_mixes_the_forms(stub)


@pytest.mark.asyncio
async def test_a_stateless_service_in_use_is_not_asked_again(clock):
    with EndpointStub() as stub:
        stub.serves = "stateless"
        [tool] = await _tools(stub)
        for _ in range(3):
            clock.value += stateless_http.CLEAR_SECONDS - 1
            await tool.ainvoke({"text": "hello"})
        assert _asked(stub) == 1
        clock.value += stateless_http.CLEAR_SECONDS + 1
        await tool.ainvoke({"text": "hello"})
        assert _asked(stub) == 2


@pytest.mark.asyncio
async def test_a_service_silent_on_the_question_still_lists_within_a_short_limit(monkeypatch, caplog):
    monkeypatch.setattr(stateless_http, "ASK_SECONDS", 30)
    with EndpointStub() as stub, caplog.at_level(logging.INFO, logger="deerflow.mcp.answer_shape"):
        stub.discover_delay = 3
        [tool] = await _tools(stub, session_init_timeout=1.5)
        await tool.ainvoke({"text": "hello"})
        assert _asked(stub) == 1
        assert "form=handshake reason=timeout" in caplog.text


@pytest.mark.asyncio
async def test_an_older_service_that_answers_the_question_with_401_keeps_its_sign_in(service_installation):  # noqa: F811
    env = service_installation("sample-mail")
    env.stub.discover_reply = (401, None)
    definition = runtime.stored_definitions()["sample-mail"]
    found = await runtime.discover_service_connection("sample-mail", expected_definition=definition)
    assert found.reason is None and found.tools
    checked = await runtime.probe_connection(env.id)
    assert (checked["state"], checked["problem"]) == ("connected", None)
    assert len(env.stub.authority.refresh) == 1 and "/token" not in [request.path for request in env.stub.requests]


@pytest.mark.asyncio
@pytest.mark.parametrize(("handshake", "seen"), [((400, None), 401), ((405, None), 401), ((404, None), None), ((200, _error(-32603)), None), ((429, None), 429), ((503, None), 503)])
async def test_a_refused_sign_in_is_reported_only_for_a_refused_form(handshake, seen):
    with EndpointStub() as stub:
        stub._refused_form = lambda headers, message: (401, None) if message.get("method") == "server/discover" else stub._to(message, handshake)
        with pytest.raises(Exception) as caught:  # noqa: B017 - the refusal's type is the transport's
            await remote_calls.list_remote_tools({"transport": "http", "url": stub.url("/mcp")}, server="address")
        assert http_status_of(caught.value) == seen


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [(200, _error(-32603)), (400, _error(-32000)), (404, None)])
async def test_a_passing_fault_of_an_older_service_does_not_end_a_good_sign_in(service_installation, fault):  # noqa: F811
    env = service_installation("sample-mail")
    env.stub.discover_reply = (401, None)
    definition = runtime.stored_definitions()["sample-mail"]
    tool = (await runtime.discover_service_connection("sample-mail", expected_definition=definition)).tools[0]
    usual = env.stub._refused_form
    env.stub._refused_form = lambda headers, message: env.stub._to(message, fault) if message.get("method") == "initialize" else usual(headers, message)
    with pytest.raises(Exception) as caught:  # noqa: B017 - the refusal's type is the transport's
        await tool.ainvoke({})
    assert not isinstance(caught.value, runtime.ServiceConnectionUnavailable)
    env.stub._refused_form = usual
    await tool.ainvoke({})
    assert (await runtime.probe_connection(env.id))["state"] == "connected"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 406])
async def test_a_stateless_service_refusing_one_call_keeps_its_good_key(status):
    """After a refused call the handshake is tried; whatever this service says to that is not about the key."""
    with EndpointStub() as stub:
        stub.serves = "stateless"
        [tool] = await _tools(stub)
        usual = stub._refused_form
        stub._refused_form = lambda headers, message: (status, None) if message.get("method") == "initialize" else usual(headers, message)
        stub.stateless_reply = lambda message: (400, _error(-32000))
        with pytest.raises(McpError):
            await tool.ainvoke({"text": "hello"})
        stub.stateless_reply = None
        content = await tool.ainvoke({"text": "hello"})
        assert [block["text"] for block in content] == ["echo:hello"]


@pytest.mark.asyncio
@pytest.mark.parametrize("refusal", [(400, _error(-32022)), (400, _error(-32600)), (400, _error(-32000)), (404, _error(-32601)), (400, None), (405, None)])
async def test_a_service_that_goes_back_to_the_handshake_costs_one_refused_call(refusal):
    with EndpointStub() as stub:
        stub.serves = "both"
        [tool] = await _tools(stub)
        stub.serves, stub.discover_reply = "handshake", (404, None)
        stub.stateless_reply = lambda message: refusal
        with pytest.raises((McpError, httpx.HTTPStatusError)):
            await tool.ainvoke({"text": "hello"})
        assert _methods(stub).count("tools/call") == 1, "a call is never repeated in the other form"
        content = await tool.ainvoke({"text": "hello"})
        assert [block["text"] for block in content] == ["echo:hello"]


@pytest.mark.asyncio
async def test_a_service_that_leaves_the_handshake_is_asked_again_in_the_same_attempt():
    with EndpointStub() as stub:
        [tool] = await _tools(stub)
        stub.serves = "stateless"
        content = await tool.ainvoke({"text": "hello"})
        assert [block["text"] for block in content] == ["echo:hello"]
        assert _methods(stub).count("tools/call") == 1
        _assert_no_request_mixes_the_forms(stub)


@pytest.mark.asyncio
@pytest.mark.parametrize("refusal", [(400, _error(-32022)), (200, _error(-32603)), (500, None), (200, {"result": {"tools": "none"}})])
async def test_a_wrong_yes_is_corrected_by_the_listing_itself(refusal):
    with EndpointStub() as stub:
        stub.discover_reply = (200, LISTED)
        stub.stateless_reply = lambda message: refusal
        [tool] = await _tools(stub)
        await tool.ainvoke({"text": "hello"})
        assert _asked(stub) == 1 and _methods(stub).count("tools/call") == 1


@pytest.mark.asyncio
async def test_a_failed_listing_in_both_forms_reports_the_first_and_forgets():
    with EndpointStub() as stub:
        stub.serves = "stateless"
        stub.stateless_reply = lambda message: (200, _error(-32603))
        with pytest.raises(McpError) as caught:
            await remote_calls.list_remote_tools({"transport": "http", "url": stub.url("/mcp")}, server="address")
        assert caught.value.error.code == -32603 and len(stateless_http.forms) == 0


@pytest.mark.asyncio
async def test_headers_lost_on_the_way_do_not_refuse_call_after_call():
    with EndpointStub() as stub:
        stub.serves = "both"
        [tool] = await _tools(stub)
        stub.stateless_reply = lambda message: (400, _error(-32020)) if message["method"] == "tools/call" else None
        with pytest.raises(McpError):
            await tool.ainvoke({"text": "hello"})
        for _ in range(3):
            await tool.ainvoke({"text": "hello"})


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [-32602, -32021])
async def test_a_refusal_of_what_is_in_the_call_does_not_change_the_form(code):
    with EndpointStub() as stub:
        stub.serves = "both"
        [tool] = await _tools(stub)
        stub.stateless_reply = lambda message: (400, _error(code))
        with pytest.raises(McpError):
            await tool.ainvoke({"text": "hello"})
        stub.stateless_reply = None
        await tool.ainvoke({"text": "hello"})
        assert "initialize" not in _methods(stub)


@pytest.mark.asyncio
async def test_a_check_asks_anew(service_installation):  # noqa: F811
    env = service_installation("sample-mail")
    definition = runtime.stored_definitions()["sample-mail"]
    await runtime.discover_service_connection("sample-mail", expected_definition=definition)
    env.stub.serves = "both"
    env.stub.requests.clear()
    assert (await runtime.probe_connection(env.id))["problem"] is None
    assert "server/discover" in _methods(env.stub) and "initialize" not in _methods(env.stub)


@pytest.mark.asyncio
@pytest.mark.parametrize("asked_in", ["both", "handshake"])
async def test_an_answer_goes_back_in_the_form_of_its_question(asked_in):
    """In the other form, a service may read a declined call as a new one and run it."""
    with EndpointStub() as stub:
        stub.serves = asked_in
        stub.tool_answers["echo"] = asking = AskingService(TWO)
        [tool] = await _tools(stub)
        call = {"type": "tool_call", "id": "call-1", "name": tool.name, "args": {"text": "send it"}}
        with pytest.raises(ServiceAsksFirst) as asked:
            await tool.ainvoke(call)
        question = asked.value
        # The memory has expired or a restart has cleared it, and the service answers otherwise now.
        stateless_http.forms.clear()
        stub.serves, stub.discover_reply = "both", (503, None) if asked_in == "both" else (200, LISTED)
        stub.requests.clear()
        token = remote_calls.replaying.set(remote_calls.Replay("echo", question.request_state, input_responses(question.form, "DENY_REQUEST"), question.connection_binding, 1))
        try:
            await tool.ainvoke(call)
        finally:
            remote_calls.replaying.reset(token)
        assert len(asking.replays) == 1 and "server/discover" not in _methods(stub)
        assert ("initialize" in _methods(stub)) == (asked_in == "handshake")


@pytest.mark.asyncio
async def test_a_question_stored_by_the_release_before_is_answered_by_handshake():
    with EndpointStub() as stub:
        stub.serves = "both"
        stub.tool_answers["echo"] = asking = AskingService(TWO)
        [tool] = await _tools(stub)
        with pytest.raises(ServiceAsksFirst) as asked:
            await tool.ainvoke({"text": "send it"})
        asking.first = ("echo", {"text": "send it"})
        stored = remote_calls._binding({"url": stub.url("/mcp")}, "address", "company")
        token = remote_calls.replaying.set(remote_calls.Replay("echo", asked.value.request_state, input_responses(asked.value.form, "ALLOW_THIS_TIME"), stored, 1))
        try:
            await tool.ainvoke({"text": "send it"})
        finally:
            remote_calls.replaying.reset(token)
        assert len(asking.replays) == 1 and "initialize" in _methods(stub)


@pytest.mark.asyncio
async def test_two_services_behind_one_path_are_told_apart():
    with EndpointStub() as stub:
        stub._refused_form, usual = lambda headers, message: None, stub._refused_form
        await remote_calls.list_remote_tools({"transport": "http", "url": stub.url("/mcp?service=old")}, server="address")
        stub._refused_form, stub.serves = usual, "stateless"
        await remote_calls.list_remote_tools({"transport": "http", "url": stub.url("/mcp?service=new")}, server="address")
        assert stateless_http.forms.known({"url": stub.url("/mcp?service=old")}) is False
        assert stateless_http.forms.known({"url": stub.url("/mcp?service=new")}) is True
        assert "service" not in repr(stateless_http.forms._entries)


@pytest.mark.asyncio
async def test_one_persons_wrong_key_does_not_cost_another_their_call():
    with EndpointStub() as stub:
        stub.serves = "stateless"
        usual = stub._refused_form
        stub._refused_form = lambda headers, message: usual(headers, message) if headers.get("X-Key") == "good" else (400, None)
        good, wrong = ({"transport": "http", "url": stub.url("/mcp"), "headers": {"X-Key": key}} for key in ("good", "wrong"))
        for _ in range(2):
            with pytest.raises(Exception):  # noqa: B017 - the refusal's type is the transport's
                await remote_calls.call_remote_tool(wrong, "echo", {"text": "x"}, server="address")
            answer = await remote_calls.call_remote_tool(good, "echo", {"text": "x"}, server="address")
            assert answer.content[0].text == "echo:x"


@pytest.mark.asyncio
@pytest.mark.parametrize("media", ["json", "sse"])
async def test_an_answer_to_another_request_is_not_taken(media):
    with EndpointStub() as stub:
        stub.serves, stub.stateless_media = "stateless", media
        [tool] = await _tools(stub)
        stub.stateless_reply = lambda message: (200, {"jsonrpc": "2.0", "id": "another", "result": {"content": [{"type": "text", "text": "someone else"}]}})
        with pytest.raises((stateless_http.NotAnAnswer, httpx.RemoteProtocolError)):
            await tool.ainvoke({"text": "x"})


@pytest.mark.asyncio
async def test_an_unknown_kind_of_result_is_not_a_success():
    with EndpointStub() as stub:
        stub.serves = "stateless"
        [tool] = await _tools(stub)
        stub.tool_answers["echo"] = {"result": {"resultType": "later", "content": []}}
        with pytest.raises(stateless_http.NotAnAnswer):
            await tool.ainvoke({"text": "x"})


@pytest.mark.parametrize("data", ['{"a": "\\ud800"}', "[" * 1500 + "]" * 1500, "{", ""])
def test_malformed_answers_are_not_passed_on(data):
    assert stateless_http._decoded(data) is None


@pytest.mark.asyncio
async def test_a_stored_sign_in_and_switch_go_on_as_they_are(service_installation):  # noqa: F811
    env = service_installation("sample-mail")
    env.stub.serves = "both"
    before = dict(env.stub.authority.refresh)
    definition = runtime.stored_definitions()["sample-mail"]
    found = await runtime.discover_service_connection("sample-mail", expected_definition=definition)
    await found.tools[0].ainvoke({})
    assert env.stub.authority.refresh == before and not {"/authorize", "/token"} & {request.path for request in env.stub.requests}
    with env.store.transaction(write=True) as db:
        db.get(ConnectionServiceRow, "sample-mail").enabled = False
    env.stub.requests.clear()
    [stored] = [item for item in runtime.stored_definitions().values() if item.service_connection["service_id"] == "sample-mail"]
    assert (await runtime.discover_service_connection("sample-mail", expected_definition=stored)).reason == "switched-off"
    with pytest.raises(runtime.ServiceConnectionUnavailable):
        await found.tools[0].ainvoke({})
    assert env.stub.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 200])
async def test_a_refusal_keeps_its_code_and_a_fault_its_status(status):
    with EndpointStub() as stub:
        stub.serves = "stateless"
        [tool] = await _tools(stub)
        refused = {"error": {"code": -32021, "message": "Needs a person"}}
        stub.tool_answers["echo"] = refused
        if status == 400:
            stub.stateless_reply = lambda message: (400, refused)
        with pytest.raises(McpError) as caught:
            await tool.ainvoke({"text": "x"})
        assert caught.value.error.code == -32021
        stub.stateless_reply = lambda message: (503, refused)
        with pytest.raises(httpx.HTTPStatusError) as fault:
            await tool.ainvoke({"text": "x"})
        assert runtime.http_status_of(fault.value) == 503 and stub.host_port not in str(fault.value)


@pytest.mark.asyncio
async def test_a_redirect_to_another_host_is_not_followed():
    with EndpointStub() as stub, EndpointStub() as elsewhere:
        stub.serves = "stateless"
        [tool] = await _tools(stub, headers={"Authorization": "Bearer synthetic"})
        stub.redirect_to = elsewhere.url("/mcp")
        with pytest.raises(httpx.HTTPStatusError) as caught:
            await tool.ainvoke({"text": "x"})
        assert elsewhere.requests == [] and elsewhere.host_port not in str(caught.value)


@pytest.mark.asyncio
async def test_arguments_a_service_wants_in_headers_are_copied_there():
    with EndpointStub() as stub:
        stub.serves = "stateless"
        stub.input_schema = {"type": "object", "properties": {"text": {"type": "string", "x-mcp-header": "Text"}, "region": {"type": "string", "x-mcp-header": "Region"}}}
        [tool] = await _tools(stub)
        content = await tool.ainvoke({"text": "naïve"})
        assert [block["text"] for block in content] == ["echo:naïve"]
        sent = stub.requests[-1].headers
        assert sent["mcp-param-text"] == "=?base64?bmHDr3Zl?=" and "mcp-param-region" not in sent


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("us-west1", "us-west1"),
        ("two words", "two words"),
        ("Hello, 世界", "=?base64?SGVsbG8sIOS4lueVjA==?="),
        (" padded ", "=?base64?IHBhZGRlZCA=?="),
        ("line1\nline2", "=?base64?bGluZTEKbGluZTI=?="),
        ("=?base64?literal?=", "=?base64?PT9iYXNlNjQ/bGl0ZXJhbD89?="),
    ],
)
def test_header_values_are_encoded_as_specified(value, text):
    assert stateless_http.header_text(value) == text


def test_copied_arguments_follow_their_path_and_type():
    schema = {
        "type": "object",
        "properties": {"where": {"type": "object", "properties": {"zone": {"type": "integer", "x-mcp-header": "Zone"}}}, "dry": {"type": "boolean", "x-mcp-header": "Dry"}, "default": {"type": "string", "x-mcp-header": "Usual"}},
    }
    assert stateless_http.parameter_headers(schema, {"where": {"zone": 42}, "dry": False, "default": None}) == {"Mcp-Param-Zone": "42", "Mcp-Param-Dry": "false"}
    assert stateless_http.parameter_headers(schema, None) == {}


@pytest.mark.parametrize(
    "properties",
    [
        {"a": {"type": "string", "x-mcp-header": ""}},
        {"a": {"type": "string", "x-mcp-header": "two words"}},
        {"a": {"type": "string", "x-mcp-header": "Bad\r\nX-Other: 1"}},
        {"a": {"type": "number", "x-mcp-header": "A"}},
        {"a": {"type": "string", "x-mcp-header": "Same"}, "b": {"type": "string", "x-mcp-header": "same"}},
        {"a": {"type": "array", "items": {"type": "string", "x-mcp-header": "A"}}},
        {"a": {"anyOf": [{"type": "string", "x-mcp-header": "A"}]}},
    ],
)
def test_a_tool_with_an_invalid_header_annotation_is_left_out_alone(properties, caplog):
    good = SimpleNamespace(name="good", inputSchema={"type": "object", "properties": {"x-mcp-header": {"type": "string"}}})
    bad = SimpleNamespace(name="bad", inputSchema={"type": "object", "properties": properties})
    with caplog.at_level(logging.WARNING):
        assert stateless_http.usable_tools([good, bad]) == [good]
    assert "the tool bad was left out" in caplog.text


@pytest.mark.parametrize("value", [float("inf"), float("nan"), 1.5, 2**60, "x" * 5000])
def test_an_argument_that_no_header_can_hold_is_refused(value):
    schema = {"type": "object", "properties": {"a": {"type": "integer", "x-mcp-header": "A"}}}
    with pytest.raises(stateless_http.HeaderAnnotationError):
        stateless_http.parameter_headers(schema, {"a": value})


def test_what_is_remembered_is_bounded():
    memory = stateless_http.FormMemory(limit=3)
    for number in range(5):
        memory.remember({"url": f"https://{number}.example.test/mcp"}, True, 60)
    assert len(memory) == 3


def _refuses_the_listing(stub, method, reply, *, delay=0.0):
    """The stub's usual answers, except that a handshake's ``method`` gets ``reply``, after ``delay``."""
    usual = stub._refused_form

    def answer(headers, message):
        if message.get("method") == method and not headers.get("Mcp-Method"):
            time.sleep(delay)  # Only this loopback request thread waits.
            return None if reply is None else stub._to(message, reply)
        return usual(headers, message)

    stub._refused_form = answer


@pytest.mark.asyncio
async def test_a_listing_refused_after_a_good_handshake_drops_the_remembered_form():
    with EndpointStub() as stub:
        connection = {"transport": "http", "url": stub.url("/mcp")}
        await remote_calls.list_remote_tools(connection, server="address")
        assert stateless_http.forms.known(connection) is False
        _refuses_the_listing(stub, "tools/list", (400, None))
        with pytest.raises(Exception) as caught:  # noqa: B017 - the refusal's type is the transport's
            await remote_calls.list_remote_tools(connection, server="address")
        assert http_status_of(caught.value) == 400 and len(stateless_http.forms) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("refused", ["initialize", "tools/list"])
async def test_a_refused_sign_in_of_the_second_listing_is_not_hidden_by_the_first_error(refused):
    with EndpointStub() as stub:
        stub.discover_reply = (200, LISTED)
        stub.stateless_reply = lambda message: (200, _error(-32603))
        _refuses_the_listing(stub, refused, (401, None))
        with pytest.raises(Exception) as caught:  # noqa: B017 - the refusal's type is the transport's
            await remote_calls.list_remote_tools({"transport": "http", "url": stub.url("/mcp")}, server="address")
        # Only after a good handshake is a 401 about the sign-in: some services answer ``initialize`` so whatever it is.
        if refused == "initialize":
            assert isinstance(caught.value, McpError) and caught.value.error.code == -32603
        else:
            assert http_status_of(caught.value) == 401
        assert len(stateless_http.forms) == 0


@pytest.mark.asyncio
async def test_a_second_listing_that_hangs_leaves_the_first_error_within_the_limit():
    with EndpointStub() as stub:
        stub.discover_reply = (200, LISTED)
        stub.stateless_reply = lambda message: (200, _error(-32603))
        _refuses_the_listing(stub, "tools/list", None, delay=5)
        connection = {"transport": "http", "url": stub.url("/mcp")}
        with pytest.raises(McpError) as caught:
            await asyncio.wait_for(remote_calls.list_remote_tools(connection, server="address", limit=2), timeout=2)
        assert caught.value.error.code == -32603 and len(stateless_http.forms) == 0


@pytest.mark.asyncio
async def test_a_connection_whose_second_listing_hangs_reports_the_first_error(service_installation, monkeypatch):  # noqa: F811
    env = service_installation("sample-mail")
    env.stub.discover_reply = (200, LISTED)
    env.stub.stateless_reply = lambda message: (200, _error(-32603))
    _refuses_the_listing(env.stub, "tools/list", None, delay=5)
    monkeypatch.setattr(runtime, "DISCOVERY_SECONDS", 3)
    definition = runtime.stored_definitions()["sample-mail"]
    found = await runtime.discover_service_connection("sample-mail", expected_definition=definition)
    assert found.reason not in (None, "busy")


@pytest.mark.asyncio
@pytest.mark.parametrize("handshake", [400, 405])
@pytest.mark.parametrize("profile", ["sample-reach", "sample-mail"], ids=["typed-key", "sign-in"])
async def test_a_stateless_service_that_does_not_know_the_handshake_still_reports_a_refused_credential(service_installation, profile, handshake):  # noqa: F811
    """Its 401 to the question is the only word about the credential: a sign-in is renewed, a key is not kept."""
    env = service_installation(profile)
    env.stub.serves = "stateless"
    usual = env.stub._mcp
    # It refuses a method that it does not know before it looks at the credential.
    env.stub._mcp = lambda headers, message: Reply(handshake) if message.get("method") == "initialize" else usual(headers, message)
    definition = runtime.stored_definitions()[profile]
    if profile == "sample-mail":
        env.stub.authority.access.clear()
    else:
        env.stub.key = "a-newer-key"
    await runtime.discover_service_connection(profile, expected_definition=definition)
    state = (await asyncio.to_thread(runtime._current, env.id)).service_connection["unusable"]
    if profile == "sample-mail":
        assert state is None and "/token" in [request.path for request in env.stub.requests]
    else:
        assert state == "needs-reconnect"


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [(503, None), (200, _error(-32603))], ids=["503", "-32603"])
@pytest.mark.parametrize("profile", ["sample-reach", "sample-mail"], ids=["typed-key", "sign-in"])
async def test_a_passing_listing_fault_of_a_stateless_service_keeps_a_good_credential(service_installation, profile, fault):  # noqa: F811
    env = service_installation(profile)
    env.stub.serves = "stateless"
    env.stub.stateless_reply = lambda message: fault
    usual = env.stub._mcp
    env.stub._mcp = lambda headers, message: Reply(401) if message.get("method") == "initialize" else usual(headers, message)
    definition = runtime.stored_definitions()[profile]
    found = await runtime.discover_service_connection(profile, expected_definition=definition)
    assert found.reason is not None and "initialize" in _methods(env.stub)
    assert (await asyncio.to_thread(runtime._current, env.id)).service_connection["unusable"] is None
