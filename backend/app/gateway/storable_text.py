"""The one rule for the characters in what a person sends to be stored.

Only free text is cleaned. Anything else, an ID above all, reaches the route's own
rule as it was sent: it must never turn silently into another one.
"""

import re

from fastapi import HTTPException, Request

from deerflow.utils.storable_text import without_nul

_HALF_A_SURROGATE = re.compile("[\ud800-\udfff]")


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
