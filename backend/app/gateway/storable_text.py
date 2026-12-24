"""The one rule for the characters in what a person sends to be stored.

Only free text is cleaned. Anything else, an ID above all, reaches the route's own
rule as it was sent: it must never turn silently into another one.
"""

import logging
import re

from fastapi import HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError, DBAPIError
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketClose

from deerflow.utils.storable_text import without_nul

_HALF_A_SURROGATE = re.compile("[\ud800-\udfff]")
# "character not in repertoire", and the same for text within JSON.
_CHARACTER_REFUSED = ("22021", "22P05")
_NUL_IN_A_QUERY = re.compile(rb"%00|\x00")
_SEARCH_WORDS = (b"query", b"search")
_REFUSED = "The text holds a character that cannot be stored. Remove it and try again."
# Many of the addresses answered here are ones whose own answers no cache may keep.
_NOT_KEPT = {"Cache-Control": "no-store"}

logger = logging.getLogger(__name__)


def _not_found() -> JSONResponse:
    return JSONResponse({"detail": "Not found"}, 404, _NOT_KEPT)


def _refused() -> JSONResponse:
    return JSONResponse({"detail": _REFUSED}, 422, _NOT_KEPT)


def holds_unstorable(sent) -> bool:
    """Whether this value, or any name or text within it, holds a NUL or half a surrogate. Changes nothing."""
    rest = [sent]
    while rest:
        value = rest.pop()
        if isinstance(value, str):
            if "\x00" in value or _HALF_A_SURROGATE.search(value):
                return True
        elif isinstance(value, dict):
            rest += [*value, *value.values()]
        elif isinstance(value, list | tuple):
            rest += value
    return False


def refuse_unstorable(sent) -> None:
    """For what names something and is looked up without SQLAlchemy, so that ``unstorable_handler`` never sees it refused."""
    if holds_unstorable(sent):
        raise HTTPException(422, _REFUSED, _NOT_KEPT)


def _storable(text: str, field: str, free: bool) -> str:
    """Free text without its NUL, which shows nowhere. No database could ever store half a surrogate."""
    if _HALF_A_SURROGATE.search(text):
        where = f' in "{field[:64]}"' if field else ""
        raise HTTPException(422, f"The text{where} holds a character that cannot be stored. Remove it and try again.")
    return without_nul(text) if free else text


def make_storable(sent, free_fields: frozenset[str]) -> None:
    """Changes this JSON object or list in place. A field named free is cleaned with all that is below it, names included."""
    rest = [("", sent, False)]
    while rest:
        field, value, free = rest.pop()
        if isinstance(value, dict):
            parts = [(_storable(name, field, free), part) for name, part in value.items()]
            value.clear()
        elif isinstance(value, list):
            parts = list(enumerate(value))
        else:
            continue
        for name, part in parts:
            within = name if isinstance(name, str) else field
            cleaned = free or name in free_fields
            value[name] = _storable(part, within, cleaned) if isinstance(part, str) else part
            rest.append((within, part, cleaned))


def storable_text(*free_fields: str):
    """A dependency for routes that store text, told which fields a person writes freely.

    FastAPI reads the fields from the same parsed body afterwards.
    """

    async def dependency(request: Request) -> None:
        # A route without a body field never reads what was sent, and neither does this.
        if request.scope["route"].body_field is None or "json" not in request.headers.get("content-type", "json").lower():
            return
        try:
            sent = await request.json()
        except ValueError:
            # An empty body, or one the route refuses itself.
            return
        make_storable(sent, frozenset(free_fields))

    dependency.free_fields = free_fields
    return dependency


class NamesNothing:
    """Answers an address with a NUL in it. No such name or ID can exist, on any database.

    The answer is the same for everybody and for every address, so it tells nothing.
    What a person searches for is free text and only loses it.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        in_path = "\x00" in scope["path"]
        if not in_path:
            parts = scope.get("query_string", b"").split(b"&")
            parts = [_NUL_IN_A_QUERY.sub(b"", part) if part.partition(b"=")[0] in _SEARCH_WORDS else part for part in parts]
            if not any(map(_NUL_IN_A_QUERY.search, parts)):
                scope["query_string"] = b"&".join(parts)
                return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            return await WebSocketClose()(scope, receive, send)
        await (_not_found() if in_path else _refused())(scope, receive, send)


def is_unstorable(exc: Exception) -> bool:
    """Whether PostgreSQL refused a text it cannot hold. A route that answers every failure itself lets this one through."""
    if not isinstance(exc, DBAPIError):
        return False
    if (state := getattr(exc.orig, "sqlstate", None)) is not None:
        return state in _CHARACTER_REFUSED
    # A synchronous connection refuses a NUL itself, before it sends anything.
    values = exc.params.values() if isinstance(exc.params, dict) else exc.params or ()
    return isinstance(exc, DataError) and any(isinstance(value, str) and "\x00" in value for value in values)


async def invalid_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """FastAPI's own answer. It repeats what was sent, which cannot be done with half a surrogate."""
    try:
        return await request_validation_exception_handler(request, exc)
    except UnicodeEncodeError:
        return _refused()


async def unstorable_handler(request: Request, exc: DBAPIError) -> JSONResponse:
    """The answer to an ID or a text of the body that PostgreSQL cannot hold, where the route had no rule for it.

    A route's own rules have run by now and keep their answers. Looking up what cannot
    be stored finds nothing. To store it is a mistake of the request. Every other
    failure goes on as it was.
    """
    if not is_unstorable(exc):
        raise exc
    logger.warning("The database was asked for a text that cannot be stored")
    if (exc.statement or "").lstrip().upper().startswith("SELECT"):
        return _not_found()
    return _refused()
