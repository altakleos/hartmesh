"""Deletes one conversation completely, everywhere it left something.

This is for the deletion of an account, which cannot be undone. The button "Delete
chat" does not come here: it does what it can and only logs what it could not.

A conversation goes only while nobody else is in it. That is decided under the
conversation's reservation and the locks everybody takes who adds a person, and asked
again before each step. In doubt it stays, and nothing of it is touched.

What proves that a conversation is not finished goes last: the row of an ordinary
chat, and that the person was in a synth's conversation. A synth's conversation loses
its own row first, in the transaction that decides, because without that row nobody can
be added any more. So the same call finishes what an earlier one could not.

A conversation may have lost its row before, when "Delete chat" failed halfway. Then
only the person's other rows, or a folder, still name it, and ``delete_rowless_chat``
takes those away last of all: without them nobody would find the rest again.

Not done here: what belongs to the person and only names the conversation (schedules,
where a chat app writes to, notifications). Where ``blob_storage`` was ever used (it is
off by default) nothing is begun: its contents are shared by hash, and nothing says
which conversations refer to one. Browsers and tool sessions are closed in this
process; another one ends its own within a minute (``left_sessions.py``).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from bisect import bisect_right
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from itertools import accumulate
from operator import itemgetter
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import sqlalchemy as sa

from app.gateway.account_data.register import Decision, Gone, Whose
from app.gateway.account_data.selection import _in_it, allowed, chat_statements, leads_to_rowless_chats, left_in, order, who_is_named, without_a_name
from deerflow.config.paths import get_paths, is_there, make_safe_user_id
from deerflow.features.resources import StorageFeatureLinkRow
from deerflow.mcp.tasks.models import TERMINAL_TASK_STATUSES, TaskStatus
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentInstanceRow
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.mcp_tasks.model import McpTaskRow
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.spaces.files import SpaceBackingRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.subagent_batches.model import SubagentBatchItemRow, SubagentBatchRow
from deerflow.persistence.subagent_batches.sql import BATCH_ACTIVE_STATUSES
from deerflow.persistence.subagent_batches.stops import stop_unconfirmed
from deerflow.persistence.thread_meta.base import THREAD_ARCHIVED_METADATA_KEY, THREAD_PINNED_METADATA_KEY, THREAD_PROJECT_METADATA_KEY
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.runtime import ConflictError, ThreadOperationKind
from deerflow.runtime.checkpoint_mode import CHECKPOINT_MODE_METADATA_KEY
from deerflow.runtime.checkpointer.seed import delete_thread_checkpoints
from deerflow.runtime.checkpointer.thread_spans import checkpoint_time, saved_states
from deerflow.runtime.context_keys import CHECKPOINT_AGENT_NAME_METADATA_KEY
from deerflow.runtime.events.store.db import DbRunEventStore
from deerflow.runtime.goal import goal_thread_lock
from deerflow.runtime.run_origin import DEERFLOW_ORIGIN_KEY
from deerflow.spaces.chat_paths import ChatStoragePaths
from deerflow.utils.file_io import await_drained, run_file_io
from deerflow.utils.thread_id import validate_thread_id
from deerflow.utils.time import coerce_iso

logger = logging.getLogger(__name__)

# In this order: a schedule that ends writes a line only while the conversation's row exists, and holds that row meanwhile.
_LATE_LINES, _ROW, _WAS_IN_IT = "scheduled_task_events", "threads_meta", "agent_conversation_participants"
# The tables with a person's replies.
_REPLIES = ("runs", "run_events")

# Nothing in the product hands a conversation on while it is reserved. If it ever happens, what is left stays, and that is told.
_TAKEN = {"the decision": RuntimeError("The conversation is no longer only this person's")}


class Outcome(StrEnum):
    GONE = "nothing is left of it"
    KEPT = "somebody else is in it, or it is not this person's: nothing was touched"
    LATER = "something still works in it: nothing was touched, end that and ask again"


class Proof(StrEnum):
    """What can be said of a conversation that no row gives an owner."""

    THEIRS = "only this person is named, and nothing in it is without a name"
    DOUBT = "this person is named, and so is somebody else or nobody"
    NOT_THEIRS = "this person has nothing in it"


#: Why such a conversation waits: somebody has to decide whose it is.
UNPROVED = "a conversation with something of this person's, and nothing proves that it was theirs alone"


class ChatRemains(Exception):
    """Something could not be removed. ``failures`` has every step that failed; the same call tries them again.

    ``theirs`` is false where nothing says that what is left is this person's.
    """

    def __init__(self, failures: dict[str, Exception], *, theirs: bool = True):
        super().__init__("Not everything of the conversation could be removed: " + ", ".join(failures))
        self.failures, self.theirs = failures, theirs


async def delete_chat(app, account_id: str, thread_id: str) -> Outcome:
    """Delete this conversation if nobody but this account is in it. Safe to repeat, also after a failure at any step.

    Raises ``ChatRemains`` when a step failed. Any other exception also means that it
    is not gone, for example when the database cannot be asked whether it still may.
    """
    return await _reserved(app, account_id, thread_id, rowless=False)


async def delete_rowless_chat(app, account_id: str, thread_id: str) -> Outcome:
    """The same for a conversation whose own row is missing and that something of this person's still names.

    It goes only where ``whose`` finds it proved to be theirs. In doubt nothing of it is
    touched, and ``ChatRemains`` says so.
    """
    return await _reserved(app, account_id, thread_id, rowless=True)


async def _reserved(app, account_id: str, thread_id: str, *, rowless: bool) -> Outcome:
    from app.gateway.deps import get_run_manager

    runs = get_run_manager(SimpleNamespace(app=app))
    try:
        # In the person's name: where the process ends before the reservation does, its row is found with what else is theirs.
        async with goal_thread_lock(thread_id), runs.reserve_thread_operation(thread_id, kind=ThreadOperationKind.delete, user_id=account_id) as reservation:
            return await await_drained(_delete(app, account_id, thread_id, reservation.run_id, rowless))
    except ConflictError:
        return Outcome.LATER


@dataclass
class _Chat:
    """A conversation that was decided to go."""

    app: SimpleNamespace
    sf: object
    gone: Gone
    thread_id: str
    # Whose folders it can have files in: the person's, and those of whoever began it.
    owners: set[str]
    synth: bool
    reservation: str
    rowless: bool = False

    async def still_goes(self) -> bool:
        async with self.sf() as session:
            return (await session.execute(allowed(Whose.CHAT, self.gone))).first() is not None

    async def unfinished(self) -> bool:
        """Whether a row that goes last is still there. Its statement asks for itself and deletes nothing it may not."""
        person = AgentConversationParticipantRow
        async with self.sf() as session:
            mark = await session.scalar(sa.select(person.user_id).where(person.thread_id == self.thread_id, person.user_id == self.gone.account_id, person.left_at.is_(None)))
            return mark is not None or await session.get(ThreadMetaRow, self.thread_id) is not None


async def _delete(app, account_id: str, thread_id: str, reservation: str, rowless: bool) -> Outcome:
    sf = get_session_factory()
    if sf is None:
        raise RuntimeError("A conversation can be deleted completely only where the database keeps it")
    # The reservation keeps new replies out meanwhile, and ``still_goes`` asks the rows again.
    proof = await whose(app, sf, account_id, thread_id, reservation, going=True) if rowless else None
    if proof is Proof.DOUBT:
        raise ChatRemains({UNPROVED: RuntimeError("Nothing proves whose the conversation is")})
    chat = await _decide(app, sf, account_id, thread_id, reservation, rowless, proof)
    if isinstance(chat, Outcome):
        return chat
    failures: dict[str, Exception] = {}

    async def attempt(name, step, *args):
        try:
            await step(*args)
        except Exception as error:
            logger.warning("A conversation could not be deleted completely yet: %s (%s)", name, type(error).__name__)
            failures[name] = error

    names_it = {"files", "history"} if chat.rowless else set()
    for name, step in _OUTSIDE.items():
        if name in names_it:
            continue
        if not await chat.still_goes():
            raise ChatRemains(failures | _TAKEN)
        await attempt(name, step, chat)
    async with sf() as session:
        there = await (await session.connection()).run_sync(lambda connection: set(sa.inspect(connection).get_table_names()))
    found_by, statements = {}, {}
    for name, parents, statement in chat_statements(chat.gone):
        if name in there:
            found_by[name], statements[name] = parents, statement
    # The reservation is a row of the same table and ends by itself.
    statements["runs"] = statements["runs"].where(sa.column("run_id") != reservation)
    last = {name: statements.pop(name) for name in list(statements) if name in (leads_to_rowless_chats() if chat.rowless else (_ROW, _WAS_IN_IT))}
    # What failed is found again only by these rows, so they wait with it.
    waits = {table for step, table in _FOUND_BY.items() if step in failures}
    for name, statement in statements.items():
        if name not in waits:
            await attempt(name, _execute, sf, statement)
        if name in waits or name in failures:
            waits |= found_by[name]
    if not failures:
        if not await chat.still_goes():
            raise ChatRemains(dict(_TAKEN))
        # What proves that it is not finished goes only after a look at every place.
        failures |= {name: error for name, error in (await _left(app, sf, thread_id, reservation)).items() if not chat.rowless or name not in names_it | set(last)}
    if chat.rowless:
        return await _names_go(chat, failures, attempt, last)
    if not failures and await run_file_io(_still_a_folder, thread_id):
        failures["files"] = _still_there()
    if not failures:
        await attempt(_ROW, _execute, sf, sa.select(ThreadMetaRow.thread_id).where(ThreadMetaRow.thread_id == thread_id).with_for_update(), statements[_LATE_LINES], last[_ROW])
    if not failures:
        await attempt(_WAS_IN_IT, _execute, sf, last[_WAS_IN_IT])
    if failures:
        raise ChatRemains(failures)
    if await chat.unfinished():
        raise ChatRemains(dict(_TAKEN))
    return Outcome.GONE


async def _names_go(chat: _Chat, failures: dict[str, Exception], attempt, last: dict[str, sa.Delete]) -> Outcome:
    """What names a conversation without a row, once nothing else is left: the folders, what is not in the database, and the rows all at once."""
    if not failures:
        await attempt("files", _files, chat)
    if not failures and await run_file_io(_folders, chat.thread_id):
        failures["files"] = _still_there()
    if not failures and not await chat.still_goes():
        failures |= _TAKEN
    if not failures and not isinstance(getattr(chat.app.state, "run_event_store", None), DbRunEventStore):
        await attempt("history", _history, chat)
    if not failures and await run_file_io(_still_a_folder, chat.thread_id):
        failures["files"] = _still_there()
    if not failures:
        await attempt("rows", _execute, chat.sf, *last.values())
    if failures := failures or await _left(chat.app, chat.sf, chat.thread_id, chat.reservation):
        raise ChatRemains(failures)
    return Outcome.GONE


async def _begin(session) -> None:
    if session.get_bind().dialect.name == "sqlite":
        await session.execute(sa.text("BEGIN IMMEDIATE"))


async def _execute(sf, *statements) -> None:
    async with sf() as session, session.begin():
        await _begin(session)
        for statement in statements:
            await session.execute(statement)


async def _decide(app, sf, account_id, thread_id, reservation, rowless, proof) -> _Chat | Outcome:
    """Whether it goes, under the locks that whoever adds a person takes: the conversation, then the synth."""
    async with sf() as session, session.begin():
        await _begin(session)
        row = await session.get(ThreadMetaRow, thread_id, with_for_update=True)
        bound = await session.get(AgentConversationRow, thread_id)
        if bound is not None:
            await session.get(AgentInstanceRow, bound.instance_id, with_for_update=True)
        gone = Gone(account_id, thread_ids=(thread_id,), synth_ids=(bound.instance_id,) if bound is not None else ())
        if (await session.execute(allowed(Whose.CHAT, gone))).first() is None:
            others = _in_it(AgentConversationParticipantRow.user_id != account_id, AgentConversationParticipantRow.thread_id == thread_id)
            if row is not None or (bound is not None and bound.kind == "assignment") or (await session.execute(others)).first() is not None:
                return Outcome.KEPT
            # Its own row does not say that it was this person's, so nothing is deleted, and it is called gone only if it is.
            unknown = True
            if rowless:
                if await _works(session, thread_id):
                    return Outcome.LATER
                asked = replace(gone, rowless=(thread_id,))
                if proof is Proof.THEIRS:
                    if (await session.execute(allowed(Whose.CHAT, asked))).first() is None:
                        return Outcome.LATER
                    unknown, gone = False, asked
                else:
                    there = await (await session.connection()).run_sync(lambda connection: set(sa.inspect(connection).get_table_names()))
                    for name, _found_by, statement in chat_statements(gone):
                        if name in there:
                            await session.execute(statement)
        else:
            unknown = False
        if not unknown and await _works(session, thread_id):
            return Outcome.LATER
        try:
            # Of one that nothing says was theirs nothing is deleted, so nothing has to be known of its contents either.
            shared = not unknown and await run_file_io(_contents_are_shared)
        except OSError as error:
            raise ChatRemains({"stored contents": error}) from error
        if shared:
            raise ChatRemains({"stored contents": RuntimeError("Pictures and long answers are kept by content, and nothing says whose they are")})
        # A repetition no longer has the row, so whoever began it or ever was in it is asked too.
        been = await session.scalars(sa.select(AgentConversationParticipantRow.user_id).where(AgentConversationParticipantRow.thread_id == thread_id))
        owners = {account_id, *been} | {owner for owner in (row and row.user_id, bound and bound.requester_id) if owner}
        if row is not None and bound is not None:
            await session.delete(row)
    if unknown:
        left = await _left(app, sf, thread_id, reservation)
        if bound is None:
            try:
                if (space := await _space_of(app, sf, account_id, thread_id)) is not None and await space.holds_files():
                    left["files in the Space"] = _still_there()
            except Exception as error:
                left["files in the Space"] = error
        if not left and await run_file_io(_still_a_folder, thread_id):
            left["files"] = _still_there()
        if left:
            raise ChatRemains(left, theirs=False)
        return Outcome.GONE
    return _Chat(app, sf, gone, thread_id, owners, bound is not None, reservation, rowless=bool(gone.rowless))


async def whose(app, sf, account_id: str, thread_id: str, reservation: str = "", *, going: bool = False) -> Proof | None:
    """Whether a conversation that no row gives an owner is this person's. ``None`` when a row does.

    Rows that name nobody, contents without a name and a folder in ``threads/`` prove
    nothing, and in doubt it stays. A folder of the person's proves nothing about the
    rest either: they may have added a file to somebody else's. Their own replies prove
    whose the contents are, as long as nobody else and nothing unnamed is there, and
    everything saved was saved while one of them was written. Whatever came in another
    way has no record of whose it was: words from before the replies, but also a title
    or a goal set in between, by the person or by somebody who had the address.

    One rule for two uses: who may open such a conversation (``unowned_chats``), and,
    with *going*, what goes with a deleted account. That gives nobody anything to read,
    and a deletion has to end, also of a conversation that is half gone. So there it is
    enough that nothing is older than the first reply.
    """
    async with sf() as session:
        row = await session.get(ThreadMetaRow, thread_id)
        if await session.get(AgentConversationRow, thread_id) is not None or (row is not None and row.user_id is not None):
            return None
        there = await (await session.connection()).run_sync(lambda connection: set(sa.inspect(connection).get_table_names()))
        named = {(name, how, person) for name, how, people in who_is_named(thread_id) if name in there for person in await session.scalars(people)}
    own, others, of_nobody = await run_file_io(_folders_by_person, account_id, thread_id)
    inside = own or any(person == account_id and how is Whose.LEFTOVER for _name, how, person in named)
    if not inside and (row is not None or not any(person == account_id for _name, _how, person in named)):
        return Proof.NOT_THEIRS
    if others or of_nobody or any(person != account_id for _name, _how, person in named):
        return Proof.DOUBT
    if any(name in _REPLIES for name, _how, _person in named):
        proved = going or row is None or (await _noted_with_a_reply(sf, row) and await _named_as_saved(app, row))
        return Proof.THEIRS if proved and await _all_from_replies(app, sf, account_id, thread_id, going) else Proof.DOUBT
    if row is not None:
        # Its row may hold a title of somebody's, and only a reply would tell whose.
        return Proof.DOUBT
    unnamed = set(await _left(app, sf, thread_id, reservation)) - {name for name, _how, _person in named} - {"files"}
    return Proof.DOUBT if unnamed & (without_a_name() | _LOOKED_INTO) else Proof.THEIRS


#: What the product itself notes about a conversation. Whatever else is noted there was sent by somebody.
_NOTED = {
    *("step", "source", "writes", "parents", "created_at", CHECKPOINT_AGENT_NAME_METADATA_KEY, CHECKPOINT_MODE_METADATA_KEY),
    *(THREAD_PINNED_METADATA_KEY, THREAD_ARCHIVED_METADATA_KEY, THREAD_PROJECT_METADATA_KEY, DEERFLOW_ORIGIN_KEY),
    *("agent_name", "channel_agent_name", "channel_model_name", "channel_source"),
}


def _not_the_products(noted: dict | None) -> dict:
    return {key: value for key, value in (noted or {}).items() if key not in _NOTED or (key == "writes" and value)}


async def _noted_with_a_reply(sf, row: ThreadMetaRow) -> bool:
    """Whether all that was sent for the row came with one reply in this conversation.

    A reply that begins a conversation leaves what is noted about itself in the row too,
    as a schedule's does. The names of the notes tell nothing, anybody could enter those.
    Whose the replies are is not asked here: ``whose`` has refused before where they name
    anybody but the one person.
    """
    if not (sent := _not_the_products(row.metadata_json)):
        return True
    async with sf() as session:
        replies = await session.scalars(sa.select(RunRow.metadata_json).where(RunRow.thread_id == row.thread_id, RunRow.operation_kind == "run"))
        return any(isinstance(noted, dict) and sent.items() <= noted.items() for noted in replies)


async def _named_as_saved(app, row: ThreadMetaRow) -> bool:
    """Whether the name in the row is the one in the latest state, where it can be told whose it is."""
    if not row.display_name or (saver := getattr(app.state, "checkpointer", None)) is None:
        return True
    found = await saver.aget_tuple({"configurable": {"thread_id": row.thread_id, "checkpoint_ns": ""}})
    return found is not None and found.checkpoint["channel_values"].get("title") == row.display_name


async def _all_from_replies(app, sf, account_id: str, thread_id: str, going: bool) -> bool:
    """Whether everything saved of the conversation was saved while one of the person's replies was written, or with *going* since the first.

    A reply is recorded before anything of it is saved, and only one is written at a
    time. What a conversation begins with holds nothing and may be older.
    """
    from deerflow.persistence.thread_meta.memory import THREADS_NS

    if not going and (store := getattr(app.state, "store", None)) is not None and (kept := await store.aget(THREADS_NS, thread_id)) is not None:
        noted = kept.value.get("metadata") or {}
        if account_id not in (kept.value.get("user_id"), noted.get("user_id")):
            return False
    if (saver := getattr(app.state, "checkpointer", None)) is None:
        return True
    states = await saved_states(saver, thread_id)
    if not going and (_with_a_gap(states) or any(sent for _ns, _own, _parent, sent in states)):
        return False
    written = await _when_written(sf, account_id, thread_id)
    if going:
        written = [(begins, datetime.max.replace(tzinfo=UTC)) for begins, _ends in written[:1]]
    for ns, own, _parent, _sent in states:
        time = checkpoint_time(own)
        nearest = bisect_right(written, time, key=itemgetter(0)) - 1
        if nearest >= 0 and time <= written[nearest][1]:
            continue
        found = await saver.aget_tuple({"configurable": {"thread_id": thread_id, "checkpoint_ns": ns, "checkpoint_id": own}})
        if found is None or found.checkpoint.get("channel_values") or found.checkpoint.get("channel_versions") or found.pending_writes or _not_the_products(found.metadata):
            return False
    return True


def _with_a_gap(states: list[tuple[str, str, str | None, bool]]) -> bool:
    there = {(ns, own) for ns, own, _parent, _sent in states}
    return any(parent and (ns, parent) not in there for ns, _own, parent, _sent in states)


async def states_are_missing(app, thread_id: str) -> bool:
    """Whether states of a conversation with replies were lost. Who wrote what they held can't be told any more."""
    if (saver := getattr(app.state, "checkpointer", None)) is None:
        return False
    states = await saved_states(saver, thread_id)
    return not states or _with_a_gap(states)


async def _when_written(sf, account_id: str, thread_id: str) -> list[tuple[datetime, datetime]]:
    """From when to when the person's replies were written, by their beginning; each end counts for the earlier ones too.

    A row and an event can both be written again long after the reply, so the earlier of the two is its end.
    """
    spans: dict[str, tuple[datetime, datetime]] = {}
    async with sf() as session:
        runs = await session.execute(sa.select(RunRow.run_id, RunRow.created_at, RunRow.updated_at, RunRow.status).where(RunRow.thread_id == thread_id, RunRow.user_id == account_id, RunRow.operation_kind == "run"))
        for run in runs:
            spans[run.run_id] = _utc(run.created_at), datetime.max.replace(tzinfo=UTC) if run.status in ("pending", "running") else _utc(run.updated_at)
        events = sa.select(RunEventRow.run_id, sa.func.min(RunEventRow.created_at), sa.func.max(RunEventRow.created_at)).where(RunEventRow.thread_id == thread_id, RunEventRow.user_id == account_id)
        for run_id, first, last in await session.execute(events.group_by(RunEventRow.run_id)):
            begins, ends = spans.get(run_id, (_utc(first), _utc(last)))
            spans[run_id] = min(begins, _utc(first)), min(ends, _utc(last))
    ordered = sorted(spans.values())
    return list(zip((begins for begins, _ends in ordered), accumulate((ends for _begins, ends in ordered), max), strict=True))


def _utc(time: Any) -> datetime:
    return datetime.fromisoformat(coerce_iso(time))


def _folders_of(account_id: str, thread_id: str) -> set[Path]:
    # The person a chat app names can have an id that no folder may have.
    paths, person = get_paths(), make_safe_user_id(account_id)
    return {paths.thread_dir(thread_id, user_id=person), ChatStoragePaths(paths, user_id=person).operational_thread_dir(thread_id, user_id=person)}


def _folders_by_person(account_id: str, thread_id: str) -> tuple[bool, bool, bool]:
    """Whether the person, somebody else and nobody has a folder of this conversation with something in it."""
    if not _has_folders(thread_id):
        return False, False, False
    own = _folders_of(account_id, thread_id)
    of_nobody = {get_paths().thread_dir(thread_id)}
    there = set(_folders(thread_id))
    return bool(there & own), bool(there - own - of_nobody), bool(there & of_nobody)


async def _works(session, thread_id) -> bool:
    """A large job or a long task that has not ended. Replies are kept out by the reservation."""
    now = datetime.now(UTC)
    tasks = [status.value for status in TaskStatus if status not in TERMINAL_TASK_STATUSES]
    item = sa.select(SubagentBatchItemRow.id).where(SubagentBatchItemRow.batch_id == SubagentBatchRow.id, _may_still_write(now))
    jobs = sa.select(SubagentBatchRow.id).where(SubagentBatchRow.thread_id == thread_id, sa.or_(SubagentBatchRow.status.in_(BATCH_ACTIVE_STATUSES), item.exists()))
    return await session.scalar(jobs.limit(1)) is not None or await session.scalar(sa.select(McpTaskRow.id).where(McpTaskRow.thread_id == thread_id, McpTaskRow.status.in_(tasks)).limit(1)) is not None


def _may_still_write(now: datetime) -> sa.ColumnElement[bool]:
    """Parts of a large job somebody may still work on, also after they were cancelled."""
    return sa.or_(SubagentBatchItemRow.status.in_(("leased", "running")), stop_unconfirmed(now))


async def _left(app, sf, thread_id: str, reservation: str) -> dict[str, Exception]:
    """The places that still hold something of the conversation, except the rows that go last. It deletes nothing.

    A place that cannot be looked into is among them.
    """
    from app.channels import store as chat_apps
    from app.gateway.routers.threads import _event_delete_owner_kwargs
    from deerflow.persistence.thread_meta.memory import THREADS_NS

    left: dict[str, Exception] = {}
    async with sf() as session:
        there = await (await session.connection()).run_sync(lambda connection: set(sa.inspect(connection).get_table_names()))
        for table in order():
            looked = left_in(table, thread_id) if table.decision is Decision.GOES and table.name in there - {_ROW, _WAS_IN_IT} else None
            if looked is not None:
                if table.name == "runs":
                    looked = looked.where(sa.column("run_id") != reservation)
                if (await session.execute(looked)).first() is not None:
                    left[table.name] = _still_there()
    if (saver := getattr(app.state, "checkpointer", None)) is not None:
        try:
            async for _ in saver.alist({"configurable": {"thread_id": thread_id}}, limit=1):
                left["checkpoints"] = _still_there()
        except Exception as error:
            left["checkpoints"] = error
    if (store := getattr(app.state, "store", None)) is not None and await store.aget(THREADS_NS, thread_id) is not None:
        left["store"] = _still_there()
    if (events := getattr(app.state, "run_event_store", None)) is not None and await events.count_messages(thread_id, **_event_delete_owner_kwargs(events.count_messages, None)):
        left["history"] = _still_there()

    looks = {
        "files": lambda: _folders(thread_id),
        "waiting files": lambda: _markers(thread_id),
        "chat app files": lambda: chat_apps.names_thread(thread_id, chat_apps.default_store_path()),
    }
    for name, look in looks.items():
        try:
            if await run_file_io(look):
                left[name] = _still_there()
        except Exception as error:
            left[name] = error
    return left


def _still_there() -> Exception:
    return RuntimeError("Something of the conversation is still there")


def _all_folders(thread_id: str) -> list[Path]:
    if not _has_folders(thread_id):
        return []
    paths = get_paths()
    return paths.existing_thread_dirs(thread_id) + ChatStoragePaths.existing_operational_thread_dirs(paths, thread_id)


def _folders(thread_id: str) -> list[Path]:
    """The folders of a conversation that hold something. An empty one is no trace of anybody."""
    return [folder for folder in _all_folders(thread_id) if _holds_something(folder)]


def _still_a_folder(thread_id: str) -> bool:
    """Remove the empty ones, whoever's they are, before the conversation is called gone: their name is its id. Whether any is there after that."""
    for folder in _all_folders(thread_id):
        if not folder.is_symlink():
            _remove_empty(folder)
    return bool(_all_folders(thread_id))


def _holds_something(folder: Path) -> bool:
    """Whether there is more below it than empty folders. Raises when one cannot be looked into."""
    if folder.is_symlink() or not folder.is_dir():
        return True
    with os.scandir(folder) as entries:
        return any(not entry.is_dir(follow_symlinks=False) or _holds_something(Path(entry)) for entry in entries)


def _remove_empty(folder: Path) -> None:
    """Remove empty folders, the innermost first; one that came to hold something stays."""
    for path, _folders_in_it, _files_in_it in os.walk(folder, topdown=False):
        try:
            os.rmdir(path)
        except OSError:
            pass


# --- what is not a row, each safe to repeat -----------------------------------------------


async def _follow_up_work(chat: _Chat) -> None:
    if (jobs := getattr(chat.app.state, "subagent_batch_repo", None)) is not None:
        await jobs.suppress_thread_continuations(chat.thread_id, teardown=True)


async def _browser(chat: _Chat) -> None:
    try:
        from deerflow.community.browser_automation import get_browser_session_manager
    except ImportError:
        return  # Playwright is an optional dependency.
    await get_browser_session_manager().close_session(chat.thread_id)


async def _tool_sessions(chat: _Chat) -> None:
    from deerflow.mcp.session_pool import get_session_pool

    await get_session_pool().close_thread_scope(user_id=None, thread_id=chat.thread_id)


def _contents_are_shared() -> bool:
    from deerflow.config import app_config
    from deerflow.storage import may_hold_contents

    return may_hold_contents(getattr(app_config.peek_loaded_app_config(), "blob_storage", None))


async def _sandbox(chat: _Chat) -> None:
    """What still runs for it and has its folder open. Before the files."""
    from app.gateway.left_sessions import end_sandbox_of

    for owner in sorted(chat.owners):
        await end_sandbox_of(chat.thread_id, user_id=owner)


async def _waiting_memory(chat: _Chat) -> None:
    from deerflow.agents.memory import manager

    if not await run_file_io(lambda: manager.forget_waiting_updates(chat.thread_id)):
        raise RuntimeError("A memory from the conversation is being written")


async def _streams(chat: _Chat) -> None:
    """Found by the runs, so before their rows."""
    if (bridge := getattr(chat.app.state, "stream_bridge", None)) is None:
        return
    async with chat.sf() as session:
        runs = (await session.scalars(sa.select(RunRow.run_id).where(RunRow.thread_id == chat.thread_id, RunRow.run_id != chat.reservation))).all()
    for run_id in runs:
        await bridge.cleanup(run_id)


async def _waiting_files(chat: _Chat) -> None:
    """Files of messages that were never sent. Some lie in the conversation's folder, so before that."""
    from app.gateway import run_input_files

    for marker, manifest in await run_file_io(_markers, chat.thread_id):
        if (backing := manifest["backing"]) is not None:
            async with chat.sf() as session:
                emptied = sa.select(SpaceRow.id).where(SpaceRow.backing_handle == backing["handle"], SpaceRow.status == "deleted", ~sa.select(SpaceBackingRow.space_id).where(SpaceBackingRow.space_id == SpaceRow.id).exists())
                if await session.scalar(emptied) is not None:
                    # The Space was reclaimed with all that lay in it. Only the record is left.
                    await run_file_io(marker.unlink, True)
                    continue
        await run_input_files.discard_input_files(chat.thread_id, manifest["user_id"], marker.stem, app=chat.app)


def _markers(thread_id: str) -> list[tuple[Path, dict]]:
    found = []
    folder = get_paths().base_dir / "queued-inputs"
    # A ``glob`` would take a folder that cannot be read for an empty one.
    for marker in sorted(folder.iterdir()) if is_there(folder) else ():
        if marker.suffix != ".json":
            continue
        try:
            text = marker.read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
        # A broken record raises only if it names this conversation.
        if thread_id in text and (manifest := json.loads(text))["thread_id"] == thread_id:
            found.append((marker, manifest))
    return found


async def _space_of(app, sf, account_id: str, thread_id: str):
    """What can look for and remove the files of an ordinary chat in the person's Space. A deleted Space is emptied as a whole, so there they go with it."""
    async with sf() as session:
        link = await session.get(StorageFeatureLinkRow, ("hm.user-space", "human:" + account_id))
        space = await session.get(SpaceRow, link.space_id) if link is not None else None
    if space is None or space.status == "deleted" or not _has_folders(thread_id):
        return None
    if getattr(app.state, "storage_spaces_enabled", False) is not True:
        raise RuntimeError("The person has a Space, and Spaces are switched off, so nothing can look into it")
    from app.gateway.chat_cleanup import conversation_cleanup_of

    return await conversation_cleanup_of(app, account_id, thread_id)


async def _space_files(chat: _Chat) -> None:
    if chat.synth or (cleanup := await _space_of(chat.app, chat.sf, chat.gone.account_id, chat.thread_id)) is None:
        return
    from deerflow.sandbox.lease import run_sync_lifecycle_operation
    from deerflow.sandbox.sandbox_provider import get_sandbox_provider

    provider = await run_sync_lifecycle_operation(get_sandbox_provider)
    async with provider.conversation_cleanup_scope(cleanup.paths, chat.thread_id, user_id=chat.gone.account_id):
        await cleanup.remove_files()


async def _synth_files(chat: _Chat) -> None:
    """The conversation's folder in the synth's Home. A deleted synth's Home is emptied as a whole."""
    if not chat.synth:
        return
    from deerflow.agent_instances.conversation_folders import remove_for_thread

    async with chat.sf() as session:
        synth = await session.get(AgentInstanceRow, chat.gone.synth_ids[0])
    if synth is None or synth.status == "deleted" or synth.home_id is None:
        return
    agents = getattr(chat.app.state, "agent_instances", None)
    if agents is None or not await remove_for_thread(agents, chat.thread_id, reserved_by_caller=True):
        raise RuntimeError("The folder of a synth's conversation stays for now")


def _has_folders(thread_id: str) -> bool:
    try:
        validate_thread_id(thread_id)
    except ValueError:
        return False
    return True


async def _files(chat: _Chat) -> None:
    if not _has_folders(chat.thread_id):
        return  # An id from before the rule for ids never had a folder.

    def remove():
        paths = get_paths()
        if not chat.rowless:
            # The one that names nobody first: a person's own is found again by looking among theirs.
            paths.delete_thread_dir(chat.thread_id)
        for owner in sorted(chat.owners):
            paths.delete_thread_dir(chat.thread_id, user_id=owner)
            try:
                shutil.rmtree(ChatStoragePaths(paths, user_id=owner).operational_thread_dir(chat.thread_id, user_id=owner))
            except FileNotFoundError:
                pass

    await run_file_io(remove)


async def _chat_app_files(chat: _Chat) -> None:
    from app.channels import store

    await run_file_io(lambda: store.forget_thread(chat.thread_id, store.default_store_path()))


async def _checkpoints(chat: _Chat) -> None:
    if (saver := getattr(chat.app.state, "checkpointer", None)) is not None:
        await delete_thread_checkpoints(saver, chat.thread_id)


async def _store(chat: _Chat) -> None:
    from deerflow.persistence.thread_meta.memory import THREADS_NS

    if (store := getattr(chat.app.state, "store", None)) is not None:
        await store.adelete(THREADS_NS, chat.thread_id)


async def _history(chat: _Chat) -> None:
    from app.gateway.routers.threads import _event_delete_owner_kwargs

    if (events := getattr(chat.app.state, "run_event_store", None)) is not None:
        await events.delete_by_thread(chat.thread_id, **_event_delete_owner_kwargs(events.delete_by_thread, None))


async def _runs_in_memory(chat: _Chat) -> None:
    await chat.app.state.run_manager.discard_thread_runs(chat.thread_id)


_OUTSIDE = {
    "follow-up work": _follow_up_work,
    "browser": _browser,
    "tool sessions": _tool_sessions,
    "sandbox": _sandbox,
    "waiting memory": _waiting_memory,
    "streams": _streams,
    "waiting files": _waiting_files,
    "files in the Space": _space_files,
    "synth's files": _synth_files,
    "files": _files,
    "chat app files": _chat_app_files,
    "checkpoints": _checkpoints,
    "store": _store,
    "history": _history,
    "runs in memory": _runs_in_memory,
}
# What ``_left`` finds by other ways than a table of the register.
_LOOKED_INTO = {"checkpoints", "store", "history", "waiting files", "chat app files"}
_FOUND_BY = {"streams": "runs", "follow-up work": "subagent_batches"}
