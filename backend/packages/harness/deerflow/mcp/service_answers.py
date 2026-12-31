"""Tell the model and the person about items a catalogue service held back, or a refusal by its administrator.

The pack supplies both rules: ``omitted`` on a service entry and ``blocked`` on
a client entry (``service_catalog.ServiceOmitted`` and ``ServiceBlockRule``).
Nothing here names a service, a reason or a field.

Product rules, not settings:

- The person reads the pack's sentences in their language. The model always
  reads the English ones: its instructions are English, and it replies in the
  person's language regardless.
- ``{vendor}`` is the vendor named by the client file, falling back to the
  service's name.
- The closing sentence follows who asked: an administrator gets the pack's
  ``admin`` sentence (nothing where the entry has none), anyone else
  ``ASK_ADMIN_*``. The artifact carries both; the browser picks by its viewer.
- When a refusal is recognised, the model's text keeps what the service said,
  then states the product's own sentence and that closing sentence.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
from typing import Any

from langchain_core.tools import ToolException

from deerflow.mcp.service_catalog import LocalizedText, ServiceOmitted
from deerflow.mcp.service_questions import ServiceAsksFirst
from deerflow.mcp.tool_call import McpError, injected_runtime

logger = logging.getLogger(__name__)

ASK_ADMIN_THEM = "Ask an administrator if you need them."
ASK_ADMIN_IT = "Ask an administrator if you need it."
BLOCKED_SENTENCE = "Your company's {vendor} administrator does not let {product} do this, so nothing was done."
MAX_LINES = 32
_SERVICE_TEXT_LIMIT = 500


def _at(value: Any, path: str) -> Any:
    for part in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def left_out_counts(omitted: ServiceOmitted, structured: Any, first_text: str | None) -> list[tuple[str | None, int]]:
    """``(reason, count)`` in the service's order, read at ``omitted.field``.

    Read from ``structuredContent``, or, without it, by decoding the leading
    text block. A non-text reason becomes ``None`` (the ``other`` sentence).
    Items whose count is zero, negative or not an integer are dropped. At most
    ``MAX_LINES`` pairs, however long the list.
    """
    source = structured
    if source is None and first_text is not None:
        try:
            source = json.loads(first_text)
        except (ValueError, RecursionError):
            return []
    items = _at(source, omitted.field)
    if not isinstance(items, list):
        return []
    found: list[tuple[str | None, int]] = []
    for item in items:
        count = _at(item, omitted.count)
        if type(count) is not int or count <= 0:
            continue
        reason = _at(item, omitted.reason)
        found.append((reason if isinstance(reason, str) else None, count))
        if len(found) == MAX_LINES:
            break
    return found


def _fill(text: LocalizedText, **values: Any) -> dict[str, str]:
    result = {}
    for lang in ("en", "zh"):
        sentence = getattr(text, lang)
        for key, value in values.items():
            sentence = sentence.replace("{" + key + "}", str(value))
        result[lang] = sentence
    return result


def left_out_notice(omitted: ServiceOmitted, counts: list[tuple[str | None, int]], *, service_id: str, vendor: str) -> dict:
    lines = [_fill(((omitted.reasons.get(reason) if reason else None) or omitted.other).for_count(n), n=n, vendor=vendor) for reason, n in counts]
    admin = _fill(omitted.admin, vendor=vendor) if omitted.admin else None
    return {"kind": "left_out", "service_id": service_id, "vendor": vendor, "lines": lines, "admin": admin}


def _for_model(notice: dict, administrator: bool, ask: str) -> str:
    last = (notice["admin"] or {}).get("en") if administrator else ask
    return " ".join([*(line["en"] for line in notice["lines"]), *([last] if last else [])])


class ServiceBlocked(ToolException):
    """A block the pack recognises: the model's text and the conversation's card."""

    def __init__(self, guidance: str, notice: dict):
        super().__init__(guidance)
        self.guidance = guidance
        self.tool_artifact = {"service_notice": notice}


def blocked_text(rule, error: BaseException) -> str | None:
    """The service's own text when ``error`` is a block by ``rule``, else ``None``.

    An error result becomes a ``ToolException`` of its text blocks
    joined by newlines; a pack prefix is one line, so it starts the joined text
    exactly when it starts the first block, leading whitespace aside. A
    JSON-RPC error matches by code.
    """
    if isinstance(error, McpError):
        return str(error.message) if error.code in rule.match.codes else None
    if isinstance(error, ToolException) and not isinstance(error, ServiceBlocked):
        text = str(error).lstrip()
        return text if any(text.startswith(prefix) for prefix in rule.match.text_starts) else None
    return None


def _bounded(text: str) -> str:
    from deerflow.agents.middlewares.tool_error_handling_middleware import _redact_inline_base64

    text = _redact_inline_base64(text.strip())
    return text if len(text) <= _SERVICE_TEXT_LIMIT else text[: _SERVICE_TEXT_LIMIT - 3] + "..."


def _requester(definition, runtime) -> str:
    from deerflow.runtime.user_context import resolve_runtime_user_id

    if definition._synth_id:
        from deerflow.agent_instances.connection_tools import personal_call_execution

        execution = personal_call_execution.get()
        if execution is not None:
            return execution.requester.subject_id
    return resolve_runtime_user_id(runtime)


def _administrator(store, user_id: str) -> bool:
    from deerflow.persistence.user.access import holds_admin_role
    from deerflow.persistence.user.model import UserRow

    with store.transaction() as db:
        return holds_admin_role(db, db.get(UserRow, user_id))


async def _reads_as_administrator(store, user_id: str) -> bool:
    """Whether the closing sentence is the administrator's; a failed read gives the member's.

    The service call has already happened, so the answer is never lost to it.
    """
    try:
        return await asyncio.to_thread(_administrator, store, user_id)
    except Exception as exc:  # noqa: BLE001 - only the class is logged
        logger.warning("service answer: administrator check failed (%s); the member's sentence is used", type(exc).__name__)
        return False


def _rules(definition):
    from deerflow.mcp.service_connections import ServiceConnectionUnavailable

    try:
        store = definition.store_for_use()
    except ServiceConnectionUnavailable:
        return None  # The call refuses for the same reason, in its own words.
    entry = store.catalog.entry(definition.service_connection["service_id"])
    if entry is None:
        return None
    client = store.catalog.client_display(entry.client_key)
    return store, entry, client, (client.vendor if client is not None else None) or entry.name


def answer_rules_tool(tool, definition):
    """Apply the pack's ``omitted`` and ``blocked`` rules to a catalogue connection's tool."""
    from deerflow.mcp.call_checkpoint import catalogue_delivery

    call = tool.coroutine

    # ``wraps`` keeps the call's annotations: a graph's tool node reads them to
    # hand the call its runtime, the run's own person.
    @functools.wraps(call)
    async def coroutine(*args: Any, **kwargs: Any) -> Any:
        rules = await asyncio.to_thread(_rules, definition)
        try:
            result = await call(*args, **kwargs)
        except ServiceAsksFirst as question:
            question.service_id = definition.service_connection["service_id"]
            question.scope = definition.service_connection["scope"]
            question.vendor = rules[3] if rules is not None else None
            raise
        except (ToolException, McpError) as exc:
            if rules is None or rules[2] is None or rules[2].blocked is None or (said := blocked_text(rules[2].blocked, exc)) is None:
                raise
            store, entry, client, vendor = rules
            from deerflow.mcp.wire import client_identity

            product = (await asyncio.to_thread(client_identity)).name
            notice = {"kind": "blocked", "service_id": entry.id, "vendor": vendor, "lines": [], "admin": _fill(client.blocked.admin, vendor=vendor)}
            administrator = await _reads_as_administrator(store, _requester(definition, injected_runtime(kwargs)))
            last = notice["admin"]["en"] if administrator else ASK_ADMIN_IT
            guidance = " ".join(part for part in (_bounded(said), BLOCKED_SENTENCE.replace("{vendor}", vendor).replace("{product}", product), last) if part)
            raise ServiceBlocked(guidance, notice) from None
        if rules is None or rules[1].omitted is None or not isinstance(result, tuple):
            return result
        content, artifact = result
        if not isinstance(content, list):
            return result
        store, entry, _, vendor = rules
        structured = (artifact or {}).get("structured_content")
        first = next((block.get("text") for block in content if isinstance(block, dict) and block.get("type") == "text"), None)
        counts = left_out_counts(entry.omitted, structured, first)
        if not counts:
            return result
        notice = left_out_notice(entry.omitted, counts, service_id=entry.id, vendor=vendor)
        administrator = await _reads_as_administrator(store, _requester(definition, injected_runtime(kwargs)))
        content = [*content, {"type": "text", "text": _for_model(notice, administrator, ASK_ADMIN_THEM)}]
        return content, {**(artifact or {}), "service_notice": notice}

    tool.coroutine = catalogue_delivery(coroutine)
    target = (tool.metadata or {}).get("service_question_target")
    if isinstance(target, dict):
        target["service_id"] = definition.service_connection["service_id"]
    return tool
