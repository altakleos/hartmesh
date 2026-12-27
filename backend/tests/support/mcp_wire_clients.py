"""HTTP clients of MCP connections, for tests that look at one layer of them."""

import httpx
import httpx2

from deerflow.mcp.remote_http import RemoteClient


def without_wrapping(client):
    """The transport and headers of *client*, whose errors then arrive as they are and not for the protocol library."""
    return httpx2.AsyncClient(transport=client._transport, headers=client.headers, trust_env=client.trust_env)


def take_offline(monkeypatch, respond):
    """Let ``respond`` answer sign-ins and MCP requests, which use a library each, with an ``httpx.Response``."""

    def respond_to_mcp(request):
        answer = respond(request)
        return httpx2.Response(answer.status_code, headers=answer.headers.multi_items(), content=answer.content)

    original, connect = httpx.AsyncClient, RemoteClient.__init__

    class OfflineClient(original):
        def __init__(self, *args, **kwargs):
            kwargs.setdefault("transport", httpx.MockTransport(respond))
            kwargs["trust_env"] = False
            super().__init__(*args, **kwargs)

    offline = {"transport": httpx2.MockTransport(respond_to_mcp), "trust_env": False}
    monkeypatch.setattr(httpx, "AsyncClient", OfflineClient)
    monkeypatch.setattr(RemoteClient, "__init__", lambda client, **options: connect(client, **{**options, **offline}))
