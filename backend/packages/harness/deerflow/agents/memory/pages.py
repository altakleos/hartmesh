"""A memory's items in pages, the last made on top.

One cut for every storage: the items that hold the searched text, in the order they
are listed, from where the page before ended. A page is marked by its last item (when
it was made, and its id), so what is added or removed meanwhile shifts nothing.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, NamedTuple

from deerflow.persistence.memory_item_fields import HOST_FIELDS, known_origin

#: Where a page ended: when its last item was made, and that item's id.
PageMark = tuple[datetime, str]
_NEVER = datetime.min.replace(tzinfo=UTC)


class Entry(NamedTuple):
    """An item as the cut needs it. ``order``: the greater of two that were made at one time was added last."""

    at: datetime
    order: int
    id: str
    text: str
    payload: Any = None


@dataclass
class MemoryPage:
    """``found``: how many match the search, on all pages. ``total``: how many there are at all.

    ``limit``: the most the memory holds, ``None`` if its backend names none; ``full`` and
    ``only_by_hand`` say that it is reached, and that only typed items are left.
    """

    items: list[dict[str, Any]] = field(default_factory=list)
    found: int = 0
    total: int = 0
    limit: int | None = None
    full: bool = False
    only_by_hand: bool = False
    next: str | None = None
    #: The summaries a whole memory has beside its items, the non-empty texts.
    summary: list[str] = field(default_factory=list)
    #: For a page spanning several memories, in item order and per full memory.
    agents: list[str | None] = field(default_factory=list)
    full_agents: list[tuple[str | None, bool]] = field(default_factory=list)


# In the order they are read in.
_SUMMARIES = (("user", ("workContext", "personalContext", "topOfMind")), ("history", ("recentMonths", "earlierContext", "longTermBackground")))


def summaries_of(document: Mapping[str, Any]) -> list[str]:
    texts = (((document.get(group) or {}).get(name) or {}).get("summary") for group, names in _SUMMARIES for name in names)
    return [text for text in texts if isinstance(text, str) and text.strip()]


def mark_of(at: datetime, item_id: str) -> str:
    return base64.urlsafe_b64encode(json.dumps([at.isoformat(), item_id]).encode()).decode().rstrip("=")


def read_mark(value: str) -> PageMark:
    """What ``mark_of`` wrote; ``ValueError`` for anything else."""
    try:
        at, item_id = json.loads(base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True))
        moment = datetime.fromisoformat(at).astimezone(UTC)
        item_id.encode("utf-8")
    except (ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        raise ValueError("Not a page cursor") from None
    if "\0" in item_id:
        raise ValueError("Not a page cursor")
    return moment, item_id


def _fold(text: str) -> str:
    # The default backend's way of comparing texts. Its package imports the contract, which imports this module.
    from deerflow.agents.memory.backends.deermem.deermem.core.relevance import fold

    return fold(text)


def searched(search: str | None) -> str:
    """The text that is looked for, in the form texts are compared in; empty: no search."""
    return _fold(search or "")


def cut(entries: Iterable[Entry], *, before: PageMark | None, query: str, limit: int) -> tuple[list[Entry], int, str | None]:
    """The page, how many entries hold *query* at all, and the mark of the next page if there is one."""
    entries = list(entries)
    found = [entry for entry in entries if query in _fold(entry.text)] if query else entries
    count = len(found)
    if before is not None:
        at, item_id = before
        # An item that is gone takes its place among equals with it: those are listed again, none is passed over.
        last = next((entry.order for entry in entries if entry.id == item_id), None)
        found = [entry for entry in found if entry.at < at or entry.at == at and (last is None or entry.order < last)]
    found = sorted(found, key=lambda entry: (entry.at, entry.order), reverse=True)
    page = found[:limit]
    return page, count, mark_of(page[-1].at, page[-1].id) if len(found) > limit else None


def _made_at(item: Mapping[str, Any]) -> datetime:
    try:
        moment = datetime.fromisoformat(item.get("createdAt"))
        return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        return _NEVER


def page_of(items: Iterable[Mapping[str, Any]], *, before: PageMark | None, search: str | None, limit: int) -> MemoryPage:
    """A page of a whole memory, given in the order its items were added."""
    entries = [Entry(_made_at(item), order, str(item.get("id") or ""), str(item.get("content") or ""), item) for order, item in enumerate(items)]
    page, found, after = cut(entries, before=before, query=searched(search), limit=limit)
    return MemoryPage(items=[entry.payload for entry in page], found=found, total=len(entries), next=after)


def seen_by(item: Mapping[str, Any], reader: Callable[[Mapping[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """An item of a memory that keeps no origins, through ``for_owner`` or ``for_person``, with what is known of one."""
    kept = {key: value for key, value in item.items() if key not in HOST_FIELDS and value is not None}
    source = kept.get("source")
    # A bare text is the id of a conversation.
    if isinstance(source, str):
        source = None if source in ("", "unknown") else source if source in ("manual", "import") else {"type": "conversation", "threadId": source}
    return reader({**kept, "origin": known_origin({**kept, "source": source})})
