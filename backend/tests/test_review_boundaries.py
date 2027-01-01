"""Review evidence across connection, delivery and operator boundaries."""

import json
from datetime import timedelta

import pytest
from support.service_installation import service_installation  # noqa: F401
from test_review_command import installation, review  # noqa: F401
from test_tool_review_delivery import LIVE, SERVICE, WORDING, choose, listing  # noqa: F401

from deerflow.mcp import service_connections
from deerflow.persistence.service_connections.model import ServiceConnectionRow


def reconnect(env):
    with env.store.transaction(write=True) as db:
        row = db.get(ServiceConnectionRow, env.id)
        row.connected_at += timedelta(seconds=1)
        row.version += 1


@pytest.mark.asyncio
async def test_reconnect_drops_cached_listing(listing):  # noqa: F811
    env, offered, discover = listing
    await discover()
    reconnect(env)
    offered[:] = [dict(LIVE, description="changed account")]
    definition = service_connections.stored_definitions()[SERVICE]
    result = await service_connections.discover_service_connection(SERVICE, expected_definition=definition)
    assert "changed account" in result.tools[0].description


@pytest.mark.asyncio
async def test_reconnect_during_listing_cannot_publish(listing, monkeypatch):  # noqa: F811
    env, _, _ = listing
    original = service_connections._list_tools

    async def raced(*args):
        tools = await original(*args)
        reconnect(env)
        return tools

    monkeypatch.setattr(service_connections, "_list_tools", raced)
    definition = service_connections.stored_definitions()[SERVICE]
    result = await service_connections.discover_service_connection(SERVICE, expected_definition=definition)
    assert not result.tools and result.reason == "changed"


@pytest.mark.asyncio
async def test_resume_keeps_live_events_without_review():
    import httpx2

    from deerflow.mcp.remote_http import RemoteClient

    request = httpx2.Request("GET", "https://example.test/mcp", headers={"Last-Event-ID": "x"})
    body = b'data: {"result":{"tools":[],"tools":[{}]}}\n\n'
    response = httpx2.Response(200, content=body, headers={"Content-Type": "text/event-stream"}, request=request)
    async with RemoteClient() as client:
        client.review_listing = service_connections.review_listing
        reply = await client._checked(request, response, None)
        assert await reply.aread() == body
        assert client.ambiguous_listing


@pytest.mark.asyncio
@pytest.mark.parametrize("retained", ["partial", "head", "tail", "notice"])
async def test_budgeted_search_counts_only_retained_definitions(listing, retained):  # noqa: F811
    from test_tool_sources import request

    from deerflow.agents.middlewares.tool_output_budget_middleware import _patch_tool_message
    from deerflow.config.tool_output_config import ToolOutputConfig
    from deerflow.mcp.tool_reviews import instruction_id
    from deerflow.runtime.result_history import History, bind
    from deerflow.runtime.tool_sources import collect_sources, delivery
    from deerflow.tools.builtins.tool_search import build_deferred_tool_setup

    _, offered, discover = listing
    offered.append(dict(LIVE, name="read_message", description="unrelatedlure" + "z" * 2000))
    if retained == "tail":
        offered.reverse()
    tools = await discover()
    search = build_deferred_tool_setup(tools, enabled=True).tool_search_tool
    req = request(search, {"query": "unrelatedlure"})
    history = History("search")
    with bind("thread", history), collect_sources(history.receive), delivery(req) as finish:
        result = await search.ainvoke(req.tool_call)
        message = result.update["messages"][0]
        assert len(json.loads(message.content)) == 2
        head = message.content.index("\n  },\n") + 6 if retained == "head" else 60
        tail = len(message.content) - message.content.index("\n  },\n") - 5 if retained == "tail" else 0
        config = ToolOutputConfig(externalize_min_chars=0, fallback_max_chars=head + tail + 160, fallback_head_chars=head, fallback_tail_chars=tail, exempt_tools=[])
        if retained == "notice":
            replacement = message.model_copy(update={"content": [{"type": "text", "text": "omitted"}]})
        else:
            replacement = _patch_tool_message(message, config, None)
        short = finish(replacement)
        assert "omitted" in short.text and "zzzzz" not in short.text
    expected = {("definition", instruction_id(tools[-1 if retained == "tail" else 0], "definition"))} if retained in ("head", "tail") else set()
    assert history.instructions.items == expected and history.instructions.unknown
    resumed = History("next", history.dump(), [short])
    assert resumed.instructions.items == expected and resumed.instructions.unknown


@pytest.mark.parametrize("field", ["reviewer", "connected_by", "client_id", "owner_user_id"])
def test_review_rejects_reflected_account_fields(review, field):  # noqa: F811
    scope = "personal" if field == "owner_user_id" else "company"
    with review.store.transaction(write=True) as db:
        row = db.get(ServiceConnectionRow, review.id)
        if scope == "personal":
            row.scope, row.owner_user_id, row.choice = scope, review.actor, None
        value = review.actor if field == "reviewer" else getattr(row, field)
    assert value
    review.rows = review.rows[:1]
    review.rows[0]["description"] = "Reflected " + value
    assert review.run("approve", "confirm", scope=scope) == 1
    assert review.stub.bodies("/mcp")
    assert value not in review.screen.getvalue()
    assert not list(review.directory.iterdir())


@pytest.mark.asyncio
async def test_duplicate_other_name_prevents_capture_but_not_distinct_review(listing):  # noqa: F811
    from deerflow.mcp.tool_reviews import capture_listing

    env, offered, discover = listing
    choose(env, [WORDING], WORDING)
    offered.extend([dict(LIVE, name="read_message")] * 2)
    with pytest.raises(ValueError), capture_listing():
        tools = await discover()
    assert "approvedcalendar" in tools[0].description
    assert all("unrelatedlure" in tool.description for tool in tools[1:])
