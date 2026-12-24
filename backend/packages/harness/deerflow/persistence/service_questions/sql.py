"""The store of service questions. Only the run path and the Gateway's routes read it.

An answer moves its row from ``open`` to ``sending`` inside the transaction
that inserts the run carrying it (``claim_in_admission``). That claim is the
single gate on delivery: regenerating, editing or rolling back a conversation
finds no ``open`` row and delivers nothing. A row a dead or stopped run left in
``sending`` is ``open`` again once that run is no longer active.

An open question keeps in ``answered_at`` when an earlier answer other than a
refusal may have reached the service. Only an approval that the service accepts
settles what that one did. However else the question ends, it is ``unknown``:
nobody can say that nothing was done.

Where the person has kept the tool from the synth, the question is over and
opens no more. Whoever saves that choice ends the waiting questions in the same
transaction, after the grant row; ``create`` locks that row too, so a question
arriving meanwhile is either ended or never stored. The same holds for the
company's connection: an administrator's choice is in its row, and the synth's
row is locked while its owner's is written to the extensions file. One whose
answer is on its way is ``stopping`` until its run knows what became of it:
``held_back`` where nothing was done, or ``unknown`` as above.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, NamedTuple

from sqlalchemy import and_, case, delete, exists, false, not_, null, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from deerflow.config import synth_start
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentInstanceRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.service_connections.model import WITH, ServiceConnectionRow, SynthConnectionGrantRow
from deerflow.persistence.service_questions.model import ServiceQuestionRow as Row
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.utils.file_io import run_file_io

ENDED = {"form": None, "request_state": None}
CLAIMED = ("sending", "stopping")
APPROVALS = ("once", "always")
_ANSWERING = exists().where(RunRow.run_id == Row.claim_run_id, RunRow.status.in_(("pending", "running")))
# A refusal does nothing, whether it arrived or not.
_REFUSES = Row.choice_kind == "decline"


class ServiceQuestionClaim(NamedTuple):
    """An admitted answer, applied when its run is inserted."""

    question_id: str
    thread_id: str
    requester_id: str
    choice: str
    choice_label: str
    choice_kind: str


def _over(sent: bool = False) -> dict[str, Any]:
    """What a question becomes that the person's choice ends. ``sent``: the service may have read the answer it holds."""
    earlier = Row.answered_at.is_not(None)
    return {"state": case((or_(earlier, not_(_REFUSES)) if sent else earlier, "unknown"), else_="held_back"), "answered_at": datetime.now(UTC), **ENDED}


def _over_if(ends: Any, sent: bool = False, **others: Any) -> dict[str, Any]:
    """Values that end the rows where ``ends`` holds and set ``others`` on the rest.

    One statement for both: a row that changed from one kind to the other between
    two would be missed by both.
    """
    over = _over(sent)

    def value(values: dict[str, Any], name: str) -> Any:
        return getattr(Row, name) if name not in values else null() if values[name] is None else values[name]

    return {name: case((ends, value(over, name)), else_=value(others, name)) for name in {**over, **others}}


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


def _ending(entry: Any, scope: str, offered: Any, choice: str | None, *which: Any, held_by: str | None = None) -> Any:
    from deerflow.mcp.service_connections import given_tools

    return (
        update(Row)
        .where(*which, Row.service_id == entry.id, Row.scope == scope, Row.state.in_(("open", "sending")), Row.remote_tool.not_in(given_tools(entry, offered, choice)))
        .values(**_over_if(Row.state == "open", state="stopping"), held_by=held_by)
        .execution_options(synchronize_session=False)
    )


def _conversations(synth_id: str) -> Any:
    return Row.thread_id.in_(select(AgentConversationRow.thread_id).where(AgentConversationRow.instance_id == synth_id))


async def end_held_back(session: AsyncSession, synth: AgentInstanceRow, requester_id: str, entry: Any, choice: str | None) -> None:
    """End what waits for this person in the synth's conversations and the saved ``choice`` keeps from it. Call it after the grant is written."""
    from deerflow.mcp.service_connections import offered_tools

    if choice != WITH:
        offered = offered_tools(entry, "personal", shared_synth=synth.sharing == "shared")
        await session.execute(_ending(entry, "personal", offered, choice, _conversations(synth.id), Row.requester_id == requester_id))


def ending_for_company(entry: Any, choice: str | None, *, synth_id: str | None = None) -> Any:
    """The statement that ends what waits for anybody and the saved ``choice`` keeps back, or None.

    An administrator's choice ends it in every conversation, an owner's in the
    synth's. Run it in the transaction that holds the connection's row or the
    synth's, after the choice is saved.
    """
    from deerflow.mcp.service_connections import offered_tools

    if choice == WITH:
        return None
    offered = offered_tools(entry, "company")
    return _ending(entry, "company", offered, choice, _conversations(synth_id), held_by="synth") if synth_id else _ending(entry, "company", offered, choice, held_by="company")


def _owners_choice(synth_id: str, row_id: str) -> str | None:
    """What the synth's owner leaves of the company's connection. Where it is not given, or the file cannot be read, the call itself is refused."""
    from deerflow.agent_instances.connections import given_choice
    from deerflow.agent_instances.contract import AgentConflict

    try:
        return given_choice(synth_id, row_id)
    except (AgentConflict, OSError, ValueError, RuntimeError):
        return WITH


async def _companys_held_back(session: AsyncSession, entry: Any, synth_id: str | None, question: Mapping[str, Any]) -> dict[str, Any] | None:
    """The same for the company's connection. Its row and the synth's stay as they are, and with them what both may save."""
    from deerflow.mcp.service_connections import given_tools, offered_tools

    if synth_id:
        await session.execute(select(AgentInstanceRow.id).where(AgentInstanceRow.id == synth_id).with_for_update(read=True))
    companys = select(ServiceConnectionRow.id, ServiceConnectionRow.choice).where(ServiceConnectionRow.service_id == entry.id, ServiceConnectionRow.scope == "company")
    found = (await session.execute(companys.with_for_update(read=True))).one_or_none()
    if found is None:
        return None
    offered = offered_tools(entry, "company")

    def kept(choice: str | None) -> bool:
        return choice != WITH and question["remote_tool"] not in given_tools(entry, offered, choice)

    if kept(found.choice):
        return {"held_by": "company"}
    return {"held_by": "synth"} if synth_id and kept(await run_file_io(_owners_choice, synth_id, found.id)) else None


async def _held_back(session: AsyncSession, synth_id: str | None, question: Mapping[str, Any]) -> dict[str, Any] | None:
    """What the row keeps of the choice that keeps the question's tool from who asked for it, or None. What was chosen stays as it is until the transaction ends."""
    from deerflow.mcp.service_connections import get_connection_store, given_tools, offered_tools

    store = get_connection_store()
    entry = store.catalog.entry(question["service_id"], "own") if store and question["service_id"] else None
    if entry is None:
        return None
    if question["scope"] == "company":
        # Closed, nobody can have chosen, and nothing more is read or locked than before.
        return await _companys_held_back(session, entry, synth_id, question) if synth_start.SYNTH_START_READY else None
    if question["scope"] != "personal" or not synth_id:
        return None
    found = (
        await session.execute(
            select(SynthConnectionGrantRow.choice, AgentInstanceRow.sharing)
            .join(ServiceConnectionRow, ServiceConnectionRow.id == SynthConnectionGrantRow.connection_id)
            .join(AgentInstanceRow, AgentInstanceRow.id == SynthConnectionGrantRow.agent_instance_id)
            .where(SynthConnectionGrantRow.agent_instance_id == synth_id, SynthConnectionGrantRow.user_id == question["requester_id"], ServiceConnectionRow.service_id == question["service_id"], ServiceConnectionRow.scope == "personal")
            .with_for_update(read=True, of=SynthConnectionGrantRow)
        )
    ).one_or_none()
    if found is None or found.choice == WITH or question["remote_tool"] in given_tools(entry, offered_tools(entry, "personal", shared_synth=found.sharing == "shared"), found.choice):
        return None
    return {"held_by": None}  # Only the person can keep their own account back.


class ServiceQuestionRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def create(self, *, synth_id: str | None = None, **fields: Any) -> str | None:
        """A new open question, bound to the thread's current incarnation; ``None`` where a choice keeps the tool back."""
        question_id = uuid.uuid4().hex
        incarnation = select(ThreadMetaRow.incarnation).where(ThreadMetaRow.thread_id == fields["thread_id"]).scalar_subquery()
        async with self._sf() as session:
            # Written before the choice is read: SQLite then lets nobody else save one.
            session.add(Row(id=question_id, state="open", incarnation=incarnation, created_at=datetime.now(UTC), **fields))
            await session.flush()
            if await _held_back(session, synth_id, fields) is not None:
                await session.rollback()
                return None
            await session.commit()
        return question_id

    async def get(self, question_id: str) -> dict[str, Any] | None:
        async with self._sf() as session:
            return _plain(await session.get(Row, question_id))

    async def claimed_by(self, run_id: str, *, synth_id: str | None = None) -> dict[str, Any] | None:
        """The question this run answers, ``sending``, or ended if a choice keeps its tool back by now. Ask before anything is sent."""
        async with self._sf.begin() as session:
            row = (await session.execute(select(Row).where(Row.claim_run_id == run_id, Row.state.in_(CLAIMED)))).scalar_one_or_none()
            question = _plain(row)
            if question is None:
                return None
            kept = {} if question["state"] == "stopping" else await _held_back(session, synth_id, question)
            if kept is None:
                return question
            # A choice saved in the moment before has marked the row itself, and says whose it was.
            marked = {name: case((Row.state == "stopping", getattr(Row, name)), else_=value) for name, value in kept.items()}
            await session.execute(update(Row).where(Row.id == question["id"], Row.state.in_(CLAIMED)).values(**_over(), **marked).execution_options(synchronize_session=False))
            return {**question, "state": "unknown" if question["answered_at"] else "held_back"}

    async def finish(self, question_id: str, run_id: str, state: str) -> bool:
        """End a claimed question as the service replied; its text and state are erased. What did happen counts, whatever was saved meanwhile.

        After a lost answer, only an accepted approval ends it as anything but ``unknown``.
        """
        settled = Row.choice_kind.in_(APPROVALS) if state == "answered" else false()
        lost = and_(Row.answered_at.is_not(None), not_(settled))
        kept = and_(Row.state == "stopping", state == "not_done")
        ended = case((lost, "unknown"), (kept, "held_back"), else_=state)
        async with self._sf.begin() as session:
            which = (Row.id == question_id, Row.claim_run_id == run_id, Row.state.in_(CLAIMED))
            result = await session.execute(update(Row).where(*which).values(state=ended, answered_at=datetime.now(UTC), **ENDED).execution_options(synchronize_session=False))
            return result.rowcount == 1

    async def release(self, question_id: str, run_id: str, *, sent: bool) -> str | None:
        """No reply came, so the question is open again as it was, unless the person ended it meanwhile. ``sent``: the service may have read the answer."""
        async with self._sf.begin() as session:
            await self._let_go(session, Row.id == question_id, Row.claim_run_id == run_id, sent=sent)
            return await session.scalar(select(Row.state).where(Row.id == question_id))

    @staticmethod
    async def _let_go(session: AsyncSession, *which: Any, sent: bool) -> None:
        earlier = {"answered_at": case((_REFUSES, Row.answered_at), else_=datetime.now(UTC))} if sent else {}
        again = {"state": "open", "claim_run_id": None, "choice": None, "choice_label": None, "choice_kind": None, **earlier}
        await session.execute(update(Row).where(*which, Row.state.in_(CLAIMED)).values(**_over_if(Row.state == "stopping", sent, **again)).execution_options(synchronize_session=False))

    async def reopen_if_stale(self, question_id: str) -> None:
        """A row whose answering run is no longer active is ``open`` again, or over if the person ended it meanwhile.

        The answer may have reached the service; a second attempt repeats the
        stored state, which the service ties to a single decision.
        """
        async with self._sf() as session:
            if not await session.scalar(select(Row.id).where(Row.id == question_id, Row.state.in_(CLAIMED), ~_ANSWERING)):
                return
        async with self._sf.begin() as session:
            await self._let_go(session, Row.id == question_id, ~_ANSWERING, sent=True)

    async def close_unanswered(self, thread_id: str, requester_id: str) -> int:
        """The asker wrote on: their open questions in the thread end, and nothing is sent."""
        theirs = (Row.thread_id == thread_id, Row.requester_id == requester_id)
        ended = case((Row.answered_at.is_not(None), "unknown"), else_="not_answered")
        async with self._sf.begin() as session:
            await self._let_go(session, *theirs, ~_ANSWERING, sent=True)
            result = await session.execute(update(Row).where(*theirs, Row.state == "open").values(state=ended, answered_at=datetime.now(UTC), **ENDED))
            return result.rowcount

    async def states(self, thread_id: str) -> dict[str, str]:
        """Each question's state, or ``refusing`` while the only answer that was ever on its way is a refusal."""
        refusing = and_(Row.state.in_(CLAIMED), _REFUSES, Row.answered_at.is_(None))
        async with self._sf() as session:
            return dict((await session.execute(select(Row.id, case((refusing, "refusing"), else_=Row.state)).where(Row.thread_id == thread_id))).all())

    async def delete_by_thread(self, thread_id: str) -> None:
        async with self._sf.begin() as session:
            await session.execute(delete(Row).where(Row.thread_id == thread_id))

    async def for_requester(self, user_id: str) -> list[dict[str, Any]]:
        """A person's own questions, for their data download; never the service's opaque state."""
        async with self._sf() as session:
            rows = (await session.execute(select(Row).where(Row.requester_id == user_id).order_by(Row.created_at))).scalars()
            # An open question's time is that of an attempt, not of an answer.
            return [{key: None if key == "answered_at" and row.state == "open" else value for key, value in _plain(row).items() if key not in {"request_state", "connection_binding"}} for row in rows]
