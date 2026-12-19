"""One row for each search the bundle offers, read by ``test_search_failures_read_the_same.py``.

A row says how to send that company's requests to the local stand-in, which
entry fields its tools need, and what its replies look like. Every module in
this package exports ``ROW``.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

QUESTION = "standin question about the filing date 7c2"
PAGE = "https://example.org/standin-page"


@dataclass(frozen=True)
class Row:
    provider: str
    #: tool name -> ``use`` of its entry
    tools: dict[str, str]
    #: Sends every request of this company to the stand-in at ``base``.
    point: Callable[[Any, str], None]
    #: tool name -> a reply in the company's own shape holding one result
    results: Callable[[str], Any]
    #: tool name -> a reply in the company's own shape holding none
    empty: Callable[[str], Any]
    #: Entry fields every tool of this company needs, such as a key.
    extra: dict[str, Any] = field(default_factory=dict)
    #: The status the company answers when an account's limit is reached.
    limit_status: int = 429
    #: An entry field that holds the company's address; the harness sets it to the stand-in's.
    address_field: str | None = None
    #: How many calls the search runs at once in a process; more wait, and the wait is not
    #: taken from their limit. None when it does not queue.
    places: int | None = None

    def args(self, tool: str) -> dict[str, Any]:
        return {"url": PAGE} if tool == "web_fetch" else {"query": QUESTION}

    @property
    def cases(self) -> list[tuple[Row, str]]:
        return [(self, tool) for tool in self.tools]


def rows() -> list[Row]:
    found = []
    for info in pkgutil.iter_modules(__path__):
        found.append(importlib.import_module(f"{__name__}.{info.name}").ROW)
    return sorted(found, key=lambda row: row.provider)
