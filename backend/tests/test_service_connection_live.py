"""Read-only checks of public MCP behavior, independent of provider account verification."""

import asyncio
import os

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from deerflow.mcp.personal_network import personal_httpx_client_factory
from deerflow.mcp.service_catalog import load_service_catalog

pytestmark = [
    pytest.mark.live,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("DEER_FLOW_RUN_LIVE_TESTS") != "1", reason="requires explicit live test opt-in"),
]

CATALOGUE = load_service_catalog(verification=True)
GOOGLE = ("gmail", "google-calendar")


@pytest.mark.parametrize("entry", CATALOGUE.valid_entries(), ids=lambda entry: entry.id)
async def test_public_mcp_endpoint_answers_anonymous_initialization(entry):
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "HartMesh-qualification", "version": "1"}},
    }
    async with personal_httpx_client_factory(timeout=httpx.Timeout(15)) as client:
        async with client.stream("POST", entry.mcp_url, headers={"Accept": "application/json, text/event-stream"}, json=request) as response:
            if entry.id in GOOGLE:
                assert response.status_code == 200
            else:
                assert response.status_code == 401
                assert response.headers.get("www-authenticate", "").lower().startswith("bearer")


@pytest.mark.parametrize("service_id", GOOGLE)
async def test_public_google_tool_inventory_contains_the_packaged_allowlists(service_id):
    entry = CATALOGUE.entry(service_id)
    async with asyncio.timeout(45):
        async with streamablehttp_client(entry.mcp_url, timeout=15, sse_read_timeout=15, httpx_client_factory=personal_httpx_client_factory) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                names = set()
                page = await session.list_tools()
                while True:
                    names.update(tool.name for tool in page.tools)
                    if not page.nextCursor:
                        break
                    page = await session.list_tools(cursor=page.nextCursor)
    assert names
    for inventory in (entry.tools.personal, entry.tools.company, entry.tools.shared_synth):
        if inventory:
            assert set(inventory) <= names


@pytest.mark.parametrize("service_id", GOOGLE)
async def test_google_rejects_an_unissued_bearer_during_tool_discovery(service_id):
    entry = CATALOGUE.entry(service_id)
    # Check uses credentialed discovery. Anonymous listing alone cannot establish
    # whether the provider will detect an unusable credential at that point.
    headers = {"Accept": "application/json, text/event-stream", "Authorization": "Bearer hartmesh-unissued-qualification-value"}
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    async with personal_httpx_client_factory(timeout=httpx.Timeout(15)) as client:
        async with client.stream("POST", entry.mcp_url, headers=headers, json=request) as response:
            assert response.status_code == 401
