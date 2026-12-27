"""What the product relies on in the protocol library, against the installed one.

A new release of the library that changes any of it fails here first, by name.
"""

from __future__ import annotations

import pytest
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client
from support.mcp_endpoint_stubs import STATELESS_VERSION, EndpointStub

from deerflow.mcp import wire
from deerflow.mcp.remote_http import RemoteClient

IDENTITY = types.Implementation(name="Example Desk", version="1")
EXTRA = {"content": [{"type": "hologram", "size": 3}], "structuredContent": 7, "isError": "perhaps", "elsewhere": None}


async def _session(stub, middleware, body, *, stateless=False):
    async with RemoteClient() as client, streamable_http_client(stub.url("/mcp"), http_client=client) as (read, write):
        async with ClientSession(read, write, client_info=IDENTITY, middleware=middleware, validate_tool_results=False) as session:
            if stateless:
                session.adopt(types.DiscoverResult(supported_versions=[STATELESS_VERSION], capabilities=types.ServerCapabilities(), ttl_ms=0, cache_scope="private"))
            else:
                await session.initialize()
            return await body(session)


@pytest.mark.asyncio
async def test_middleware_gets_an_answer_as_it_was_sent_and_may_give_another_on():
    """The library checks what the middleware returns. Without that, an answer it cannot read would fail a call that was done."""
    kept = []

    async def keep(message, call_next):
        answer = await call_next(message)
        if message.method == "tools/call":
            kept.append(answer)
            return {"content": [], "resultType": "complete"}
        return answer

    with EndpointStub() as stub:
        stub.tool_answers["echo"] = {"result": EXTRA}
        answer = await _session(stub, [keep], lambda session: session.call_tool("echo", {"text": None}))
        assert stub.requests_of("tools/call")[0]["params"]["arguments"] == {"text": None}
    assert kept == [EXTRA] and answer.content == []


@pytest.mark.asyncio
async def test_a_listing_answered_by_middleware_sends_nothing_and_gives_the_call_its_headers():
    exchange = wire.Exchange(IDENTITY)
    schema = {"type": "object", "properties": {"text": {"type": "string", "x-mcp-header": "Text"}}}
    exchange.known_tool = {"name": "echo", "inputSchema": schema}

    async def body(session):
        await session.list_tools()
        assert stub.requests == []
        await session.call_tool("echo", {"text": "x"})

    with EndpointStub() as stub:
        stub.serves, stub.input_schema = "stateless", schema
        await _session(stub, [exchange], body, stateless=True)
        assert stub.requests[-1].headers["mcp-param-text"] == "x"
        assert exchange.raw["content"] == [{"type": "text", "text": "echo:x"}]


@pytest.mark.asyncio
async def test_the_greeting_carries_none_of_the_products_marks():
    with EndpointStub() as stub:
        await _session(stub, [wire.Exchange(IDENTITY)], lambda session: session.list_tools())
        [greeting] = stub.requests_of("initialize")
        assert "_meta" not in greeting["params"] and greeting["params"]["clientInfo"] == {"name": "Example Desk", "version": "1"}
