"""Read a single ordered attachment stream from a classified call. No I/O or authority."""

from base64 import b64decode, b64encode
from dataclasses import dataclass
from typing import Literal

from deerflow.mcp.tool_descriptions import Field, Operation, _inspect_fields

MAX_BYTES = 8 * 1024 * 1024
MAX_PARTS = 64


@dataclass(frozen=True, repr=False)
class Part:
    kind: Literal["inline", "revision", "mutable"]
    name: str
    content: bytes | None = None
    item: str | None = None
    revision: str | None = None
    contract: str | None = None


def _paths(spec: Field, path: tuple):
    if spec.role == "attachment":
        if not spec.delivery:
            raise ValueError
        yield path, spec.delivery
    elif spec.items:
        yield from _paths(spec.items, (*path, (None, False)))
    else:
        for key, child in spec.fields.items():
            yield from _paths(child, (*path, (key, child.default == ())))


def _values(value, path):
    if value is None:
        raise ValueError
    if not path:
        yield value
        return
    key, empty_default = path[0]
    if key is None:
        for child in value:
            yield from _values(child, path[1:])
    elif key in value or not empty_default:
        yield from _values(value.get(key), path[1:])


def _decode(data: str, remaining: int) -> bytes:
    if len(data) > 4 * ((remaining + 2) // 3) or not data.isascii():
        raise ValueError
    content = b64decode(data, validate=True)
    if len(content) > remaining or b64encode(content).decode("ascii") != data:
        raise ValueError
    return content


def extract(operation: Operation, arguments: dict) -> tuple[Part, ...]:
    """Call with the matched operation for these exact arguments. Bind metadata via the entire call."""
    if not isinstance(operation, Operation) or operation.lookup or type(arguments) is not dict:
        raise ValueError
    if operation.selector:
        value = arguments.get(operation.selector)
        if type(value) is not type(operation.selector_value) or value != operation.selector_value:
            raise ValueError
    unresolved = []
    _inspect_fields(operation.fields, arguments, "", unresolved, operation.selector)
    if unresolved:
        raise ValueError
    # Multiple paths have no defined relative order. Check the schema even for empty lists.
    paths = [match for key, spec in operation.fields.items() for match in _paths(spec, ((key, spec.default == ()),))]
    if len(paths) != 1:
        raise ValueError
    path, delivery = paths[0]
    parts = []
    remaining = MAX_BYTES
    for value in _values(arguments, path):
        if len(parts) >= MAX_PARTS:
            raise ValueError
        name = value[delivery.name]
        if delivery.content in value:
            content = _decode(value[delivery.content], remaining)
            remaining -= len(content)
            parts.append(Part("inline", name, content=content))
        elif delivery.revision in value:
            parts.append(Part("revision", name, item=value[delivery.item], revision=value[delivery.revision], contract=delivery.contract))
        else:
            parts.append(Part("mutable", name, item=value[delivery.item]))
    return tuple(parts)
