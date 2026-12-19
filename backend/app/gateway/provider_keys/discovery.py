"""Bounded model discovery and single-message checks with explicit credentials."""

import asyncio
import json
import logging
import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

import httpx

from app.gateway.model_discovery import MAX_BYTES, MAX_MODELS
from app.gateway.provider_keys.probe import _REJECTED_MARKERS
from deerflow.config.model_provider_catalog import Provider, classify
from deerflow.mcp.discovery_errors import EndpointAddressRefused
from deerflow.mcp.personal_network import personal_httpx_client_factory

# A reason phrase, a cursor and response headers can contain provider text.
# Redacting the request URL alone is insufficient. Keep unrelated calls visible.
_private_call = ContextVar("private_company_probe", default=False)


def _public_log(record):
    return not _private_call.get()


for _name in ("httpx", "httpcore.connection", "httpcore.http11", "httpcore.http2"):
    logging.getLogger(_name).addFilter(_public_log)


MESSAGES = {
    "refused": "The model provider did not accept this key.",
    "no_answer": "The model provider did not answer.",
    "timeout": "The model provider took too long to answer.",
    "address": "This address is not allowed.",
}


class ProbeError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(MESSAGES[code])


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
            async with asyncio.timeout(20), personal_httpx_client_factory(headers=headers, timeout=15) as client:
                async with client.stream("GET" if payload is None else "POST", self.base + path, json=payload, params=params) as response:
                    if response.status_code in (401, 403):
                        raise ProbeError("refused")
                    if response.is_redirect:
                        raise ProbeError("address")
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise ProbeError("no_answer")
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > remaining:
                            raise ProbeError("no_answer")
            try:
                result = json.loads(data)
            except ValueError:
                result = None
            if response.status_code != 200 or not isinstance(result, dict) or result.get("error") is not None:
                message = data.decode("utf-8", "replace")
                sign = classify(self.provider, response.status_code, result, message, on_model=payload is not None)
                if (sign and sign[0] == "key_refused") or any(marker in message for marker in _REJECTED_MARKERS):
                    raise ProbeError("refused")
                raise ProbeError("no_answer")
            return result, len(data)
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
