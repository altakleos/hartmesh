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
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, NamedTuple

from sqlalchemy import and_, case, delete, exists, false, not_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from deerflow.persistence.run.model import RunRow
from deerflow.persistence.service_questions.model import ServiceQuestionRow as Row
from deerflow.persistence.thread_meta.model import ThreadMetaRow

ENDED = {"form": None, "request_state": None}
APPROVALS = ("once", "always")
_ANSWERING = exists().where(RunRow.run_id == Row.claim_run_id, RunRow.status.in_(("pending", "running")))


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


class ServiceQuestionRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def create(self, **fields: Any) -> str:
        """A new open question, bound to the thread's current incarnation."""
        question_id = uuid.uuid4().hex
        async with self._sf.begin() as session:
            incarnation = await session.scalar(select(ThreadMetaRow.incarnation).where(ThreadMetaRow.thread_id == fields["thread_id"]))
            session.add(Row(id=question_id, state="open", incarnation=incarnation, created_at=datetime.now(UTC), **fields))
        return question_id

    async def get(self, question_id: str) -> dict[str, Any] | None:
        async with self._sf() as session:
            return _plain(await session.get(Row, question_id))

    async def claimed_by(self, run_id: str) -> dict[str, Any] | None:
        async with self._sf() as session:
            return _plain((await session.execute(select(Row).where(Row.claim_run_id == run_id, Row.state == "sending"))).scalar_one_or_none())

    async def finish(self, question_id: str, run_id: str, state: str) -> bool:
        """End a claimed question; its service text and state are erased. After a lost answer, only an accepted approval ends it as anything but ``unknown``."""
        settled = Row.choice_kind.in_(APPROVALS) if state == "answered" else false()
        ended = case((and_(Row.answered_at.is_not(None), not_(settled)), "unknown"), else_=state)
        async with self._sf.begin() as session:
            result = await session.execute(update(Row).where(Row.id == question_id, Row.claim_run_id == run_id, Row.state == "sending").values(state=ended, answered_at=datetime.now(UTC), **ENDED))
            return result.rowcount == 1

    async def release(self, question_id: str, run_id: str, *, sent: bool) -> None:
        """No reply came: the question is open again, as it was. ``sent``: the service may have read the answer."""
        async with self._sf.begin() as session:
            await self._let_go(session, Row.id == question_id, Row.claim_run_id == run_id, sent=sent)

    @staticmethod
    async def _let_go(session: AsyncSession, *which: Any, sent: bool) -> None:
        # A refusal does nothing, whether it arrived or not.
        earlier = {"answered_at": case((Row.choice_kind == "decline", Row.answered_at), else_=datetime.now(UTC))} if sent else {}
        await session.execute(update(Row).where(*which, Row.state == "sending").values(state="open", claim_run_id=None, choice=None, choice_label=None, choice_kind=None, **earlier).execution_options(synchronize_session=False))

    async def reopen_if_stale(self, question_id: str) -> None:
        """A row whose answering run is no longer active is ``open`` again.

        The answer may have reached the service; a second attempt repeats the
        stored state, which the service ties to a single decision.
        """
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
        async with self._sf() as session:
            return dict((await session.execute(select(Row.id, Row.state).where(Row.thread_id == thread_id))).all())

    async def delete_by_thread(self, thread_id: str) -> None:
        async with self._sf.begin() as session:
            await session.execute(delete(Row).where(Row.thread_id == thread_id))

    async def for_requester(self, user_id: str) -> list[dict[str, Any]]:
        """A person's own questions, for their data download; never the service's opaque state."""
        async with self._sf() as session:
            rows = (await session.execute(select(Row).where(Row.requester_id == user_id).order_by(Row.created_at))).scalars()
            # An open question's time is that of an attempt, not of an answer.
            return [{key: None if key == "answered_at" and row.state == "open" else value for key, value in _plain(row).items() if key not in {"request_state", "connection_binding"}} for row in rows]
