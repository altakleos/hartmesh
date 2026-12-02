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


# Keep these public qualification sources independent of the packaged catalogue.
# The running Gateway continues to send credentials only to its packaged endpoints.
GOOGLE_METADATA = "https://accounts.google.com/.well-known/openid-configuration"
AUTHORIZATION_METADATA = {
    "gmail": GOOGLE_METADATA,
    "google-calendar": GOOGLE_METADATA,
    "hubspot": "https://mcp.hubspot.com/.well-known/oauth-authorization-server",
    "notion": "https://mcp.notion.com/.well-known/oauth-authorization-server",
    "atlassian": "https://auth.atlassian.com/.well-known/oauth-authorization-server/VCeDsk8ZHncYF1g234fKtc4lNipbBhu3",
    "linear": "https://mcp.linear.app/.well-known/oauth-authorization-server",
    "canva": "https://mcp.canva.com/.well-known/oauth-authorization-server",
}
RESOURCE_METADATA = {
    "hubspot": "https://mcp.hubspot.com/.well-known/oauth-protected-resource",
    "notion": "https://mcp.notion.com/.well-known/oauth-protected-resource/mcp",
    "atlassian": "https://mcp.atlassian.com/.well-known/oauth-protected-resource/v2/mcp",
    "linear": "https://mcp.linear.app/.well-known/oauth-protected-resource/mcp",
    "canva": "https://mcp.canva.com/.well-known/oauth-protected-resource/mcp",
}


@pytest.mark.parametrize(("service_id", "url"), RESOURCE_METADATA.items(), ids=RESOURCE_METADATA)
async def test_provider_protects_the_packaged_resource_with_the_expected_issuer(service_id, url):
    entry = CATALOGUE.entry(service_id)
    async with asyncio.timeout(20), personal_httpx_client_factory(timeout=httpx.Timeout(15)) as client:
        response = await client.get(url, headers={"Accept": "application/json"})
    assert response.status_code == 200
    metadata = response.json()
    assert metadata["resource"] == entry.resource
    assert entry.issuer in metadata["authorization_servers"]
    assert set(entry.scopes) <= set(metadata.get("scopes_supported", []))


@pytest.mark.parametrize(("service_id", "url"), AUTHORIZATION_METADATA.items(), ids=AUTHORIZATION_METADATA)
async def test_public_authorization_metadata_agrees_with_the_packaged_sign_in(service_id, url):
    entry = CATALOGUE.entry(service_id)
    assert entry is not None
    async with asyncio.timeout(20), personal_httpx_client_factory(timeout=httpx.Timeout(15)) as client:
        response = await client.get(url, headers={"Accept": "application/json"})
    assert response.status_code == 200
    metadata = response.json()
    for name in ("issuer", "authorization_endpoint", "token_endpoint", "registration_endpoint"):
        assert metadata.get(name) == getattr(entry, name), name
    assert "code" in metadata["response_types_supported"]
    assert {"authorization_code", "refresh_token"} <= set(metadata["grant_types_supported"])
    assert "S256" in metadata["code_challenge_methods_supported"]
    assert entry.token_endpoint_auth_method in metadata["token_endpoint_auth_methods_supported"]
    if service_id in GOOGLE:
        # Google revokes the project's shared grant. Each local disconnect intentionally keeps the sibling's access.
        assert entry.revocation_endpoint is None
        assert metadata["revocation_endpoint"] == "https://oauth2.googleapis.com/revoke"
    else:
        assert metadata.get("revocation_endpoint") == entry.revocation_endpoint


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
