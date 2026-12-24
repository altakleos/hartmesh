"""The store of service questions. Only the run path and the Gateway's routes read it.

An answer moves its row from ``open`` to ``sending`` inside the transaction
that inserts the run carrying it (``claim_in_admission``). That claim is the
single gate on delivery: regenerating, editing or rolling back a conversation
finds no ``open`` row and delivers nothing. A row a dead or stopped run left in
``sending`` is ``open`` again once that run is no longer active.

Where the person has kept the tool from the synth, the question is over
(``held_back``) and opens no more. Whoever saves that choice ends the waiting
questions in the same transaction, after the grant row; ``create`` locks that
row too, so a question arriving meanwhile is either ended or never stored.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, NamedTuple

from sqlalchemy import delete, exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentInstanceRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.service_connections.model import WITH, ServiceConnectionRow, SynthConnectionGrantRow
from deerflow.persistence.service_questions.model import ServiceQuestionRow as Row
from deerflow.persistence.thread_meta.model import ThreadMetaRow

ENDED = {"form": None, "request_state": None}


class ServiceQuestionClaim(NamedTuple):
    """An admitted answer, applied when its run is inserted."""

    question_id: str
    thread_id: str
    requester_id: str
    choice: str
    choice_label: str
    choice_kind: str


def _plain(row: Row | None) -> dict[str, Any] | None:
    return None if row is None else {column.name: getattr(row, column.name) for column in Row.__table__.columns}


async def claim_in_admission(session: AsyncSession, claim: ServiceQuestionClaim, run_id: str) -> None:
    """``open`` → ``sending`` for ``run_id``, in the run insert's transaction; any other state refuses."""
    from deerflow.runtime.runs.manager import ConflictError

    result = await session.execute(
        update(Row)
        .where(Row.id == claim.question_id, Row.thread_id == claim.thread_id, Row.requester_id == claim.requester_id, Row.state == "open")
        .values(state="sending", claim_run_id=run_id, choice=claim.choice, choice_label=claim.choice_label, choice_kind=claim.choice_kind)
    )
    if result.rowcount != 1:
        raise ConflictError("This question is no longer open")


async def end_held_back(session: AsyncSession, synth: AgentInstanceRow, requester_id: str, entry: Any, choice: str | None) -> None:
    """End what waits for this person in the synth's conversations and the saved ``choice`` keeps from it. Call it after the grant is written."""
    from deerflow.mcp.service_connections import given_tools, offered_tools

    if choice == WITH:
        return
    given = given_tools(entry, offered_tools(entry, "personal", shared_synth=synth.sharing == "shared"), choice)
    conversations = select(AgentConversationRow.thread_id).where(AgentConversationRow.instance_id == synth.id)
    await session.execute(
        update(Row)
        .where(Row.thread_id.in_(conversations), Row.requester_id == requester_id, Row.service_id == entry.id, Row.scope == "personal", Row.state.in_(("open", "sending")), Row.remote_tool.not_in(given))
        .values(state="held_back", answered_at=datetime.now(UTC), **ENDED)
        .execution_options(synchronize_session=False)
    )


async def _held_back(session: AsyncSession, synth_id: str | None, question: Mapping[str, Any]) -> bool:
    """Whether the asker keeps the question's tool from this synth. The grant stays as it is until the transaction ends."""
    from deerflow.mcp.service_connections import get_connection_store, given_tools, offered_tools

    store = get_connection_store()
    entry = store.catalog.entry(question["service_id"], "own") if store and synth_id and question["service_id"] and question["scope"] == "personal" else None
    if entry is None:
        return False
    found = (
        await session.execute(
            select(SynthConnectionGrantRow.choice, AgentInstanceRow.sharing)
            .join(ServiceConnectionRow, ServiceConnectionRow.id == SynthConnectionGrantRow.connection_id)
            .join(AgentInstanceRow, AgentInstanceRow.id == SynthConnectionGrantRow.agent_instance_id)
            .where(SynthConnectionGrantRow.agent_instance_id == synth_id, SynthConnectionGrantRow.user_id == question["requester_id"], ServiceConnectionRow.service_id == question["service_id"], ServiceConnectionRow.scope == "personal")
            .with_for_update(read=True, of=SynthConnectionGrantRow)
        )
    ).one_or_none()
    if found is None or found.choice == WITH:
        return False
    return question["remote_tool"] not in given_tools(entry, offered_tools(entry, "personal", shared_synth=found.sharing == "shared"), found.choice)


class ServiceQuestionRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def create(self, *, synth_id: str | None = None, **fields: Any) -> str | None:
        """A new open question, bound to the thread's current incarnation; ``None`` where the asker keeps the tool from the synth."""
        question_id = uuid.uuid4().hex
        incarnation = select(ThreadMetaRow.incarnation).where(ThreadMetaRow.thread_id == fields["thread_id"]).scalar_subquery()
        async with self._sf() as session:
            # Written before the choice is read: SQLite then lets nobody else save one.
            session.add(Row(id=question_id, state="open", incarnation=incarnation, created_at=datetime.now(UTC), **fields))
            await session.flush()
            if await _held_back(session, synth_id, fields):
                await session.rollback()
                return None
            await session.commit()
        return question_id

    async def get(self, question_id: str) -> dict[str, Any] | None:
        async with self._sf() as session:
            return _plain(await session.get(Row, question_id))

    async def claimed_by(self, run_id: str, *, synth_id: str | None = None) -> dict[str, Any] | None:
        """The question this run answers, ``sending``, or ``held_back`` if it ended meanwhile."""
        async with self._sf.begin() as session:
            row = (await session.execute(select(Row).where(Row.claim_run_id == run_id, Row.state.in_(("sending", "held_back"))))).scalar_one_or_none()
            question = _plain(row)
            if question is None or question["state"] == "held_back" or not await _held_back(session, synth_id, question):
                return question
            await session.execute(update(Row).where(Row.id == question["id"], Row.state == "sending").values(state="held_back", answered_at=datetime.now(UTC), **ENDED))
            return {**question, "state": "held_back"}

    async def finish(self, question_id: str, run_id: str, state: str) -> bool:
        """End a claimed question; its service text and state are erased. An answer that did go out counts, whatever was saved meanwhile."""
        states = ("sending", "held_back") if state == "answered" else ("sending",)
        async with self._sf.begin() as session:
            result = await session.execute(update(Row).where(Row.id == question_id, Row.claim_run_id == run_id, Row.state.in_(states)).values(state=state, answered_at=datetime.now(UTC), **ENDED))
            return result.rowcount == 1

    async def release(self, question_id: str, run_id: str) -> bool:
        """The answer could not be sent: the question is open again, as it was, unless it ended meanwhile."""
        async with self._sf.begin() as session:
            result = await session.execute(update(Row).where(Row.id == question_id, Row.claim_run_id == run_id, Row.state == "sending").values(state="open", claim_run_id=None, choice=None, choice_label=None, choice_kind=None))
            return result.rowcount == 1

    async def reopen_if_stale(self, question_id: str) -> None:
        """A row whose answering run is no longer active is ``open`` again.

        The answer may have reached the service; a second attempt repeats the
        stored state, which the service ties to a single decision.
        """
        active = exists().where(RunRow.run_id == Row.claim_run_id, RunRow.status.in_(("pending", "running")))
        async with self._sf.begin() as session:
            await session.execute(update(Row).where(Row.id == question_id, Row.state == "sending", ~active).values(state="open", claim_run_id=None, choice=None, choice_label=None, choice_kind=None))

    async def close_unanswered(self, thread_id: str, requester_id: str) -> int:
        """The asker wrote on: their open questions in the thread end, and nothing is sent."""
        async with self._sf.begin() as session:
            result = await session.execute(update(Row).where(Row.thread_id == thread_id, Row.requester_id == requester_id, Row.state == "open").values(state="not_answered", answered_at=datetime.now(UTC), **ENDED))
            return result.rowcount

    async def states(self, thread_id: str) -> dict[str, str]:
        async with self._sf() as session:
            return dict((await session.execute(select(Row.id, Row.state).where(Row.thread_id == thread_id))).all())

    async def delete_by_thread(self, thread_id: str) -> None:
        async with self._sf.begin() as session:
            await session.execute(delete(Row).where(Row.thread_id == thread_id))

    async def for_requester(self, user_id: str) -> list[dict[str, Any]]:
        """A person's own questions, for their data download; never the service's opaque state."""
        async with self._sf() as session:
            rows = (await session.execute(select(Row).where(Row.requester_id == user_id).order_by(Row.created_at))).scalars()
            return [{key: value for key, value in _plain(row).items() if key not in {"request_state", "connection_binding"}} for row in rows]
