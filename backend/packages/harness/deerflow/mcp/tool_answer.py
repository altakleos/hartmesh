"""What a tool answered, in the product's own types.

They are derived from the library's classes and keep the names that those had
before the library renamed them. An operator's interceptor that asks
``isinstance(block, TextContent)``, reads ``isError`` or copies with
``model_copy(update={"structuredContent": …})`` therefore still finds what it
takes out. With types that only look alike it would let everything through,
without an error.
"""

from __future__ import annotations

from typing import Any

from mcp import types
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


class _FormerNames(BaseModel):
    """Fields of a class of the library, under their present and their former names (``isError``, ``mimeType``)."""

    model_config = ConfigDict(extra="allow")

    @classmethod
    def _present(cls, name: str) -> str:
        return next((field for field, info in cls.model_fields.items() if info.alias == name), name)

    def __getattr__(self, name: str) -> Any:
        present = name if name.startswith("_") else self._present(name)
        return getattr(self, present) if present != name else super().__getattr__(name)

    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name if name.startswith("_") else self._present(name), value)

    def model_copy(self, *, update: dict[str, Any] | None = None, deep: bool = False) -> Any:
        return super().model_copy(update={self._present(name): value for name, value in (update or {}).items()}, deep=deep)

    def model_dump(self, *, by_alias: bool | None = None, **options: Any) -> dict[str, Any]:
        for chosen in ("include", "exclude"):
            if isinstance(names := options.get(chosen), dict):
                options[chosen] = {self._present(name): inner for name, inner in names.items()}
            elif names is not None:
                options[chosen] = {self._present(name) for name in names}
        dumped = super().model_dump(by_alias=by_alias is not False, **options)
        return dumped if by_alias else _former_meta(self, dumped)

    def model_dump_json(self, *, by_alias: bool | None = None, **options: Any) -> str:
        return super().model_dump_json(by_alias=by_alias is not False, **options)


def _former_meta(part: Any, dumped: Any) -> Any:
    """``meta`` was the one field whose name in a dump was not the protocol's."""
    if not isinstance(part, BaseModel) or not isinstance(dumped, dict):
        return dumped
    if "_meta" in dumped:
        dumped["meta"] = dumped.pop("_meta")
    if "resource" in dumped:
        _former_meta(part.resource, dumped["resource"])
    if isinstance(part, ToolAnswer) and len(dumped.get("content", ())) == len(part.content):
        for block, inner in zip(part.content, dumped.get("content", ()), strict=True):
            _former_meta(block, inner)
    return dumped


class ToolAnswer(_FormerNames, types.CallToolResult):
    """What a tool answered. The field names are the ones interceptors have always read.

    An interceptor may put blocks of the library into ``content``; they are
    read here too.
    """

    content: list[Any]
    structured_content: Any
    is_error: bool
    meta: Any = Field(alias="_meta")

    @field_validator("content", mode="after")
    @classmethod
    def _parts(cls, content: list[Any]) -> list[Any]:
        return [answer_part(block) for block in content]

    @classmethod
    def from_library(cls, result: Any) -> ToolAnswer:
        """Read anew, since an interceptor may have changed it. A field under neither name is an error, never a success."""
        return cls(
            content=list(result.content),
            structuredContent=_either(result, "structuredContent", "structured_content"),
            isError=bool(_either(result, "isError", "is_error")),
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


def _either(result: Any, former: str, present: str) -> Any:
    # ``model_copy`` of the library's own class keeps a name it does not know beside the unchanged field.
    return getattr(result, former if former in vars(result) else present)


class AnswerPart(BaseModel):
    """A part of an unknown or incomplete kind. It keeps its fields and is shown as text."""

    model_config = ConfigDict(extra="allow")
    type: str


class _Text(_FormerNames, types.TextContent):
    pass


class _Image(_FormerNames, types.ImageContent):
    pass


class _Audio(_FormerNames, types.AudioContent):
    pass


class _Link(_FormerNames, types.ResourceLink):
    pass


class _File(_FormerNames, types.EmbeddedResource):
    resource: Any


class _FileText(_FormerNames, types.TextResourceContents):
    pass


class _FileBytes(_FormerNames, types.BlobResourceContents):
    pass


# The class of each kind, and what it must have.
_PARTS: dict[str, tuple[type[BaseModel], tuple[str, ...]]] = {
    "text": (_Text, ("text",)),
    "image": (_Image, ("data", "mimeType")),
    "audio": (_Audio, ("data", "mimeType")),
    "resource_link": (_Link, ("uri", "name")),
}


def _made(kind: type[BaseModel], fields: dict[str, Any]) -> BaseModel:
    try:
        return kind.model_validate(fields)
    except ValidationError:  # An odd extra, such as an annotation, does not cost the part.
        return kind.model_construct(**fields)


def answer_part(block: Any) -> BaseModel:
    if isinstance(block, _FormerNames | AnswerPart):
        return block
    if isinstance(block, BaseModel):
        block = block.model_dump(by_alias=True, mode="json", exclude_none=True)
    if not isinstance(block, dict) or not isinstance(kind := block.get("type"), str):
        return AnswerPart(type="unknown", value=block)
    if kind == "resource" and isinstance(inner := block.get("resource"), dict):
        for field, contents in (("text", _FileText), ("blob", _FileBytes)):
            if isinstance(inner.get(field), str):
                return _made(_File, {**block, "resource": _made(contents, {"uri": None, **inner})})
    elif kind in _PARTS and all(isinstance(block.get(field), str) for field in _PARTS[kind][1]):
        return _made(_PARTS[kind][0], block)
    if kind in ("image", "audio") and "data" in block:
        block = {**block, "data": "(left out)"}  # Of no use to the model as text, and long.
    return AnswerPart(type="unknown", value=block)


__all__ = ["AnswerPart", "ToolAnswer", "answer_part"]
