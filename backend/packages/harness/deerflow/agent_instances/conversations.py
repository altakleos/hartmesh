"""Durable conversation authority and host-owned execution admission."""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from uuid import uuid4

from sqlalchemy import and_, exists, false, func, or_, select
from sqlalchemy.exc import IntegrityError

from deerflow.agent_instances import agent_access, task_access
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, AgentLifecycleChanged, DefinitionSnapshot, InstanceIdentity, LeftConversation
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentInstanceRow
from deerflow.persistence.readers import reader_session
from deerflow.persistence.thread_meta.beginning import beginning_of, conversation_began, shared_source
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.spaces.contract import Permission, PrincipalRef
from deerflow.utils.file_io import refuse_file_worker

AGENT_EXECUTION_CONTEXT_KEY = "__agent_execution"
HOME_ROOT = "/mnt/spaces/home"
READABLE = ("active", "suspended")


@dataclass(frozen=True, slots=True)
class BoundConversation:
    """What a gate asks about a conversation whose reader it has admitted."""

    instance_id: str
    name: str
    owner_id: str | None
    status: str
    kind: str
    work_id: str | None


@dataclass(frozen=True, slots=True)
class ConnectionOrigin:
    kind: Literal["message", "assignment", "package", "batch_followup"]
    package: str | None = None


@dataclass(frozen=True)
class AgentExecution:
    instance: InstanceIdentity
    requester: PrincipalRef
    definition: DefinitionSnapshot
    home_generation: int
    authority: "AgentConversations"
    thread_id: str
    thread_incarnation: str
    owner_loop: object | None = field(default=None, compare=False, repr=False)
    execution_allowed: bool = True
    work: object | None = field(default=None, compare=False, repr=False)
    connection_origin: ConnectionOrigin | None = None
    batch_mode: Literal["submit", "results"] | None = None
    _workspace_identity: object = field(default_factory=object, repr=False, compare=False)

    item_step_allowed: Callable[[], bool] | None = field(default=None, repr=False, compare=False)

    # How many people the conversation has had in it when the run was admitted, those who left included.
    # The run is told several people write here when it is more than one, or when its messages name more.
    participants: int = field(default=1, repr=False, compare=False)

    def for_helper(self):
        return self if self.connection_origin is None and self.batch_mode is None else replace(self, connection_origin=None, batch_mode=None)

    async def _validate(self, environment=None):
        if self.item_step_allowed is not None and not self.item_step_allowed():
            raise AgentDenied("The job item is no longer running")
        await self.authority.validate(self)
        if environment is not None:
            from deerflow.agent_instances.runtime import require_live_workspace

            await require_live_workspace(self, environment)
        if self.work is not None:
            from deerflow.agent_instances.work_execution import WorkAttempt

            if not isinstance(self.work, WorkAttempt):
                raise AgentDenied("The Work capability is unavailable")
            await self.work.validate(self)

    @property
    def thread_paths(self):
        """The run's own folder: its conversation's, or in an attempt its assignment's; and the library.

        A function of this execution alone, so two runs of one workspace never
        share a folder that is not the library.
        """
        work_id = getattr(self.work, "work_id", None)
        if work_id is not None:
            folder = f"{HOME_ROOT}/assignments/{work_id}"
            return {"workspace_path": folder, "uploads_path": folder, "outputs_path": folder + "/outputs", "library_path": HOME_ROOT + "/library"}
        folder = f"{HOME_ROOT}/conversations/{self.thread_id}"
        return {"workspace_path": folder, "uploads_path": folder + "/uploads", "outputs_path": folder + "/outputs", "library_path": HOME_ROOT + "/library"}

    async def validate(self, environment=None):
        if self.owner_loop is None or asyncio.get_running_loop() is self.owner_loop:
            if environment is not None and getattr(self.authority.instances, "residents", None) is not None:
                from deerflow.utils.file_io import await_drained

                return await await_drained(self._validate(environment))
            return await self._validate(environment)
        if not self.owner_loop.is_running():
            raise AgentDenied("The host execution authority is unavailable")
        future = asyncio.run_coroutine_threadsafe(self._validate(environment), self.owner_loop)
        wrapped = asyncio.wrap_future(future)
        if environment is not None and getattr(self.authority.instances, "residents", None) is not None:
            from deerflow.utils.file_io import await_drained

            return await await_drained(wrapped)
        return await wrapped

    def validate_sync(self, environment=None):
        refuse_file_worker()
        if self.owner_loop is None or not self.owner_loop.is_running():
            raise AgentDenied("Instance execution requires a live host authority loop")
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        if current is self.owner_loop:
            raise AgentDenied("Synchronous instance operations cannot block their authority loop")
        return asyncio.run_coroutine_threadsafe(self._validate(environment), self.owner_loop).result()

    async def _owner_now(self):
        async with self.authority.instances._sf() as session:
            return await session.scalar(select(AgentInstanceRow.owner_id).where(AgentInstanceRow.id == self.instance.id, AgentInstanceRow.status != "deleted"))

    def owner_now_sync(self):
        """Who owns the synth at this moment, read again; the run's own copy may predate a change of owner.

        Without a host loop the run's copy is all there is.
        """
        refuse_file_worker()
        if self.owner_loop is None:
            return self.instance.owner_id
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        if current is self.owner_loop or not self.owner_loop.is_running():
            raise AgentDenied("Synchronous instance operations cannot block their authority loop")
        return asyncio.run_coroutine_threadsafe(self._owner_now(), self.owner_loop).result()


def execution_of(runtime) -> AgentExecution | None:
    """What a synth's run is admitted for; ``None`` for a run that is not a synth's."""
    context = getattr(runtime, "context", None)
    execution = context.get(AGENT_EXECUTION_CONTEXT_KEY) if isinstance(context, dict) else None
    return execution if isinstance(execution, AgentExecution) else None


class AgentConversations:
    def __init__(self, instances, *, session_factory=None):
        self.instances = instances
        self._sf = instances._sf if instances is not None else session_factory

    async def binding(self, thread_id):
        async with self._sf() as session:
            row = await session.get(AgentConversationRow, thread_id)
            return row.instance_id if row else None

    async def bindings(self, thread_ids: Sequence[str]) -> dict[str, dict]:
        """One host metadata read; callers admit their thread page beforehand."""
        if not thread_ids:
            return {}
        async with self._sf() as session:
            rows = (
                await session.execute(
                    select(AgentConversationRow.thread_id, AgentInstanceRow.id, AgentInstanceRow.name, AgentInstanceRow.sharing, AgentInstanceRow.status, AgentConversationRow.requester_id)
                    .select_from(AgentConversationRow)
                    .join(AgentInstanceRow, AgentInstanceRow.id == AgentConversationRow.instance_id)
                    .where(AgentConversationRow.thread_id.in_(thread_ids))
                )
            ).all()
        return {thread_id: {"id": identity, "name": name, "sharing": sharing, "status": status, "requester_id": requester} for thread_id, identity, name, sharing, status, requester in rows}

    @staticmethod
    def _read_rule(user_id):
        """Who reads a bound thread, for a query on its binding and its synth's row.

        A person who has access, and is in the conversation; for an assignment's
        whoever reads the assignment. Who started it, who owns the synth and the
        state of the owner's account decide nothing.
        """
        row = AgentConversationParticipantRow
        here = select(row.user_id).where(row.thread_id == AgentConversationRow.thread_id, row.user_id == user_id, row.left_at.is_(None)).correlate(AgentConversationRow).exists()
        return and_(
            AgentInstanceRow.status.in_(READABLE),
            AgentInstanceRow.home_id.is_not(None),
            agent_access.has_access(user_id),
            or_(and_(AgentConversationRow.kind == "assignment", task_access.reads_of(AgentConversationRow.work_id, user_id)), here),
        )

    async def clause(self, user_id, *, assignments=True, include_synths=True):
        """The read rule, for lists: it filters before pagination.

        ``assignments`` is False for a list of a person's conversations: an
        assignment's opens from the assignment.
        """
        if self.instances is None or not include_synths:
            return self._legacy(user_id)
        try:
            await self.instances._human(PrincipalRef("human", user_id))
        except AgentDenied:
            return false()
        return or_(self._legacy(user_id), self._readable(user_id, ThreadMetaRow.thread_id, assignments=assignments))

    def usable_by(self, user_id):
        """The read rule of ``clause`` as one condition alone, for a person whose request is already admitted."""
        if self.instances is None:
            return self._legacy(user_id)
        return or_(self._legacy(user_id), self._readable(user_id, ThreadMetaRow.thread_id))

    def _legacy(self, user_id):
        return and_(~self._bound(ThreadMetaRow.thread_id), ThreadMetaRow.user_id == user_id)

    async def open_to(self, user_id, thread_id):
        """The read rule, for rows of a person that name a thread, such as the runs they requested.

        A thread no synth has is left to the caller's own filter.
        """
        bound = self._bound(thread_id)
        if self.instances is None:
            return ~bound
        try:
            await self.instances._human(PrincipalRef("human", user_id))
        except AgentDenied:
            return ~bound
        exists = select(ThreadMetaRow.thread_id).where(ThreadMetaRow.thread_id == thread_id).correlate(thread_id.class_).exists()
        return or_(~bound, and_(exists, self._readable(user_id, thread_id)))

    async def open_threads(self, user_id, thread_ids: Sequence[str]) -> set[str]:
        """Of these threads, those no synth has and those this person reads."""
        async with self._sf() as session:
            bound = set(await session.scalars(select(AgentConversationRow.thread_id).where(AgentConversationRow.thread_id.in_(thread_ids))))
        if not bound:
            return set(thread_ids)
        readable = await self.clause(user_id)
        async with self._sf() as session:
            read = set(await session.scalars(select(ThreadMetaRow.thread_id).where(ThreadMetaRow.thread_id.in_(bound), readable)))
        return (set(thread_ids) - bound) | read

    @staticmethod
    def _bound(thread_id):
        return select(AgentConversationRow.thread_id).where(AgentConversationRow.thread_id == thread_id).correlate(thread_id.class_).exists()

    def _readable(self, user_id, thread_id, *, assignments=True):
        return (
            select(AgentConversationRow.thread_id)
            .join(AgentInstanceRow, AgentInstanceRow.id == AgentConversationRow.instance_id)
            .where(
                AgentConversationRow.thread_id == thread_id,
                AgentInstanceRow.principal_id == "agent:" + AgentInstanceRow.id,
                True if assignments else AgentConversationRow.kind != "assignment",
                self._read_rule(user_id),
            )
            .correlate(thread_id.class_)
            .exists()
        )

    async def described(self, thread_id) -> BoundConversation | None:
        """The binding a gate decides by; None for a thread no synth has."""
        async with self._sf() as session:
            found = (
                await session.execute(
                    select(AgentInstanceRow.id, AgentInstanceRow.name, AgentInstanceRow.owner_id, AgentInstanceRow.status, AgentConversationRow.kind, AgentConversationRow.work_id)
                    .join(AgentConversationRow, AgentConversationRow.instance_id == AgentInstanceRow.id)
                    .where(AgentConversationRow.thread_id == thread_id)
                )
            ).one_or_none()
        return BoundConversation(*found) if found is not None else None

    async def allowed(self, *, actor, thread_id, work=None):
        """The read rule, for one thread, or for the attempt ``work`` what ``_may_go_on`` asks. A synth whose record is damaged is nobody's."""
        rule = self._read_rule(actor.subject_id)
        if work is not None:
            rule = or_(rule, and_(AgentConversationRow.work_id == work.work_id, agent_access.has_access(actor.subject_id)))
        if self.instances is None:
            return False
        try:
            await self.instances._human(actor)
        except AgentDenied:
            return False
        async with self._sf() as session:
            return await self._synth_by(session, thread_id, rule) is not None

    async def _synth_by(self, session, thread_id, rule) -> InstanceIdentity | None:
        row = await session.scalar(
            select(AgentInstanceRow)
            .join(AgentConversationRow, AgentConversationRow.instance_id == AgentInstanceRow.id)
            .join(ThreadMetaRow, ThreadMetaRow.thread_id == AgentConversationRow.thread_id)
            .where(AgentConversationRow.thread_id == thread_id, rule)
        )
        return InstanceIdentity.from_row(row) if self._sound(row) else None

    async def synth_read_by(self, session, thread_id, user_id) -> InstanceIdentity | None:
        """The synth of this thread if this person reads it, as ``allowed`` says; callers check that their account is on."""
        return await self._synth_by(session, thread_id, self._read_rule(user_id)) if self.instances is not None else None

    async def still_allowed(self, *, actor, thread_id, session_over=None) -> bool | None:
        """``binding`` and ``allowed`` for a person, in one statement: a stream asks before every frame.

        None for a thread no synth has. The host's human lookup puts the account
        into the statement (``beside``), and asks ``session_over`` whether that
        account has ended the session the person reads with.
        """
        beside_account, account_allows = await self.instances.directory.human.beside(actor, session_over=session_over)
        query = (
            select(and_(ThreadMetaRow.thread_id.is_not(None), self._read_rule(actor.subject_id)).label("read"), AgentInstanceRow)
            .select_from(AgentConversationRow)
            .outerjoin(AgentInstanceRow, AgentInstanceRow.id == AgentConversationRow.instance_id)
            .outerjoin(ThreadMetaRow, ThreadMetaRow.thread_id == AgentConversationRow.thread_id)
            .where(AgentConversationRow.thread_id == thread_id)
        )
        async with reader_session(self._sf) as session:
            rows = (await session.execute(beside_account(query))).all()
        if not rows:
            return None
        return bool(rows[0].read) and account_allows(rows) and self._sound(rows[0].AgentInstanceRow)

    @staticmethod
    def _sound(row) -> bool:
        """A synth whose record is damaged is nobody's."""
        try:
            return row is not None and InstanceIdentity.from_row(row) is not None
        except (TypeError, ValueError):
            return False

    @classmethod
    def readable_threads(cls, user_id):
        """SQL projection of readable bound threads. Callers check that the account is on."""
        sources = select(AgentConversationRow.thread_id).join(AgentInstanceRow, AgentInstanceRow.id == AgentConversationRow.instance_id).join(ThreadMetaRow, ThreadMetaRow.thread_id == AgentConversationRow.thread_id)
        return sources.where(cls._read_rule(user_id))

    async def readable(self, session, thread_ids, user_id) -> set[str]:
        """Which of these threads this person reads, by the read rule; callers check that their account is on."""
        found = self.readable_threads(user_id).where(AgentConversationRow.thread_id.in_(set(thread_ids)))
        return set(await session.scalars(found))

    async def mutation_allowed(self, session, thread_id, user_id):
        return await self.locked_permission(session, thread_id, user_id)

    async def locked_permission(self, session, thread_id, user_id, *, shared=False):
        """The read rule under the synth's row lock, which every change of sharing or of owner takes.

        None for a thread no synth has. ``shared`` is for a reader that changes nothing.
        """
        binding = await session.get(AgentConversationRow, thread_id)
        if binding is None:
            return None
        if self.instances is None:
            return False
        # Keep it locked through the conversation mutation, so that a person whose
        # access ends cannot commit one afterwards.
        row = (await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.id == binding.instance_id).with_for_update(read=shared))).scalar_one_or_none()
        try:
            InstanceIdentity.from_row(row)
            await self.instances._human(PrincipalRef("human", user_id), session=session)
        except (AgentDenied, TypeError, ValueError, AttributeError):
            return False
        return await self._reads(session, thread_id, user_id)

    async def _reads(self, session, thread_id, user_id):
        """The read rule, for callers that already hold the locks."""
        found = select(AgentConversationRow.thread_id).join(AgentInstanceRow, AgentInstanceRow.id == AgentConversationRow.instance_id).where(AgentConversationRow.thread_id == thread_id, self._read_rule(user_id))
        return await session.scalar(found) is not None

    async def _may_go_on(self, session, thread_id, user_id, work):
        """Whether a run in this conversation is still its person's.

        The read rule decides that, except for an attempt at the assignment the
        conversation belongs to: whoever started it needs only the synth, for it
        goes on when they no longer read the assignment. ``work`` is that attempt.
        """
        binding = await session.get(AgentConversationRow, thread_id) if work is not None else None
        if binding is not None and binding.work_id == work.work_id:
            return await agent_access.access(session, binding.instance_id, user_id) is not None
        return await self._reads(session, thread_id, user_id)

    async def assignment(self, *, actor, instance_id, work_id):
        """The one conversation of an assignment. Whoever first starts work on it starts it.

        Whoever reads the assignment reads it and nobody is in it, so it has no participant.
        """
        creation_id = sha256(("synth-assignment-conversation-v1:" + work_id).encode()).hexdigest()[:32]
        return await self.create(actor=actor, instance_id=instance_id, kind="assignment", work_id=work_id, creation_id=creation_id)

    async def create(self, *, actor, instance_id, kind="conversation", thread_id=None, creation_id=None, metadata=None, display_name=None, source_thread_id=None, work_id=None, starts_empty=False, from_publication=None):
        """Start a conversation of one ``kind``; whoever starts it is its first participant.

        ``starts_empty`` says that nothing anybody else wrote will be put into it. A
        caller that does not say so, or that copies history from elsewhere, leaves the
        conversation recorded as not begun alone. A branch takes its record from
        ``source_thread_id`` instead. ``from_publication`` names the shared copy
        that is about to be taken over: the conversation begins where its source did.
        """
        from deerflow.persistence.thread_meta.sql import ThreadMetaRepository

        # Thread ID syntax remains the runtime's public contract.
        from deerflow.utils.thread_id import validate_thread_id

        thread_id = thread_id or uuid4().hex
        creation_id = creation_id or uuid4().hex
        validate_thread_id(thread_id)
        self.instances.files._operation_id(creation_id)
        if kind not in {"conversation", "telegram", "assignment"} or (kind == "assignment") != (work_id is not None):
            raise ValueError("A conversation is started on the web, in Telegram or by work on a task")
        view = await self.instances.get(actor=actor, instance_id=instance_id)
        if view.status != "active":
            raise AgentDenied("Only active instances can start conversations")

        async def admit(session, row):
            if source_thread_id is not None:
                source_thread = (await session.execute(select(ThreadMetaRow).where(ThreadMetaRow.thread_id == source_thread_id).with_for_update())).scalar_one_or_none()
                if source_thread is None:
                    raise AgentDenied("Branch source is unavailable")
            current = (await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.id == instance_id).with_for_update())).scalar_one_or_none()
            held = await agent_access.access(session, instance_id, actor.subject_id)
            if current is None or current.status != "active" or current.generation != view.generation or held is None:
                raise AgentDenied("Instance conversation admission changed")
            await self.instances._human(actor, session=session)
            if await session.get(AgentConversationRow, thread_id) is not None:
                raise AgentDenied("Conversation identity cannot be reused")
            begun_alone = starts_empty
            if source_thread_id is not None:
                source = await session.get(AgentConversationRow, source_thread_id)
                if source is None or source.instance_id != instance_id:
                    raise AgentDenied("Branch context must belong to the same instance")
                if not await self._reads(session, source_thread_id, actor.subject_id):
                    raise AgentDenied("Branch source access changed")
                # Only a conversation is branched; Telegram's and an assignment's are not.
                if source.kind != "conversation":
                    raise AgentDenied("Branch source is not a conversation")
                # Under the source thread's row lock, which adding a person takes too.
                begun_alone = source.begun_alone is True and await self._nobody_elses(session, source_thread_id, actor.subject_id)
            if source_thread_id is not None:
                # The branch holds what its source held. Under the source's row lock.
                row.began_as, row.began_at = "branch", beginning_of(source_thread.began_at, source_thread.created_at)
            if from_publication is not None:
                row.began_as, row.began_at = "branch", await conversation_began(session, shared_source(from_publication))
            if work_id is not None:
                made = await self._words_of(session, instance_id, work_id)
                if made is None or not await task_access.may_read(session, work_id, actor.subject_id):
                    raise AgentDenied("Work is unavailable")
                row.began_at, row.began_as = made
            session.add(AgentConversationRow(thread_id=thread_id, instance_id=instance_id, requester_id=actor.subject_id, creation_id=creation_id, kind=kind, work_id=work_id, begun_alone=begun_alone))
            await session.flush()
            if work_id is None:
                session.add(AgentConversationParticipantRow(thread_id=thread_id, user_id=actor.subject_id, added_at=datetime.now(UTC)))

        created = AgentConversationRow.work_id == work_id if work_id is not None else and_(AgentConversationRow.requester_id == actor.subject_id, AgentConversationRow.creation_id == creation_id)

        for attempt in range(3):
            async with self._sf() as session:
                existing = (await session.execute(select(AgentConversationRow).where(created))).scalar_one_or_none()
                if existing is not None:
                    if existing.instance_id != instance_id:
                        raise AgentConflict("Conversation creation identity belongs to another instance")
                    row = await session.get(ThreadMetaRow, existing.thread_id)
                    if row is None:
                        raise AgentDenied("Conversation retry cannot recreate a deleted chat")
                    if not await self._reads(session, existing.thread_id, actor.subject_id):
                        raise AgentDenied("Conversation retry requires a person who is in it")
                    return ThreadMetaRepository._row_to_dict(row)
            try:
                return await ThreadMetaRepository(self._sf, instance_authority=self).create(thread_id, user_id=actor.subject_id, assistant_id="lead_agent", metadata=metadata or {}, display_name=display_name, admission=admit)
            except IntegrityError as exc:
                if attempt == 2:
                    raise AgentConflict("Conversation identity was claimed concurrently") from exc

    @staticmethod
    async def _words_of(session, instance_id, work_id):
        """From when an assignment's words are, and how it began; None where it is not the synth's.

        One handed on keeps where the conversation it came from began. A timed one
        is a ``launch``: it keeps the words its task had when it was made, the
        prompt and "done when". Should one of the task's have changed since, from
        when its own are is no longer told anywhere, and they count from the day
        the task was made.
        """
        from deerflow.persistence.agent_instances.work import AgentWorkRow
        from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow
        from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

        work, piece, task = AgentWorkRow, ScheduledTaskPieceRow, ScheduledTaskRow
        query = (
            select(work.created_at, work.began_at, work.success_criteria, piece.occurrence_id, task.prompt_changed_at, task.done_when_changed_at, task.created_at)
            .outerjoin(piece, piece.work_id == work.id)
            .outerjoin(task, task.id == piece.task_id)
        )
        found = (await session.execute(query.where(work.id == work_id, work.instance_id == instance_id))).one_or_none()
        if found is None:
            return None
        made, handed_on, done_when, occurrence_id, *changed, task_made = (beginning_of(None, value) if isinstance(value, datetime) else value for value in found)
        if occurrence_id is None:
            return (made, None) if handed_on is None else (handed_on, "branch")
        carried = changed if done_when else changed[:1]
        return min(moment if moment is not None and moment <= made else task_made or made for moment in carried), "launch"

    @staticmethod
    async def _nobody_elses(session, thread_id, user_id) -> bool:
        """Whether only this person was ever in the conversation and every run in it is theirs."""
        from deerflow.persistence.run.model import RunRow

        person = AgentConversationParticipantRow
        another = exists().where(person.thread_id == thread_id, person.user_id != user_id)
        others_run = exists().where(RunRow.thread_id == thread_id, or_(RunRow.user_id.is_(None), RunRow.user_id != user_id))
        return bool(await session.scalar(select(and_(~another, ~others_run))))

    async def execution(self, *, actor, thread_id, require_ready=False, work=None):
        """What a run in this conversation may do for ``actor``. ``work`` is the attempt it runs for, already reserved."""
        instance_id = await self.binding(thread_id)
        if instance_id is None or not await self.allowed(actor=actor, thread_id=thread_id, work=work):
            raise AgentDenied("Agent conversation is unavailable")
        view = await self.instances.get(actor=actor, instance_id=instance_id)
        if view.status != "active":
            raise AgentDenied("Agent instance is not active")
        if require_ready and self.instances.execution_probe is not None:
            from deerflow.agent_instances.contract import ExecutionUnavailable

            state = await self.instances.execution_probe(view.id)
            if state.execution == "unavailable":
                raise ExecutionUnavailable(state.reason)
        async with self._sf() as session:
            definition = await self.instances._stored_definition(session, view.definition_revision)
        home = await self.instances.files.registry.get(actor=view.principal, space_id=view.home_id)
        if home.permissions & (Permission.READ | Permission.WRITE) != Permission.READ | Permission.WRITE:
            raise AgentDenied("Agent home is unavailable for execution")
        async with self._sf() as session:
            thread = await session.get(ThreadMetaRow, thread_id)
            if thread is None or not thread.incarnation:
                raise AgentDenied("Agent conversation is unavailable")
            # A person who left keeps their row, so what they wrote keeps its name.
            people = await session.scalar(select(func.count()).select_from(AgentConversationParticipantRow).where(AgentConversationParticipantRow.thread_id == thread_id))
            execution = AgentExecution(view, actor, definition, home.generation, self, thread_id, thread.incarnation, asyncio.get_running_loop(), work=work, participants=int(people or 0))
        from deerflow.agent_instances.runtime import admit_storage

        await admit_storage(self.instances, view, lambda: self.context_admission(execution))
        return execution

    async def require_ready(self, execution):
        """Recheck the person's access before deployment state, without touching storage."""
        await self._validate_authority(execution)
        if self.instances.execution_probe is not None:
            from deerflow.agent_instances.contract import ExecutionUnavailable

            state = await self.instances.execution_probe(execution.instance.id)
            if state.execution == "unavailable":
                raise ExecutionUnavailable(state.reason)

    async def admit(self, execution, *, require_ready=None):
        from deerflow.agent_instances.runtime import admit_storage

        if require_ready is None:
            require_ready = execution.work is None
        if require_ready:
            await self.require_ready(execution)
        else:
            await self._validate_authority(execution)
        await admit_storage(self.instances, execution.instance, lambda: self.validate(execution))

    async def _validate_authority(self, execution):
        if not execution.execution_allowed:
            raise AgentDenied("A conversation inspection context cannot execute")
        async with self._sf() as session:
            thread = await session.get(ThreadMetaRow, execution.thread_id)
            binding = await session.get(AgentConversationRow, execution.thread_id)
            if thread is None or thread.incarnation != execution.thread_incarnation or binding is None or binding.instance_id != execution.instance.id:
                raise AgentDenied("Agent conversation authority changed")
        current = await self.instances.get(actor=execution.requester, instance_id=execution.instance.id)
        async with self._sf() as session:
            goes_on = await self._may_go_on(session, execution.thread_id, execution.requester.subject_id, execution.work)
        if not goes_on:
            # They have access and the conversation exists, so they are out of it. In an assignment's nobody is.
            raise LeftConversation() if current.status in READABLE and binding.kind != "assignment" else AgentDenied("Agent conversation audience changed")
        self._require_current_instance(current, execution)
        return current

    @staticmethod
    def _require_current_instance(current, execution):
        """Only after the conversation and the person's access have been verified."""
        if current.status != "active" or current.generation != execution.instance.generation or current.definition_revision != execution.definition.revision:
            raise AgentLifecycleChanged(execution._workspace_identity)

    async def validate(self, execution):
        current = await self._validate_authority(execution)
        home = await self.instances.files.registry.get(actor=current.principal, space_id=current.home_id)
        if home.generation != execution.home_generation or home.permissions & (Permission.READ | Permission.WRITE) != Permission.READ | Permission.WRITE:
            raise AgentDenied("Agent storage authority changed")
        await self.context_admission(execution)

    async def context_admission(self, execution):
        """Resource→thread→instance snapshot; no model or SDK calls."""
        async with self.instances.files.registry.admitted(actor=execution.instance.principal, requests={execution.instance.home_id: (Permission.READ, execution.home_generation)}) as (session, _):
            await self.context_admission_in_session(session, execution)

    async def context_admission_in_session(self, session, execution):
        """Borrow the already-admitted Home transaction; lock thread then instance."""
        thread = (await session.execute(select(ThreadMetaRow).where(ThreadMetaRow.thread_id == execution.thread_id).with_for_update())).scalar_one_or_none()
        instance = (await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.id == execution.instance.id).with_for_update())).scalar_one_or_none()
        try:
            identity = InstanceIdentity.from_row(instance)
        except (AttributeError, TypeError, ValueError):
            raise AgentDenied("Agent context authority is unavailable") from None
        binding = await session.get(AgentConversationRow, execution.thread_id)
        if identity.status not in READABLE or identity.home_id != execution.instance.home_id or thread is None or thread.incarnation != execution.thread_incarnation or binding is None or binding.instance_id != identity.id:
            raise AgentDenied("Agent context authority changed")
        await self.instances._human(execution.requester, session=session)
        if not await self._may_go_on(session, execution.thread_id, execution.requester.subject_id, execution.work):
            held = await agent_access.access(session, identity.id, execution.requester.subject_id)
            raise LeftConversation() if held is not None and binding.kind != "assignment" else AgentDenied("Agent context access changed")
        self._require_current_instance(identity, execution)

    async def admit_file_export(self, session, inspection, home_generation):
        """Fresh human inspection while the source Home's READ/EXPORT transaction is held."""
        thread = await session.get(ThreadMetaRow, inspection.thread_id, with_for_update=True)
        instance = await session.get(AgentInstanceRow, inspection.instance.id, with_for_update=True)
        binding = await session.get(AgentConversationRow, inspection.thread_id)
        if (
            inspection.authority is not self
            or thread is None
            or thread.incarnation != inspection.thread_incarnation
            or instance is None
            or instance.generation != inspection.instance.generation
            or instance.home_id != inspection.instance.home_id
            or home_generation != inspection.home_generation
            or instance.status not in READABLE
            or binding is None
            or binding.instance_id != instance.id
            or not await self._reads(session, inspection.thread_id, inspection.requester.subject_id)
        ):
            raise AgentDenied("Agent output is unavailable")
        await self.instances._human(inspection.requester, session=session)

    async def inspection(self, *, actor, thread_id):
        """Adopted graph projection for authorized readers; never a run grant."""
        from deerflow.persistence.spaces.model import SpaceRow

        instance_id = await self.binding(thread_id)
        if instance_id is None or not await self.allowed(actor=actor, thread_id=thread_id):
            raise AgentDenied("Agent conversation is unavailable")
        async with self._sf() as session:
            row = await session.get(AgentInstanceRow, instance_id)
            definition = await self.instances._stored_definition(session, row.definition_revision)
            thread = await session.get(ThreadMetaRow, thread_id)
            home = await session.get(SpaceRow, row.home_id)
            if thread is None or home is None:
                raise AgentDenied("Agent conversation is unavailable")
            return AgentExecution(InstanceIdentity.from_row(row), actor, definition, home.generation, self, thread_id, thread.incarnation, asyncio.get_running_loop(), execution_allowed=False)

    async def update_run_metadata(self, execution, *, status=None, display_name=None, ended=False):
        """Host worker bookkeeping for the person the run answers.

        ``ended`` records how a run ended whoever it answered, so that a
        conversation its person has left does not stay running for the others.
        """
        if not ended:
            await execution.validate()
        elif display_name is not None:
            raise ValueError("An ended run records its status only")
        async with self._sf() as session, session.begin():
            await self.instances._reserve_writer(session)
            thread = (await session.execute(select(ThreadMetaRow).where(ThreadMetaRow.thread_id == execution.thread_id).with_for_update())).scalar_one_or_none()
            parent = (await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.id == execution.instance.id).with_for_update())).scalar_one_or_none()
            binding = await session.get(AgentConversationRow, execution.thread_id)
            if parent is None or thread is None or thread.incarnation != execution.thread_incarnation or binding is None or binding.instance_id != parent.id:
                raise AgentDenied("Agent execution bookkeeping authority changed")
            if not ended and (
                parent.status != "active"
                or parent.generation != execution.instance.generation
                or parent.definition_revision != execution.definition.revision
                or not await self._may_go_on(session, execution.thread_id, execution.requester.subject_id, execution.work)
            ):
                raise AgentDenied("Agent execution bookkeeping authority changed")
            if status is not None:
                thread.status = status
            if display_name is not None:
                thread.display_name = display_name
            thread.updated_at = datetime.now(UTC)
