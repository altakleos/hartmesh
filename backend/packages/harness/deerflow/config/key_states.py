"""In-process copy of the key states, read by the merge that builds each run's line.

A state marks a key, or a key-and-model pair, as unable to answer for now:

- ``at_limit`` and ``refused`` mark a whole key: a company key by id, a
  setting's key by the setting's name;
- ``not_answering`` and ``gone`` mark a pair, the model being the identifier
  sent in the call.

The Gateway persists every state and passes the full set to ``hold_states``,
in the way it passes company keys to ``company_keys.hold``; the database is
authoritative and this module performs no writes to it.
``company_keys.apply_company_keys`` uses what is held to drop marked entries
from the lines and to move a row's name onto a free key.

Each kind's ``try_again`` pair in the lists times it: the first wait is
``first``, ``next_wait`` doubles it up to ``longest``, and the reached wait is kept.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from deerflow.config.company_keys import KeyRef

StateKind = Literal["at_limit", "refused", "not_answering", "gone"]
KINDS: tuple[StateKind, ...] = ("at_limit", "refused", "not_answering", "gone")
# The states of a key itself; the others are of one model with one key.
KEY_KINDS: frozenset[str] = frozenset({"at_limit", "refused"})
# The class a failed message carries for each state.
CLASSES: Mapping[str, str] = {"at_limit": "limit_reached", "refused": "key_refused", "not_answering": "did_not_answer", "gone": "no_longer_offered"}


def _now() -> datetime:
    return datetime.now(UTC)


# The wall clock states are timed by, in UTC. Tests replace it.
clock: Callable[[], datetime] = _now


@dataclass(frozen=True)
class KeyState:
    """One subject in a state: a key (``model`` None), or one model through a key."""

    key: KeyRef
    model: str | None
    kind: StateKind
    provider: str | None
    began_at: datetime
    # The wait reached, in minutes: the next check is due that long after the last.
    wait: int
    due_at: datetime
    checked_at: datetime | None = None

    @property
    def subject(self) -> tuple[KeyRef, str | None]:
        return (self.key, self.model)

    @property
    def cls(self) -> str:
        """The class a call this state keeps from being made fails with."""
        return CLASSES[self.kind]


@dataclass(frozen=True)
class States:
    """What ``hold_states`` was given, swapped whole and never changed."""

    by_subject: Mapping[tuple[Any, str | None], KeyState] = field(default_factory=dict)
    version: int = -1


NO_STATES = States()

_lock = threading.Lock()
_held = NO_STATES


def hold_states(states: Iterable[KeyState], *, version: int) -> bool:
    """Replace the held states, unless what is held already came from a later state of the store.

    *version* is the largest id of the store's record of states when it was
    read: readers that finish out of order cannot put an earlier state back.
    """
    global _held
    snapshot = States({state.subject: state for state in states}, version)
    with _lock:
        if version < _held.version:
            return False
        _held = snapshot
    return True


def held_states() -> States:
    return _held


def forget_states() -> None:
    """Hold no state, whatever was held: a Gateway start reads the store afresh."""
    global _held
    with _lock:
        _held = NO_STATES


def blocking(states: States, key: KeyRef | None, model: str | None) -> KeyState | None:
    """The state that keeps *model* through *key* from being asked: the key's own, else that model's with that key."""
    if key is None:
        return None
    own = states.by_subject.get((key, None))
    if own is not None or model is None:
        return own
    return states.by_subject.get((key, model))


def try_again_in_force(config: Any) -> dict[str, tuple[int, int]]:
    """``(first, longest)`` in minutes for each kind: the lists' ``try_again``, else the pack's."""
    from deerflow.config.model_lists import _WAITS

    policy = getattr(config, "model_policy", None)
    given = policy.get("try_again") if isinstance(policy, Mapping) else None
    times: dict[str, tuple[int, int]] = {}
    for kind, (first, longest) in _WAITS.items():
        pair = given.get(kind) if isinstance(given, Mapping) else None
        if isinstance(pair, Mapping):
            first = _minutes(pair.get("first"), first)
            longest = _minutes(pair.get("longest"), longest)
        times[kind] = (first, max(first, longest))
    return times


def first_wait(kind: str, try_again: Mapping[str, tuple[int, int]]) -> int:
    return try_again[kind][0]


def next_wait(kind: str, wait: int, try_again: Mapping[str, tuple[int, int]]) -> int:
    """The wait after one more failed check: twice *wait*, never past the longest in force, never below the first."""
    first, longest = try_again[kind]
    return max(first, min(wait * 2, longest))


def capped(kind: str, wait: int, try_again: Mapping[str, tuple[int, int]]) -> int:
    """The wait reached, cut down to ``longest`` if the lists now give a smaller one."""
    return min(wait, try_again[kind][1])


def _minutes(value: object, default: int) -> int:
    return value if type(value) is int and value >= 1 else default
