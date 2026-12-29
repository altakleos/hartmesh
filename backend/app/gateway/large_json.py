"""For routes whose body can hold thousands of entries: a memory in a file, above all.

FastAPI reads and checks a body on the event loop, which serves nobody meanwhile. Here
that is done on a thread. One call of the JSON parser or of a model still keeps the
interpreter to itself until it ends, so what is large goes through them in steps.

Such a route has no body parameter of FastAPI's. It gets what it was sent from ``large_json``,
itself or by a dependency, whose refusals are those that FastAPI would answer, and takes
``described`` as its ``openapi_extra``.
"""

import asyncio
import json
import re
from collections.abc import Callable
from email.message import Message
from typing import Any

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError

from app.gateway.storable_text import make_storable

_SPACE = re.compile(r"[ \t\n\r]*")
_scan = json.JSONDecoder().scan_once
# So deep the parser is called for each entry on its own: an object, a document in it, and a list in that.
_STEPS_DOWN = 3


def _after_space(text: str, at: int) -> int:
    return _SPACE.match(text, at).end()


def _expect(text: str, at: int, character: str) -> int:
    at = _after_space(text, at)
    if text[at : at + 1] != character:
        raise json.JSONDecodeError(f"Expecting {character!r} delimiter", text, at)
    return at + 1


def _value(text: str, at: int, down: int) -> tuple[Any, int]:
    at = _after_space(text, at)
    opening = text[at : at + 1]
    if not down or opening not in ("{", "["):
        try:
            return _scan(text, at)
        except StopIteration as end:
            raise json.JSONDecodeError("Expecting value", text, end.value) from None
    closing = "}" if opening == "{" else "]"
    found: Any = {} if opening == "{" else []
    at = _after_space(text, at + 1)
    if text[at : at + 1] == closing:
        return found, at + 1
    while True:
        if opening == "{":
            at = _after_space(text, at)
            if text[at : at + 1] != '"':
                raise json.JSONDecodeError("Expecting property name enclosed in double quotes", text, at)
            name, at = _scan(text, at)
            found[name], at = _value(text, _expect(text, at, ":"), down - 1)
        else:
            entry, at = _value(text, at, down - 1)
            found.append(entry)
        at = _after_space(text, at)
        if text[at : at + 1] == closing:
            return found, at + 1
        at = _expect(text, at, ",")


def loads_in_steps(body: bytes) -> Any:
    """``json.loads``, whose longest single step is one entry of a list and not the whole."""
    text = body.decode(json.detect_encoding(body), "surrogatepass")
    value, end = _value(text, 0, _STEPS_DOWN)
    if (end := _after_space(text, end)) != len(text):
        raise json.JSONDecodeError("Extra data", text, end)
    return value


def _is_json(request: Request) -> bool:
    # As FastAPI asks. Another site's form can send JSON only under another type.
    header = Message()
    header["content-type"] = request.headers.get("content-type", "")
    subtype = header.get_content_subtype()
    return header.get_content_maintype() == "application" and (subtype == "json" or subtype.endswith("+json"))


def checked(model: type[BaseModel], sent: Any, *where: str | int) -> Any:
    """*sent* as *model*, or FastAPI's refusal, which says *where* in the body it is."""
    try:
        return model.model_validate(sent, from_attributes=True)
    except ValidationError as error:
        raise RequestValidationError([{**one, "loc": ("body", *where, *one["loc"])} for one in error.errors(include_url=False)]) from None


async def large_json[T](request: Request, check: Callable[[Any], T], *free_fields: str) -> T:
    """The body, made storable as ``storable_text`` does it, and then through *check*. All of that on a thread."""
    body = await request.body()

    def read() -> T:
        if not body:
            raise RequestValidationError([{"type": "missing", "loc": ("body",), "msg": "Field required", "input": None}])
        if not _is_json(request):
            raise RequestValidationError([{"type": "model_attributes_type", "loc": ("body",), "msg": "Input should be a valid dictionary or object to extract fields from", "input": None}])
        try:
            sent = loads_in_steps(body)
        except json.JSONDecodeError as error:
            raise RequestValidationError([{"type": "json_invalid", "loc": ("body", error.pos), "msg": "JSON decode error", "input": {}, "ctx": {"error": error.msg}}]) from None
        except (ValueError, RecursionError):
            raise HTTPException(status_code=400, detail="There was an error parsing the body") from None
        make_storable(sent, frozenset(free_fields))
        return check(sent)

    return await asyncio.to_thread(read)


def described(model: type[BaseModel]) -> dict[str, Any]:
    """The body of such a route in the API's description. What *model* is made of must be described by an answer already."""
    schema = model.model_json_schema(ref_template="#/components/schemas/{model}")
    schema.pop("$defs", None)
    return {"requestBody": {"required": True, "content": {"application/json": {"schema": schema}}}}
