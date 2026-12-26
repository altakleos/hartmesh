"""One call to an MCP tool, in the product's own types.

The library that speaks the protocol names its fields and errors as it likes,
and renames them between versions. What the product and an operator's
interceptors read is defined here instead:

- ``ToolCall``: what an interceptor gets.
- ``ToolAnswer``: what is converted for the model. ``from_library`` is the one
  place that reads the library's names, and reads them without a default: an
  answer whose failure is not seen would be taken for a success.
- ``McpError``: the service refused in the protocol.
- ``McpTool`` and ``build_mcp_tool``: the tool the model calls. It knows its
  server and its name there from when it is built.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from inspect import Parameter, Signature
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from mcp.shared import exceptions as library_errors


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
    """What a tool answered. The field names are the ones interceptors have always read."""

    content: list[Any]
    structuredContent: Any | None
    isError: bool
    meta: dict[str, Any] | None

    @classmethod
    def from_library(cls, result: Any) -> ToolAnswer:
        if isinstance(result, cls):
            return result
        return cls(content=list(result.content), structuredContent=result.structuredContent, isError=bool(result.isError), meta=result.meta)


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


class McpError(library_errors.McpError):
    """The service refused in the protocol.

    The model and the logs read the name of this class, so it stays when the
    library renames its own.
    """

    http_status: int | None = None

    @property
    def code(self) -> int:
        return self.error.code

    @property
    def message(self) -> str:
        return self.error.message


def own_error(failure: BaseException) -> BaseException:
    """A refusal as the product's own error; anything else as it is."""
    if not isinstance(failure, library_errors.McpError) or isinstance(failure, McpError):
        return failure
    error = McpError(failure.error)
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


def original_tool_name(tool: BaseTool, server_name: str, *, prefixed: bool) -> str:
    """The tool's name at its service."""
    if isinstance(tool, McpTool):
        return tool.remote_name
    # A tool that the archived package built knows only its name with the prefix.
    return tool.name.removeprefix(f"{server_name}_") if prefixed else tool.name
