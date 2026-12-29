"""When an update came in, which can be long before it is stored.

A fetched update waits while the bot starts or the store is down. Its row's
``accepted_at`` and its press's ``pressed_at`` say when it was stored: replay,
ordering and expiry go by them. The arrival is kept beside them, and is what a
run's message carries.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime

ARRIVED_AT_KEY = "arrived_at"
# Tasks started for one update keep its context, so the update is named as well.
_arrival: ContextVar[tuple[str, int, datetime] | None] = ContextVar("telegram_update_arrival", default=None)


@contextmanager
def handling(link_id: str, update_id: int, arrived_at: datetime | None) -> Iterator[None]:
    marker = _arrival.set(None if arrived_at is None else (link_id, update_id, arrived_at))
    try:
        yield
    finally:
        _arrival.reset(marker)


def arrival_of(link_id: str, update_id: int) -> dict[str, str]:
    """What to store beside the time of storing; nothing if the arrival is not known."""
    known = _arrival.get()
    return {ARRIVED_AT_KEY: known[2].isoformat()} if known is not None and known[:2] == (link_id, update_id) else {}


def kept_arrival(basis: dict) -> dict[str, str]:
    """The part of a row's basis that a new one takes over."""
    return {ARRIVED_AT_KEY: basis[ARRIVED_AT_KEY]} if ARRIVED_AT_KEY in basis else {}


def without_arrival(basis: dict) -> dict:
    return {key: value for key, value in basis.items() if key != ARRIVED_AT_KEY}


def arrived_at(row) -> datetime:
    """When a stored message came in; rows from before this was kept have only the time of storing."""
    saved = row.route_basis.get(ARRIVED_AT_KEY)
    if saved is not None:
        return datetime.fromisoformat(saved)
    return row.accepted_at if row.accepted_at.tzinfo is not None else row.accepted_at.replace(tzinfo=UTC)
