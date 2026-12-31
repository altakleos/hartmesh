"""Bind a schedule's private instruction evidence to one occurrence and its prompt."""

import hashlib
import json
from contextlib import contextmanager
from contextvars import ContextVar

from deerflow.runtime.result_history import LIMIT, Contribution, Read, Transfer

_GAP = Contribution(frozenset(), True)
_launch = ContextVar("schedule_instruction_sources", default=None)


def _digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True).encode()).hexdigest()


_FIELDS = ("prompt", "goal_objective", "stop_condition")


def _binding(row):
    return _digest(row.id, row.user_id, row.origin_thread_id, row.prompt, row.goal_objective, row.stop_condition)


def encode(row, material):
    if not isinstance(material, Contribution):
        return None
    return json.dumps(dict(binding=_binding(row), kept=[field for field in _FIELDS if getattr(row, field)], reads=sorted(material.reads)[:LIMIT], unknown=material.unknown or len(material.reads) > LIMIT))


def _reads(data):
    rows = data["reads"]
    if not isinstance(rows, list) or len(rows) > LIMIT or any(not isinstance(row, list) or len(row) != 4 or any(not isinstance(value, str) or not 1 <= len(value) <= 256 for value in row) for row in rows):
        raise ValueError
    return [Read(*row) for row in rows]


def _previous(row):
    try:
        if not row.instruction_sources or len(row.instruction_sources) > 2**21:
            return {}
        data = json.loads(row.instruction_sources)
        if data["binding"] != _binding(row):
            return {}
        reads = _reads(data)
        if "fields" not in data:
            # Creation records have one shared contribution for the original words.
            material = Contribution(frozenset(reads), data["unknown"] is not False)
            return dict.fromkeys(data["kept"], material)
        previous = {}
        for field, evidence in data["fields"].items():
            indices = evidence["indices"]
            if not isinstance(indices, list) or len(indices) > LIMIT or any(type(i) is not int or not 0 <= i < len(reads) for i in indices):
                return {}
            previous[field] = Contribution(frozenset(reads[i] for i in indices), evidence["unknown"] is not False)
        return previous
    except (AttributeError, KeyError, ValueError, TypeError, RecursionError):
        return {}


async def retain(session, row, updates, material):
    """Replace only the evidence for words rewritten under this task lock."""
    words = {field: updates.get(field, getattr(row, field)) for field in _FIELDS}
    changed = {field for field, value in words.items() if value != getattr(row, field)}
    if not changed:
        return None
    await session.refresh(row, attribute_names=["instruction_sources"])
    previous = _previous(row)
    if not previous and not isinstance(material, Contribution):
        return None
    incoming = material if isinstance(material, Contribution) else _GAP
    kept = {field: incoming if field in changed else previous.get(field, _GAP) for field, value in words.items() if value}
    return _encode_fields(_digest(row.id, row.user_id, row.origin_thread_id, *words.values()), kept)


async def copy_prompt(session, source, target):
    """Called only for the authorized source with the same trimmed prompt."""
    await session.refresh(source, attribute_names=["instruction_sources"])
    material = _previous(source).get("prompt", _GAP)
    fields = {field: material if field == "prompt" else _GAP for field in _FIELDS if getattr(target, field)}
    target.instruction_sources = _encode_fields(_binding(target), fields)


def _encode_fields(binding, kept):
    # Share the bounded read table while preserving each field's uncertainty
    # independently. Removing a field later must also remove its last source.
    reads = sorted(set().union(*(item.reads for item in kept.values())))[:LIMIT]
    fields = {}
    for field, item in kept.items():
        indices = [i for i, read in enumerate(reads) if read in item.reads]
        fields[field] = dict(indices=indices, unknown=item.unknown or len(indices) < len(item.reads))
    return json.dumps(dict(binding=binding, fields=fields, reads=reads, unknown=any(value["unknown"] for value in fields.values())))


async def for_assignment(sessions, owner_id, occurrence_id, start):
    """Match the admitted assignment to its task, including a resumed earlier piece."""
    from sqlalchemy import select
    from sqlalchemy.orm import undefer

    from deerflow.persistence.agent_instances.work import AgentWorkRow as Work
    from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow as Piece
    from deerflow.persistence.scheduled_tasks.model import SYNTH_CONTEXT_MODE
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow as Task

    try:
        task_id = select(Piece.task_id).where(Piece.occurrence_id == occurrence_id).scalar_subquery()
        query = (
            select(Task, Work)
            .options(undefer(Task.instruction_sources))
            .join_from(Task, Piece, Piece.task_id == Task.id)
            .join(Work, Work.id == Piece.work_id)
            .where(Task.id == task_id, Task.user_id == owner_id, Task.context_mode == SYNTH_CONTEXT_MODE, Work.instance_id == start.instance_id, Work.id == start.work_id)
        )
        async with sessions() as session:
            task, work = (await session.execute(query)).one()
            if work.objective.strip() != task.prompt.strip():
                return _GAP
            material = _previous(task).get("prompt", _GAP)
            return Contribution(material.reads, material.unknown or bool(work.success_criteria))
    except Exception:
        return _GAP


async def at_launch(repo, task, done_when):
    from sqlalchemy import select

    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow as Task

    try:
        # A page task can receive instructions in a run chat. Its original
        # null origin remains part of both the database filter and binding.
        async with repo._sf() as session:
            raw = await session.scalar(
                select(Task.instruction_sources).where(
                    Task.id == task["id"],
                    Task.user_id == task["user_id"],
                    Task.origin_thread_id == task["origin_thread_id"],
                    Task.prompt == task["prompt"],
                    Task.goal_objective == task.get("goal_objective"),
                    Task.stop_condition == task.get("stop_condition"),
                )
            )
        if not raw or len(raw) > 2**21:
            return _GAP
        data = json.loads(raw)
        if data["binding"] != _digest(task["id"], task["user_id"], task["origin_thread_id"], task["prompt"], task.get("goal_objective"), task.get("stop_condition")):
            return _GAP
        return Contribution(frozenset(_reads(data)), data["unknown"] is not False or bool(done_when or task.get("standing_notes")))
    except Exception:
        # Failed evidence cannot cause a launch retry or an assurance.
        return _GAP


@contextmanager
def bind(task, occurrence, prompt, material):
    # The worker task inherits this context at admission. No persisted run
    # metadata, model arguments or public launch parameters carry the proof.
    token = _launch.set((task.get("user_id"), task["id"], occurrence["id"], _digest(prompt), material))
    try:
        yield
    finally:
        _launch.reset(token)


def receive(history, runtime, record, payload):
    from langchain_core.messages import HumanMessage

    try:
        occurrence = runtime["occurrence_id"]
        key = "scheduled-" + occurrence
        # A previous-conversation reference may follow the scheduled message.
        (message,) = [m for m in payload["messages"] if (m.get("id") if isinstance(m, dict) else m.id) == key]
        if isinstance(message, dict):
            message = HumanMessage(id=key, content=message["content"])
        launch = _launch.get()
        expected = (record.user_id, runtime["task_id"], occurrence, _digest(message.content))
        valid = launch and launch[:4] == expected and runtime["user_id"] == record.user_id
        history.receive(message, (Transfer(occurrence, launch[4] if valid else _GAP),))
    except Exception:
        history.incomplete = history.unknown = True
