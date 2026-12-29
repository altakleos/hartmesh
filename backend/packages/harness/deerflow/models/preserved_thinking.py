"""Keep a chat going when something before its earlier Claude thinking changed.

Newer Claude models tie each thinking block to the system prompt, the tools and
the messages before it, and refuse a request in which any of those changed.
The app changes them on purpose: it compacts, adds durable context, moves the
project note, and renews the date, the language and the tool list. So a request that carries earlier thinking
asks the API to leave out the blocks that no longer fit. Where that cannot be
asked, the request carries no earlier thinking.

``config/claude_thinking_checks.json`` holds the facts: the Claude models
documented to check, those that do not, and the hosts documented to take the
setting's beta. Any other name with ``claude-`` in it, such as a later model or
a deployment's own name, is taken to check, but nothing is assumed about how
the model behind it thinks.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Iterable, Mapping
from fnmatch import fnmatchcase
from itertools import takewhile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

_FACTS = json.loads((Path(__file__).parents[1] / "config" / "claude_thinking_checks.json").read_text(encoding="utf-8"))
BINDING_BETA: str = _FACTS["beta"]
_ADDRESSES: tuple[str, ...] = tuple(_FACTS["addresses"])
_THINKING = ("thinking", "redacted_thinking")
_BETA_HEADER = "anthropic-beta"


def _identity(name: str) -> tuple[str, tuple[int, int] | str] | None:
    """Family and version in a Claude model's name, in either order; ``None`` when it does not say."""
    words = re.split(r"[^a-z0-9]+", name)
    family = next((word for word in words if word in _FAMILIES), None)
    if family is None:
        return None
    at = words.index(family)

    def numbers(candidates: Iterable[str]) -> list[int]:
        # Dates have more digits, and suffixes such as ``1m`` or ``v1`` have letters.
        return [int(word) for word in takewhile(lambda word: word.isdecimal() and len(word) < 3, candidates)][:2]

    version = numbers(reversed(words[:at]))[::-1] or numbers(words[at + 1 :])
    if version:
        return family, (version[0], version[1] if len(version) > 1 else 0)
    return (family, "preview") if "preview" in words else None


_FAMILIES = frozenset(name.split("-")[1] for name in _FACTS["models_with_check"])
_WITH_CHECK = frozenset(map(_identity, _FACTS["models_with_check"]))
_WITHOUT_CHECK = frozenset(map(_identity, _FACTS["models_without_check"]))


def checks_earlier_thinking(model: Any) -> bool | None:
    """Whether *model* refuses thinking whose beginning changed; ``None`` for a Claude name that does not tell."""
    if not isinstance(model, str):
        return False
    # Gateways and clouds put a prefix before the name, which can hold ``claude-`` itself.
    _, found, name = re.sub(r"[._]", "-", model.lower()).rpartition("claude-")
    if not found:
        return False
    identity = _identity(name)
    if identity in _WITHOUT_CHECK:
        return False
    return True if identity in _WITH_CHECK else None


def _is_thinking(block: Any) -> bool:
    return isinstance(block, dict) and block.get("type") in _THINKING


def _carries_thinking(message: Any) -> bool:
    return isinstance(message, dict) and isinstance(message.get("content"), list) and any(map(_is_thinking, message["content"]))


def _split(value: Any) -> list[str]:
    return [beta.strip() for beta in value.split(",") if beta.strip()] if isinstance(value, str) else []


def _request_betas(payload: dict, default_headers: Mapping[str, Any] | None) -> list[str]:
    """The betas the SDK sends: the client's header, which a request's ``betas`` replace."""
    betas = payload.get("betas")
    if betas is not None:
        return list(betas)
    return [beta for key, value in (default_headers or {}).items() if key.lower() == _BETA_HEADER for beta in _split(value)]


def _takes_beta(address: str | None) -> bool:
    # Without an address the SDK reads this variable, then uses its own default.
    address = address or os.environ.get("ANTHROPIC_BASE_URL")
    if not address:
        return True
    host = (urlsplit(address).hostname or "").lower()
    return any(fnmatchcase(host, pattern) for pattern in _ADDRESSES)


def _without_thinking(messages: list) -> list:
    """Copies without any thinking. A message that held nothing else goes; tool calls stay."""
    kept = []
    for message in messages:
        if _carries_thinking(message):
            content = [block for block in message["content"] if not _is_thinking(block)]
            if not content:
                continue
            message = {**message, "content": content}
        kept.append(message)
    return kept


def allow_changed_beginning(payload: dict, *, address: str | None, default_headers: Mapping[str, Any] | None) -> None:
    """Make a request with earlier thinking acceptable whatever changed before it.

    Replaces values of *payload* and never writes into them: they can be the
    client's own settings or the thread's messages.
    """
    messages = payload.get("messages")
    if not isinstance(messages, list) or not any(map(_carries_thinking, messages)):
        return
    checks = checks_earlier_thinking(payload.get("model"))
    if checks is False:
        return

    extra_body = payload.get("extra_body")
    in_extra_body = isinstance(extra_body, Mapping) and "thinking" in extra_body
    thinking = extra_body["thinking"] if in_extra_body else payload.get("thinking")
    unset = thinking is None
    if unset and checks:
        # These models think adaptively when the field is absent; naming it changes nothing.
        # Another name can stand for a model that refuses it, or that it would make think.
        thinking = {"type": "adaptive"}
    binding = thinking.get("block_binding") if isinstance(thinking, Mapping) else None
    if isinstance(binding, Mapping) and binding.get("prefix_mismatch_behavior") is not None:
        return  # The operator chose.

    # A beta header given for one request replaces ``betas``.
    extra_headers = payload.get("extra_headers")
    header = next((key for key in extra_headers if key.lower() == _BETA_HEADER), None) if isinstance(extra_headers, Mapping) else None
    header_removed = header is not None and not isinstance(extra_headers[header], str)
    betas = _split(extra_headers[header]) if header is not None else _request_betas(payload, default_headers)

    thinks = isinstance(thinking, Mapping) and thinking.get("type") in ("adaptive", "enabled")
    if not thinks or header_removed or not (BINDING_BETA in betas or _takes_beta(address)):
        payload["messages"] = _without_thinking(messages)
        return

    thinking = {**thinking, "block_binding": {**(binding or {}), "prefix_mismatch_behavior": "drop_block"}}
    if in_extra_body or unset:
        # LangChain streams text, not blocks, without tools and ``thinking``; that stays so.
        payload["extra_body"] = {**(extra_body or {}), "thinking": thinking}
    else:
        payload["thinking"] = thinking
    if BINDING_BETA not in betas:
        betas.append(BINDING_BETA)
    if header is not None:
        payload["extra_headers"] = {**extra_headers, header: ",".join(betas)}
    else:
        payload["betas"] = betas


def _log_dropped(message: Any) -> None:
    changes = getattr(message, "input_transformations", None)
    if not changes or not logger.isEnabledFor(logging.DEBUG):
        return
    kinds = [change.get("type") if isinstance(change, Mapping) else getattr(change, "type", None) for change in changes]
    logger.debug("%s left out %d earlier thinking blocks", getattr(message, "model", None), kinds.count("thinking_dropped"))


class PreservedThinking:
    """Mixin directly above ``ChatAnthropic``: every Claude client's requests pass here once."""

    def _get_request_payload(self, *args: Any, **kwargs: Any) -> dict:
        payload = super()._get_request_payload(*args, **kwargs)
        allow_changed_beginning(payload, address=self.anthropic_api_url, default_headers=self.default_headers)
        return payload

    def _make_message_chunk_from_anthropic_event(self, event: Any, **kwargs: Any) -> Any:
        if event.type == "message_start":
            _log_dropped(event.message)
        return super()._make_message_chunk_from_anthropic_event(event, **kwargs)

    def _format_output(self, data: Any, **kwargs: Any) -> Any:
        _log_dropped(data)
        result = super()._format_output(data, **kwargs)
        # Streamed answers do not carry this list; keep it out of saved messages here too.
        (result.llm_output or {}).pop("input_transformations", None)
        return result
