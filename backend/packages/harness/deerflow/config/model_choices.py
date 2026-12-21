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
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal

# The model a row is, as the merge joins a key's model to a row of the lists:
# its model provider and the canonical identifier there. None for a row that
# names no model provider (an address's model), which is known by its name alone.
Identity = tuple[str | None, str]


@dataclass(frozen=True)
class RowSwitch:
    """One model's most recent on or off act; absent for a model nobody has touched.

    Kept under the row name it was made under, for display and the record.
    It applies to the row of that name while that row is still its model,
    and otherwise to the rows that are (``switches_of``): a row's name changes
    when a setting's row of the lists takes over a model only keys brought,
    and back when the setting leaves.
    """

    name: str
    off: bool
    by_id: str
    # The actor's label, as the company keys record it; "" when no person acted.
    by: str
    at: datetime
    identity: Identity | None = None


@dataclass(frozen=True)
class DefaultChoice:
    """The default an administrator chose, or (``kept``) the one written down when the installation was upgraded.

    Like a switch, it follows its model to whichever row is that model (``chosen_row``).
    """

    name: str
    kept: bool
    by_id: str
    by: str
    at: datetime
    identity: Identity | None = None


@dataclass(frozen=True)
class Choices:
    """What ``hold_choices`` was given, swapped whole and never changed."""

    switches: Mapping[str, RowSwitch] = field(default_factory=dict)
    default: DefaultChoice | None = None
    # The highest event sequence present when the store was read.
    version: int = -1

    def off(self) -> frozenset[str]:
        """The names the switches that are off were made under; ``switches_of`` says which rows they reach now."""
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
    identity: Identity | None = None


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


def _reaches(name: str, identity: Identity | None, rows: Mapping[str, Identity | None]) -> bool:
    """Whether a choice made under *name* for the model *identity* stays with the row of that name."""
    return name in rows and (identity is None or rows[name] == identity)


def switches_of(rows: Sequence[tuple[str, Identity | None]], choices: Choices) -> dict[str, RowSwitch]:
    """The switch that applies to each row, by row name; a row nobody switched has none.

    *rows* are each row's name and model, in the list's order. A switch
    applies to the row of its own name while that row is its model; otherwise
    to every row that is its model, the latest switch first.
    """
    by_name = dict(rows)
    found: dict[str, RowSwitch] = {}
    following: dict[Identity, RowSwitch] = {}
    for switch in choices.switches.values():
        if _reaches(switch.name, switch.identity, by_name):
            found[switch.name] = switch
        elif switch.identity is not None:
            latest = following.get(switch.identity)
            if latest is None or switch.at > latest.at:
                following[switch.identity] = switch
    for name, identity in rows:
        if name not in found and identity is not None and identity in following:
            found[name] = following[identity]
    return found


def chosen_row(choice: DefaultChoice | None, rows: Sequence[tuple[str, Identity | None]]) -> str | None:
    """The row a default choice is now, among *rows* (name and model, in order); None when no row is its model."""
    if choice is None:
        return None
    if _reaches(choice.name, choice.identity, dict(rows)):
        return choice.name
    if choice.identity is None:
        return None
    return next((name for name, identity in rows if identity == choice.identity), None)


def following(choice: DefaultChoice | None, rows: Sequence[tuple[str, Identity | None]]) -> DefaultChoice | None:
    """*choice* under the name of the row it is now among *rows*; None when it is none of them."""
    name = chosen_row(choice, rows)
    return None if name is None or choice is None else replace(choice, name=name)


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
