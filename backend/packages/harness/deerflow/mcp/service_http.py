"""The fixed catalogue endpoints share a public-only transport and response parser."""

import asyncio

import httpx

from deerflow.mcp.personal_network import personal_httpx_client_factory


class ServiceTransportError(RuntimeError):
    """A safe boundary around HTTP errors whose messages may contain request data."""


class ServiceNotReached(ServiceTransportError):
    """No connection came about, so nothing was sent."""


# Far more than an answer of the provider's sign-in service needs.
SIGN_IN_ANSWER_BYTES = 256 * 1024


async def _limited(client, method, url, limit, **content):
    """The answer read up to ``limit`` bytes. A compressed one is not opened: it can be of any size."""
    body = bytearray()
    async with client.stream(method, url, headers={"Accept-Encoding": "identity"}, **content) as response:
        if response.headers.get("Content-Encoding", "identity") != "identity":
            raise ValueError
        async for part in response.aiter_raw():
            body += part
            if len(body) > limit:
                raise ValueError
    return httpx.Response(response.status_code, content=bytes(body))


async def _request(method, url, *, timeout, auth=None, limit=None, **content):
    """The status and the JSON object of the answer, or None where it holds none."""
    try:
        async with asyncio.timeout(timeout), personal_httpx_client_factory(headers={"Accept": "application/json"}, timeout=timeout, auth=auth) as client:
            if limit is None:
                response = await client.request(method, url, follow_redirects=False, **content)
            else:
                response = await _limited(client, method, url, limit, follow_redirects=False, **content)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        raise ServiceNotReached("The service could not be reached.") from None
    except (httpx.HTTPError, TimeoutError, ValueError, OSError):
        raise ServiceTransportError("The service could not be reached.") from None
    try:
        payload = response.json()
    except (ValueError, UnicodeError, RecursionError):
        payload = None
    return response.status_code, payload if isinstance(payload, dict) else None


async def post_service_json(url, *, form=None, document=None, auth=None, timeout, limit=None):
    status, payload = await _request("POST", url, timeout=timeout, auth=auth, limit=limit, data=form, json=document)
    return status, payload or {}


async def get_service_json(url, *, auth, timeout, limit):
    """``auth`` is an ID and a secret, sent in the header only."""
    return await _request("GET", url, timeout=timeout, auth=auth, limit=limit)


async def delete_service_json(url, *, document, auth, timeout, limit):
    """The body names what else the service needs. ``auth`` goes in the header only."""
    status, payload = await _request("DELETE", url, timeout=timeout, auth=auth, limit=limit, json=document)
    return status, payload or {}


def access_expiry(received_at, seconds):
    if type(seconds) is not int:
        return None
    try:
        return received_at + seconds
    except OverflowError:
        return None
