"""One log line for each answer of a remote server: what it looked like, never what it said.

Types, counts and declared key names; no value, text, error message or address.
A key is named only where the tool's ``outputSchema`` declares it.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from deerflow.mcp.service_questions import read_form
from deerflow.mcp.tool_call import McpError, ToolAnswer, texts_of

shape_logger = logging.getLogger("deerflow.mcp.answer_shape")

_SAFE_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_LONG_NUMBER = re.compile(r"[0-9]{6}")
_TOKEN = re.compile(r"[A-Za-z0-9_./-]{1,64}")


def _safe_key(key: Any) -> bool:
    return isinstance(key, str) and _SAFE_KEY.fullmatch(key) is not None and _LONG_NUMBER.search(key) is None


_LINE_LIMIT = 2000
_SCHEMA_DEPTH = 4


def _keys(count: int) -> str:
    return f"{count} key" if count == 1 else f"{count} keys"


def _shape(value: Any, schema: Any = None, depth: int = 0) -> str:
    """The value's shape. A key is named only where the tool's ``outputSchema`` declares it.

    Keys an answer chooses (people, shops, subjects) are data: they are counted,
    never named. Without a schema no key is named at all.
    """
    schema = schema if isinstance(schema, dict) and depth < _SCHEMA_DEPTH else {}
    if isinstance(value, dict):
        declared = schema.get("properties")
        declared = declared if isinstance(declared, dict) else {}
        named = [key for key in value if key in declared and _safe_key(key)]
        if not named:
            return "{" + _keys(len(value)) + "}"
        parts = [f"{key}:{_shape(value[key], declared[key], depth + 1)}" for key in named]
        if len(named) < len(value):
            parts.append(f"<{'1 other key' if len(value) - len(named) == 1 else f'{len(value) - len(named)} other keys'}>")
        return "{" + ",".join(parts) + "}"
    if isinstance(value, list):
        items = schema.get("items")
        if value and isinstance(items, dict) and isinstance(value[0], dict) and isinstance(items.get("properties"), dict):
            return f"[{len(value)} {_shape(value[0], items, depth + 1)}]"
        return f"[{len(value)}]"
    if value is None:
        return "null"
    return type(value).__name__


def answer_shape(
    *,
    server: str,
    tool: str,
    protocol: str | None,
    sent: int | None = None,
    answer: ToolAnswer | None = None,
    raw: dict[str, Any] | None = None,
    failure: BaseException | None = None,
    omitted=None,
    tools: int | None = None,
    output_schema: Any = None,
    replay_round: int = 0,
) -> None:
    """Log what an answer looked like, never what it said.

    ``answer`` was read from ``raw``. ``sent`` counts the ``tools/call`` requests that left.
    """
    from deerflow.mcp.service_answers import left_out_counts

    fields = {"server": server, "tool": tool if _TOKEN.fullmatch(tool or "") else "<other>", "protocol": protocol if protocol and _TOKEN.fullmatch(protocol) else "-"}
    if sent is not None:
        fields["sent"] = str(sent)
    if replay_round:
        fields["replay"] = "true"
        fields["round"] = str(replay_round)
    if tools is not None:
        fields["tools"] = str(tools)
    if answer is not None:
        result_type = (raw or {}).get("resultType")
        fields["result_type"] = result_type if isinstance(result_type, str) and _SAFE_KEY.fullmatch(result_type) else "-"
        if result_type == "input_required":
            fields["round"] = str(replay_round + 1)
            form = read_form(raw or {})
            fields["question"] = f"choices:{len(form.choices)}" if form is not None else "other"
        fields["is_error"] = str(answer.isError).lower()
        kinds: dict[str, int] = {}
        for block in answer.content:
            kinds[block.type] = kinds.get(block.type, 0) + 1
        fields["content"] = ",".join(f"{kind}:{count}" for kind, count in kinds.items()) or "none"
        fields["structured"] = _shape(answer.structuredContent, output_schema) if answer.structuredContent is not None else "none"
        if omitted is not None:
            first = next(iter(texts_of(answer.content)), None)
            counted: dict[str, int] = {}
            for reason, count in left_out_counts(omitted, answer.structuredContent, first):
                name = reason if reason in omitted.reasons else "other"
                counted[name] = counted.get(name, 0) + count
            fields["omitted"] = ",".join(f"{name}:{count}" for name, count in counted.items()) or "none"
    if isinstance(failure, McpError):
        fields["rpc_error"] = str(failure.code)
    elif failure is not None:
        from deerflow.mcp.service_connections import http_status_of

        fields["failure"] = type(failure).__name__
        if (status := http_status_of(failure)) is not None:
            fields["http_status"] = str(status)
    line = "mcp answer " + " ".join(f"{key}={value}" for key, value in fields.items())
    shape_logger.info("%s", line if len(line) <= _LINE_LIMIT else line[: _LINE_LIMIT - 3] + "...")
