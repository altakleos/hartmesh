"""The one check of the characters in what a person sends to be stored."""

import re

from fastapi import HTTPException, Request

# PostgreSQL text cannot hold a NUL, and half a surrogate can neither be stored nor answered as UTF-8.
_NOT_STORABLE = re.compile("[\x00\ud800-\udfff]")


def is_storable(sent) -> bool:
    """Whether no text in this JSON value, names of fields included, holds a character that cannot be stored."""
    rest = [sent]
    while rest:
        value = rest.pop()
        if isinstance(value, str) and _NOT_STORABLE.search(value):
            return False
        if isinstance(value, dict):
            rest += [*value, *value.values()]
        elif isinstance(value, list):
            rest += value
    return True


async def storable_text(request: Request) -> None:
    """A dependency that refuses a JSON body with such a character, before its fields are read."""
    if request.method in {"GET", "HEAD"} or "json" not in request.headers.get("content-type", "json"):
        return
    try:
        sent = await request.json()
    except ValueError:
        # An empty body, or one the route refuses itself.
        return
    if not is_storable(sent):
        raise HTTPException(422, "The text holds a character that cannot be stored. Remove it and try again.")
