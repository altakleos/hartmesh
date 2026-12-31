"""Human-managed Work records, with no launch, worker or implicit completion path."""

from copy import deepcopy
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import and_, func, select
from sqlalchemy.orm import aliased

from deerflow.access import synths as agent_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks, work_files
from deerflow.agent_instances.contract import PRIVATE, AgentConflict, AgentDenied, NotGiver, Refusal, WorkRefused
from deerflow.agent_instances.conversations import AgentConversations
from deerflow.agent_instances.task_name import task_name
from deerflow.agent_instances.work_contract import AssignmentFields, DelegateWork, WorkBlocker, WorkCommand, WorkOutcome, WorkReview, WorkSource
from deerflow.config.work_policy import WorkPolicy
from deerflow.persistence.agent_instances.model import AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.spaces.model import SpaceGrantRow, SpaceRow
from deerflow.persistence.thread_meta.beginning import conversation_began
from deerflow.spaces.contract import Permission, PrincipalRef
from deerflow.utils.file_io import await_drained

UNRESOLVED = ("starting", "running", "stopping", "uncertain")
_UNREAD = object()
# What of an assignment only the synth's owner sets, whoever gave it.
_OWNERS = frozenset({"priority", "due_at", "review_required"})
# What somebody answers a synth with, and in whose hands the task was then: kept for the start that follows, told to nobody.
ANSWERS = frozenset({"human_response", "input", "decide"})
HELD_BY = "held_by"
# Whose an assignment is and what was opened of it is no part of its history.
_ASIDE = frozenset({"open_to_everyone", "giver_id", "news_from", "opened_key", "opened_by", "began_at"})


def _date(value):
    return value.replace(tzinfo=UTC).isoformat() if value.tzinfo is None else value.astimezone(UTC).isoformat()


class WorkRevisionConflict(AgentConflict):
    """The caller acted on an outdated work or assignment revision."""


class AgentWork:
    def __init__(self, agents):
        self.agents = agents
        self._sf = agents._sf

    async def _parent(self, session, actor, instance_id, *, owner=False, lock=False):
        query = select(AgentInstanceRow).where(AgentInstanceRow.id == instance_id)
        row = (await session.execute(query.with_for_update().execution_options(populate_existing=True) if lock else query)).scalar_one_or_none()
        await self.agents._human(actor, session=session)
        held = await agent_access.access(session, instance_id, actor.subject_id)
        if row is None or held is None or row.status == "provisioning":
            raise AgentDenied("Work requires current instance visibility", reason="not-visible")
        view = self.agents._view(row, held)
        if owner:
            await self.agents.require_owner(view, held, session)
        return row, view

    async def _require_in_hand(self, session, actor, view, work_id):
        """Refuse somebody who reads the assignment and does not have it in hand. Until scheduled tasks are ready the synth's owner has them all."""
        if not timed_tasks.SYNTH_TASKS_READY:
            await self.agents.require_owner(view, view.access, session)
        elif work_id not in await task_access.held_by(session, [work_id], actor.subject_id):
            raise NotGiver

    async def _require_may_stop(self, session, actor, view, attempt):
        """The synth's owner ends any work of it. Beside them whoever has the assignment in hand does, or until tasks are ready whoever started it."""
        if agent_access.manages(view.access) or (not timed_tasks.SYNTH_TASKS_READY and attempt.requester_id == actor.subject_id):
            return
        await self._require_in_hand(session, actor, view, attempt.work_id)

    async def parent_of_task(self, session, actor, instance_id, task_id):
        """The synth of a scheduled task, locked, for its owner. Whoever does not read the task is not told that it exists."""
        await self._parent(session, actor, instance_id, lock=True)
        if not await task_access.may_read_task(session, task_id, actor.subject_id):
            raise AgentDenied("Task is unavailable")
        return await self._parent(session, actor, instance_id, owner=True)

    async def _policy(self, session, parent) -> WorkPolicy:
        """The brief's rules for assignments. They are available without any, and ``enabled`` is not read."""
        snapshot = await self.agents._stored_definition(session, parent.definition_revision)
        from deerflow.config.agents_config import AgentConfig

        return AgentConfig.model_validate(snapshot.config).work_policy or WorkPolicy()

    async def require_active(self, session, parent):
        """Refuse to start or change work on a synth that is paused."""
        if parent.status == "active":
            return
        if parent.owner_id is None:
            doing = f"{parent.name} is paused and has no owner, so its tasks cannot start or change until an administrator assigns an owner who resumes it."
        else:
            doing = f"{parent.name} is paused, so its tasks cannot start or change until {await self.agents.directory.person_name(parent.owner_id, session)} resumes it."
        raise WorkRefused(doing, reason="agent-not-active")

    @staticmethod
    def _snapshot(row):
        return {column.name: _date(value) if isinstance(value, datetime) else deepcopy(value) for column in row.__table__.columns if column.name not in _ASIDE and (value := getattr(row, column.name)) is not None} | {
            "due_at": _date(row.due_at) if row.due_at else None,
            "responsibility": row.responsibility,
            "blocker": deepcopy(row.blocker),
            "outcome": deepcopy(row.outcome),
            "review": deepcopy(row.review),
        }

    async def _can_read_source(self, session, actor, source):
        return (await self._sources_read(session, actor, [source]))[0]

    async def _sources_read(self, session, actor, sources) -> list[bool]:
        """Whether this person reads each of these files, in the same few queries for one as for a page of them."""

        def valid(source):
            try:
                return WorkSource.model_validate(source)
            except ValueError:
                return None

        refs = [valid(source) for source in sources]
        named = {ref.space_id for ref in refs if ref is not None}
        if not named:
            return [False] * len(refs)
        spaces = {row.id: row for row in await session.scalars(select(SpaceRow).where(SpaceRow.id.in_(named), SpaceRow.status.in_(("active", "archived"))))}
        # Nobody holds a right on a synth's Home: its files follow access to it, and a task's files who reads the task.
        homes = dict((await session.execute(select(AgentInstanceRow.home_id, AgentInstanceRow.id).where(AgentInstanceRow.home_id.in_(spaces)))).tuples().all()) if spaces else {}
        tasks, synths = set(), set()
        for ref in refs:
            if ref is not None and ref.space_id in homes:
                folder, *rest = ref.path.split("/")
                if folder != "assignments":
                    synths.add(homes[ref.space_id])
                elif rest:
                    tasks.add(rest[0])
        read = await task_access.read_of(session, tasks, actor.subject_id)
        held = set(await session.scalars(select(AgentInstanceRow.id).where(AgentInstanceRow.id.in_(synths), agent_access.has_access(actor.subject_id)))) if synths else set()
        others = spaces.keys() - homes.keys()
        grants = {}
        if others:
            query = select(SpaceGrantRow).where(SpaceGrantRow.space_id.in_(others), SpaceGrantRow.principal_kind == "human", SpaceGrantRow.subject_id == actor.subject_id)
            grants = {grant.space_id: grant for grant in await session.scalars(query)}

        def reads(ref):
            if ref is None or ref.space_id not in spaces:
                return False
            if ref.space_id in homes:
                folder, *rest = ref.path.split("/")
                return bool(rest) and rest[0] in read if folder == "assignments" else homes[ref.space_id] in held
            if ref.space_id not in grants:
                return False
            try:
                return bool(self.agents.files.registry._view(spaces[ref.space_id], grants[ref.space_id].permissions).permissions & Permission.READ)
            except ValueError:
                return False

        return [reads(ref) for ref in refs]

    @staticmethod
    def _is_its_own(parent, space_id, path, work_id):
        """Whether a file lies in the folder of this assignment, which the synth works on now."""
        return work_id is not None and space_id == parent.home_id and path.startswith(f"assignments/{work_id}/")

    async def _redact(self, session, actor, parent, value, *, at_work=None):
        """What ``actor`` may know of stored files. ``at_work`` is the assignment whose run is told: its own files are never hidden from it."""
        return (await self._redact_all(session, actor, [(parent, value)], at_work=at_work))[0]

    async def _redact_all(self, session, actor, values, *, at_work=None) -> list:
        """``_redact`` of a page of values, each with its synth. Every file named in them is looked up together."""

        def files(value):
            if isinstance(value, list):
                for item in value:
                    yield from files(item)
            elif isinstance(value, dict):
                if value.get("kind") == "space_file":
                    yield value
                else:
                    for item in value.values():
                        yield from files(item)

        named = [(parent, file) for parent, value in values for file in files(value)]
        shared = await work_files.company_shared_space(session) if any(file.get("space_id") != parent.home_id for parent, file in named) else None
        asked, shown = [], set()
        for parent, file in named:
            space_id, path = file.get("space_id"), file.get("path", "")
            if space_id != parent.home_id and not work_files.in_company_shared(shared, space_id, path):
                continue
            if self._is_its_own(parent, space_id, path, at_work):
                shown.add(id(file))
            else:
                asked.append(file)
        if asked:
            shown |= {id(file) for file, read in zip(asked, await self._sources_read(session, actor, asked), strict=True) if read}

        def redacted(value):
            if isinstance(value, list):
                return [redacted(item) for item in value]
            if isinstance(value, dict):
                if value.get("kind") == "space_file":
                    return {**value, "current_contents": "not_checked"} if id(value) in shown else {"kind": "unavailable", "current_contents": "not_checked"}
                return {key: redacted(item) for key, item in value.items()}
            return value

        return [redacted(value) for _parent, value in values]

    async def _validate_snapshot(self, session, snapshot, *, attempts=None):
        """``attempts`` are those of ``_reported_by``, if they were read already."""
        try:
            for name in ("objective", "success_criteria", "progress", "next_action"):
                if not isinstance(snapshot[name], str) or len(snapshot[name]) > 4096:
                    raise ValueError("Invalid text bound")
            if len(snapshot["sources"]) > 16:
                raise ValueError("Invalid sources bound")
            for source in snapshot["sources"]:
                WorkSource.model_validate(source)
            blocker = WorkBlocker.model_validate(snapshot["blocker"]) if snapshot.get("blocker") is not None else None
            if blocker and blocker.assignment_revision != snapshot["assignment_revision"]:
                raise ValueError("The blocker's task changed")
            outcome = WorkOutcome.model_validate(snapshot["outcome"]) if snapshot.get("outcome") is not None else None
            review = WorkReview.model_validate(snapshot["review"]) if snapshot.get("review") is not None else None
            if outcome:
                if outcome.id != snapshot.get("outcome_id") or outcome.assignment_revision != snapshot["assignment_revision"] or outcome.assignment_revision != snapshot.get("outcome_assignment_revision"):
                    raise ValueError("Outcome identity changed")
                attempt = await session.get(AgentWorkAttemptRow, outcome.attempt_id) if attempts is None else attempts.get(outcome.attempt_id)
                if attempt is None or attempt.work_id != snapshot["id"] or attempt.assignment_revision != outcome.assignment_revision or attempt.definition_revision != snapshot["definition_revision"] or attempt.status != "succeeded":
                    raise ValueError("Outcome lacks reconciled attempt")
            if review and (outcome is None or review.outcome_id != outcome.id or review.assignment_revision != outcome.assignment_revision or review.evidence_revision != outcome.evidence_revision):
                raise ValueError("Review identity changed")
        except (ValueError, TypeError, KeyError):
            raise AgentConflict("Stored Work bindings are invalid; preserve the record for host reconciliation") from None

    @staticmethod
    def _with_attempt(query):
        """Settling commits a row and its attempt together, so a read that shows both takes them in one statement."""
        other = aliased(AgentWorkAttemptRow)
        latest = select(other.id).where(other.work_id == AgentWorkRow.id).order_by(other.created_at.desc(), other.id.desc()).limit(1).scalar_subquery()
        return query.add_columns(AgentWorkAttemptRow).outerjoin(AgentWorkAttemptRow, AgentWorkAttemptRow.id == latest)

    async def _project(self, session, actor, parent, snapshot, *, current_attempt=True, execution_state=None, attempt=_UNREAD, at_work=None):
        if attempt is _UNREAD:
            attempt = None
            if current_attempt:
                attempt = (await session.execute(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.work_id == snapshot["id"]).order_by(AgentWorkAttemptRow.created_at.desc(), AgentWorkAttemptRow.id.desc()).limit(1))).scalar_one_or_none()
        found = await self._project_all(session, actor, [(parent, snapshot, attempt)], current_attempt=current_attempt, at_work=at_work)
        return self._execution_projection(found[0], execution_state)

    async def _project_all(self, session, actor, found, *, current_attempt=True, at_work=None) -> list[dict]:
        """Assignments as this person sees them, from their synth, snapshot and last attempt. A page takes no more queries than one of them."""
        from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
        from deerflow.persistence.run.model import RunRow

        found = [(parent, {name: value for name, value in snapshot.items() if name != HELD_BY}, attempt) for parent, snapshot, attempt in found]
        reported = await self._reported_by(session, [snapshot for _parent, snapshot, _attempt in found])
        for _parent, snapshot, _attempt in found:
            await self._validate_snapshot(session, snapshot, attempts=reported)
        ids = [snapshot["id"] for _parent, snapshot, _attempt in found]
        redacted = await self._redact_all(session, actor, [(parent, snapshot) for parent, snapshot, _attempt in found], at_work=at_work)
        live, suggestions = {}, {}
        if current_attempt and ids:
            request, event = HumanInputRequestRow, AgentWorkEventRow
            # At most one of an assignment is not closed.
            live = dict((await session.execute(select(request.work_id, request.id).where(request.work_id.in_(ids), request.state != "closed"))).tuples().all())
            suggested = (event.action == "suggest", event.actor_kind == "nonhuman")
            last = select(event.work_id, func.max(event.revision).label("revision")).where(event.work_id.in_(ids), *suggested).group_by(event.work_id).subquery()
            query = select(event).join(last, and_(last.c.work_id == event.work_id, last.c.revision == event.revision)).where(*suggested)
            suggestions = {row.work_id: row for row in await session.scalars(query)}
        # An attempt from before assignments had their own conversation ran in a person's.
        threads = {attempt.thread_id for _parent, _snapshot, attempt in found if attempt is not None and attempt.thread_id is not None}
        opened = await AgentConversations(self.agents).readable(session, threads, actor.subject_id) if threads else set()
        # After the conversations: access that ends in between must not leave a closed conversation with the files it made.
        candidates = await self._redact_all(session, actor, [(parent, attempt.candidate if attempt else None) for parent, _snapshot, attempt in found], at_work=at_work)
        # Only the run's owner may read the run, and everybody who reads the
        # assignment is told that the steps ran out. No other reason.
        failed = {attempt.run_id for _parent, _snapshot, attempt in found if attempt is not None and attempt.status == "failed" and attempt.run_id is not None and attempt.contained_reason is None}
        capped = set((await session.execute(select(RunRow.run_id, RunRow.thread_id).where(RunRow.run_id.in_(failed), RunRow.stop_reason == "recursion_capped"))).tuples().all()) if failed else set()
        values = []
        for (parent, snapshot, attempt), value, candidate in zip(found, redacted, candidates, strict=True):
            suggestion = suggestions.get(snapshot["id"])
            readable = attempt is not None and attempt.thread_id in opened
            value.update(
                suggestion={"id": suggestion.id, "statement": suggestion.request["statement"]} if suggestion else None,
                human_input_request_id=live.get(snapshot["id"]),
                execution_available=True,
                availability="explicit_activation",
                # Always; the Telegram cards still read it.
                work_enabled=True,
                needs_mandate_reconciliation=parent.definition_revision != snapshot["definition_revision"],
                current_contents="not_checked",
                attempt={
                    "id": attempt.id,
                    "status": attempt.status,
                    "assignment_revision": attempt.assignment_revision,
                    "instance_generation": attempt.instance_generation,
                    # Which conversation it is is for those who may open it, as the memory's answers leave threads out.
                    "thread_id": attempt.thread_id if readable else None,
                    "conversation_readable": readable,
                    "run_id": attempt.run_id,
                    "activation_id": attempt.activation_id,
                    # An attempt made before assignments had their own conversation kept the one it was asked for here.
                    "activation_request": attempt.request if readable or not isinstance(attempt.request, dict) else {key: item for key, item in attempt.request.items() if key != "thread_id"},
                    "requester_id": attempt.requester_id,
                    "candidate": candidate,
                    "settled_at": _date(attempt.settled_at) if attempt.settled_at else None,
                    "workspace": "ready" if attempt.status in UNRESOLVED and attempt.workspace_ready_at is not None else "starting" if attempt.status in {"starting", "running"} else None,
                    "contained": {"reason": attempt.contained_reason, "at": _date(attempt.settled_at) if attempt.settled_at else None} if attempt.contained_reason is not None else None,
                }
                if attempt
                else None,
            )
            if attempt is not None and attempt.status == "failed" and attempt.contained_reason is None and (attempt.run_id, attempt.thread_id) in capped:
                value["attempt"]["stop_reason"] = "recursion_capped"
            values.append(value)
        if timed_tasks.SYNTH_TASKS_READY:
            await self._whose(session, actor, found, values, current=current_attempt)
        return values

    @staticmethod
    async def _reported_by(session, snapshots) -> dict[str, AgentWorkAttemptRow]:
        """The attempts these results name, by id."""
        named = {outcome.get("attempt_id") for snapshot in snapshots if isinstance(outcome := snapshot.get("outcome"), dict)}
        named = {attempt_id for attempt_id in named if isinstance(attempt_id, str)}
        return {row.id: row for row in await session.scalars(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.id.in_(named)))} if named else {}

    @staticmethod
    async def _whose(session, actor, found, values, *, current):
        """Add the name of each assignment, and for the ``current`` ones whose they are and what waits for this person."""
        for value in values:
            value["name"] = task_name(value["objective"])
        if not current or not values:
            return
        from deerflow.agent_instances import work_news

        stands = await task_access.standings(session, [snapshot["id"] for _parent, snapshot, _attempt in found])
        shown = {}
        for (_parent, snapshot, _attempt), value in zip(found, values, strict=True):
            held = stands[snapshot["id"]]
            value |= held.seen_by(actor.subject_id)
            if value["attempt"] is not None and value["attempt"]["settled_at"] is not None and value["mine"] and held.task_id is None:
                # An end that came while this was read is not in what the person is shown: named, it would count as seen.
                shown[snapshot["id"]] = snapshot.get("outcome_id") or value["attempt"]["id"]
        # What Attention names for it, so that opening its page ends that waiting. One made at a set time has its task's.
        news = {one.work.id: one.key for one in await work_news.waiting(session, actor.subject_id, AgentWorkRow.id.in_(shown))} if shown else {}
        for (_parent, snapshot, _attempt), value in zip(found, values, strict=True):
            key = shown.get(snapshot["id"])
            value["news_key"] = key if key is not None and news.get(snapshot["id"]) == key else None

    @staticmethod
    def _execution_projection(value, state):
        if state is not None:
            available = state.execution == "ready"
            value.update(execution_available=available, availability="explicit_activation" if available else "unavailable", execution_reason=state.reason)
        return value

    @staticmethod
    def _pagination(limit, offset):
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset <= 100000:
            raise ValueError("Invalid Work pagination")

    async def list(self, *, actor, instance_id=None, limit=50, offset=0):
        self._pagination(limit, offset)
        await self.agents._human(actor)
        async with self._sf() as session:
            if instance_id is not None:
                await self._parent(session, actor, instance_id)
            query = self._with_attempt(
                select(AgentWorkRow, AgentInstanceRow)
                .join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id)
                .where(task_access.reads(actor.subject_id), AgentInstanceRow.status != "deleted", timed_tasks.listed())
                .order_by(AgentWorkRow.created_at.desc(), AgentWorkRow.id.desc())
                .limit(limit)
                .offset(offset)
            )
            if instance_id is not None:
                query = query.where(AgentWorkRow.instance_id == instance_id)
            results = (await session.execute(query)).all()
            records = await self._project_all(session, actor, [(parent, self._snapshot(row), attempt) for row, parent, attempt in results])
        # The probe owns its read session. Never hold a connection while it
        # checks current host/Space state, including a one-connection pool.
        states = {}
        if self.agents.execution_probe is not None:
            for _row, parent, _attempt in results:
                if parent.id not in states:
                    states[parent.id] = await self.agents.execution_probe(parent.id)
        return [self._execution_projection(record, states.get(parent.id)) for record, (_row, parent, _attempt) in zip(records, results, strict=True)]

    async def list_state(self, *, actor, instance_id, state, limit=50, cursor=None, timed=True):
        """``timed=False`` leaves out what a task at set times made."""
        from deerflow.agent_instances.work_states import read_state

        self._pagination(limit, 0)
        await self.agents._human(actor)
        async with self._sf() as session:
            await self._parent(session, actor, instance_id)
            result = await read_state(self, session, actor, instance_id, state, limit, cursor, shown=timed_tasks.listed() if timed else ~timed_tasks.made_for_a_time())
        if self.agents.execution_probe is not None:
            availability = await self.agents.execution_probe(instance_id)
            result["work"] = [self._execution_projection(record, availability) for record in result["work"]]
        return result

    async def list_page(self, *, actor, instance_id, limit=100, cursor=None, as_of=None, work_ids=None):
        """Read one creation-ordered page; mutable status never moves its key. ``work_ids`` reads only those of it."""
        from deerflow.agent_instances.paging import PageCursor

        basis = PageCursor.read(actor=actor, instance=instance_id, view="work", limit=limit, cursor=cursor, as_of=as_of)

        async def read():
            await self.agents._human(actor)
            async with self._sf() as session:
                await self._parent(session, actor, instance_id)
                query = self._with_attempt(
                    select(AgentWorkRow, AgentInstanceRow)
                    .join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id)
                    .where(AgentWorkRow.instance_id == instance_id, task_access.reads(actor.subject_id), timed_tasks.listed(), *basis.where(AgentWorkRow))
                    .order_by(AgentWorkRow.created_at, AgentWorkRow.id)
                    .limit(limit + 1)
                )
                if work_ids is not None:
                    query = query.where(AgentWorkRow.id.in_(work_ids))
                rows = list((await session.execute(query)).all())
                items = await self._project_all(session, actor, [(parent, self._snapshot(row), attempt) for row, parent, attempt in rows[:limit]])
                following = basis.next(rows[limit - 1][0]) if len(rows) > limit else None
            state = await self.agents.execution_probe(instance_id) if self.agents.execution_probe is not None else None
            return {"items": [self._execution_projection(item, state) for item in items], "next_cursor": following}

        return await await_drained(read())

    async def count_active(self, *, actor, instance_id):
        """Count the unresolved assignments this person reads, independent of pagination/residents."""
        return await await_drained(self._count_active(actor=actor, instance_id=instance_id))

    async def _count_active(self, *, actor, instance_id):
        await self.agents._human(actor)
        async with self._sf() as session:
            count = await session.scalar(
                select(func.count(AgentWorkAttemptRow.id))
                .select_from(AgentInstanceRow)
                .outerjoin(AgentWorkRow, and_(AgentWorkRow.instance_id == AgentInstanceRow.id, task_access.reads(actor.subject_id)))
                .outerjoin(AgentWorkAttemptRow, and_(AgentWorkAttemptRow.work_id == AgentWorkRow.id, AgentWorkAttemptRow.status.in_(UNRESOLVED)))
                .where(AgentInstanceRow.id == instance_id, AgentInstanceRow.status.not_in(("provisioning", "deleted")), agent_access.has_access(actor.subject_id))
                .group_by(AgentInstanceRow.id)
            )
            if count is None:
                raise AgentDenied("Work requires current instance visibility")
            return int(count)

    async def get(self, *, actor, instance_id, work_id, web_detail=False, started=None):
        """``started`` is the attempt this same request has begun: whoever began it is told so, even if the task closed meanwhile."""
        async with self._sf() as session:
            parent, view = await self._parent(session, actor, instance_id)
            found = (await session.execute(self._with_attempt(select(AgentWorkRow).where(AgentWorkRow.id == work_id, AgentWorkRow.instance_id == instance_id)))).one_or_none()
            row, attempt = found or (None, None)
            theirs = started is not None and attempt is not None and (attempt.id, attempt.requester_id) == (started, actor.subject_id)
            if row is None or not (theirs or await task_access.may_read(session, work_id, actor.subject_id)):
                raise AgentDenied("Work is unavailable")
            record = await self._project(session, actor, parent, self._snapshot(row), attempt=attempt)
            if web_detail and agent_access.manages(view.access):
                record["brief_changed_at"] = _date(parent.brief_changed_at) if parent.brief_changed_at else None
            if web_detail and attempt is not None and record["attempt"]["status"] in {"starting", "running"}:
                record["attempt"]["started_at"] = _date(attempt.created_at)
                if await timed_tasks.started_by_schedule(session, attempt):
                    record["attempt"]["by_schedule"] = True
            if web_detail and (task := await timed_tasks.made_by(session, work_id)):
                record["task"] = task
        state = await self.agents.execution_probe(parent.id) if self.agents.execution_probe is not None else None
        return self._execution_projection(record, state)

    async def attempt_for_stop(self, *, actor, instance_id, work_id, attempt_id):
        """Read only the original attempt under current cancellation rights.

        This view does not project mutable assignment contents, select a latest
        attempt, probe execution readiness or reserve any work. So the synth's
        owner has it of a task they cannot read, too.
        """

        async def read():
            async with self._sf() as session:
                parent, view = await self._parent(session, actor, instance_id)
                unread = timed_tasks.SYNTH_TASKS_READY and agent_access.manages(view.access)
                await self._row(session, instance_id, work_id, reader=None if unread else actor)
                person = agent_access.people()
                found = (
                    await session.execute(
                        select(AgentWorkAttemptRow, person.c.access)
                        .join(AgentWorkRow, AgentWorkRow.id == AgentWorkAttemptRow.work_id)
                        .join(person, person.c.instance_id == AgentWorkRow.instance_id)
                        .where(
                            AgentWorkAttemptRow.id == attempt_id,
                            AgentWorkRow.id == work_id,
                            AgentWorkRow.instance_id == instance_id,
                            person.c.user_id == actor.subject_id,
                        )
                    )
                ).one_or_none()
                if found is None:
                    return None
                attempt, held = found
                await self._require_may_stop(session, actor, self.agents._view(parent, held), attempt)
                return {
                    "id": attempt.id,
                    "work_id": attempt.work_id,
                    "requester_id": attempt.requester_id,
                    "thread_id": attempt.thread_id,
                    "run_id": attempt.run_id,
                    "status": attempt.status,
                    "assignment_revision": attempt.assignment_revision,
                    "instance_generation": attempt.instance_generation,
                    "settled_at": _date(attempt.settled_at) if attempt.settled_at else None,
                }

        return await await_drained(read())

    async def history(self, *, actor, instance_id, work_id, limit=50, offset=0):
        self._pagination(limit, offset)
        async with self._sf() as session:
            parent, _ = await self._parent(session, actor, instance_id)
            await self._row(session, instance_id, work_id, reader=actor)
            events = (await session.execute(select(AgentWorkEventRow).where(AgentWorkEventRow.work_id == work_id).order_by(AgentWorkEventRow.revision.desc()).limit(limit).offset(offset))).scalars().all()
            return [
                {
                    "id": event.id,
                    "actor_id": event.actor_id,
                    "actor_kind": event.actor_kind,
                    "action": event.action,
                    "revision": event.revision,
                    "assignment_revision": event.assignment_revision,
                    "created_at": _date(event.created_at),
                    "note": event.request.get("note"),
                    "report": await self._redact(session, actor, parent, {k: event.request[k] for k in ("statement", "sources", "attempt_id", "run_id", "status", "reason", "attachment_id") if k in event.request})
                    if event.actor_kind in {"nonhuman", "host"}
                    else None,
                    "record": await self._project(session, actor, parent, event.result, current_attempt=False),
                }
                for event in events
            ]

    @staticmethod
    async def _row(session, instance_id, work_id, *, reader, lock=False):
        """The assignment, for a person who reads it. ``reader`` is None where the host works on it and tells nobody."""
        query = select(AgentWorkRow).where(AgentWorkRow.id == work_id, AgentWorkRow.instance_id == instance_id)
        row = (await session.execute(query.with_for_update().execution_options(populate_existing=True) if lock else query)).scalar_one_or_none()
        if row is None or (reader is not None and not await task_access.may_read(session, work_id, reader.subject_id)):
            raise AgentDenied("Work is unavailable")
        return row

    async def _receipt(self, session, actor, parent, request, work_id):
        event = (await session.execute(select(AgentWorkEventRow).where(AgentWorkEventRow.instance_id == parent.id, AgentWorkEventRow.operation_id == request.operation_id))).scalar_one_or_none()
        if event is None:
            return None
        if event.actor_kind != "human" or event.actor_id != actor.subject_id or event.request != request.model_dump(mode="json", exclude_unset=True) or (work_id is not None and event.work_id != work_id):
            raise AgentConflict("Operation identity belongs to another actor, Work or request", reason="operation-mismatch")
        if not await task_access.may_read(session, event.work_id, actor.subject_id):
            raise AgentDenied("Work is unavailable")
        return await self._project(session, actor, parent, event.result)

    async def _lock_sources(self, session, sources):
        # Lock resources before the instance. Retry receipts are checked before
        # source admission, so revoked locators can be redacted without replay.
        for space_id in sorted({source.space_id for source in sources or []}):
            await session.execute(select(SpaceRow).where(SpaceRow.id == space_id).with_for_update())

    async def _admit_sources(self, session, actor, parent, sources, *, held=(), at_work=None):
        """Sources a person or the synth gives now: the library, an assignment of the synth that ``actor`` reads, or Company shared.

        ``held`` are the sources the assignment has already, which an edit keeps untested.
        ``at_work`` is the assignment whose run gives them: it names its own files whoever reads it.
        """
        kept = {(source.get("space_id"), source.get("path")) for source in held}
        audience = None
        for source in sources or []:
            if (source.space_id, source.path) in kept or self._is_its_own(parent, source.space_id, source.path, at_work):
                continue
            if source.space_id == parent.home_id:
                if not await self._can_be_given(session, actor, parent, source.path):
                    raise self._not_shared(parent)
                continue
            if not work_files.in_company_shared(await work_files.company_shared_space(session), source.space_id, source.path):
                raise self._not_shared(parent)
            payload = source.model_dump()
            if not await self._can_read_source(session, actor, payload):
                raise AgentDenied("Source is unavailable", reason="source-unavailable")
            audience = await agent_access.everyone(session, parent.id) if audience is None else audience
            for user_id, _held in audience:
                principal = PrincipalRef("human", user_id)
                try:
                    await self.agents._human(principal, session=session)
                except AgentDenied:
                    continue
                if not await self._can_read_source(session, principal, payload):
                    raise self._not_shared(parent)

    @staticmethod
    async def _can_be_given(session, actor, parent, path):
        """Whether a path of the synth's Home lies where everyone with access opens it, or in an assignment this person reads."""
        place, *rest = path.split("/")
        if place == "library":
            return bool(rest)
        if place != "assignments" or len(rest) < 2:
            return False
        here = await session.scalar(select(AgentWorkRow.id).where(AgentWorkRow.id == rest[0], AgentWorkRow.instance_id == parent.id)) is not None
        return here and await task_access.may_read(session, rest[0], actor.subject_id)

    @staticmethod
    def _not_shared(parent):
        return WorkRefused(f"Only files from {parent.name}'s library, from its tasks or from Company shared can be given to a task. Save the file to the library first.", reason="source-not-shared")

    async def _blocks_decision(self, session, actor, parent, source):
        """Whether a decision waits for a source the person cannot read.

        A file on a person's own Space was given before sources were limited to
        shared places. It stays unavailable, and nothing waits for it.
        """
        if await self._can_read_source(session, actor, source):
            return False
        row = await session.get(SpaceRow, source.get("space_id")) if isinstance(source.get("space_id"), str) else None
        return row is None or row.custody_kind == "company"

    @staticmethod
    def _responsibility(policy, key):
        if key is not None and key not in {item.key for item in policy.responsibilities}:
            raise AgentConflict("Responsibility is absent from the adopted mandate", reason="responsibility-unknown")

    async def _event(self, session, actor, row, request, action):
        await session.flush()
        snapshot = self._snapshot(row)
        kept = snapshot
        if action in ANSWERS and timed_tasks.SYNTH_TASKS_READY:
            kept = {**snapshot, HELD_BY: (await task_access.standing(session, row.id)).holder_id}
        session.add(
            AgentWorkEventRow(
                id=uuid4().hex,
                instance_id=row.instance_id,
                work_id=row.id,
                actor_id=actor.subject_id,
                actor_kind="human",
                operation_id=request.operation_id,
                action=action,
                revision=row.revision,
                assignment_revision=row.assignment_revision,
                request=request.model_dump(mode="json", exclude_unset=True),
                result=kept,
            )
        )
        await session.flush()
        return snapshot

    @staticmethod
    def opened(parent, wanted) -> bool | None:
        """What a new task of this synth has as its switch: none on a private synth. Without scheduled tasks each is everyone's, as before."""
        if parent.sharing == PRIVATE:
            return None
        return bool(wanted) or not timed_tasks.SYNTH_TASKS_READY

    async def delegate(self, *, actor, instance_id, request: DelegateWork, open_to_everyone=False, admission=None, timed_work_id=None, review_never=False, words_began=None):
        """Record an assignment. The last three are the host's and no route takes them: two for one it makes
        at a set time, and ``words_began`` for words that were proposed in a chat app."""
        request = DelegateWork.model_validate(request.model_dump(exclude_unset=True))
        await self.agents._human(actor)

        async def admit(session):
            """The synth and its view when this request may be recorded, or the answer it already has."""
            await self._lock_sources(session, request.sources)
            parent, view = await self._parent(session, actor, instance_id, lock=True)
            receipt = await self._receipt(session, actor, parent, request, None)
            if receipt is not None:
                return receipt, None, None, None
            await self.require_active(session, parent)
            policy = await self._policy(session, parent)
            if await session.scalar(select(AgentLifecycleRow.operation_id).where(AgentLifecycleRow.instance_id == instance_id, AgentLifecycleRow.phase == "pending")):
                raise AgentConflict("Resolve the pending lifecycle operation before delegating", reason="lifecycle-pending")
            if request.model_fields_set & _OWNERS:
                await self.agents.require_owner(view, view.access, session)
            if policy.review_required and request.review_required is False:
                raise AgentConflict("The adopted policy requires review", reason="review-required")
            self._responsibility(policy, request.responsibility)
            await self._admit_sources(session, actor, parent, request.sources)
            return None, parent, view, policy

        async def perform():
            work_id, copied = timed_work_id or uuid4().hex, []
            if request.conversation_files is not None:
                async with self._sf() as session, session.begin():
                    receipt, _parent, view, _policy = await admit(session)
                    if receipt is not None:
                        return receipt
                # Nothing of the assignment exists before its files do.
                work_id = work_files.work_id_of(instance_id, actor.subject_id, request.operation_id)
                copied = await work_files.copy_conversation_files(self.agents, instance=view, requester=actor, work_id=work_id, given=request.conversation_files)
            async with self._sf() as session, session.begin():
                await self.agents._reserve_writer(session)
                receipt, parent, _view, policy = await admit(session)
                if receipt is not None:
                    return receipt
                if admission is not None:
                    await admission(session)
                # With files of a conversation it holds what that one holds.
                began = [] if request.conversation_files is None else [await conversation_began(session, request.conversation_files.thread_id)]
                if words_began is not None:
                    began.append(words_began)
                # A conversation whose files come along is already counted.
                counted = request.conversation_files is not None and request.words_from is not None and request.words_from.thread_id == request.conversation_files.thread_id
                if request.words_from is not None and not counted:
                    from deerflow.agent_instances.words_from import words_since

                    began += [since for since in await words_since(session, request.words_from, actor.subject_id, request.objective, request.success_criteria) if since is not None]
                row = AgentWorkRow(
                    id=work_id,
                    instance_id=instance_id,
                    creator_id=actor.subject_id,
                    objective=request.objective,
                    success_criteria=request.success_criteria,
                    responsibility=request.responsibility,
                    priority=request.priority or policy.default_priority,
                    due_at=request.due_at,
                    definition_revision=parent.definition_revision,
                    assignment_revision=1,
                    revision=1,
                    status="open",
                    sources=[source.model_dump() for source in [*(request.sources or []), *copied]],
                    review_required=not review_never and (policy.review_required if request.review_required is None else request.review_required),
                    review_state="none",
                    # One made at a set time goes by its task.
                    open_to_everyone=self.opened(parent, open_to_everyone) if timed_work_id is None else None,
                    news_from=datetime.now(UTC) if timed_work_id is None else None,
                    began_at=min(began, default=None),
                )
                session.add(row)
                snapshot = await self._event(session, actor, row, request, "delegate")
                result = await self._project(session, actor, parent, snapshot)
                if admission is not None:
                    await admission(session)
                return result

        return await await_drained(perform())

    async def command(self, *, actor, instance_id, work_id, request: WorkCommand, can_stop=False, admission=None):
        request = WorkCommand.model_validate(request.model_dump(exclude_unset=True))
        await self.agents._human(actor)
        decision_sources = []
        if request.action == "decide":
            async with self._sf() as session:
                await self._parent(session, actor, instance_id, owner=not timed_tasks.SYNTH_TASKS_READY)
                current = await self._row(session, instance_id, work_id, reader=actor)
                from deerflow.agent_instances.human_input import HumanInput

                decision_sources = [WorkSource.model_validate(source) for source in (current.blocker or {}).get("sources", []) + await HumanInput.decision_sources(session, current)]

        async def perform():
            async with self._sf() as session, session.begin():
                await self.agents._reserve_writer(session)
                return await self._command(session, actor, instance_id, work_id, request, can_stop=can_stop, admission=admission, decision_sources=decision_sources)

        return await await_drained(perform())

    async def _command(self, session, actor, instance_id, work_id, request, *, can_stop=False, admission=None, decision_sources=(), unread=False):
        """``command`` in the caller's transaction, which has locked nothing that comes after the synth.

        ``unread``: the caller has checked what this person may do with a task they cannot read, and tells them nothing of the answer.
        """
        if request.action == "reconcile_attempt":
            candidate = await session.get(AgentInstanceRow, instance_id)
            if candidate is not None:
                await session.execute(select(SpaceRow).where(SpaceRow.id == candidate.home_id).with_for_update())
        await self._lock_sources(session, decision_sources if request.action == "decide" else request.sources)
        ready = timed_tasks.SYNTH_TASKS_READY
        parent, view = await self._parent(session, actor, instance_id, owner=request.action != "stop" and not ready, lock=True)
        row = await self._row(session, instance_id, work_id, reader=None if unread else actor, lock=True)
        answers = request.action in {"input", "decide"}
        if ready and request.action != "stop" and not answers:
            await self._require_in_hand(session, actor, view, work_id)
        if request.action == "stop":
            # A replay still dispatches cancellation, so authority must
            # be current even when the exact receipt already exists.
            if not can_stop:
                raise AgentDenied("Changing active Work requires the run cancellation capability")
            attempt = await session.get(AgentWorkAttemptRow, request.attempt_id)
            if attempt is None or attempt.work_id != row.id:
                raise Refusal("There is no running attempt to stop", reason="no-running-attempt", status=409)
            await self._require_may_stop(session, actor, view, attempt)
        receipt = await self._receipt(session, actor, parent, request, work_id)
        if receipt is not None:
            return receipt
        if ready and answers:
            from deerflow.agent_instances.human_input import HumanInput

            await HumanInput(self).require_may_answer(session, actor, parent, row, request.request_basis)
        if admission is not None:
            await admission(session)
        if request.action in {"edit", "reconcile_mandate", "reopen", "changes_requested", "input", "decide"}:
            await timed_tasks.require_newest(session, work_id, changes=request.action == "changes_requested")
        if row.revision != request.expected_revision or row.assignment_revision != request.expected_assignment_revision or row.revision >= 2147483647:
            raise WorkRevisionConflict("Work changed; reload before acting")
        if ready and request.action != "stop" and not answers:
            kept, asked = self._snapshot(row), {field: getattr(request, field) for field in _OWNERS & request.model_fields_set}
            # Whoever sends them back as they are, as Telegram does with the due date, sets nothing.
            if any(kept.get(field) != (_date(value) if isinstance(value, datetime) else value) for field, value in asked.items()):
                await self.agents.require_owner(view, view.access, session)
        active_attempt = await session.scalar(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.work_id == row.id, AgentWorkAttemptRow.status.in_(UNRESOLVED)))
        if request.action == "stop" and (active_attempt is None or active_attempt.id != request.attempt_id or active_attempt.status not in {"starting", "running"}):
            raise Refusal("There is no running attempt to stop", reason="no-running-attempt", status=409)
        if active_attempt is not None:
            if request.action not in {"edit", "cancel", "stop", "reconcile_attempt"}:
                raise AgentConflict("An unresolved attempt requires host reconciliation", reason="attempt-unresolved")
            if request.action != "reconcile_attempt" and not can_stop:
                raise AgentDenied("Changing active Work requires the run cancellation capability")
            if request.action != "reconcile_attempt":
                active_attempt.status = "stopping"
        if request.action == "decide":
            from deerflow.agent_instances.human_input import HumanInput

            current_sources = (row.blocker or {}).get("sources", []) + await HumanInput.decision_sources(session, row)
            if current_sources != [source.model_dump() for source in decision_sources]:
                raise AgentConflict("Decision basis changed; reload before acting")
            for source in current_sources:
                if await self._blocks_decision(session, actor, parent, source):
                    raise AgentDenied("Decision basis is unavailable")
        await self._validate_snapshot(session, self._snapshot(row))
        policy = await self._policy(session, parent)
        from deerflow.agent_instances.human_input import HumanInput

        await HumanInput(self).work_transition(session, actor, row, request)
        await self._apply(session, actor, parent, row, policy, request)
        row.revision += 1
        row.updated_at = datetime.now(UTC)
        snapshot = await self._event(session, actor, row, request, request.action)
        result = await self._project(session, actor, parent, snapshot)
        if admission is not None:
            await admission(session)
        return result

    async def _apply(self, session, actor, parent, row, policy, request):
        action = request.action
        if action == "reconcile_attempt":
            from deerflow.agent_instances.lifecycle import InstanceLifecycle
            from deerflow.agent_instances.ownership import OWNER_CHANGES

            attempt = await session.get(AgentWorkAttemptRow, request.attempt_id)
            containment = await session.get(AgentLifecycleRow, (parent.id, request.containment_operation_id))
            home = await session.get(SpaceRow, parent.home_id)
            if home is None or home.status not in {"active", "archived"}:
                raise AgentDenied("Attempt recovery requires the current Home")
            if (
                not attempt
                or attempt.work_id != row.id
                or attempt.status not in UNRESOLVED
                or not containment
                # A change of owner contains nothing.
                or containment.request.get("action") in OWNER_CHANGES
                or containment.phase not in {"complete", "abandoned"}
                or containment.generation < attempt.instance_generation
                or containment.home_id != parent.home_id
                or not await InstanceLifecycle._scope_fenced(session, containment)
            ):
                raise AgentConflict("The exact prior execution must be contained before recovery")
            # Preserve candidate/effect history. Containment proves cessation, not success.
            attempt.status, attempt.settled_at = "failed", datetime.now(UTC)
            await timed_tasks.note_end(session, attempt)
            row.next_action = "The last work on this was interrupted. Check what it changed before you press Resume."
        elif action in {"edit", "reconcile_mandate"}:
            if row.status not in {"open", "blocked"}:
                raise AgentConflict("Changes requested or Reopen is required before the task is edited")
            if action == "edit":
                if policy.review_required and request.review_required is False:
                    raise AgentConflict("The adopted policy requires review")
                if "responsibility" in request.model_fields_set:
                    self._responsibility(policy, request.responsibility)
                await self._admit_sources(session, actor, parent, request.sources, held=row.sources)
                for field in set(AssignmentFields.model_fields) & request.model_fields_set:
                    value = getattr(request, field)
                    setattr(row, field, [source.model_dump() for source in value] if field == "sources" else value)
            else:
                self._responsibility(policy, row.responsibility)
                row.definition_revision = parent.definition_revision
                row.review_required = row.review_required or (policy.review_required and not await timed_tasks.goes_without_review(session, row.id))
            row.assignment_revision += 1
            row.blocker = None
            if row.status == "blocked":
                row.status = "open"
        elif action in {"cancel", "reopen", "changes_requested"}:
            valid = {"cancel": {"open", "blocked", "submitted"}, "reopen": {"completed", "cancelled"}, "changes_requested": {"submitted"}}
            # What a repeating task reported is done without a review, and can still be asked to change.
            unreviewed = action == "changes_requested" and (row.status, row.review_state) == ("completed", "reported") and await timed_tasks.goes_without_review(session, row.id)
            if row.status not in valid[action] and not unreviewed:
                raise AgentConflict("This transition is unavailable for the current Work state")
            row.status = "cancelled" if action == "cancel" else "open"
            row.assignment_revision += 1
            row.outcome_id = row.outcome_assignment_revision = row.outcome = row.review = row.blocker = None
            row.review_state = "none"
        elif action == "accept":
            if (
                row.status != "submitted"
                or row.review_state != "pending"
                or not row.outcome
                or row.outcome_id != request.outcome_id
                or row.outcome.get("evidence_revision") != request.evidence_revision
                or row.outcome_assignment_revision != row.assignment_revision
            ):
                raise AgentConflict("The exact submitted outcome is no longer available")
            row.review = {
                "actor_kind": "human",
                "actor_id": actor.subject_id,
                "assignment_revision": row.assignment_revision,
                "outcome_id": row.outcome_id,
                "evidence_revision": request.evidence_revision,
                "basis": request.basis,
                "current_contents": "not_checked",
                "note": request.note,
                "accepted_at": datetime.now(UTC).isoformat(),
            }
            row.status = "completed"
            row.review_state = "accepted"
        elif action in {"input", "decide"}:
            if row.status != "blocked" or not row.blocker or row.blocker.get("id") != request.blocker_id or row.blocker.get("revision") != request.blocker_revision:
                raise AgentConflict("The exact blocker is no longer current")
            if action == "decide":
                if row.blocker.get("kind") != "decision":
                    raise AgentConflict("Factual input is not a manager decision")
                # A decision cannot rely on an inaccessible source. Statement
                # review is deliberately a different, explicitly limited action.
                for source in row.blocker.get("sources", []):
                    if await self._blocks_decision(session, actor, parent, source):
                        raise AgentDenied("Decision basis is unavailable")
                row.blocker = {**row.blocker, "resolution": {"actor_kind": "human", "actor_id": actor.subject_id, "statement": request.note}}
                row.status = "open"
            # Factual input is an attributed event only. It does not clear a
            # blocker, waive review or start a run; later execution assesses it.
