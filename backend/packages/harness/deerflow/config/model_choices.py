"""What administrators chose about the rows people pick from, held in memory: rows switched off, and the default.

The Gateway stores every choice and hands the whole set to ``hold_choices``,
as it hands company keys to ``company_keys.hold``; the database is the source
of truth and nothing here writes to it. A process that holds nothing (the
embedded client, the harness used on its own) has ``NO_CHOICES``: every row
of the lists is offered and the lists decide the default.

``company_keys.apply_company_keys`` applies what is held on every merge: a row
switched off leaves ``models`` with every entry of its keys, and the default
row's own entry goes first, where every reader of ``models[0]`` finds it.
The default is never stored as the merge's result; ``effective_default``
derives it each time from what is offered, so a row switched off or gone can
never be the default.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal


@dataclass(frozen=True)
class RowSwitch:
    """One row's most recent on or off act, keyed by row name; absent for a row nobody has touched."""

    name: str
    off: bool
    by_id: str
    # The actor's label, as the company keys record it; "" when no person acted.
    by: str
    at: datetime


@dataclass(frozen=True)
class DefaultChoice:
    """The default an administrator chose, or (``kept``) the one written down when the installation was upgraded."""

    name: str
    kept: bool
    by_id: str
    by: str
    at: datetime


@dataclass(frozen=True)
class Choices:
    """What ``hold_choices`` was given, swapped whole and never changed."""

    switches: Mapping[str, RowSwitch] = field(default_factory=dict)
    default: DefaultChoice | None = None
    # The highest event sequence present when the store was read.
    version: int = -1

    def off(self) -> frozenset[str]:
        """The names of the rows switched off."""
        return frozenset(name for name, switch in self.switches.items() if switch.off)


NO_CHOICES = Choices()

# Where the default in force comes from, in the order they are tried (see ``effective_default``).
DefaultSource = Literal["administrator", "lists", "upgrade", "first"]


@dataclass(frozen=True)
class Source:
    """One key a row is asked through, in the order it is asked: the provider's key, or a company key by its id."""

    kind: Literal["provider", "company"]
    key: str | None = None
    model_provider: str | None = None


@dataclass(frozen=True)
class RowInfo:
    """One row, from the lists or brought by a company key, on or off, as the merge found it."""

    name: str
    display_name: str | None
    model_provider: str | None
    # The model id this row means: the lists' own, or the canonical id when keys alone bring the row.
    model_id: str
    sources: tuple[Source, ...]
    # The switch that took the row out of ``models``; None while it is offered.
    off: RowSwitch | None = None


@dataclass(frozen=True)
class DefaultFacts:
    """The default in force and its source, with the chooser and the time where a choice made it."""

    name: str
    source: DefaultSource
    by: str | None = None
    at: datetime | None = None


_lock = threading.Lock()
_held = NO_CHOICES


def hold_choices(choices: Choices, *, version: int) -> bool:
    """Replace the held choices, unless what is held already came from a later state of the store.

    Readers that finish out of order cannot put an earlier state back.
    """
    global _held
    snapshot = Choices(dict(choices.switches), choices.default, version)
    with _lock:
        if version < _held.version:
            return False
        _held = snapshot
    return True


def held_choices() -> Choices:
    return _held


def forget_choices() -> None:
    """Hold no choice, whatever was held: a Gateway start reads the store afresh."""
    global _held
    with _lock:
        _held = NO_CHOICES


def effective_default(order: Iterable[str], offered: Iterable[str], choice: DefaultChoice | None, lists_default: str | None) -> tuple[str, DefaultSource] | None:
    """The default in force, and where it comes from; None when nothing is offered.

    Tried in turn, each only while it is offered: an administrator's choice;
    *lists_default*; a kept choice; the first name of *order*.
    """
    offered = set(offered)
    if choice is not None and not choice.kept and choice.name in offered:
        return choice.name, "administrator"
    if lists_default and lists_default in offered:
        return lists_default, "lists"
    if choice is not None and choice.kept and choice.name in offered:
        return choice.name, "upgrade"
    first = next((name for name in order if name in offered), None)
    return (first, "first") if first is not None else None


def facts_of(found: tuple[str, DefaultSource] | None, choice: DefaultChoice | None) -> DefaultFacts | None:
    """``effective_default``'s answer with the chooser and the time, where a choice made it."""
    if found is None:
        return None
    name, source = found
    if source in ("administrator", "upgrade") and choice is not None:
        return DefaultFacts(name, source, choice.by, choice.at)
    return DefaultFacts(name, source)
