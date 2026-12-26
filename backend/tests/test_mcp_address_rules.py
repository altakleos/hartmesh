"""Which addresses a remote MCP connection reaches, the same on both HTTP libraries.

Every test sends through the real client over a socket to a loopback stub.
"""

from __future__ import annotations

from contextlib import ExitStack

import pytest
from support import loopback_only
from support.mcp_endpoint_stubs import EndpointStub
from support.mcp_wire_clients import without_wrapping

from deerflow.mcp.discovery_errors import EndpointAddressRefused
from deerflow.mcp.personal_network import personal_httpx_client_factory, tenant_written_httpx_client_factory
from deerflow.mcp.remote_http import personal_client, tenant_written_client

NAME = "records.example.test"
PROXIES = ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")


@pytest.fixture(params=["httpx", "httpx2"])
def client(request):
    """``client(listed=…)``: whether the provider's list of private endpoints counts for it."""
    if request.param == "httpx":
        return lambda *, listed=True: tenant_written_httpx_client_factory() if listed else personal_httpx_client_factory()
    return lambda *, listed=True: without_wrapping(tenant_written_client() if listed else personal_client())


@pytest.fixture(autouse=True)
def network(monkeypatch):
    guard = loopback_only.install(monkeypatch)
    yield guard
    guard.assert_nothing_blocked()


@pytest.fixture
def stubs():
    with ExitStack() as stack:
        yield lambda: stack.enter_context(EndpointStub())


@pytest.fixture
def listed(monkeypatch):
    monkeypatch.setenv("DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", "on")
    monkeypatch.setenv("DEER_FLOW_PRIVATE_ENDPOINTS", "")
    return lambda *pairs: monkeypatch.setenv("DEER_FLOW_PRIVATE_ENDPOINTS", ",".join(pairs))


@pytest.mark.asyncio
async def test_a_redirect_is_handed_back_and_not_followed(client, stubs, listed):
    service, elsewhere = stubs(), stubs()
    listed(service.host_port, elsewhere.host_port)
    service.redirect_to = elsewhere.url("/mcp")
    async with client() as http:
        assert (await http.post(service.url("/mcp"), json={})).status_code == 307
    assert elsewhere.connections == 0


@pytest.mark.asyncio
async def test_the_address_that_was_checked_is_the_one_connected_to(client, stubs, listed, network):
    service = stubs()
    network.names[NAME] = ["8.8.8.8"]
    network.routes[("8.8.8.8", service.port)] = ("127.0.0.1", service.port)
    async with client() as http:
        await http.post(service.url("/mcp", host=NAME), json={})
    assert network.routed == [("8.8.8.8", service.port)]
    assert network.answers(NAME) == ["8.8.8.8"], "a connection by name would look it up again"
    assert service.header_values("Host") == [f"{NAME}:{service.port}"]


@pytest.mark.asyncio
async def test_a_name_that_turns_private_is_refused_at_the_next_request(client, stubs, listed, network):
    service = stubs()
    network.names[NAME] = ["8.8.8.8", "127.0.0.1"]
    network.routes[("8.8.8.8", service.port)] = ("127.0.0.1", service.port)
    async with client() as http:
        await http.post(service.url("/mcp", host=NAME), json={})
        with pytest.raises(EndpointAddressRefused):
            await http.post(service.url("/mcp", host=NAME), json={})
    assert len(service.calls()) == 1


@pytest.mark.asyncio
async def test_a_listed_private_endpoint_is_exact_and_not_for_personal_connections(client, stubs, listed):
    service, other_port = stubs(), stubs()
    listed(service.host_port)
    async with client() as http:
        assert (await http.post(service.url("/token"), json={})).status_code == 200
        with pytest.raises(EndpointAddressRefused, match=r"^MCP connections require a public HTTP\(S\) endpoint$"):
            await http.post(other_port.url("/token"), json={})
    async with client(listed=False) as http:
        with pytest.raises(EndpointAddressRefused, match=r"^Personal MCP connections require a public HTTP\(S\) endpoint$"):
            await http.post(service.url("/token"), json={})
    assert (len(service.calls()), other_port.connections) == (1, 0)


@pytest.mark.asyncio
async def test_a_listed_name_is_compared_in_the_form_that_is_sent(client, stubs, listed, network):
    service = stubs()
    network.names["xn--bcher-kva.example"] = ["127.0.0.1"]
    listed(f"xn--bcher-kva.example:{service.port}")
    async with client() as http:
        assert (await http.post(service.url("/token", host="bücher.example"), json={})).status_code == 200


@pytest.mark.asyncio
async def test_the_proxies_of_the_environment_are_not_used(client, stubs, listed, monkeypatch):
    service, proxy = stubs(), stubs()
    listed(service.host_port)
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    for name in PROXIES:
        monkeypatch.setenv(name, proxy.url(""))
    async with client() as http:
        assert (await http.post(service.url("/token"), json={})).status_code == 200
    assert proxy.connections == 0
