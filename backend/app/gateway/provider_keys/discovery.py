"""Bounded model discovery and single-message checks with explicit credentials."""

import asyncio
import json
import logging
import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import SimpleNamespace
from urllib.parse import quote, urlsplit

import httpx

from app.gateway.model_discovery import MAX_BYTES, MAX_MODELS
from app.gateway.provider_keys.probe import _REJECTED_MARKERS
from deerflow.config.model_provider_catalog import Provider
from deerflow.mcp.discovery_errors import EndpointAddressRefused
from deerflow.mcp.personal_network import personal_httpx_client_factory

# A reason phrase, a cursor and response headers can contain provider text.
# Redacting the request URL alone is insufficient. Keep unrelated calls visible.
_private_call = ContextVar("private_company_probe", default=False)


def _public_log(record):
    return not _private_call.get()


for _name in ("httpx", "httpx2", *(f"{core}.{part}" for core in ("httpcore", "httpcore2") for part in ("connection", "http11", "http2"))):
    logging.getLogger(_name).addFilter(_public_log)


MESSAGES = {
    "refused": "The model provider did not accept this key.",
    "limit": "This key is at its limit.",
    "model": "This model can't be used with this key.",
    "not_now": "The model provider isn't taking requests with this key now. The key may be out of credit, or too many were sent.",
    "no_answer": "The model provider did not answer.",
    "timeout": "The model provider took too long to answer.",
    "address": "This address is not allowed.",
}
# Each call's own limit: one page of a listing, or one model's test.
CALL_SECONDS = 20
# What a sign says, in a listing and in a test. A gone model is read only in a test.
_SIGNED = {"key_refused": "refused", "limit_reached": "limit", "no_longer_offered": "model"}


class ProbeError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(MESSAGES[code])


class _Failed(Exception):
    """A failed answer, in the shape the chat's reading of a failed model call takes (``read_failure``)."""

    def __init__(self, status, body):
        super().__init__(f"HTTP {status}")
        self.status_code = status
        self.body = body
        self.response = SimpleNamespace(status_code=status, json=lambda: body)


def _failure_code(provider, key, status, data, *, on_model):
    """Apply provider rules before classifying by HTTP status.

    Reuse chat's single-pass classification to keep quota errors
    consistent. *data* is None when the body could not
    be read; then the status alone decides. A listing keeps its own sentences:
    an HTTP 403 there refuses the key, and so does a known phrase of a refused key.
    """
    from deerflow.models.call_failures import deerflow_reading, read_failure

    parsed = None
    if data is not None:
        try:
            parsed = json.loads(data)
        except ValueError:
            parsed = None
    answer = _Failed(status, parsed if isinstance(parsed, dict) else None)
    failure = read_failure(answer, provider, secrets=(key,), on_model=on_model)
    if failure.sign in _SIGNED:
        return _SIGNED[failure.sign]
    if not on_model and data is not None and any(marker in data.decode("utf-8", "replace") for marker in _REJECTED_MARKERS):
        return "refused"
    if status == 401 or (status == 403 and not on_model):
        return "refused"
    if deerflow_reading(answer)[1] == "quota":
        return "limit"
    if status == 429:
        return "not_now"
    if on_model and 400 <= status < 500:
        return "model"
    return "no_answer"


def _path(path):
    if not re.fullmatch(r"(/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*", path):
        raise ProbeError("address")


def address(value):
    try:
        url = urlsplit(value)
        if not value.startswith("https://") or not url.hostname or url.username is not None or url.port == 0 or any(c in value for c in "?#\\") or any(c.isspace() for c in value):
            raise ProbeError("address")
        _path(url.path.removesuffix("/"))
        return str(httpx.URL(value)).removesuffix("/")
    except (ValueError, httpx.InvalidURL, UnicodeError):
        raise ProbeError("address") from None


async def _content(response, remaining):
    """The answer's body, or None when it is encoded or longer than *remaining*."""
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        return None
    data = bytearray()
    async for chunk in response.aiter_bytes():
        data.extend(chunk)
        if len(data) > remaining:
            return None
    return bytes(data)


def identifier(value):
    return isinstance(value, str) and value.isprintable() and value.strip() == value and 0 < len(value) <= 200


@dataclass(frozen=True)
class Destination:
    provider: Provider | None
    base: str
    catalog: dict[str, Provider] = field(default_factory=dict, repr=False)

    @property
    def mode(self):
        return self.provider.listing.key_in if self.provider else "bearer"

    async def _send(self, key, path, payload=None, *, params=None, remaining=65536):
        if self.provider is None and key in self.base:
            raise ProbeError("address")
        token = _private_call.set(True)
        try:
            return await self._request(key, path, payload, params, remaining)
        finally:
            _private_call.reset(token)

    async def _request(self, key, path, payload, params, remaining):
        headers = {"Accept-Encoding": "identity"}
        if self.mode == "bearer":
            headers["Authorization"] = "Bearer " + key
        else:
            headers[self.mode] = key
        if self.mode == "x-api-key":
            headers["anthropic-version"] = "2023-06-01"
        try:
            async with asyncio.timeout(CALL_SECONDS), personal_httpx_client_factory(headers=headers, timeout=15) as client:
                async with client.stream("GET" if payload is None else "POST", self.base + path, json=payload, params=params) as response:
                    if response.is_redirect:
                        raise ProbeError("address")
                    data = await _content(response, remaining)
            if response.status_code == 200 and data is not None:
                try:
                    result = json.loads(data)
                except ValueError:
                    result = None
                if isinstance(result, dict) and result.get("error") is None:
                    return result, len(data)
            raise ProbeError(_failure_code(self.provider, key, response.status_code, data, on_model=payload is not None))
        except ProbeError:
            raise
        except EndpointAddressRefused:
            raise ProbeError("address") from None
        except (httpx.TimeoutException, TimeoutError):
            raise ProbeError("timeout") from None
        except Exception:
            raise ProbeError("no_answer") from None

    async def discover(self, key):
        listing = self.provider.listing if self.provider else None
        path = listing.path if listing else "/models"
        _path(path)
        group, field = (listing.ids if listing else "data[].id").split("[].")
        remaining = MAX_BYTES
        params = {"limit": 100} if self.mode == "x-api-key" else {}
        cursors = set()
        result = {}
        try:
            async with asyncio.timeout(20):
                for _ in range(20):
                    data, size = await self._send(key, path, params=params, remaining=remaining)
                    remaining -= size
                    if not isinstance(data.get(group), list):
                        raise ProbeError("no_answer")
                    for item in data[group]:
                        name = item.get(field) if isinstance(item, dict) else None
                        if not identifier(name) or key in name:
                            continue
                        if self.mode == "x-goog-api-key":
                            name = name.removeprefix("models/")
                        if identifier(name):
                            result[name] = None
                        if len(result) >= MAX_MODELS:
                            return list(result)
                    if self.mode == "x-api-key" and data.get("has_more"):
                        param, cursor = "after_id", data.get("last_id")
                    elif self.mode == "x-goog-api-key" and data.get("nextPageToken"):
                        param, cursor = "pageToken", data["nextPageToken"]
                    else:
                        return list(result)
                    if not isinstance(cursor, str) or not cursor or not cursor.isprintable() or len(cursor) > 2048 or cursor in cursors or key in cursor:
                        raise ProbeError("no_answer")
                    cursors.add(cursor)
                    params[param] = cursor
        except TimeoutError:
            raise ProbeError("timeout") from None
        return list(result)

    async def test(self, key, model):
        body = {"model": model, "messages": [{"role": "user", "content": "ping"}]}
        path = "/chat/completions"
        expected = "choices"
        if self.mode == "x-api-key":
            path = "/v1/messages"
            body["max_tokens"] = 8
            expected = "content"
        elif self.mode == "x-goog-api-key":
            if model in (".", "..") or "/" in model or "\\" in model:
                raise ProbeError("address")
            path = "/models/" + quote(model, safe="") + ":generateContent"
            body = {"contents": [{"parts": [{"text": "ping"}]}]}
            expected = "candidates"
        elif self.provider and self.provider.settings(model, "").get("use_responses_api"):
            path = "/responses"
            body = {"model": model, "input": "ping"}
            expected = "output"
        response, _ = await self._send(key, path, body)
        if not isinstance(response.get(expected), list) or not response[expected]:
            raise ProbeError("no_answer")
