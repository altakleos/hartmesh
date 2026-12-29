"""Moments in the database: a column type for them, and database-clock expressions for expiries.

Deployments run several Gateway instances, and their host clocks can drift
independently of each other. A deadline stored by one instance must be judged
against the same clock that other instances read, so leases and grants compare
with the database statement clock instead of ``time()``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, Double, TypeDecorator, cast, extract, func

#: Julian day number of the Unix epoch (1970-01-01T00:00:00Z).
_UNIX_EPOCH_JULIAN_DAY = 2440587.5
_SECONDS_PER_DAY = 86400.0


class UtcDateTime(TypeDecorator):
    """A moment, aware and in UTC on both databases.

    SQLite keeps no zone, so every value is brought to UTC on the way in; comparisons there then hold.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("A moment needs its zone")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        return in_utc(value)


def from_text(value: str) -> datetime:
    """A moment as either database writes it into a text."""
    return in_utc(datetime.fromisoformat(value))


def in_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def db_now(dialect: str) -> Any:
    """The current time of the statement, in epoch seconds, from the database clock.

    SQLite evaluates ``'now'`` once per statement step, PostgreSQL's
    ``statement_timestamp()`` is fixed for the statement, so every reference in
    one statement sees the same instant.
    """
    if dialect == "postgresql":
        return cast(extract("epoch", func.statement_timestamp()), Double)
    return (func.julianday("now") - _UNIX_EPOCH_JULIAN_DAY) * _SECONDS_PER_DAY
