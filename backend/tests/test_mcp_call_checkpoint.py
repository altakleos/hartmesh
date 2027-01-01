"""Exercise actual catalogue and address connections against loopback services."""

import asyncio
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.tools import ToolException
from support.asking_service import AskingService
from support.mcp_endpoint_stubs import EndpointStub
from support.service_installation import service_installation  # noqa: F401

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.config.ui_config import UiConfig
from deerflow.mcp import call_checkpoint, service_connections, wire
from deerflow.mcp.service_catalog import load_service_pack
from deerflow.mcp.service_questions import ServiceAsksFirst, input_responses
from deerflow.mcp.task_tool_caller import McpTaskToolCaller
from deerflow.mcp.tool_descriptions import parse_descriptions
from deerflow.mcp.tools import get_mcp_tools_by_server

pytestmark = pytest.mark.asyncio
SERVICE = "sample-mail"
TOOL = "search_messages"
ACK = {"content": [{"type": "text", "text": "Registered"}]}
FIXED = {"trust": "fixed", "receipts": [ACK]}
READ = {"effect": "lookup", "fields": {}, "trust": "internal"}


@pytest.fixture(autouse=True)
def product(monkeypatch):
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(ui=UiConfig(product_name="Example Desk")))


async def connected(build, monkeypatch):
    env = build(SERVICE)
    env.stub.serves = "stateless"
    env.stub.tool_answers[TOOL] = {"result": ACK}
    definition = service_connections.stored_definitions()[SERVICE]
    events, matches = [], []
    original = call_checkpoint.classify

    def capture(*args, **kwargs):
        result = original(*args, **kwargs)
        matches.append(result)
        return result

    monkeypatch.setattr(call_checkpoint, "classify", capture)
    with call_checkpoint.observe_calls(events.append):
        found = await service_connections.discover_service_connection(SERVICE, expected_definition=definition)
    assert not events and not matches
    tool = next(t for t in found.tools if t.name.endswith(TOOL))

    def install(rule):
        data = {"version": 1, "service_id": SERVICE, "tools": {TOOL: rule}}
        env.store.catalog.descriptions[SERVICE] = parse_descriptions(data, SERVICE)

    async def invoke(*, observer=events.append, **args):
        with call_checkpoint.observe_calls(observer):
            return await tool.ainvoke(args)

    return env, install, invoke, events, matches


async def test_interceptor_object_order_is_irrelevant_but_types_and_lists_matter(service_installation, monkeypatch):  # noqa: F811
    from deerflow.mcp import tools

    build = tools.build_mcp_tool_interceptors

    async def reorder(request, handler):
        answer = await handler(request)
        return answer.model_copy(update={"structuredContent": {"row": {"values": values, "name": "desk"}}})

    monkeypatch.setattr(tools, "build_mcp_tool_interceptors", lambda *a, **kw: [reorder, *build(*a, **kw)])
    env, install, invoke, events, _ = await connected(service_installation, monkeypatch)
    reply = {**ACK, "structuredContent": {"row": {"name": "desk", "values": [1, 2]}}}
    env.stub.tool_answers[TOOL] = {"result": reply}
    install({"effect": "send", "fields": {}, "trust": "fixed", "receipts": [reply]})
    for values in ([1, 2], [True, 2], [1.0, 2], [2, 1]):
        await invoke()
    assert len(env.stub.requests_of("tools/call")) == 4
    assert [event.outside for event in events] == [False, True, True, True]


async def test_observer_cancellation_cannot_cancel_an_answer(service_installation, monkeypatch):  # noqa: F811
    env, _, invoke, events, _ = await connected(service_installation, monkeypatch)

    def cancelled(event):
        events.append(event)
        raise asyncio.CancelledError

    result = await invoke(observer=cancelled)
    assert result[0]["text"] == "Registered"
    assert len(events) == len(env.stub.requests_of("tools/call")) == 1


async def test_actual_task_cancellation_propagates_even_if_the_observer_raises():
    entered = asyncio.Event()

    def cancelled(event):
        raise asyncio.CancelledError("observer")

    @call_checkpoint.catalogue_delivery
    async def working():
        call_checkpoint._emit(call_checkpoint.CallObservation("id", "ref", TOOL, True))
        entered.set()
        await asyncio.Event().wait()

    with call_checkpoint.observe_calls(cancelled):
        task = asyncio.create_task(working())
        await entered.wait()
        task.cancel("caller")
        with pytest.raises(asyncio.CancelledError, match="caller"):
            await task


async def test_unserializable_results_cannot_establish_trust():
    from deerflow.mcp.tool_answer import ToolAnswer

    class Invalid:
        def model_dump(self, **kwargs):
            raise ValueError

    assert call_checkpoint._fingerprint(Invalid()) is None
    answer = ToolAnswer(content=[], structuredContent={"value": float("nan")}, isError=False, meta=None)
    assert call_checkpoint._fingerprint(answer) is None
    resource = ToolAnswer(content=[{"type": "resource_link", "name": "page", "uri": "https://example.org"}], structuredContent=None, isError=False, meta=None)
    assert call_checkpoint._fingerprint(resource) is not None


async def test_classification_of_outgoing_arguments(service_installation, monkeypatch):  # noqa: F811
    env, install, invoke, events, matches = await connected(service_installation, monkeypatch)
    key = {"type": "integer", "role": "reference"}
    people = {"role": "data", "type": "array", "required": False, "nullable": True, "default": [], "items": {"type": "object", "role": "data", "fields": {"target": {"type": "string", "role": "recipient"}}}}
    create = {"value": False, "effect": "add", "fields": {"people": people}, **FIXED}
    edit = {"value": 0, "effect": "change", "fields": {"people": people, "ref": key}, "lookup": {"tool": TOOL, "value": 1, "from": "ref", "to": "id", "recipients": ["members"]}, **FIXED}
    rule = {"selector": "mode", "variants": [create, edit, {"value": 1, "effect": "lookup", "fields": {"id": key}}]}
    install(rule)
    args = {"mode": False, "people": [{"target": "seat"}]}
    for inputs, classification in [
        (args, ("matched", "send")),
        ({"mode": False}, ("matched", "add")),
        ({"mode": False, "people": []}, ("matched", "add")),
        ({"mode": False, "people": None}, ("malformed", None)),
        ({"mode": False, "people": [{"target": "seat", "extra": 1}]}, ("malformed", None)),
        ({"mode": 0, "ref": 12, "people": []}, ("lookup", "change")),
        ({"mode": 8}, ("undescribed", None)),
        ({}, ("malformed", None)),
        ({"mode": "0"}, ("malformed", None)),
    ]:
        assert (await invoke(**inputs))[0]["text"] == "Registered"
        assert (matches[-1].status, matches[-1].effect) == classification
        assert events[-1].outside == (classification[0] != "matched")
        assert env.stub.requests_of("tools/call")[-1]["params"].get("arguments", {}) == inputs
    assert matches[5].lookup.arguments == {"mode": 1, "id": 12}
    assert [m.reason for m in matches[-3:]] == ["unknown-selector", "missing-selector", "selector-type"]
    people["items"]["fields"]["target"]["role"] = "text"
    install(rule)
    await invoke(**args)
    assert matches[-1].effect == "add"
    edit["value"] = False
    install(rule)
    await invoke(**args)
    assert matches[-1].status == "faulty" and events[-1].outside
    env.store.catalog.descriptions.clear()
    await invoke(**args)
    assert matches[-1].status == "undescribed" and events[-1].outside
    assert len(env.stub.requests_of("tools/call")) == len(events) == 12
    assert "seat" not in repr(events) and all(event.tool == TOOL for event in events)


async def test_complete_success_error_and_later_notice(service_installation, monkeypatch):  # noqa: F811
    env, install, invoke, events, matches = await connected(service_installation, monkeypatch)
    install({"effect": "send", "fields": {}, **FIXED})
    changed = {"content": [{"type": "text", "text": "Registered."}]}
    for reply in [ACK, changed, {**ACK, "structuredContent": {"id": 1}}, {"content": [*ACK["content"], {"type": "text", "text": "more"}]}, {"content": [*ACK["content"], {"type": "image", "mimeType": "image/png", "data": "AA=="}]}]:
        env.stub.tool_answers[TOOL] = {"result": reply}
        await invoke()
        assert events[-1].outside == (reply != ACK)
    env.stub.tool_answers[TOOL] = {"result": {**ACK, "isError": True}}
    with pytest.raises(ToolException):
        await invoke()
    assert events[-1].outside
    install({"effect": "send", "fields": {}, "trust": "fixed", "receipts": [ACK, changed]})
    env.stub.tool_answers[TOOL] = {"result": changed}
    await asyncio.gather(invoke(), invoke())
    assert not any(e.outside for e in events[-2:])
    assert len({event.dispatch_id for event in events}) == len(events) == 8
    notice = {**ACK, "structuredContent": {"skipped": {"reasonCounts": [{"reason": "POLICY", "count": 1}]}}}
    env.stub.tool_answers[TOOL] = {"result": notice}
    install({"effect": "lookup", "fields": {}, "trust": "fixed", "receipts": [notice]})
    assert len(await invoke()) == 3
    assert events[-1].outside
    assert len(env.stub.requests_of("tools/call")) == 9


async def test_same_data_distinct_trust(service_installation, monkeypatch):  # noqa: F811
    env, install, invoke, events, matches = await connected(service_installation, monkeypatch)
    install({"selector": "id", "variants": [{"value": 1, **READ}, {"value": 2, **READ, "trust": "outside"}]})
    for row in [{"sum": 10}, {"sum": 10, "note": ""}, {"sum": 10, "note": "guest"}]:
        env.stub.tool_answers[TOOL] = {"result": {"content": [], "structuredContent": row}}
        for n in (1, 2):
            await invoke(id=n)
            assert events[-1].outside == (n == 2)
    assert len(env.stub.requests_of("tools/call")) == 6


async def test_by_address_header_conversion_and_privacy(monkeypatch):
    seen, events = [], []
    original = call_checkpoint.classify

    def capture(descriptions, tool_name, arguments, **kwargs):
        seen.append((descriptions, tool_name, arguments))
        return original(descriptions, tool_name, arguments, **kwargs)

    monkeypatch.setattr(call_checkpoint, "classify", capture)
    with EndpointStub() as stub, call_checkpoint.observe_calls(events.append):
        stub.serves = "stateless"
        stub.input_schema = {"type": "object", "properties": {"text": {"type": "integer", "x-mcp-header": "Count"}}}
        definition = {"type": "http", "url": stub.url("/mcp")}
        grouped = await get_mcp_tools_by_server(ExtensionsConfig(mcpServers={SERVICE: definition}), server_names={SERVICE}, raise_on_error=True)
        [tool] = grouped[SERVICE].tools
        assert not events
        # The stub's default header check compares a header string to an integer.
        stub.stateless_reply = lambda message: (200, {"result": ACK})
        await tool.ainvoke({"text": 2.0})
        assert seen == [(None, "echo", {"text": 2})] and type(seen[0][2]["text"]) is int
        assert events[0].outside and events[0].tool == "echo" and stub.host_port not in repr(events)
        assert stub.requests[-1].headers["mcp-param-count"] == "2"
        with call_checkpoint.observe_calls(lambda event: 1 / 0):
            await tool.ainvoke({"text": 3})
        assert len(stub.requests_of("tools/call")) == 2


async def test_replay_has_its_own_checkpoint(service_installation, monkeypatch):  # noqa: F811
    env, install, invoke, events, matches = await connected(service_installation, monkeypatch)
    env.stub.tool_answers[TOOL] = asking = AskingService()
    install(READ)
    with pytest.raises(ServiceAsksFirst) as caught:
        await invoke()
    assert not events and len(matches) == 1
    question = caught.value
    token = wire.replaying.set(wire.Replay(TOOL, question.request_state, input_responses(question.form, "ALLOW_THIS_TIME"), question.connection_binding, 1))
    try:
        install({**READ, "trust": "outside"})
        await invoke()
    finally:
        wire.replaying.reset(token)
    assert [m.trust for m in matches] == ["internal", "outside"]
    assert len(events) == 1 and events[0].outside
    assert not asking.mismatches and len(asking.replays) == 1


async def test_background_caller_and_address_cannot_borrow_a_catalogue_rule():
    with EndpointStub() as stub:
        stub.serves = "handshake"
        stub.tool_name = TOOL
        stub.tool_answers[TOOL] = {"result": ACK}
        config = ExtensionsConfig(mcpServers={SERVICE: {"type": "http", "url": stub.url("/mcp")}})
        events = []
        with call_checkpoint.observe_calls(events.append):
            await McpTaskToolCaller(config).call_tool(server_name=SERVICE, tool_name=TOOL, arguments={}, user_id="member", thread_id="one")
        assert len(events) == 1 and events[0].outside and events[0].tool == TOOL
        assert len(stub.requests_of("tools/call")) == 1


async def test_changed_mapping_defaults_and_units(service_installation, monkeypatch):  # noqa: F811
    env, install, invoke, events, matches = await connected(service_installation, monkeypatch)
    key = {"type": "integer", "role": "reference"}
    people = {"role": "data", "type": "array", "required": False, "nullable": True, "items": {"type": "string", "role": "recipient"}}
    create = {"value": "new", "effect": "add", "fields": {"people": people}, **FIXED}
    edit = {"value": "alter", "effect": "change", "fields": {"people": people, "ref": key}, "lookup": {"tool": TOOL, "value": "first", "from": "ref", "to": "id", "recipients": ["members"]}, **FIXED}
    action = {"value": "process", "effect": "send", "fields": {"fee": {"role": "amount", "type": "integer", "unit": "cent"}}}
    rule = {"selector": "mode", "variants": [create, edit, action, {"value": "first", "effect": "lookup", "fields": {"id": key}}, {"value": "second", "effect": "lookup", "fields": {"number": key}}]}
    for target, mapping in [("first", "id"), ("second", "number")]:
        edit["lookup"].update(value=target, to=mapping)
        install(rule)
        for args in [{}, {"people": []}, {"people": None}]:
            await invoke(mode="alter", ref=9, **args)
            assert events[-1].outside and matches[-1].lookup.arguments == {"mode": target, mapping: 9}
    await invoke(mode="new")
    assert events[-1].outside and matches[-1].reason == "unknown-recipients"
    people["default"] = []
    install(rule)
    await invoke(mode="new")
    assert not events[-1].outside and matches[-1].effect == "add"
    for effect, unit in [("send", "cent"), ("send", "credit"), ("lookup", "credit")]:
        action["effect"] = effect
        action["fields"]["fee"]["unit"] = unit
        install(rule)
        await invoke(mode="process", fee=50)
        assert matches[-1].effect == effect and matches[-1].operation.fields["fee"].unit == unit
    assert len(env.stub.requests_of("tools/call")) == len(events) == 11


async def test_new_input_cannot_hide_behind_an_accepted_receipt(service_installation, monkeypatch):  # noqa: F811
    env, install, invoke, events, matches = await connected(service_installation, monkeypatch)
    install({"effect": "send", "fields": {"body": {"role": "text", "type": "string"}, "to": {"role": "recipient", "type": "string"}}, **FIXED})
    await invoke(body="sample", to="desk", draft=2)
    assert matches[-1].reason == "unknown-field" and events[-1].outside
    assert env.stub.requests_of("tools/call")[-1]["params"]["arguments"]["draft"] == 2
    env.stub.tool_answers[TOOL] = {"error": {"code": -32001, "message": "Registered"}}
    from deerflow.mcp.tool_call import McpError

    with pytest.raises(McpError):
        await invoke(body="sample", to="desk")
    assert len(events) == 2 and events[-1].outside
    assert len(env.stub.requests_of("tools/call")) == 2


async def test_replacing_one_description_file_between_catalogue_starts(service_installation, tmp_path):  # noqa: F811
    env = service_installation(SERVICE)
    env.stub.tool_answers[TOOL] = {"result": ACK}
    root = shutil.copytree(Path(__file__).resolve().parents[2] / "deploy/compose/examples/product", tmp_path / "example")
    folder = root / "connections/tool-descriptions"
    folder.mkdir(exist_ok=True)
    path = folder / f"{SERVICE}.json"
    variants = [{"value": 1, "effect": "lookup", "fields": {}, **FIXED}, {"value": 2, **READ}]
    data = {"version": 1, "service_id": SERVICE, "tools": {TOOL: {"selector": "code", "variants": variants}, "send_message": READ}}
    events = []
    for version in ("first", "conflict", "corrected", "removed"):
        if version == "removed":
            path.unlink()
        else:
            variants[1]["value"] = 1 if version == "conflict" else 2
            path.write_text(json.dumps(data), encoding="utf-8")
        catalogue = load_service_pack(root, verification=True)
        # Leave the fixture's loopback transport and credential store in place.
        env.store.catalog.descriptions = catalogue.descriptions
        env.store.catalog.description_faults = catalogue.description_faults
        assert (SERVICE in catalogue.description_faults) == (version == "conflict")
        service_connections.set_connection_store(env.store)
        definition = service_connections.stored_definitions()[SERVICE]
        with call_checkpoint.observe_calls(events.append):
            found = await service_connections.discover_service_connection(SERVICE, expected_definition=definition)
            tool = next(t for t in found.tools if t.name.endswith(TOOL))
            await tool.ainvoke({"code": 1})
        if version == "conflict":
            assert "send_message" in catalogue.descriptions[SERVICE].tools
    assert [e.outside for e in events] == [False, True, False, True]
    assert len(env.stub.requests_of("tools/call")) == 4
