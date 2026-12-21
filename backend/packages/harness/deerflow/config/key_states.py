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

Entries are opened, altered and closed solely on the evidence of a probe: a
fixed short prompt sent through one key to one model. Code here requests a
probe through ``request_check``; whatever sends it is installed by the Gateway
(``set_check_receiver``). Outside the Gateway (the embedded client, or the
harness used on its own) nothing is installed, so no probe goes out and no
entry is ever opened. A request shares a probe already out for the same key
when it would learn the same thing: due probes of a key-wide entry share one
whatever model they go through, and an operator's or a failed call's request
for one model shares only a probe of that model. ``before_run`` requests the
probes that have come due when a run starts, and returns the one that run has
to await, if any; a due request whose entry has moved on since (another probe
landed) is not sent.

A call refused with no sign asks for an ``unsigned`` probe, at most one per
key every ``UNSIGNED_CHECK_EVERY``. A key it finds refused the same way is
noted (``hold_notes``, ``noted``): a note is no state and drops nothing from
a line. ``answered`` tells the Gateway when a call through a noted key gets a
reply, so the note ends.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import Future
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from deerflow.config.company_keys import KeyRef

StateKind = Literal["at_limit", "refused", "not_answering", "gone"]
KINDS: tuple[StateKind, ...] = ("at_limit", "refused", "not_answering", "gone")
# The states of a key itself; the others are of one model with one key.
KEY_KINDS: frozenset[str] = frozenset({"at_limit", "refused"})
# The class a failed message carries for each state.
CLASSES: Mapping[str, str] = {"at_limit": "limit_reached", "refused": "key_refused", "not_answering": "did_not_answer", "gone": "no_longer_offered"}
# The reverse mapping: which entry a failure class would open once a probe confirms it.
STATE_OF_CLASS: Mapping[str, StateKind] = {cls: kind for kind, cls in CLASSES.items()}

logger = logging.getLogger(__name__)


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
    record_id: str | None = field(default=None, repr=False, compare=False)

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
    """Hold no state and no note, whatever was held: a Gateway start reads the store afresh."""
    global _held
    with _lock:
        _held = NO_STATES
    hold_notes(())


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


# ── probes ────────────────────────────────────────────────────────────────────

CheckPurpose = Literal["confirm", "due", "asked", "unsigned"]
# How long a key waits between probes asked for by calls refused with no sign.
UNSIGNED_CHECK_EVERY = timedelta(minutes=10)
# The longest a run holds for the probe ``before_run`` gives it, in seconds: above the Gateway's own
# limit on a probe, so it bounds only a sender that never finishes one.
BEFORE_RUN_WAIT_SECONDS = 90.0


@dataclass(frozen=True)
class CheckTarget:
    """A probe of *model* through *key*, built from entry *entry* (of row *row*) in *config*.

    *purpose* decides what the result may record: ``confirm`` comes after a
    person's call failed as *kind*, and opens that entry only on an identical
    failure; ``due`` re-probes an entry whose pause is over; ``asked`` comes
    from an administrator or operator and can never open an entry;
    ``unsigned`` follows a refusal no sign explains, and can only write a
    note (never an entry). A ``due`` probe carries *seen*, the entry's due
    time as read when it was requested: what it finds is recorded only while
    the entry still has that due time, so two probes of one pause never
    count twice.
    """

    key: KeyRef
    model: str
    entry: str
    row: str
    purpose: CheckPurpose
    kind: StateKind | None = None
    # The configuration *entry* is named in: a confirm check's, the one the failed call was built from.
    config: Any = field(default=None, repr=False, compare=False)
    seen: datetime | None = field(default=None, compare=False)
    observed: KeyState | None = field(default=None, repr=False, compare=False)
    note_id: str | None = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        object.__setattr__(self, "note_id", _noted.get(self.key))


@dataclass(frozen=True)
class CheckOutcome:
    """What a check found: it works, or it fails with *kind* (None: with no state's kind), at *at*.

    *status* and *code* are the model provider's, for a log line or an
    operator; never its words. *refused* marks a refusal of the key that no
    sign of the provider's explains (never a rejected request: 400, 413, 422).
    """

    works: bool
    kind: StateKind | None
    at: datetime
    status: int | None = None
    code: str | None = None
    refused: bool = False


_checks_lock = threading.Lock()
_receiver: Callable[[CheckTarget], Future[CheckOutcome]] | None = None
# The probes outstanding for each key, with what they were sent for.
_in_flight: dict[Any, list[tuple[CheckTarget, Future[CheckOutcome]]]] = {}
# When each key last sent a probe after an unsigned refusal.
_unsigned_sent: dict[Any, datetime] = {}
# The keys noted as refusing for no known reason, and what ends a note when a call through one answers.
_noted: dict[Any, str | None] = {}
_note_receiver: Callable[[Any], Future[Any]] | None = None
_note_ends: dict[Any, Future[Any]] = {}


def set_check_receiver(receiver: Callable[[CheckTarget], Future[CheckOutcome]], *, answered: Callable[[Any], Future[Any]] | None = None) -> None:
    """Register what sends a check: called with a target from any thread, it returns at once with a future of the outcome.

    *answered*, called with a noted key when a call through it answered,
    ends that key's note the same way.
    """
    global _receiver, _note_receiver
    with _checks_lock:
        _receiver = receiver
        _note_receiver = answered


def reset_check_receiver() -> None:
    """Register none: from here on nothing is checked, and no state begins."""
    global _receiver, _note_receiver
    with _checks_lock:
        _receiver = None
        _note_receiver = None
        _in_flight.clear()
        _unsigned_sent.clear()
        _note_ends.clear()


def checking() -> bool:
    """Whether a receiver is registered."""
    return _receiver is not None


def checks_in_flight() -> list[Future[Any]]:
    """Every probe outstanding, and every note being ended."""
    with _checks_lock:
        return [future for running in _in_flight.values() for _, future in running] + list(_note_ends.values())


def _joins(target: CheckTarget, running: CheckTarget) -> bool:
    """Whether *target* may take the outcome of the probe already sent for *running*, on the same key.

    Rechecks of a key-wide entry share one probe whatever model it is sent
    to. Otherwise only a probe of the same model, sent for the same purpose,
    is shared; an administrator's check and a confirmation may also take a
    recheck's, whose recording covers theirs.
    """
    if target.note_id != running.note_id:
        return False
    if target.observed is not None and (running.observed is None or target.observed != running.observed or target.observed.record_id != running.observed.record_id):
        return False
    if target.config is not running.config:
        from deerflow.config.company_keys import key_value

        def binding(item):
            if item.config is None or (entry := item.config.get_model_config(item.entry)) is None:
                return None
            destination = item.config.company_destination(item.key.ref) if item.key.kind == "company" else item.config.address_of(item.entry)
            return destination, key_value(entry)

        if binding(target) != binding(running):
            return False
    if target.purpose == running.purpose == "due" and target.kind in KEY_KINDS and running.kind in KEY_KINDS:
        return True
    if target.model != running.model:
        return False
    return target.purpose == running.purpose or (running.purpose == "due" and target.purpose in ("asked", "confirm"))


def _still_due(target: CheckTarget) -> bool:
    """Whether the entry a ``due`` probe was requested for is held, unchanged since, and due."""
    subject = (target.key, None if target.kind in KEY_KINDS else target.model)
    state = held_states().by_subject.get(subject)
    return state is not None and (target.seen is None or state.due_at == target.seen) and state.due_at <= clock()


def request_check(target: CheckTarget) -> Future[CheckOutcome] | None:
    """Start the check *target* names, or join one in flight it may share (``_joins``); None with no receiver.

    None too for a ``due`` probe whose entry another probe has meanwhile
    changed or ended, and for an ``unsigned`` probe of a key that sent one in
    the last ``UNSIGNED_CHECK_EVERY``. Safe from any thread and never blocks
    on the check: the caller decides whether to wait for the future.
    """
    with _checks_lock:
        receiver = _receiver
        if receiver is None:
            return None
        for running_target, running in _in_flight.get(target.key, ()):
            if not running.done() and _joins(target, running_target):
                return running
        if target.purpose == "due" and not _still_due(target):
            return None
        unsigned_at = None
        if target.purpose == "unsigned":
            unsigned_at = clock()
            last = _unsigned_sent.get(target.key)
            if last is not None and unsigned_at - last < UNSIGNED_CHECK_EVERY:
                return None
            # Marked while the check is out, so the key has one at a time; taken back if it sends nothing.
            _unsigned_sent[target.key] = unsigned_at
        try:
            future = receiver(target)
        except Exception as error:  # noqa: BLE001 - a check that cannot be sent leaves the key as it is
            logger.warning("A model key check could not be started (%s).", type(error).__name__)
            if unsigned_at is not None:
                _unmark_unsigned(target.key, unsigned_at)
            return None
        _in_flight.setdefault(target.key, []).append((target, future))
    future.add_done_callback(lambda done, key=target.key: _landed(key, done))
    if unsigned_at is not None:
        future.add_done_callback(lambda done, key=target.key, at=unsigned_at: _unsigned_landed(key, at, done))
    return future


# The code of a check's outcome when the check could not be built, so nothing reached the model provider.
NOT_BUILT = "not_built_"


def sent_nothing(outcome: CheckOutcome) -> bool:
    """Whether a check could not be built, so nothing reached the model provider: it finds nothing about the key."""
    return not outcome.works and (outcome.code or "").startswith(NOT_BUILT)


def _unmark_unsigned(key: Any, at: datetime) -> None:
    """Take back a key's mark of an unsigned check sent at *at*, unless a later one replaced it; called under ``_checks_lock``."""
    if _unsigned_sent.get(key) == at:
        del _unsigned_sent[key]


def _unsigned_landed(key: Any, at: datetime, future: Future[CheckOutcome]) -> None:
    """An unsigned check that failed before it reached the model provider does not count against the key's ten minutes."""
    reached = not future.cancelled() and future.exception() is None and not sent_nothing(future.result())
    if not reached:
        with _checks_lock:
            _unmark_unsigned(key, at)


def _landed(key: Any, future: Future[CheckOutcome]) -> None:
    with _checks_lock:
        running = [(target, other) for target, other in _in_flight.get(key, ()) if other is not future]
        if running:
            _in_flight[key] = running
        else:
            _in_flight.pop(key, None)


# ── notes: a key refusing for no known reason ─────────────────────────────────


def hold_notes(keys: Iterable[Any]) -> None:
    """Replace the keys held as noted; a note is no state, so nothing built from the configuration reads it."""
    global _noted
    with _checks_lock:
        _noted = dict(keys) if isinstance(keys, Mapping) else dict.fromkeys(keys)


def noted() -> frozenset[Any]:
    return frozenset(_noted)


def answered(key: Any) -> None:
    """A call through *key* answered: end its note, if it has one, without waiting; one ending at a time."""
    if key not in _noted:
        return
    with _checks_lock:
        receiver = _note_receiver
        if receiver is None or key in _note_ends:
            return
        try:
            future = receiver(key)
        except Exception as error:  # noqa: BLE001 - the note stays until the next answer
            logger.warning("A model key note could not be ended (%s).", type(error).__name__)
            return
        _note_ends[key] = future
    future.add_done_callback(lambda _done, key=key: _note_ended(key))


def _note_ended(key: Any) -> None:
    with _checks_lock:
        _note_ends.pop(key, None)


def target_of(config: Any, state: KeyState, purpose: CheckPurpose = "due", states: States | None = None) -> CheckTarget | None:
    """The check of *state* in *config* (read with no state): for a key's, the first row it reaches; for a model's, that model through it.

    A key's check passes over a row whose model *states* (else those held)
    hold in a state of its own through that key: a model no longer offered
    would answer about itself, never about the key. When every row's model is
    so held, the first row it reaches is checked. None when the key reaches
    no row the list offers: then nothing is checked.
    """
    held = held_states() if states is None else states
    first: tuple[str, str] | None = None
    for row in config.rows():
        entry = config.entry_for(row.name, state.key)
        if entry is None or (state.model is not None and config.model_id_of(entry) != state.model):
            continue
        first = first or (row.name, entry)
        if state.model is None and (state.key, config.model_id_of(entry)) in held.by_subject:
            continue
        chosen = (row.name, entry)
        break
    else:
        chosen = first
    if chosen is None:
        return None
    row_name, entry = chosen
    seen = state.due_at if purpose == "due" else None
    return CheckTarget(key=state.key, model=config.model_id_of(entry), entry=entry, row=row_name, purpose=purpose, kind=state.kind, config=config, seen=seen, observed=state)


def target_of_key(config: Any, key: Any) -> CheckTarget | None:
    """An administrator's check of a noted *key* (no state of it held): the first row it reaches in *config*."""
    for row in config.rows():
        entry = config.entry_for(row.name, key)
        if entry is not None:
            return CheckTarget(key=key, model=config.model_id_of(entry), entry=entry, row=row.name, purpose="asked", config=config)
    return None


def targets_asked(config: Any, state: KeyState, states: States) -> list[CheckTarget]:
    """What an administrator's "Check again" on *state* probes, in *config* (read with no state), *state* first.

    A key-wide entry: its key, through the earliest row it serves. A per-model
    entry: that model through every key its row has, each once. Another key
    carries the kind of what *states* hold for that model through it, so only
    a success there can close something; with nothing held, its answer is
    reported and nothing is recorded. Empty when *state*'s key serves no row.
    """
    first = target_of(config, state, "asked", states)
    if first is None or state.model is None:
        return [] if first is None else [first]
    found = [first]
    for model in config.models:
        key = config.key_ref_of(model.name)
        if config.row_of(model.name) != first.row or key is None or any(target.key == key for target in found):
            continue
        model_id = config.model_id_of(model.name)
        held = states.by_subject.get((key, model_id))
        found.append(CheckTarget(key=key, model=model_id, entry=model.name, row=first.row, purpose="asked", kind=None if held is None else held.kind, config=config, observed=held))
    return found


def before_run(app_config: Any, row: str | None) -> Future[CheckOutcome] | None:
    """Request each overdue probe (one per key) as a run starts; return the future that run must await, if any.

    A run awaits a probe only if its requested row (*row*, or else the
    default) and all of that row's stand-ins, taken from the line with nothing
    set aside, are blocked, and at least one of those is overdue. That probe
    targets the requested row when it is overdue, otherwise the earliest
    overdue stand-in. The remaining overdue probes go out unawaited. Without
    an installed sender, or with nothing overdue, nothing is requested.
    """
    states = held_states()
    if _receiver is None or not states.by_subject or app_config is None:
        return None
    now = clock()
    if not any(state.due_at <= now for state in states.by_subject.values()):
        return None
    base = app_config.without_states()
    waited: CheckTarget | None = None
    rows = base.rows()
    asked = row if row and base.get_row_config(row) is not None else (rows[0].name if rows else None)
    if asked is not None:
        places = [asked, *app_config.full_line_of(asked)]
        found = [blocking(states, base.key_ref_of(place), base.model_id_of(place)) for place in places]
        if all(state is not None for state in found):
            for place, state in zip(places, found, strict=True):
                if state.due_at <= now:
                    if state.model is None and (state.key, base.model_id_of(place)) in states.by_subject:
                        # The key's own state, through a model held through that key: checked where it can tell.
                        waited = target_of(base, state, states=states)
                    else:
                        waited = CheckTarget(key=state.key, model=base.model_id_of(place), entry=place, row=base.row_of(place) or place, purpose="due", kind=state.kind, config=base, seen=state.due_at, observed=state)
                    break
    future = request_check(waited) if waited is not None else None
    for state in states.by_subject.values():
        if state.due_at <= now and (waited is None or state.key != waited.key):
            target = target_of(base, state)
            if target is not None:
                request_check(target)
    return future
