"""Exercise personal MCP policy through the real transport and TLS boundary of both HTTP libraries."""

import ipaddress
import socket
from types import SimpleNamespace

import httpcore
import httpcore2
import pytest
from httpcore._backends.anyio import AnyIOBackend
from httpcore2._backends.anyio import AnyIOBackend as AnyIOBackend2
from support.mcp_wire_clients import without_wrapping

from deerflow.mcp.discovery_errors import EndpointAddressRefused, discovery_failure
from deerflow.mcp.personal_network import personal_httpx_client_factory, tenant_written_httpx_client_factory
from deerflow.mcp.remote_http import personal_client, tenant_written_client


@pytest.fixture(params=["httpx", "httpx2"])
def library(request):
    """One HTTP library: the client under the rules, and what opens its connections."""
    if request.param == "httpx":
        return SimpleNamespace(client=personal_httpx_client_factory, backend=AnyIOBackend, refused=httpcore.ConnectError, tenant_written=tenant_written_httpx_client_factory)
    return SimpleNamespace(client=lambda **options: without_wrapping(personal_client(**options)), backend=AnyIOBackend2, refused=httpcore2.ConnectError, tenant_written=lambda **options: without_wrapping(tenant_written_client(**options)))


class RecordingStream(httpcore.AsyncNetworkStream, httpcore2.AsyncNetworkStream):
    def __init__(self):
        self.writes = []
        self.tls_hosts = []
        self.closed = False

    async def read(self, max_bytes, timeout=None):
        return b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"

    async def write(self, buffer, timeout=None):
        self.writes.append(buffer)

    async def aclose(self):
        self.closed = True

    async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        assert ssl_context.check_hostname
        self.tls_hosts.append(server_hostname)
        return self


@pytest.mark.asyncio
@pytest.mark.parametrize("scheme", ["http", "https"])
async def test_personal_transport_pins_dns_and_preserves_authority(library, monkeypatch, scheme):
    lookups = []
    connections = []
    streams = []
    real_resolve = socket.getaddrinfo

    def resolve(host, port, *args, **kwargs):
        if host == "mcp.example":
            address = "8.8.8.8" if not lookups else "127.0.0.1"
            lookups.append(address)
            return real_resolve(address, port, *args, **kwargs)
        return real_resolve(host, port, *args, **kwargs)

    async def connect(self, host, port, **kwargs):
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        connections.append((host, addresses[0][4][0]))
        stream = RecordingStream()
        streams.append(stream)
        return stream

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(library.backend, "connect_tcp", connect)
    async with library.client(headers={"Authorization": "Bearer test"}) as client:
        response = await client.post(f"{scheme}://mcp.example:8443/mcp?session=1", content=b"payload")
        assert response.text == "ok"
        assert str(response.request.url) == f"{scheme}://mcp.example:8443/mcp?session=1"
        assert connections == [("8.8.8.8", "8.8.8.8")]
        assert lookups == ["8.8.8.8"]
        wire = b"".join(streams[0].writes)
        assert b"POST /mcp?session=1 HTTP/1.1" in wire
        assert b"Host: mcp.example:8443" in wire
        assert b"Authorization: Bearer test" in wire
        assert b"payload" in wire
        assert streams[0].tls_hosts == (["mcp.example"] if scheme == "https" else [])
        with pytest.raises(ValueError, match="public HTTP"):
            await client.get(f"{scheme}://mcp.example:8443/mcp")
        assert len(connections) == 1
    assert all(stream.closed for stream in streams)


@pytest.mark.asyncio
async def test_personal_transport_does_not_share_tls_across_hostnames(library, monkeypatch):
    streams = []
    real_resolve = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *args, **kwargs: real_resolve("8.8.8.8", port, *args, **kwargs))

    async def connect(self, host, port, **kwargs):
        stream = RecordingStream()
        streams.append(stream)
        return stream

    monkeypatch.setattr(library.backend, "connect_tcp", connect)
    async with library.client() as client:
        for host in ("first.example", "second.example"):
            assert (await client.get(f"https://{host}/mcp")).status_code == 200
    assert [stream.tls_hosts for stream in streams] == [["first.example"], ["second.example"]]
    assert all(stream.closed for stream in streams)


@pytest.mark.asyncio
@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.1", "169.254.169.254", "100.100.100.200", "::ffff:100.100.100.200", "::1"])
async def test_personal_transport_blocks_private_addresses_before_connect(library, monkeypatch, address):
    real_resolve = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *args, **kwargs: real_resolve(address, port, *args, **kwargs))

    async def connect(*args, **kwargs):
        pytest.fail("Private address reached TCP connect")

    monkeypatch.setattr(library.backend, "connect_tcp", connect)
    async with library.client() as client:
        with pytest.raises(ValueError, match="public HTTP"):
            await client.get("https://mcp.example/mcp")


@pytest.mark.asyncio
@pytest.mark.parametrize("rules", ["personal", "written by a tenant"])
async def test_a_missing_name_reads_like_a_private_or_mixed_one(library, monkeypatch, rules):
    """Otherwise the error tells which names exist in the inner network."""
    client, whose = (library.client, "Personal MCP") if rules == "personal" else (library.tenant_written, "MCP")

    async def connect(*args, **kwargs):
        pytest.fail("Rejected DNS answers reached TCP connect")

    monkeypatch.setattr(library.backend, "connect_tcp", connect)
    for addresses in ([], ["10.0.0.7"], ["8.8.8.8", "127.0.0.1"], ["2606:4700:4700::1111", "::1"]):
        monkeypatch.setattr("deerflow.mcp.personal_network.resolve_host_addresses", lambda host, found=addresses: [ipaddress.ip_address(address) for address in found])
        async with client() as http:
            with pytest.raises(Exception) as refused:  # noqa: B017 - its class and text are what counts
                await http.get("https://mcp.example/mcp")
        assert (type(refused.value), str(refused.value)) == (EndpointAddressRefused, f"{whose} connections require a public HTTP(S) endpoint")
        assert discovery_failure(refused.value) == "address-not-public"


@pytest.mark.asyncio
async def test_personal_transport_tries_only_vetted_addresses(library, monkeypatch):
    addresses = ["2606:4700:4700::1111", "8.8.8.8"]
    monkeypatch.setattr("deerflow.mcp.personal_network.resolve_host_addresses", lambda host: [ipaddress.ip_address(address) for address in addresses])
    attempts = []

    async def connect(self, host, port, **kwargs):
        attempts.append(host)
        if host == addresses[0]:
            raise library.refused("IPv6 unavailable")
        return RecordingStream()

    monkeypatch.setattr(library.backend, "connect_tcp", connect)
    async with library.client() as client:
        assert (await client.get("https://mcp.example/mcp")).status_code == 200
    assert attempts == addresses


@pytest.mark.asyncio
@pytest.mark.parametrize("address", ["8.8.8.8", "[2606:4700:4700::1111]"])
async def test_personal_transport_accepts_public_literal_ips(library, monkeypatch, address):
    attempts = []

    async def connect(self, host, port, **kwargs):
        attempts.append(host)
        return RecordingStream()

    monkeypatch.setattr(library.backend, "connect_tcp", connect)
    async with library.client() as client:
        assert (await client.get(f"http://{address}/mcp")).status_code == 200
    assert attempts == [address.strip("[]")]
