"""One call to an MCP tool, in the product's own types.

The library that speaks the protocol names its fields and errors as it likes,
and renames them between versions. What the product and an operator's
interceptors read is defined here instead:

- ``ToolCall``: what an interceptor gets.
- ``ToolAnswer``: what is converted for the model. ``from_library`` is the one
  place that reads the library's names, and reads them without a default: an
  answer whose failure is not seen would be taken for a success. ``from_wire``
  reads an answer as the protocol writes it.
- ``McpError``: the service refused in the protocol.
- ``McpTool`` and ``build_mcp_tool``: the tool the model calls. It knows its
  server and its name there from when it is built.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from inspect import Parameter, Signature
from types import SimpleNamespace
from typing import Any

from langchain_core.tools import StructuredTool
from mcp import MCPError
from pydantic import BaseModel

from deerflow.mcp.traces import KeptRefusal


@dataclass
class ToolCall:
    """The request that passes through the interceptors.

    ``name``, ``args`` and ``headers`` are theirs to change, with ``override``;
    ``server_name`` and ``runtime`` say whose call it is.
    """

    name: str
    args: dict[str, Any]
    server_name: str
    headers: dict[str, Any] | None = None
    runtime: object | None = None

    def override(self, **changes: Any) -> ToolCall:
        return replace(self, **changes)


@dataclass(frozen=True)
class ToolAnswer:
    """What a tool answered. The field names are the ones interceptors have always read.

    An interceptor may put blocks of the library into ``content``; they are
    read here too.
    """

    content: list[Any]
    structuredContent: Any | None
    isError: bool
    meta: dict[str, Any] | None

    def __post_init__(self) -> None:
        object.__setattr__(self, "content", [_part(block) for block in self.content])

    @classmethod
    def from_library(cls, result: Any) -> ToolAnswer:
        if isinstance(result, cls):
            return result
        return cls(
            content=result.content,
            structuredContent=result.structured_content,
            isError=bool(result.is_error),
            meta=result.meta,
        )

    @classmethod
    def from_wire(cls, result: dict[str, Any]) -> ToolAnswer:
        """An answer without ``content`` is a whole one. Whatever cannot be read does not fail an action that was done."""
        content, failed = result.get("content"), result.get("isError")
        return cls(
            content=content if isinstance(content, list) else [],
            structuredContent=result.get("structuredContent"),
            isError=failed not in (None, False),
            meta=None,
        )


class AnswerPart(SimpleNamespace):
    """One part of an answer. Its attributes have the protocol's own names, such as ``mimeType``."""


# What each kind must have, and what it may leave out.
_PARTS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "text": (("text",), ()),
    "image": (("data", "mimeType"), ()),
    "audio": (("data", "mimeType"), ()),
    "resource_link": (("uri", "name"), ("mimeType",)),
}


def _part(block: Any) -> AnswerPart:
    """A part of an unknown or incomplete kind keeps its fields and is shown as text."""
    if isinstance(block, AnswerPart):
        return block
    if isinstance(block, BaseModel):
        block = block.model_dump(by_alias=True, mode="json", exclude_none=True)
    if not isinstance(block, dict) or not isinstance(kind := block.get("type"), str):
        return AnswerPart(type="unknown", value=block)
    if kind == "resource" and isinstance(inner := block.get("resource"), dict):
        if any(isinstance(inner.get(field), str) for field in ("text", "blob")):
            return AnswerPart(**{**block, "resource": AnswerPart(**{"mimeType": None, "uri": None, **{key: value for key, value in inner.items() if value is not None}})})
    elif kind in _PARTS and all(isinstance(block.get(field), str) for field in _PARTS[kind][0]):
        return AnswerPart(**{**dict.fromkeys(_PARTS[kind][1]), **block})
    if kind in ("image", "audio") and "data" in block:
        block = {**block, "data": "(left out)"}  # Of no use to the model as text, and long.
    return AnswerPart(type="unknown", value=block)


def texts_of(content: list[Any], *, embedded: bool = False) -> list[str]:
    """The texts among an answer's blocks; with ``embedded``, those of enclosed files too."""
    texts = [item.text for item in content if getattr(item, "type", None) == "text"]
    if embedded:
        texts += [item.resource.text for item in content if getattr(item, "type", None) == "resource" and hasattr(item.resource, "text")]
    return texts


def whole_answer_json(texts: list[str], structured: Any) -> str | None:
    """Structured content serialised for the model, or ``None`` when absent or already said by the text.

    Python servers wrap a tool's plain value as ``{"result": value}`` beside
    its text; that wrapper alone is looked into. A list sent one text per item
    counts as said only when its items are objects: the ends of other items
    are lost once a model's client joins the texts.
    """
    if structured is None:
        return None
    said = {_canonical(text, encoded=True) for text in texts} - {None}
    if _canonical(structured) in said:
        return None
    if isinstance(structured, dict) and structured.keys() == {"result"}:
        value = structured["result"]
        if _canonical(value) in said or (isinstance(value, str) and value.strip() and value in texts):
            return None
        if value and isinstance(value, list) and all(isinstance(item, dict) for item in value):
            items = [_canonical(item) for item in value]
            if None not in items and items == [_canonical(text, encoded=True) for text in texts]:
                return None
    return json.dumps(structured, ensure_ascii=False)


def _canonical(value: Any, *, encoded: bool = False) -> str | None:
    """JSON that keeps types apart (``1``, ``1.0`` and ``true`` differ), or ``None`` if there is none."""
    try:
        return json.dumps(json.loads(value) if encoded else value, sort_keys=True)
    except (TypeError, ValueError, RecursionError):
        return None


def answer_json_position(content: list, end: int) -> int:
    """Where the JSON goes among the blocks made from *content*, ``end`` being after the last.

    Ahead of them when the server sent text and none of it says anything, so
    that whitespace cannot crowd the data out of a budgeted preview.
    """
    texts = texts_of(content, embedded=True)
    return 0 if texts and not any(text.strip() for text in texts) else end


class McpError(MCPError):
    """The service refused in the protocol.

    The model and the logs read the name of this class, so it stays when the
    library renames its own.
    """

    http_status: int | None = None


def own_error(failure: BaseException) -> BaseException:
    """A refusal as the product's own error; anything else as it is."""
    if not isinstance(failure, MCPError) or isinstance(failure, McpError):
        return failure
    said = failure.data.error if isinstance(failure.data, KeptRefusal) else failure.error
    error = McpError(said.code, said.message, said.data)
    error.http_status = getattr(failure, "http_status", None)
    error.__cause__, error.__suppress_context__ = failure.__cause__, failure.__suppress_context__
    return error.with_traceback(failure.__traceback__)


RUNTIME_PARAMETER = "deerflow_runtime"


class McpTool(StructuredTool):
    """Every argument of the service's tool arrives, whatever its name.

    ``StructuredTool`` keeps ``config`` and ``run_manager`` for itself, and a
    plain method takes no argument named ``self``.
    """

    server_name: str
    remote_name: str

    def _run(self, /, *args: Any, **kwargs: Any) -> Any:
        if self.func is None:
            raise NotImplementedError("This tool does not support sync invocation.")
        return self.func(*args, **kwargs)

    async def _arun(self, /, *args: Any, **kwargs: Any) -> Any:
        return await self.coroutine(*args, **kwargs)


def _runtime_parameter(args_schema: Any) -> str:
    """A name for the injected runtime that is none of the tool's own arguments."""
    taken = args_schema.get("properties") if isinstance(args_schema, dict) else args_schema.model_fields
    name = RUNTIME_PARAMETER
    while name in (taken or ()):
        name += "_"
    return name


def build_mcp_tool(
    call: Callable[[Any | None, dict[str, Any]], Awaitable[Any]],
    *,
    name: str,
    description: str,
    args_schema: Any,
    metadata: dict[str, Any] | None,
    server_name: str,
    remote_name: str,
    response_format: str = "content_and_artifact",
) -> McpTool:
    """A tool that runs ``call(runtime, arguments)``.

    LangGraph finds the parameter it injects the runtime into by its type, so
    its name can give way to an argument of the tool. LangChain leaves it out of
    what traces show by the same type, which must stand there bare: it does not
    look into ``Runtime | None``.
    """
    from deerflow.tools.types import Runtime

    parameter = _runtime_parameter(args_schema)

    async def coroutine(**arguments: Any) -> Any:
        runtime = arguments.pop(parameter, None)
        return await call(runtime, arguments)

    coroutine.__annotations__ = {parameter: Runtime}
    coroutine.__signature__ = Signature(
        [
            Parameter(parameter, Parameter.KEYWORD_ONLY, default=None, annotation=Runtime),
            Parameter("arguments", Parameter.VAR_KEYWORD),
        ]
    )
    return McpTool(
        name=name,
        description=description,
        args_schema=args_schema,
        coroutine=coroutine,
        response_format=response_format,
        metadata=metadata,
        server_name=server_name,
        remote_name=remote_name,
    )


def injected_runtime(arguments: dict[str, Any]) -> Any | None:
    """The run's own runtime among a tool's keyword arguments. Nothing a model sends has this type."""
    from langchain.tools import ToolRuntime

    return next((value for value in arguments.values() if isinstance(value, ToolRuntime)), None)
