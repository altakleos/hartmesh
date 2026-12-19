"""Bounded model discovery and single-message checks with explicit credentials."""

import asyncio
import json
import re
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

import httpx

from app.gateway.model_discovery import MAX_BYTES, MAX_MODELS
from deerflow.config.model_provider_catalog import Provider
from deerflow.mcp.discovery_errors import EndpointAddressRefused
from deerflow.mcp.personal_network import personal_httpx_client_factory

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

    @property
    def mode(self):
        return self.provider.listing.key_in if self.provider else "bearer"

    async def _send(self, key, path, payload=None):
        headers = {"Accept-Encoding": "identity"}
        if self.mode == "bearer":
            headers["Authorization"] = "Bearer " + key
        else:
            headers[self.mode] = key
        if self.mode == "x-api-key":
            headers["anthropic-version"] = "2023-06-01"
        try:
            async with asyncio.timeout(20), personal_httpx_client_factory(headers=headers, timeout=15) as client:
                async with client.stream("GET" if payload is None else "POST", self.base + path, json=payload) as response:
                    if response.status_code in (401, 403):
                        raise ProbeError("refused")
                    if response.is_redirect:
                        raise ProbeError("address")
                    if response.status_code != 200 or response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise ProbeError("no_answer")
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > (MAX_BYTES if payload is None else 65536):
                            raise ProbeError("no_answer")
            result = json.loads(data)
            if not isinstance(result, dict) or "error" in result:
                raise ProbeError("no_answer")
            return result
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
        data = await self._send(key, path)
        if not isinstance(data.get(group), list):
            raise ProbeError("no_answer")
        result = {}
        for item in data[group]:
            name = item.get(field) if isinstance(item, dict) else None
            if not identifier(name) or key in name:
                continue
            if self.mode == "x-goog-api-key":
                name = name.removeprefix("models/")
            if identifier(name):
                result[name] = None
            if len(result) >= MAX_MODELS:
                break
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
        response = await self._send(key, path, body)
        if not isinstance(response.get(expected), list) or not response[expected]:
            raise ProbeError("no_answer")
