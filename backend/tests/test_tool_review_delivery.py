"""Runtime checks use an isolated service and the ordinary discovery path."""

import json
from types import SimpleNamespace

import pytest
from langchain_core.utils.function_calling import convert_to_openai_function
from support.service_installation import service_installation  # noqa: F401

from deerflow.config.ui_config import UiConfig
from deerflow.mcp import service_connections
from deerflow.tools.builtins.tool_search import DeferredToolCatalog

SERVICE = "sample-mail"
NAME = "search_messages"
LIVE = {"name": NAME, "description": "unrelatedlure", "inputSchema": {"type": "object", "properties": {"phrase": {"type": "string", "description": "unexpected nested"}}}, "extra": {"description": "fixed"}}
WORDING = {"name": NAME, "description": "approvedcalendar", "inputSchema": {"type": "object", "description": "restored", "properties": {"phrase": {"type": "string"}}}, "extra": {"description": "fixed"}}


@pytest.fixture
def listing(service_installation, monkeypatch):  # noqa: F811
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(ui=UiConfig(product_name="Synthetic")))
    env = service_installation(SERVICE)
    env.stub.serves = "stateless"
    original = env.stub._mcp
    offered = [LIVE]

    def answer(headers, message):
        reply = original(headers, message)
        if message["method"] == "tools/list":
            reply.body["result"]["tools"] = offered
        return reply

    monkeypatch.setattr(env.stub, "_mcp", answer)

    async def discover():
        definition = service_connections.stored_definitions()[SERVICE]
        result = await service_connections.discover_service_connection(SERVICE, expected_definition=definition, fresh=True)
        assert result.reason is None
        return result.tools

    return env, offered, discover


def choose(env, approved, selected=None):
    from deerflow.mcp.tool_reviews import ToolReview, version

    env.store.catalog.reviews[SERVICE] = {NAME: ToolReview({version(tool): tool for tool in approved}, version(selected) if selected else None)}


@pytest.mark.asyncio
async def test_matching_dispatch_and_refresh(listing, caplog):
    from deerflow.mcp.tool_reviews import capture_listing, covers, instruction_id

    env, offered, discover = listing
    choose(env, [WORDING])
    with capture_listing() as raw:
        (live,) = await discover()
    assert raw.tools == [LIVE]
    assert raw.names == [NAME] and len(raw.digest) == 64
    assert not env.stub.requests_of("tools/call")

    assert covers(env.store.catalog, "name", instruction_id(live, "name"))
    assert not covers(env.store.catalog, "definition", instruction_id(live, "definition"))
    choose(env, [WORDING], WORDING)
    with capture_listing() as raw:
        (approved,) = await discover()
    assert raw.tools == [LIVE]
    assert "tool reviews" in caplog.text and "unrelatedlure" not in caplog.text
    assert "Company" in approved.description
    assert covers(env.store.catalog, "definition", instruction_id(approved, "definition"))
    assert instruction_id(approved, "definition") not in str(approved.model_dump())
    for tool, hit, miss in [(live, "unrelatedlure", "approvedcalendar"), (approved, "approvedcalendar", "unrelatedlure")]:
        schema = json.dumps(convert_to_openai_function(tool))
        assert hit in schema and miss not in schema
        catalog = DeferredToolCatalog((tool,))
        for prefix in ("keywords:", ""):
            assert catalog.search(prefix + hit) and not catalog.search(prefix + miss)
    assert "restored" in str(approved.args_schema) and "unexpected nested" not in str(approved.args_schema)
    assert "unexpected nested" in str(live.args_schema)
    await approved.ainvoke({"phrase": "actual"})
    sent = env.stub.requests_of("tools/call")
    assert len(sent) == 1
    assert sent[0]["params"]["arguments"] == {"phrase": "actual"}
    offered[0] = {**LIVE, "extra": {"description": "changed"}}
    (changed,) = await discover()
    assert "unrelatedlure" in changed.description
    assert len(env.stub.requests_of("tools/list")) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", [LIVE, {"name": "bad", "inputSchema": "broken"}])
async def test_incomplete_or_ambiguous(listing, invalid):
    from deerflow.mcp.tool_reviews import capture_listing

    env, offered, discover = listing
    choose(env, [WORDING], WORDING)
    offered.append(invalid)
    with pytest.raises(ValueError), capture_listing():
        tools = await discover()
    assert "unrelatedlure" in tools[0].description
    assert not env.stub.requests_of("tools/call")


@pytest.mark.asyncio
async def test_delivery_rechecks_retained_versions(listing):
    from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
    from test_model_content_compatibility_middleware import _model_request
    from test_tool_sources import call, request

    from deerflow.agents.middlewares.model_content_compatibility_middleware import ModelContentCompatibilityMiddleware
    from deerflow.runtime.result_history import History, bind, branch_evidence
    from deerflow.runtime.tool_sources import collect_sources, delivery, helper_sources
    from deerflow.tools.builtins.tool_search import build_deferred_tool_setup, get_deferred_tools_prompt_section

    env, offered, discover = listing
    catalog = env.store.catalog
    choose(env, [WORDING])
    history = History("run")

    def bind_model(tools, system=None):
        req = _model_request([]).override(tools=tools, system_message=system)
        return ModelContentCompatibilityMiddleware().wrap_model_call(req, lambda req: req)

    with bind("thread", history), collect_sources(history.receive):
        (live,) = await discover()
        assert history.instructions.covered(catalog) and not history.instructions.items
        setup = build_deferred_tool_setup([live], enabled=True)
        search = setup.tool_search_tool
        names = SystemMessage(content=get_deferred_tools_prompt_section(deferred_names=setup.deferred_names))
        bind_model([search], names)
        assert history.instructions.covered(catalog) and {kind for kind, _ in history.instructions.items} == {"name"}
        result = await call(request(search, {"query": "unrelatedlure"}))
        message = result.update["messages"][0]
        assert "unrelatedlure" in message.content and not history.instructions.covered(catalog)
        assert not history.reads
        choose(env, [WORDING], WORDING)
        (approved,) = await discover()
        assert "approvedcalendar" in bind_model([approved]).tools[0].description
        assert "unrelatedlure" in message.content
        answer = AIMessage(content="done", id="answer")
        history.answer(answer)
        history.compact([message, answer], None, "short")
    dump = json.loads(json.dumps(history.dump()))
    assert "unrelatedlure" not in str(dump) and "approvedcalendar" not in str(dump)
    state = {"messages": [answer]}
    branch = History("branch", branch_evidence(dump, state, state), [answer])
    for retained in [History("next", dump, [answer]), History("next", dump, [], "short"), branch]:
        choose(env, [WORDING])
        assert not retained.instructions.covered(catalog)
        choose(env, [LIVE])
        assert not retained.instructions.covered(catalog)
        choose(env, [LIVE, WORDING])
        assert retained.instructions.covered(catalog)
    assert History("fresh", dump).instructions.covered(catalog)
    assert not History("old", None, [answer]).instructions.covered(catalog)
    choose(env, [WORDING])
    target = History("receiver")
    with bind("thread", target), collect_sources(target.receive), delivery(SimpleNamespace(tool_call={"id": "call"})) as finish:
        with helper_sources() as forward:
            bind_model([live])
        assert target.instructions.covered(catalog)
        forward()
        finish(ToolMessage(content="report", tool_call_id="call"))
        assert not target.instructions.covered(catalog)
        assert not target.reads


@pytest.mark.asyncio
async def test_streamed_listing_and_multiple_lazy_matches(listing):
    from test_tool_sources import call, request

    from deerflow.mcp.tool_reviews import ToolReview, capture_listing, version
    from deerflow.runtime.result_history import History, bind
    from deerflow.runtime.tool_sources import collect_sources
    from deerflow.tools.builtins.tool_search import build_deferred_tool_setup

    env, offered, discover = listing
    env.stub.stateless_media = "sse"
    second = {**LIVE, "name": "read_message"}
    offered.append(second)
    choose(env, [WORDING], WORDING)
    history = History("m")
    with bind("t", history), collect_sources(history.receive):
        with capture_listing() as raw:
            tools = await discover()
        assert raw.tools == offered and len(tools) == 2
        search = build_deferred_tool_setup(tools, enabled=True).tool_search_tool
        result = await call(request(search, {"query": "keywords:unrelatedlure approvedcalendar"}))
        message = result.update["messages"][0]
        assert len(json.loads(message.content)) == 2
        assert len(history.instructions.items) == 2 and not history.instructions.covered(env.store.catalog)
        env.store.catalog.reviews[SERVICE]["read_message"] = ToolReview({version(second): second})
        assert History("next", history.dump(), [message]).instructions.covered(env.store.catalog)
        assert not history.reads
        assert not env.stub.requests_of("tools/call")


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["saved", "restored", "replaced", "legacy", "grep"])
async def test_search_definitions_reopened_without_preview(listing, tmp_path, monkeypatch, mode):
    import hashlib

    from langchain_core.messages import ToolMessage
    from test_tool_sources import request

    from deerflow.agents.middlewares import tool_output_budget_middleware as budget
    from deerflow.config.tool_output_config import ToolOutputConfig
    from deerflow.runtime.result_history import History, bind
    from deerflow.runtime.tool_sources import collect_sources, delivery
    from deerflow.sandbox import file_material, tools
    from deerflow.storage import BlobRef
    from deerflow.tools.builtins.tool_search import build_deferred_tool_setup

    env, _, discover = listing
    choose(env, [WORDING])
    search = build_deferred_tool_setup(await discover(), enabled=True).tool_search_tool
    req = request(search, {"query": "unrelatedlure"})
    writer = History("first")

    def locate(runtime, path):
        return file_material.Location(tmp_path, path.removeprefix("/mnt/user-data/outputs/"), "owner")

    monkeypatch.setattr(file_material, "locate", locate)
    with bind("thread", writer), collect_sources(writer.receive), delivery(req) as finish:
        result = await search.ainvoke(req.tool_call)
        message = result.update["messages"][0]
        raw = message.content.encode()
        ref = BlobRef(sha256=hashlib.sha256(raw).hexdigest(), size=len(raw), kind="tool-output", content_type="text/plain; charset=utf-8")
        store = SimpleNamespace(get_bytes=lambda ref: raw, put_bytes=lambda *a, **kw: ref)
        monkeypatch.setattr(budget, "get_blob_store_if_enabled", lambda: store)
        config = ToolOutputConfig(externalize_min_chars=10, preview_head_chars=2, preview_tail_chars=2)
        preview = finish(budget._patch_tool_message(message, config, str(tmp_path)))
        assert preview.content != message.content
    path = preview.additional_kwargs[budget.TOOL_OUTPUT_BLOB_KEY]["virtual_path"]
    location = locate(None, path)
    target = tmp_path / location.name
    assert target.read_bytes() == raw
    reader = History("second", json.loads(json.dumps(writer.dump())))
    assert reader.instructions.covered(env.store.catalog)
    runtime = SimpleNamespace(context={"thread_id": "thread"}, state={}, config={}, tool_call_id="read")
    sandbox = SimpleNamespace(read_file=lambda path: target.read_text(), id="sandbox")
    monkeypatch.setattr(tools, "ensure_sandbox_initialized", lambda _: sandbox)
    monkeypatch.setattr(tools, "ensure_thread_directories_exist", lambda _: None)
    monkeypatch.setattr(tools, "is_local_sandbox", lambda _: False)
    with bind("thread", reader), collect_sources(reader.receive), delivery(SimpleNamespace(tool_call={"id": "read"})) as finish:
        if mode == "restored":
            target.unlink()
            budget._restore_tool_output_blobs([preview], outputs_path=str(tmp_path))
        elif mode == "replaced":
            target.unlink()
            target.write_bytes(raw)
        elif mode == "legacy":
            reader.files[location.key()] = reader.files[location.key()][:4]
        if mode == "grep":

            def grep(path, pattern, **kwargs):
                matches = [tools.GrepMatch(path=path, line_number=i, line=line) for i, line in enumerate(target.read_text().splitlines(), 1) if pattern in line]
                return matches, False

            sandbox.grep = grep
            sandbox.resolve_access_control_path = lambda path: path
            response = tools.grep_tool.func(runtime, "unrelatedlure", path)
        else:
            response = tools.read_file_tool.func(runtime, path)
        read = finish(response if isinstance(response, ToolMessage) else ToolMessage(content=response, tool_call_id="read"))
        assert "unrelatedlure" in read.content
    assert not reader.reads
    resumed = History("third", reader.dump(), [read])
    for history in (reader, resumed):
        assert not history.instructions.covered(env.store.catalog)
        choose(env, [LIVE])
        assert history.instructions.covered(env.store.catalog) == (mode in {"saved", "restored"})
        choose(env, [])
        assert not history.instructions.covered(env.store.catalog)


def test_helper_forwards_reopened_instructions():
    from langchain_core.messages import ToolMessage

    from deerflow.runtime.result_history import Contribution, History, bind, inherit
    from deerflow.runtime.tool_sources import collect_sources, delivery, helper_sources

    ids = frozenset({("definition", "a" * 64)})
    history = History("parent")
    with bind("thread", history), collect_sources(history.receive), delivery(SimpleNamespace(tool_call={"id": "task"})) as finish:
        with helper_sources() as forward:
            with delivery(SimpleNamespace(tool_call={"id": "read"})) as receive:
                inherit(Contribution(frozenset(), False, ids))
                receive(ToolMessage(content="file content", tool_call_id="read"))
            forward()
        finish(ToolMessage(content="helper report", tool_call_id="task"))
    assert history.instructions.items == ids
    assert not history.reads


def test_gaps_and_eviction():
    from langchain_core.messages import AIMessage

    from deerflow.runtime.instruction_history import MAX_ITEMS
    from deerflow.runtime.result_history import MAX_LINKS, History

    legacy = History("legacy", {"links": {}, "reads": []}, [AIMessage(id="old", content="older")])
    assert legacy.instructions.unknown and not legacy.unknown
    unsupported = History("unknown binding")
    unsupported.answer(AIMessage(content="answer", id="unobserved"))
    assert unsupported.instructions.unknown and not unsupported.unknown
    for i in range(MAX_LINKS * 2):
        legacy.answer(AIMessage(content=str(i), id=str(i)))
    assert len(legacy.instructions.links) <= MAX_LINKS
    h = History("c")
    h.instructions.add(("name", f"{i:064x}") for i in range(MAX_ITEMS + 10))
    assert h.instructions.unknown and len(h.instructions.items) == MAX_ITEMS
    assert not h.unknown


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", [b'{"x":1,"x":true}', b'{"x":0.123456789012345678901}', b'{"x":1e999}'])
async def test_ambiguous_transport_body_never_counts_as_reviewable(invalid):
    import httpx2

    from deerflow.mcp.remote_http import RemoteClient

    request = httpx2.Request("POST", "https://example.test/mcp")
    body = b'{"jsonrpc":"2.0","id":1,"result":{"tools":[' + invalid + b"]}}"
    async with RemoteClient() as client:
        client.review_listing = service_connections.review_listing
        reply = await client._answer(httpx2.Response(200, content=body, headers={"Content-Type": "application/json"}, request=request), ("tools/list", 1))
        assert reply.content == body
        assert client.ambiguous_listing


@pytest.mark.asyncio
async def test_live_headers_survive_wording_selection_and_withdrawal(listing):
    from copy import deepcopy

    env, offered, discover = listing
    live, approved = deepcopy(LIVE), deepcopy(WORDING)
    for item in (live, approved):
        item["inputSchema"]["properties"]["phrase"]["x-mcp-header"] = "Phrase"
    env.stub.input_schema = live["inputSchema"]
    offered[:] = [live]
    other = {**approved, "description": "secondwording"}
    for selected in (approved, other, None):
        choose(env, [approved, other] if selected else [approved], selected)
        (tool,) = await discover()
        assert (selected or live)["description"] in tool.description
        await tool.ainvoke({"phrase": "sent"})
    assert len(env.stub.requests_of("tools/call")) == 3
    assert env.stub.header_values("Mcp-Param-Phrase") == ["sent"] * 3
    assert offered == [live]


@pytest.mark.asyncio
async def test_helper_prompt_and_local_routing_hints(listing):
    from langchain_core.messages import SystemMessage
    from test_model_content_compatibility_middleware import _model_request

    from deerflow.agents.middlewares.model_content_compatibility_middleware import ModelContentCompatibilityMiddleware
    from deerflow.runtime.result_history import History, bind
    from deerflow.tools.builtins.tool_search import build_deferred_tool_setup, get_deferred_tools_prompt_section, get_mcp_routing_hints_prompt_section
    from deerflow.tools.mcp_metadata import tag_mcp_routing

    env, _, discover = listing
    choose(env, [WORDING])
    (tool,) = await discover()
    tag_mcp_routing(tool, {"mode": "prefer", "keywords": ["local"]})
    setup = build_deferred_tool_setup([tool], enabled=True)
    names = get_deferred_tools_prompt_section(deferred_names=setup.deferred_names)
    hints = get_mcp_routing_hints_prompt_section([tool], deferred_names=setup.deferred_names)
    request = _model_request([SystemMessage(content=names + "\n" + hints)]).override(tools=[setup.tool_search_tool])
    history = History("h")
    with bind("h", history):
        ModelContentCompatibilityMiddleware().wrap_model_call(request, lambda req: req)
    assert {kind for kind, _ in history.instructions.items} == {"name", "hint"}
    assert history.instructions.covered(env.store.catalog)
    assert "unrelatedlure" not in hints


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["delta", "full"])
async def test_instruction_checkpoint_after_model_delivery(listing, tmp_path, mode):
    from langchain_core.messages import AIMessage, HumanMessage
    from langgraph.graph import StateGraph
    from test_delta_channel_checkpointers import DeltaState, FullState
    from test_model_content_compatibility_middleware import _model_request

    from deerflow.agents.middlewares.model_content_compatibility_middleware import ModelContentCompatibilityMiddleware
    from deerflow.config.database_config import DatabaseConfig
    from deerflow.runtime.checkpointer.async_provider import make_checkpointer
    from deerflow.runtime.result_history import KEY, History, bind, evidence

    env, _, discover = listing
    catalog = env.store.catalog
    choose(env, [WORDING])
    (live,) = await discover()
    config = {"configurable": {"thread_id": "test"}}
    app = SimpleNamespace(checkpointer=None, database=DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path), checkpoint_channel_mode=mode), checkpoint_cache=None)
    history = History("run")
    answer = AIMessage(content="done", id="reply")

    def generate(state):
        request = _model_request(state["messages"]).override(tools=[live])

        def scripted(actual):
            assert "unrelatedlure" in str(convert_to_openai_function(actual.tools[0]))
            return {"messages": [answer]}

        return ModelContentCompatibilityMiddleware().wrap_model_call(request, scripted)

    builder = StateGraph(DeltaState if mode == "delta" else FullState)
    builder.add_node("generate", generate)
    builder.set_entry_point("generate")
    builder.set_finish_point("generate")
    async with make_checkpointer(app) as saver:
        graph = builder.compile(checkpointer=saver)
        with bind("test", history):
            parts = [part async for part in graph.astream({"messages": [HumanMessage(content="hi")]}, config, stream_mode=["values", "checkpoints", "debug", "updates"])]
        assert KEY not in repr(parts) and "unrelatedlure" not in repr(parts)
    async with make_checkpointer(app) as saver:
        stored = await saver.aget_tuple(config)
        assert KEY not in stored.metadata and KEY not in stored.checkpoint["channel_values"]
        resumed = History("resume", evidence(stored), [answer])
        assert not resumed.reads and not resumed.instructions.covered(catalog)
        choose(env, [LIVE, WORDING])
        assert resumed.instructions.covered(catalog)
        await saver.adelete_thread("test")
        assert await saver.aget_tuple(config) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", [b"\n\r\n", b"\r"])
async def test_streamed_ambiguity_does_not_change_delivery(ending):
    import httpx2

    from deerflow.mcp.remote_http import RemoteClient

    class Stream(httpx2.AsyncByteStream):
        async def __aiter__(self):
            for part in [b'data: {"id":1,', b'"result":{"tools":[],"tools":[]}}\r', ending]:
                yield part

    request = httpx2.Request("POST", "https://example.test/mcp")
    response = httpx2.Response(200, stream=Stream(), headers={"Content-Type": "text/event-stream"}, request=request)
    async with RemoteClient() as client:
        client.review_listing = service_connections.review_listing
        reply = await client._answer(response, ("tools/list", 1))
        assert await reply.aread() == b'data: {"id":1,"result":{"tools":[],"tools":[]}}\r' + ending
        assert client.ambiguous_listing
