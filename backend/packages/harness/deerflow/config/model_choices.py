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

A list can say that a row starts switched off. That is no choice and is never
stored as one: ``starting_off`` derives it each time, and any switch wins over
it. The Gateway writes "on" down where the mark reaches a model that is in use.
"""

from __future__ import annotations

import threading
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal, NamedTuple, get_args

# The model a row is: the pair the merge joins keys' models to rows by, the
# provider id first, then the canonical model id at that provider. None for a
# row that names no model provider (an address's model): its name alone says it.
Identity = tuple[str | None, str]

# What a model is good for, in the order people find the headings; a model without one follows them.
Heading = Literal["most_work", "harder_work"]
HEADINGS: tuple[Heading, ...] = get_args(Heading)


def rank(heading: str | None) -> int:
    """Where a heading stands among the others; the models without one come last."""
    return HEADINGS.index(heading) if heading in HEADINGS else len(HEADINGS)


class Row(NamedTuple):
    """What a choice is matched against: a row's name, its model, and whether it is one of the lists' own rows."""

    name: str
    identity: Identity | None
    listed: bool


@dataclass(frozen=True)
class RowSwitch:
    """One row's most recent on or off act; absent for a row nobody has touched.

    Kept under the row name it was made under, with the model that row was
    and whether it was one of the lists' own rows. A row bearing that name
    gets it, whatever its model; with no such row, it goes to its model
    across the merge's renames (``switches_of``): a setting's row of
    the lists takes over a model only keys brought, and gives it back when
    the setting leaves.
    """

    name: str
    off: bool
    by_id: str
    # The actor's label, as the company keys record it; "" when no person acted.
    by: str
    at: datetime
    identity: Identity | None = None
    listed: bool = True


@dataclass(frozen=True)
class DefaultChoice:
    """The default an administrator chose, or (``kept``) the one written down when the installation was upgraded.

    Matched to a row as a switch is (``chosen_row``).
    """

    name: str
    kept: bool
    by_id: str
    by: str
    at: datetime
    identity: Identity | None = None
    listed: bool = True


@dataclass(frozen=True)
class Choices:
    """What ``hold_choices`` was given, swapped whole and never changed."""

    switches: Mapping[str, RowSwitch] = field(default_factory=dict)
    default: DefaultChoice | None = None
    # The highest event sequence present when the store was read.
    version: int = -1

    def off(self) -> frozenset[str]:
        """The names the switches that are off were made under; ``switches_of`` says which rows they apply to now."""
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
    # The saved selection for this key, which can be an alias of the row.
    model_id: str | None = None


@dataclass(frozen=True)
class RowInfo:
    """One row, from the lists or brought by a company key, on or off, as the merge found it."""

    name: str
    display_name: str | None
    model_provider: str | None
    # The model id this row means: the lists' own, or the canonical id when keys alone bring the row.
    model_id: str
    sources: tuple[Source, ...]
    # The switch that took the row out of ``models``; None where nobody switched it off.
    off: RowSwitch | None = None
    identity: Identity | None = None
    # One of the lists' own rows, not a row only company keys bring.
    listed: bool = True
    # The list says that the row starts switched off, whether or not that still counts here.
    marked: bool = False
    # Out of ``models`` for that reason alone: no person did it, on no day.
    starts_off: bool = False
    # Still in ``models``, but it leaves for that reason once the pages about it are open.
    will_start_off: bool = False
    good_for: Heading | None = None

    @property
    def on(self) -> bool:
        """Whether the row is offered; the one question to ask, as there are two reasons not to be."""
        return self.off is None and not self.starts_off

    def row(self) -> Row:
        return Row(self.name, self.identity, self.listed)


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


def _follows(choice: RowSwitch | DefaultChoice | Row, row: Row) -> bool:
    """Whether a choice whose row name is gone reaches *row*, which is the same model.

    Only across the renames the merge makes: a row only keys brought takes a
    setting's name in the lists once that is offered, and back. A
    choice made on one of the lists' rows never reaches another of them.
    """
    return choice.identity is not None and row.identity == choice.identity and not (choice.listed and row.listed)


def carried(row: Row, rows: Sequence[Row]) -> bool:
    """Whether a choice made on *row* still applies to one of *rows*: under its name, or through a rename the merge makes."""
    if any(other.name == row.name for other in rows):
        return True
    return any(_follows(row, other) for other in rows)


def switches_of(rows: Sequence[Row], choices: Choices) -> dict[str, RowSwitch]:
    """The switch that applies to each row, by row name; a row nobody switched has none.

    A row bearing a switch's name gets that switch, whatever model the row
    is. A switch whose name no row bears goes to its model (``_follows``),
    the latest such switch first.
    """
    names = {row.name for row in rows}
    found = {switch.name: switch for switch in choices.switches.values() if switch.name in names}
    gone = sorted((switch for switch in choices.switches.values() if switch.name not in names), key=lambda switch: switch.at, reverse=True)
    for row in rows:
        if row.name not in found:
            switch = next((switch for switch in gone if _follows(switch, row)), None)
            if switch is not None:
                found[row.name] = switch
    return found


def starting_off(rows: Sequence[Row], marked: Collection[str], choices: Choices, lists_default: str | None, keyed: Collection[Identity]) -> frozenset[str]:
    """Names of the rows for which ``starts_off`` is in effect.

    Exempt from *marked*: rows with a switch, both defaults (from the lists and
    chosen here), and models with a company key (*keyed*). If that leaves
    nothing, the first of them in *rows* is spared.
    """
    switches = switches_of(rows, choices)
    default = {lists_default, chosen_row(choices.default, rows)}
    found = [row.name for row in rows if row.name in marked and row.name not in switches and row.name not in default and row.identity not in keyed]
    off = {*found, *(name for name, switch in switches.items() if switch.off)}
    if found and all(row.name in off for row in rows):
        found = found[1:]
    return frozenset(found)


def inherited(rows: Sequence[Row], choices: Choices, name: str) -> tuple[dict[str, RowSwitch], list[str]]:
    """What a switch of row *name* replaces: the switches it follows from a name gone, and what the other rows they reach keep.

    Returns each other row's inherited switch, to be kept under that row's own
    name, and the names of the switches that are replaced.
    """
    target = next((row for row in rows if row.name == name), None)
    names = {row.name for row in rows}
    if target is None or name in choices.switches:
        return {}, []
    stale = [switch for switch in choices.switches.values() if switch.name not in names and _follows(switch, target)]
    if not stale:
        return {}, []
    applying = switches_of(rows, choices)
    kept = {row.name: replace(applying[row.name], name=row.name, listed=row.listed) for row in rows if row.name != name and row.name in applying and applying[row.name] in stale}
    return kept, [switch.name for switch in stale]


def chosen_row(choice: DefaultChoice | None, rows: Sequence[Row], offered: Iterable[str] | None = None) -> str | None:
    """The row a default choice is now: the row bearing its name, else the first row its model follows to.

    Among rows it follows to, one in *offered* comes first. None when no row is reached.
    """
    if choice is None:
        return None
    if any(row.name == choice.name for row in rows):
        return choice.name
    reached = [row.name for row in rows if _follows(choice, row)]
    live = set(offered) if offered is not None else set(reached)
    return next((name for name in reached if name in live), reached[0] if reached else None)


def following(choice: DefaultChoice | None, rows: Sequence[Row], offered: Iterable[str] | None = None) -> DefaultChoice | None:
    """*choice* under the name of the row it is now among *rows*; None when it reaches none of them."""
    name = chosen_row(choice, rows, offered)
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
