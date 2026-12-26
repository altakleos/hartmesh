"""The address rules of remote MCP connections on ``httpx2``.

Newer MCP libraries send through ``httpx2`` instead of ``httpx``. Nothing in
the product connects through this module yet; the rules are the same ones as
in ``personal_network`` and are tested on both libraries.
"""

import httpx2

from deerflow.mcp.personal_network import PublicEndpoints


class PublicTransport(PublicEndpoints, httpx2.AsyncBaseTransport):
    """Each request goes to an address that was just checked, and to no other."""

    http = httpx2


def public_client(*, allow_listed_private_endpoints: bool = False, headers=None, timeout=None) -> httpx2.AsyncClient:
    """A client that follows no redirect and reads no proxy or trust setting from the environment."""
    transport = PublicTransport(allow_listed_private_endpoints=allow_listed_private_endpoints)
    options = {} if timeout is None else {"timeout": timeout}
    return httpx2.AsyncClient(headers=headers, transport=transport, follow_redirects=False, trust_env=False, **options)
