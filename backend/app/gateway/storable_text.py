"""The one rule for the characters in what a person sends to be stored.

Only free text is cleaned. Anything else, an ID above all, reaches the route's own
rule as it was sent: it must never turn silently into another one.
"""

import logging
import re

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError

from deerflow.utils.storable_text import without_nul

_HALF_A_SURROGATE = re.compile("[\ud800-\udfff]")
# "character not in repertoire", and the same for text within JSON.
_CHARACTER_REFUSED = ("22021", "22P05")

logger = logging.getLogger(__name__)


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


def is_unstorable(exc: Exception) -> bool:
    """Whether PostgreSQL refused a text it cannot hold. A route that answers every failure itself lets this one through."""
    return isinstance(exc, DBAPIError) and getattr(exc.orig, "sqlstate", None) in _CHARACTER_REFUSED


async def unstorable_handler(request: Request, exc: DBAPIError) -> JSONResponse:
    """The answer to a text or an ID that PostgreSQL cannot even look for, where the route had no rule for it.

    A route's own rules have run by now and keep their answers. What cannot be stored
    does not exist: naming it in the path finds nothing, nor does looking up an ID of
    the body. In the query, or in what is to be stored, it is a mistake of the request.
    Every other failure goes on as it was.
    """
    if request.scope["type"] != "http" or not is_unstorable(exc):
        raise exc
    logger.warning("The database was asked for a text that cannot be stored")
    in_query = any("\x00" in text for text in request.query_params.values())
    looked_up = (exc.statement or "").lstrip().upper().startswith("SELECT")
    if "\x00" in request.scope["path"] or (looked_up and not in_query):
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    return JSONResponse(status_code=422, content={"detail": "The text holds a character that cannot be stored. Remove it and try again."})
