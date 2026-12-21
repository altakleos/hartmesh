"""Route remote discovery through a faked library client, for tests that fake one.

The product lists the tools of an ``http`` or ``sse`` server itself
(``deerflow.mcp.remote_calls``). Tests written against a fake
``MultiServerMCPClient`` or ``load_mcp_tools`` control which tools a remote
server returns through that fake; this fixture sends remote discovery to the
fake exactly as the product did before it owned the listing, so those tests
keep testing what they were written for. Tests of the wire use
``support.mcp_endpoint_stubs`` instead.
"""

from __future__ import annotations

import pytest


async def _through_library(prepared_client):
    import langchain_mcp_adapters.tools as adapter_tools

    client = prepared_client.client
    if prepared_client.tool_name_prefix:
        return await client.get_tools(server_name=prepared_client.server_name)
    return await adapter_tools.load_mcp_tools(
        None,
        connection=prepared_client.connection,
        callbacks=client.callbacks,
        server_name=prepared_client.server_name,
        tool_interceptors=client.tool_interceptors,
        tool_name_prefix=False,
    )


@pytest.fixture
def remote_discovery_through_fake_client(monkeypatch):
    monkeypatch.setattr("deerflow.mcp.tools._list_remote_server_tools", _through_library)


class FakeSessionCalls:
    """For a fake ``ClientSession`` with ``call_tool``: the request the product sends instead.

    The product calls a remote tool with ``send_request`` (``remote_calls``);
    this answers it from the fake's own ``call_tool``.
    """

    async def send_request(self, request, result_type, *args, **kwargs):
        params = request.root.params
        result = await self.call_tool(params.name, params.arguments)
        return result_type.model_validate(result.model_dump(by_alias=True, exclude_none=True))
