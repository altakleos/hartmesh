"""Durable human requests. The only qualified source is a locked Work record.

No run admission or filesystem effects belong here. A reference never mounts data.
"""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import and_, select

from deerflow.access import synths as agent_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, AlreadyAnswered, NotGiver
from deerflow.agent_instances.human_input_contract import CreateRequest, RequestCommand, Respond
from deerflow.agent_instances.work import UNRESOLVED, _date
from deerflow.persistence.agent_instances.human_input import HumanInputEventRow, HumanInputReadRow, HumanInputRequestRow, HumanInputResponseRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.spaces.contract import PrincipalRef
from deerflow.utils.file_io import await_drained
from deerflow.utils.storable_text import without_nul


class HumanInput:
    def __init__(self, work):
        self.work = work
        self.agents = work.agents
        self._sf = work._sf

    async def _eligible(self, session, parent, user_id, *, owner=False):
        """Whether Telegram tells this person of the synth's assignments, or, with ``owner``, of its questions."""
        if not user_id or parent.status in {"provisioning", "deleted"}:
            return False
        try:
            await self.agents._human(PrincipalRef("human", user_id), session=session)
        except AgentDenied:
            return False
        held = await agent_access.access(session, parent.id, user_id)
        return agent_access.manages(held) if owner else held is not None

    @staticmethod
    def _source_current(row, work):
        if row.assignment_revision != work.assignment_revision:
            return False
        if row.purpose == "review":
            return work.status == "submitted" and work.outcome_id == row.basis_id and (work.outcome or {}).get("evidence_revision") == row.basis_revision
        return work.status == "blocked" and (work.blocker or {}).get("id") == row.basis_id and (work.blocker or {}).get("revision") == row.basis_revision

    @staticmethod
    async def _holds(session, actor, parent, work) -> bool:
        """Whether this person has the task in hand. Until scheduled tasks are ready the synth's owner has them all."""
        if not timed_tasks.SYNTH_TASKS_READY:
            return await agent_access.owner(session, parent.id, actor.subject_id)
        return work.id in await task_access.held_by(session, [work.id], actor.subject_id)

    @staticmethod
    async def _answered_first(session, request_ids) -> dict[str, str]:
        """Who answered each of these questions for information first. "I can't answer" is none."""
        if not timed_tasks.SYNTH_TASKS_READY:
            return {}
        row, response = HumanInputRequestRow, HumanInputResponseRow
        query = select(row.id, response.actor_id).join(response, and_(response.request_id == row.id, response.request_revision == row.request_revision))
        query = query.where(row.id.in_(request_ids), row.purpose == "information", response.disposition == "supplied")
        found = (await session.execute(query.order_by(response.created_at.desc(), response.id.desc()))).tuples().all()
        return dict(found)

    async def _project(self, session, actor, parent, work, row, *, can_write=True):
        """A question goes to whoever has the task in hand when it is read, and one of an open task to everybody; everyone who reads the task reads it."""
        return (await self._project_all(session, actor, [(row, parent, work)], can_write=can_write))[0]

    async def _project_all(self, session, actor, found, *, can_write) -> list[dict]:
        """``_project`` of each of these rows, in the same few queries for all."""
        values = await self._with_sources(session, actor, found, can_write=can_write)
        return await self.work._redact_all(session, actor, [(parent, value) for (_row, parent, _work), value in zip(found, values, strict=True)])

    async def _with_sources(self, session, actor, found, *, can_write) -> list[dict]:
        """``_project_all`` before it hides the files that the person may not read: never to be answered like this."""
        if not found:
            return []
        held = await task_access.held_by(session, {work.id for _row, _parent, work in found}, actor.subject_id) if timed_tasks.SYNTH_TASKS_READY else self._of_the_owner(actor, found)
        values = await self._unredacted(session, actor, found, can_write=can_write, whose={}, held=held)
        # Last: access that ends in between must not leave a question that is the reader's own and not in their hands.
        whose = await self._whose(session, actor, found)
        return [value | whose.get(work.id, {}) for value, (_row, _parent, work) in zip(values, found, strict=True)]

    def _values(self, actor, parent, work, row, *, can_write, holds, first, read_revision, gone):
        """All of a question, for somebody who reads the task; its sources are still to be redacted.

        For what is ``gone`` nobody can use an answer. ``first`` is who answered
        it already: whoever has the task in hand adds only to their own answer.
        """
        recovers = can_write and holds
        current = can_write and row.state != "closed" and self._source_current(row, work) and (row.purpose == "review" or work.id not in gone)
        if holds:
            answers = decides = current and first in {None, actor.subject_id}
        else:
            asked = current and timed_tasks.SYNTH_TASKS_READY and row.state == "pending"
            answers, decides = asked and row.purpose == "information", asked and row.purpose == "decision"
        values = {c.name: _date(v) if isinstance(v, datetime) else v for c in row.__table__.columns if c.name != "recipient_id" and (v := getattr(row, c.name)) is not None}
        return {
            **values,
            **self._earlier_fields(parent, answers, decides),
            "waits": bool(current and holds or answers or decides),
            "closed_reason": row.closed_reason,
            "instance_name": parent.name,
            "work_objective": work.objective,
            "read_revision": read_revision,
            "can_recover_response": bool(recovers),
            "can_recover_management": bool(recovers),
            "can_answer": bool(answers),
            "can_decide": bool(decides),
            "execution_available": False,
            "assessment_available": False,
        }

    async def without_sources(self, session, actor, found, *, can_write):
        """These rows of ``visible`` as a list shows them, in one query for all. Each names its files where it is read alone."""
        whose = await self._whose(session, actor, found)
        held = {work_id for work_id, stands in whose.items() if stands["mine"] is not None} if timed_tasks.SYNTH_TASKS_READY else self._of_the_owner(actor, found)
        return [{key: kept for key, kept in value.items() if key != "sources"} for value in await self._unredacted(session, actor, found, can_write=can_write, whose=whose, held=held)]

    @staticmethod
    async def _whose(session, actor, found) -> dict[str, dict]:
        return await task_access.whose(session, {work.id for _row, _parent, work in found}, actor.subject_id) if timed_tasks.SYNTH_TASKS_READY else {}

    @staticmethod
    def _of_the_owner(actor, found) -> set[str]:
        """Until scheduled tasks are ready the synth's owner has them all in hand."""
        return {work.id for _row, parent, work in found if agent_access.owned_by(parent, actor.subject_id)}

    async def _unredacted(self, session, actor, found, *, can_write, whose, held) -> list[dict]:
        read = HumanInputReadRow
        reads = select(read.request_id, read.revision).where(read.actor_id == actor.subject_id, read.request_id.in_([row.id for row, *_ in found]))
        seen = {request_id: revision for request_id, revision in await session.execute(reads)}
        gone = await timed_tasks.gone_on(session, {work.id for row, _parent, work in found if row.state != "closed"})
        first = await self._answered_first(session, [row.id for row, *_ in found])
        return [self._values(actor, parent, work, row, can_write=can_write, holds=work.id in held, first=first.get(row.id), read_revision=seen.get(row.id, 0), gone=gone) | whose.get(work.id, {}) for row, parent, work in found]

    @staticmethod
    def _earlier_fields(parent, answers, decides):
        """What the Telegram cards still read of a question, in the words they know. No route returns it."""
        return {"recipient_id": parent.owner_id, "needs_routing": False, "can_respond": bool(answers), "can_manage": bool(decides)}

    @staticmethod
    def public(value):
        """A question as the routes return it: who it goes to follows from the task, and is not a field of it."""
        return {key: kept for key, kept in value.items() if key not in {"recipient_id", "needs_routing", "can_respond", "can_manage", "waits"}}

    @staticmethod
    def _bucket(value, row):
        """The person's list that a question is on: waiting for a reply, or answered and not checked yet."""
        return row.state if value["waits"] and row.state in {"pending", "answered"} else None

    async def _lookup(self, session, actor, request_id, *, in_hand=False, lock=False):
        candidate = await session.get(HumanInputRequestRow, request_id)
        if candidate is None:
            raise AgentDenied("Request is unavailable")
        parent, view = await self.work._parent(session, actor, candidate.instance_id, lock=lock)
        if not await task_access.may_read(session, candidate.work_id, actor.subject_id):
            raise AgentDenied("Request is unavailable")
        if in_hand:
            # Only now: being told whose it is would say that there is such a question.
            await self.work._require_in_hand(session, actor, view, candidate.work_id)
        work = await self.work._row(session, parent.id, candidate.work_id, reader=actor, lock=lock)
        # The parent lock serializes all writes, including legacy Work commands.
        row = (await session.execute(select(HumanInputRequestRow).where(HumanInputRequestRow.id == request_id).execution_options(populate_existing=True))).scalar_one()
        return parent, work, row

    async def get(self, *, actor, request_id, can_write=True):
        async with self._sf() as session:
            parent, work, row = await self._lookup(session, actor, request_id)
            return await self._project(session, actor, parent, work, row, can_write=can_write)

    @staticmethod
    def visible(actor):
        """The questions of every task the person reads, newest first."""
        return (
            select(HumanInputRequestRow, AgentInstanceRow, AgentWorkRow)
            .join(AgentInstanceRow, AgentInstanceRow.id == HumanInputRequestRow.instance_id)
            .join(AgentWorkRow, AgentWorkRow.id == HumanInputRequestRow.work_id)
            .where(task_access.reads(actor.subject_id), AgentInstanceRow.status.not_in(("provisioning", "deleted")))
            .order_by(HumanInputRequestRow.updated_at.desc(), HumanInputRequestRow.id.desc())
        )

    async def list(self, *, actor, view="pending", instance_id=None, work_id=None, limit=50, offset=0, can_write=True):
        self.work._pagination(limit, offset)
        if view not in {"pending", "answered", "all"}:
            raise ValueError("Unknown Attention view")
        await self.agents._human(actor)
        async with self._sf() as session:
            query = self.visible(actor)
            if instance_id is not None:
                query = query.where(HumanInputRequestRow.instance_id == instance_id)
            if work_id is not None:
                query = query.where(HumanInputRequestRow.work_id == work_id)
            if view != "all":
                query = query.where(HumanInputRequestRow.state != "closed")
            counts = {"pending": 0, "answered": 0}
            page, matched = [], 0
            # Stream SQL-visible candidates; apply who may answer BEFORE counting/paging.
            stream = await session.stream(query.execution_options(yield_per=100))
            async for found in stream.partitions():
                for (row, parent, _work), value in zip(found, await self._with_sources(session, actor, found, can_write=can_write), strict=True):
                    bucket = self._bucket(value, row)
                    if bucket:
                        counts[bucket] += 1
                    if view == "all" or bucket == view:
                        if offset <= matched < offset + limit:
                            page.append((parent, value))
                        matched += 1
            return {"requests": await self.work._redact_all(session, actor, page), "counts": counts, "has_more": matched > offset + limit, "execution_available": False}

    async def list_page(self, *, actor, view, instance_id, limit=100, cursor=None, as_of=None, can_write=True, work_ids=None):
        """Fill an authorized page across bounded SQL batches of stable keys. ``work_ids`` reads only the questions of those assignments."""
        from deerflow.agent_instances.paging import PageCursor, stored_time

        if type(can_write) is not bool:
            raise ValueError("Invalid write projection")
        if view not in {"pending", "answered", "all"}:
            raise ValueError("Unknown Attention view")
        basis = PageCursor.read(actor=actor, instance=instance_id, view="requests:" + view + (":write" if can_write else ":read"), limit=limit, cursor=cursor, as_of=as_of)

        async def read():
            await self.agents._human(actor)
            async with self._sf() as session:
                await self.work._parent(session, actor, instance_id)
                scan, found = basis, []
                while len(found) <= limit:
                    query = (
                        select(HumanInputRequestRow, AgentInstanceRow, AgentWorkRow)
                        .join(AgentInstanceRow, AgentInstanceRow.id == HumanInputRequestRow.instance_id)
                        .join(AgentWorkRow, AgentWorkRow.id == HumanInputRequestRow.work_id)
                        .where(
                            HumanInputRequestRow.instance_id == instance_id,
                            task_access.reads(actor.subject_id),
                            AgentInstanceRow.status.not_in(("provisioning", "deleted")),
                            *scan.where(HumanInputRequestRow),
                        )
                        .order_by(HumanInputRequestRow.created_at, HumanInputRequestRow.id)
                        .limit(100)
                    )
                    if work_ids is not None:
                        query = query.where(HumanInputRequestRow.work_id.in_(work_ids))
                    rows = list((await session.execute(query)).all())
                    for (row, _parent, _work), value in zip(rows, await self._project_all(session, actor, rows, can_write=can_write), strict=True):
                        if view == "all" or self._bucket(value, row) == view:
                            found.append((value, row))
                            if len(found) > limit:
                                break
                    if len(found) > limit or len(rows) < 100:
                        break
                    last = rows[-1][0]
                    scan = PageCursor(basis.actor, basis.instance, basis.view, basis.as_of, (stored_time(last.created_at), last.id))
                return {"items": [value for value, _row in found[:limit]], "next_cursor": basis.next(found[limit - 1][1]) if len(found) > limit else None}

        return await await_drained(read())

    async def responses(self, *, actor, request_id, limit=50, offset=0):
        self.work._pagination(limit, offset)
        async with self._sf() as session:
            parent, _, _ = await self._lookup(session, actor, request_id)
            rows = (
                (await session.execute(select(HumanInputResponseRow).where(HumanInputResponseRow.request_id == request_id).order_by(HumanInputResponseRow.created_at, HumanInputResponseRow.id).limit(limit + 1).offset(offset)))
                .scalars()
                .all()
            )
            values = [{c.name: _date(v) if isinstance(v, datetime) else v for c in row.__table__.columns if (v := getattr(row, c.name)) is not None} | {"actor_kind": "human"} for row in rows[:limit]]
            return {"responses": await self.work._redact(session, actor, parent, values), "has_more": len(rows) > limit}

    async def history(self, *, actor, request_id, limit=50, offset=0):
        self.work._pagination(limit, offset)
        async with self._sf() as session:
            parent, _, _ = await self._lookup(session, actor, request_id)
            rows = (await session.execute(select(HumanInputEventRow).where(HumanInputEventRow.request_id == request_id).order_by(HumanInputEventRow.revision.desc()).limit(limit + 1).offset(offset))).scalars().all()
            return {
                "events": await self.work._redact(
                    session, actor, parent, [{"id": r.id, "actor_id": r.actor_id, "actor_kind": r.actor_kind, "action": r.action, "revision": r.revision, "request": r.request, "created_at": _date(r.created_at)} for r in rows[:limit]]
                ),
                "has_more": len(rows) > limit,
            }

    async def _receipt(self, session, actor, instance_id, request, request_id=None, work_id=None):
        event = (await session.execute(select(HumanInputEventRow).where(HumanInputEventRow.instance_id == instance_id, HumanInputEventRow.operation_id == request.operation_id))).scalar_one_or_none()
        if event is None:
            if await session.scalar(select(AgentWorkEventRow.id).where(AgentWorkEventRow.instance_id == instance_id, AgentWorkEventRow.operation_id == request.operation_id)):
                raise AgentConflict("Operation identity belongs to another Work command")
            return None
        if event.actor_kind != "human" or event.actor_id != actor.subject_id or event.request != request.model_dump(mode="json", exclude_unset=True) or (request_id and event.request_id != request_id):
            raise AgentConflict("Operation identity belongs to another actor or request")
        parent, work, row = await self._lookup(session, actor, event.request_id)
        if work_id is not None and work.id != work_id:
            raise AgentConflict("Operation identity belongs to another Work")
        return {**await self._project(session, actor, parent, work, row), "receipt": event.receipt}

    async def _event(self, session, actor, row, request, action, response_id=None):
        receipt = {"operation_id": request.operation_id, "request_id": row.id, "revision": row.revision, "request_revision": row.request_revision, "actor_id": actor.subject_id, "actor_kind": "human", "response_id": response_id}
        session.add(
            HumanInputEventRow(
                id=uuid4().hex,
                instance_id=row.instance_id,
                request_id=row.id,
                actor_id=actor.subject_id,
                operation_id=request.operation_id,
                action=action,
                revision=row.revision,
                request=request.model_dump(mode="json", exclude_unset=True),
                receipt=receipt,
            )
        )
        await session.flush()
        return receipt

    @staticmethod
    def _advance(row):
        if row.revision >= 2147483647:
            raise AgentConflict("Request revision exhausted")
        row.revision += 1
        row.updated_at = datetime.now(UTC)

    async def _mutable_work(self, session, parent, work, *, responding=False):
        if not responding and await session.scalar(select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.work_id == work.id, AgentWorkAttemptRow.status.in_(UNRESOLVED))):
            raise AgentConflict("An unresolved attempt requires host reconciliation")
        await self.work._validate_snapshot(session, self.work._snapshot(work))
        if work.revision >= 2147483647:
            raise AgentConflict("Work revision exhausted")

    async def create(self, *, actor, instance_id, work_id, request: CreateRequest):
        request = CreateRequest.model_validate(request.model_dump(exclude_unset=True))

        async def perform():
            async with self._sf() as session, session.begin():
                await self.agents._reserve_writer(session)
                await self.work._lock_sources(session, request.sources)
                parent, view = await self.work._parent(session, actor, instance_id, owner=not timed_tasks.SYNTH_TASKS_READY, lock=True)
                work = await self.work._row(session, instance_id, work_id, reader=actor, lock=True)
                await self.work._require_in_hand(session, actor, view, work_id)
                receipt = await self._receipt(session, actor, instance_id, request, work_id=work_id)
                if receipt is not None:
                    return receipt
                await self._mutable_work(session, parent, work)
                await self.work.require_active(session, parent)
                if work.definition_revision != parent.definition_revision:
                    raise AgentConflict("New requests require a reconciled task")
                if await session.scalar(select(AgentLifecycleRow.operation_id).where(AgentLifecycleRow.instance_id == instance_id, AgentLifecycleRow.phase == "pending")):
                    raise AgentConflict("Resolve the pending lifecycle operation first")
                if (work.revision, work.assignment_revision) != (request.expected_work_revision, request.expected_assignment_revision):
                    raise AgentConflict("Work changed; reload before requesting input")
                if request.purpose != "review":
                    await timed_tasks.require_newest(session, work.id)
                if await session.scalar(select(HumanInputRequestRow.id).where(HumanInputRequestRow.work_id == work.id, HumanInputRequestRow.state != "closed")):
                    raise AgentConflict("This Work already has a live request; withdraw or change its scope first")
                await self.work._admit_sources(session, actor, parent, request.sources)
                if request.purpose == "review":
                    if work.status != "submitted" or work.review_state != "pending" or not work.outcome:
                        raise AgentConflict("Review requires a canonical submitted outcome")
                    basis_id, basis_revision = work.outcome_id, work.outcome["evidence_revision"]
                else:
                    if work.status != "open":
                        raise AgentConflict("A new blocking request requires open Work")
                    basis_id, basis_revision = uuid4().hex, 1
                    work.blocker = {
                        "id": basis_id,
                        "revision": 1,
                        "assignment_revision": work.assignment_revision,
                        "kind": request.purpose,
                        "question": request.question,
                        "sources": [s.model_dump() for s in request.sources],
                        "resolution": None,
                    }
                    work.status = "blocked"
                row = HumanInputRequestRow(
                    id=uuid4().hex,
                    source_kind="work",
                    instance_id=instance_id,
                    work_id=work_id,
                    assignment_revision=work.assignment_revision,
                    basis_id=basis_id,
                    basis_revision=basis_revision,
                    creator_id=actor.subject_id,
                    revision=1,
                    request_revision=1,
                    purpose=request.purpose,
                    question=request.question,
                    reason=request.reason,
                    expected_response=request.expected_response,
                    choices=request.choices,
                    sources=[s.model_dump() for s in request.sources],
                    state="pending",
                )
                session.add(row)
                work.revision += 1
                work.updated_at = datetime.now(UTC)
                await self.work._event(session, actor, work, request, "request_input")
                receipt = await self._event(session, actor, row, request, "create")
                return {**await self._project(session, actor, parent, work, row), "receipt": receipt}

        return await await_drained(perform())

    async def _require_first(self, session, actor, parent, work, row, request):
        """The first answer counts, also once the work has gone on with it. Who only reads the task answers what it asks, and nothing else."""
        holds = await self._holds(session, actor, parent, work)
        if row.request_revision == request.expected_request_revision and row.closed_reason != "withdrawn":
            self._refuse_later(actor, holds, (await self._answered_first(session, [row.id])).get(row.id))
        if not holds and (row.purpose != "information" or request.disposition != "supplied"):
            raise NotGiver

    async def require_may_answer(self, session, actor, parent, work, basis):
        """The same for an answer given as a command on the task: a decision, which closes its question.

        A question from before there were requests names none. The synth's
        owner answers it as well as whoever has the task in hand;
        ``work_transition`` refuses that way for any other question.
        """
        holds = await self._holds(session, actor, parent, work)
        if basis is None:
            if not holds and not agent_access.owned_by(parent, actor.subject_id):
                raise NotGiver
            return
        row = await session.get(HumanInputRequestRow, basis.id)
        if row is not None and (row.work_id, row.purpose, row.request_revision) == (work.id, "decision", basis.request_revision):
            event = HumanInputEventRow
            self._refuse_later(actor, holds, await session.scalar(select(event.actor_id).where(event.request_id == row.id, event.action == "decide")))
        elif not holds:
            raise NotGiver

    @staticmethod
    def _refuse_later(actor, holds, first):
        if first is not None and not (holds and first == actor.subject_id):
            raise AlreadyAnswered(first)

    async def respond(self, *, actor, request_id, request: Respond, admission=None):
        request = Respond.model_validate(request.model_dump(exclude_unset=True))

        async def perform():
            async with self._sf() as session, session.begin():
                await self.agents._reserve_writer(session)
                await self.work._lock_sources(session, request.sources)
                parent, work, row = await self._lookup(session, actor, request_id, in_hand=not timed_tasks.SYNTH_TASKS_READY, lock=True)
                receipt = await self._receipt(session, actor, parent.id, request, request_id)
                if receipt is not None:
                    return receipt
                if timed_tasks.SYNTH_TASKS_READY:
                    await self._require_first(session, actor, parent, work, row, request)
                if admission is not None:
                    await admission(session)
                if row.state == "closed" or not self._source_current(row, work) or (row.request_revision, row.assignment_revision) != (request.expected_request_revision, request.expected_assignment_revision):
                    raise AgentConflict("The request changed; reload before replying")
                if row.purpose != "review":
                    # Only "Resume" brings an answer to the synth.
                    await timed_tasks.require_newest(session, work.id)
                await self._mutable_work(session, parent, work, responding=True)
                await self.work._admit_sources(session, actor, parent, request.sources)
                if request.choice is not None and without_nul(request.choice) not in map(without_nul, row.choices):
                    raise AgentConflict("Choice is not offered by this request")
                ids = await self._response_ids(session, row.id)
                if len(ids) >= 200:
                    raise AgentConflict("Response limit reached; the owner must revise the request")
                response = HumanInputResponseRow(
                    id=uuid4().hex,
                    request_id=row.id,
                    actor_id=actor.subject_id,
                    request_revision=row.request_revision,
                    assignment_revision=row.assignment_revision,
                    disposition=request.disposition,
                    text=request.text,
                    choice=request.choice,
                    sources=[s.model_dump() for s in request.sources],
                )
                session.add(response)
                if row.purpose == "information" and request.disposition == "supplied":
                    row.state = "answered"
                self._advance(row)
                work.revision += 1
                work.updated_at = datetime.now(UTC)
                await self.work._event(session, actor, work, request, "human_response")
                receipt = await self._event(session, actor, row, request, "respond", response.id)
                result = {**await self._project(session, actor, parent, work, row), "receipt": receipt}
                if admission is not None:
                    await admission(session)
                return result

        return await await_drained(perform())

    @staticmethod
    async def _response_ids(session, request_id):
        return list((await session.scalars(select(HumanInputResponseRow.id).where(HumanInputResponseRow.request_id == request_id).order_by(HumanInputResponseRow.id))).all())

    async def command(self, *, actor, request_id, request: RequestCommand, admission=None):
        request = RequestCommand.model_validate(request.model_dump(exclude_unset=True))

        async def perform():
            async with self._sf() as session, session.begin():
                await self.agents._reserve_writer(session)
                parent, work, row = await self._lookup(session, actor, request_id, in_hand=True, lock=True)
                receipt = await self._receipt(session, actor, parent.id, request, request_id)
                if receipt is not None:
                    return receipt
                if admission is not None:
                    await admission(session)
                if row.state == "closed" or not self._source_current(row, work) or (row.revision, row.request_revision) != (request.expected_revision, request.expected_request_revision):
                    raise AgentConflict("The request changed; reload before acting")
                await self._mutable_work(session, parent, work)
                if sorted(request.response_ids) != await self._response_ids(session, row.id):
                    raise AgentConflict("Responses changed; review them before withdrawal")
                if row.purpose == "review":
                    raise AgentConflict("Use Changes requested or Cancel on the submitted Work")
                row.state, row.closed_reason = "closed", "withdrawn"
                work.blocker, work.status = None, "open"
                self._advance(row)
                work.revision += 1
                work.updated_at = datetime.now(UTC)
                await self.work._event(session, actor, work, request, "request_" + request.action)
                receipt = await self._event(session, actor, row, request, request.action)
                result = {**await self._project(session, actor, parent, work, row), "receipt": receipt}
                if admission is not None:
                    await admission(session)
                return result

        return await await_drained(perform())

    async def mark_read(self, *, actor, request_id, revision):
        if type(revision) is not int or not 1 <= revision <= 2147483647:
            raise ValueError("Invalid read revision")
        async with self._sf() as session, session.begin():
            await self.agents._reserve_writer(session)
            _, _, row = await self._lookup(session, actor, request_id, lock=True)
            if revision > row.revision:
                raise AgentConflict("Cannot mark unseen future content read")
            read = await session.get(HumanInputReadRow, (row.id, actor.subject_id))
            if read:
                read.revision = max(read.revision, revision)
            else:
                session.add(HumanInputReadRow(request_id=row.id, actor_id=actor.subject_id, revision=revision))
        return {"request_id": request_id, "read_revision": max(read.revision if read else 0, revision)}

    @staticmethod
    async def decision_sources(session, work):
        request_id = await session.scalar(select(HumanInputRequestRow.id).where(HumanInputRequestRow.work_id == work.id, HumanInputRequestRow.state != "closed"))
        if not request_id:
            return []
        rows = (await session.scalars(select(HumanInputResponseRow).where(HumanInputResponseRow.request_id == request_id).order_by(HumanInputResponseRow.id))).all()
        return [source for row in rows for source in row.sources]

    async def work_transition(self, session, actor, work, command):
        """Called inside every canonical Work command before applying its transition."""
        row = await session.scalar(select(HumanInputRequestRow).where(HumanInputRequestRow.work_id == work.id, HumanInputRequestRow.state != "closed"))
        if row is None:
            if command.request_basis is not None:
                raise AgentConflict("Linked request is no longer current")
            return
        if command.action == "input":
            raise AgentConflict("Reply through the linked human-input request")
        if command.action in {"decide", "accept"}:
            basis = command.request_basis
            if (
                not basis
                or (basis.id, basis.revision, basis.request_revision) != (row.id, row.revision, row.request_revision)
                or sorted(basis.response_ids) != await self._response_ids(session, row.id)
                or not self._source_current(row, work)
            ):
                raise AgentConflict("Review the current request and all responses before deciding")
            if (command.action, row.purpose) not in {("decide", "decision"), ("accept", "review")}:
                raise AgentConflict("This request requires a different canonical action")
            reason = "resolved"
        elif command.action in {"edit", "reconcile_mandate", "reopen", "changes_requested"}:
            reason = "superseded"
        elif command.action == "cancel":
            reason = "withdrawn"
        else:
            return
        row.state, row.closed_reason = "closed", reason
        self._advance(row)
        await self._event(session, actor, row, command, command.action)
