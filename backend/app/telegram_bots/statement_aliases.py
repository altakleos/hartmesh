"""The aliased rows of a check's statement, made once per process.

A check writes its statement anew, from the sources that the message at hand
needs. SQLAlchemy finds the compiled SQL again by itself. But every new alias of
a table copies all of its columns, and a statement has up to some twenty-five:
that took longer than everything else the Gateway does for the check.

Within ``one_statement`` the first alias of a table is always the same object,
the second always the same other one, and so on. No alias is handed out twice in
one statement, however its sources are nested or repeated: an inner query would
silently mean the row of the outer one. An alias is a name for a table. It knows
no person, task or answer, and is complete before anybody gets it.

Never keep a part written in one ``one_statement`` for another statement: both
get the same aliases, and two rows would silently become one.
"""

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock

from sqlalchemy import inspect, orm, select

# More aliases of one table than any statement has. Beyond it they are new ones, as outside a statement.
PLACES = 32

_kept = {}
_making = Lock()
_taken = ContextVar("telegram_statement_aliases", default=None)


@contextmanager
def one_statement():
    """Around the writing of one statement, which awaits nothing. One within another belongs to it."""
    if _taken.get() is not None:
        yield
        return
    token = _taken.set(Counter())
    try:
        yield
    finally:
        _taken.reset(token)


def aliased(row, *, name=None):
    """``sqlalchemy.orm.aliased`` of a mapped class."""
    taken = _taken.get()
    if taken is None:
        return orm.aliased(row, name=name)
    place = taken[row, name]
    taken[row, name] += 1
    if place >= PLACES:
        return orm.aliased(row, name=name)
    return _kept.get((row, name, place)) or _make(row, name, place)


def _make(row, name, place):
    with _making:
        if (row, name, place) not in _kept:
            alias = orm.aliased(row, name=name)
            # SQLAlchemy copies the columns when they are first asked for: here, and not while others use them.
            select(alias, *(getattr(alias, column.key) for column in inspect(row).column_attrs)).compile()
            _kept[row, name, place] = alias
        return _kept[row, name, place]
