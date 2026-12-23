"""The one rule for the characters in what a person sends to be stored."""

import re

from fastapi import HTTPException, Request

from deerflow.utils.storable_text import without_nul

_HALF_A_SURROGATE = re.compile("[\ud800-\udfff]")


def _storable(text: str, field: str) -> str:
    """The text without NUL, which shows nowhere. No database could ever store half a surrogate."""
    if _HALF_A_SURROGATE.search(text):
        where = f' in "{field[:64]}"' if field else ""
        raise HTTPException(422, f"The text{where} holds a character that cannot be stored. Remove it and try again.")
    return without_nul(text)


def make_storable(sent) -> None:
    """Changes this JSON object or list in place, names of fields included."""
    rest = [("", sent)]
    while rest:
        field, value = rest.pop()
        if isinstance(value, dict):
            parts = [(_storable(name, field), part) for name, part in value.items()]
            value.clear()
        elif isinstance(value, list):
            parts = list(enumerate(value))
        else:
            continue
        for name, part in parts:
            within = name if isinstance(name, str) else field
            value[name] = _storable(part, within) if isinstance(part, str) else part
            rest.append((within, part))


async def storable_text(request: Request) -> None:
    """A dependency for routes that store text. FastAPI reads the fields from the same parsed body afterwards."""
    if request.method in {"GET", "HEAD"} or "json" not in request.headers.get("content-type", "json"):
        return
    try:
        sent = await request.json()
    except ValueError:
        # An empty body, or one the route refuses itself.
        return
    make_storable(sent)
