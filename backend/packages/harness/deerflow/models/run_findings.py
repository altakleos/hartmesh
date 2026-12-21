"""What one run found out about keys, models and addresses, kept until the run ends.

A key found used up or turned away is not called again by any entry of that
run, and a model found gone is not asked through that key again either. An
address where a call went silent, or where ``CROWDED_ADDRESS`` rows gave no
answer, gets less time and fewer attempts. The model handler records and reads
these (``ModelSwitchMiddleware``); a subagent carries its parent's run id, so
it reads what its parent found.

The findings are found by run id in a bounded registry, released when the run
ends, by the worker or by the embedded client's stream. A run with no id, or
one already released, keeps them in its context; with no dict context, they
last one model call.
"""

from __future__ import annotations

import logging
import threading
from collections import Counter, OrderedDict
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from deerflow.models.answer_caption import Caption

# How many runs' findings are kept at once. A run that never reaches its end
# cannot keep memory for ever: when a new run starts past this, the run that
# started longest ago and is not in a model call is dropped.
MAX_TRACKED_RUNS = 64
# How many ended runs are remembered as ended, so a late call does not track them again.
MAX_RELEASED_RUNS = 1024
# How many times one run keeps that another model answered for the one asked.
MAX_STAND_INS = 256
MAX_ANSWERS = 256
CONTEXT_KEY = "__deerflow_run_findings"

logger = logging.getLogger(__name__)


@dataclass
class RunFindings:
    """One run's findings. ``keys`` and ``models`` map to the public class found."""

    keys: dict[Any, str] = field(default_factory=dict)
    models: dict[tuple[Any, str], str] = field(default_factory=dict)
    # For each address, how many models were given up there because they did not answer.
    no_answer: Counter[str] = field(default_factory=Counter)
    silent: set[str] = field(default_factory=set)
    # For each row asked (a subagent may ask another than its parent): its last failure, through any of its keys.
    left_rows: dict[str, str] = field(default_factory=dict)
    # And its last failure other than a rejection through a key at its own provider (``_switch_is_asked``):
    # the class a later call's message tells, as a call's own line would.
    asked_left: dict[str, str] = field(default_factory=dict)
    # Each time another model answered for the one asked, in order, at most ``MAX_STAND_INS``.
    stand_ins: list[dict[str, Any]] = field(default_factory=list)
    _given_up: set[tuple[str, str]] = field(default_factory=set, repr=False)
    _stand_ins_full: bool = field(default=False, repr=False)
    _answers_full: bool = field(default=False, repr=False)
    answers: list[dict[str, Any]] = field(default_factory=list, repr=False)
    previous_model: tuple[str, str] | None = None
    caption: Caption = field(default_factory=Caption)
    _asked: str | None = None
    _labels: dict[str, str | None] = field(default_factory=dict, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def found_key(self, key: Any, cls: str) -> None:
        with self._lock:
            self.keys.setdefault(key, cls)

    def found_model(self, key: Any, model: str, cls: str) -> None:
        with self._lock:
            self.models.setdefault((key, model), cls)

    def found_silent(self, address: str) -> None:
        with self._lock:
            self.silent.add(address)

    def gave_up(self, address: str, row: str) -> None:
        """The model of *row* did not answer at *address* and was given up; each row counts once there, whatever key it used."""
        with self._lock:
            if (address, row) not in self._given_up:
                self._given_up.add((address, row))
                self.no_answer[address] += 1

    def left(self, row: str | None, cls: str) -> None:
        """The row asked failed with *cls*: the reason another model answers for it."""
        if row is None:
            return
        with self._lock:
            self.left_rows[row] = cls

    def reason_left(self, row: str | None) -> str | None:
        with self._lock:
            return self.left_rows.get(row) if row is not None else None

    def asked_failed(self, row: str | None, cls: str) -> None:
        """A key at the asked row's own provider failed with *cls*, a rejection aside."""
        if row is None or cls == "rejected_request":
            return
        with self._lock:
            self.asked_left[row] = cls

    def asked_class(self, row: str | None) -> str | None:
        with self._lock:
            return self.asked_left.get(row) if row is not None else None

    def requested(self, name: str, label: str | None) -> None:
        with self._lock:
            if self._asked is None:
                self._asked = name
                self._labels[name] = label

    def answered_by(self, message_id: str, row: str, display_name: str, model_provider: str | None, key_kind: str, *, subagent: bool) -> None:
        from datetime import UTC, datetime

        with self._lock:
            if len(self.answers) >= MAX_ANSWERS:
                if not self._answers_full:
                    self._answers_full = True
                    logger.warning("Run answer limit reached (%d)", MAX_ANSWERS)
                return
            self._labels[row] = display_name
            self.answers.append(dict(message_id=message_id, row=row, display_name=display_name, subagent=subagent, model_provider=model_provider, at=datetime.now(UTC), key_kind=key_kind))

    def completion(self, rows: dict, config: Any) -> dict:
        """Freeze both projections under one lock before the worker releases this run."""
        with self._lock:
            labels = dict(self._labels)
            stand_ins = [dict(item) for item in self.stand_ins]
            answers = [dict(item) for item in self.answers]
            asked = self._asked

        if asked is None and not (rows or answers or stand_ins):
            return {}
        if stand_ins and callable(getattr(config, "row_infos", None)):
            for info in config.row_infos():
                labels.setdefault(info.name, info.display_name or info.name)

        def describe(name):
            return {"name": name, "display_name": labels.get(name)}

        for entry in stand_ins:
            for field_name in ("asked", "answered", "default"):
                if field_name in entry:
                    entry[field_name] = describe(entry[field_name])
        for answer in answers:
            rows.setdefault(answer["row"], dict(display_name=answer["display_name"], input_tokens=0, output_tokens=0, total_tokens=0))
        return {"model_record": {"asked": describe(asked), "stand_ins": stand_ins, "rows": rows}, "model_answers": answers}

    def stood_in(self, asked: str, answered: str, reason: str, *, not_offered: bool, subagent: bool, default: str | None = None, default_label: str | None = None, pictures_left_out: bool = False) -> None:
        """Another model, *answered*, answered for *asked*, for *reason*; past the bound, nothing more is kept."""
        with self._lock:
            if len(self.stand_ins) >= MAX_STAND_INS:
                if not self._stand_ins_full:
                    self._stand_ins_full = True
                    logger.warning("A run kept %d models answering for another; later ones are not kept.", MAX_STAND_INS)
                return
            entry = {"asked": asked, "answered": answered, "reason": reason, "not_offered": not_offered, "subagent": subagent}
            if default:
                entry["default"] = default
                if default_label:
                    self._labels[default] = default_label
            if pictures_left_out:
                entry["pictures_left_out"] = True
            self.stand_ins.append(entry)

    def ruled_out(self, key: Any, model: str) -> str | None:
        """The class that keeps a call through *key* to *model* from being made, if any."""
        with self._lock:
            return self.keys.get(key) or self.models.get((key, model))


# In the order the runs started: reading a run's findings never moves it.
_registry: dict[str, RunFindings] = {}
# For each run in a model call, how many calls: its findings are never dropped meanwhile.
_reading: Counter[str] = Counter()
# The runs released lately, oldest first: a subagent still calling after its run ended does not
# bring the run back into the registry, where nothing would release it again.
_released: OrderedDict[str, None] = OrderedDict()
_registry_lock = threading.Lock()


def findings_for(run_id: str | None, context: MutableMapping[str, Any] | None = None) -> RunFindings:
    """The findings of the run *run_id*; with no id, or for a run already released, those kept in *context*.

    Only a run seen for the first time can push another out, never a run
    reading what it found.
    """
    if run_id:
        with _registry_lock:
            found = _registry.get(run_id)
            if found is None and run_id not in _released:
                found = _registry[run_id] = RunFindings()
                _drop_over_cap(keep=run_id)
            if found is not None:
                return found
    if context is None:
        return RunFindings()
    found = context.get(CONTEXT_KEY)
    if not isinstance(found, RunFindings):
        found = RunFindings()
        context[CONTEXT_KEY] = found
    return found


def _drop_over_cap(*, keep: str) -> None:
    """Past ``MAX_TRACKED_RUNS``, drop the runs that started longest ago, none of them in a model call."""
    over = len(_registry) - MAX_TRACKED_RUNS
    for run_id in list(_registry):
        if over <= 0:
            return
        if run_id != keep and not _reading[run_id]:
            del _registry[run_id]
            over -= 1


@contextmanager
def reading(run_id: str | None) -> Iterator[None]:
    """Keep the findings of *run_id* for as long as one of its model calls lasts."""
    if not run_id:
        yield
        return
    with _registry_lock:
        _reading[run_id] += 1
    try:
        yield
    finally:
        with _registry_lock:
            _reading[run_id] -= 1
            if _reading[run_id] <= 0:
                del _reading[run_id]


def model_completion(run_id: str, journal: Any, config: Any) -> dict:
    with _registry_lock:
        findings = _registry.get(run_id)
    read_usage = getattr(journal, "row_usage", None)
    rows = read_usage() if read_usage else {}
    if not isinstance(rows, dict):
        rows = {}
    if findings is None and not rows:
        return {}
    return (findings or RunFindings()).completion(rows, config)


def release_findings(run_id: str | None) -> None:
    """Forget what the run *run_id* found: it has ended."""
    if run_id:
        with _registry_lock:
            _registry.pop(run_id, None)
            _released[run_id] = None
            _released.move_to_end(run_id)
            while len(_released) > MAX_RELEASED_RUNS:
                _released.popitem(last=False)


def was_released(run_id: str | None) -> bool:
    """Whether the run *run_id* ended lately: its findings are no longer kept by its id."""
    with _registry_lock:
        return bool(run_id) and run_id in _released


def tracked_runs() -> list[str]:
    """The run ids whose findings are kept, in the order the runs started."""
    with _registry_lock:
        return list(_registry)
