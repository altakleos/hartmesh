"""The fixed catalogue endpoints share a public-only transport and response parser."""

import asyncio

import httpx

from deerflow.mcp.personal_network import personal_httpx_client_factory


class ServiceTransportError(RuntimeError):
    """A safe boundary around HTTP errors whose messages may contain request data."""


async def post_service_json(url, *, form=None, document=None, timeout):
    try:
        async with asyncio.timeout(timeout), personal_httpx_client_factory(headers={"Accept": "application/json"}, timeout=timeout) as client:
            response = await client.post(url, data=form, json=document, follow_redirects=False)
    except (httpx.HTTPError, TimeoutError, ValueError, OSError):
        raise ServiceTransportError("The service could not be reached.") from None
    try:
        payload = response.json()
    except (ValueError, UnicodeError, RecursionError):
        payload = None
    return response.status_code, payload if isinstance(payload, dict) else {}


def access_expiry(received_at, seconds):
    if type(seconds) is not int:
        return None
    try:
        return received_at + seconds
    except OverflowError:
        return None
