"""Current-recipient exports of exact Work outcome references; no worker wiring."""

from copy import deepcopy
from dataclasses import dataclass

from sqlalchemy import and_

from app.telegram_bots.attention_authority import prepare_attention
from app.telegram_bots.instance_file_exports import require_moved
from app.telegram_bots.producer import DeliveryClaimRetired, ProductSourceRetired
from app.telegram_bots.statement_aliases import aliased
from app.telegram_bots.work_actions import same_body
from deerflow.access import synths as agent_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.earlier_files import for_everyone, task_of
from deerflow.agent_instances.work_contract import WorkOutcome, WorkSource
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.spaces.model import SpaceGrantRow, SpaceRow
from deerflow.spaces.contract import Permission, PrincipalRef, SpaceDenied
from deerflow.spaces.service import SpaceFiles
from deerflow.spaces.upgrade_record import moved, resolve
from deerflow.utils.file_io import await_drained


@dataclass(frozen=True)
class _WorkFileExport:
    reader: object
    link: object
    files: SpaceFiles
    work_id: str
    outcome_id: str
    evidence_revision: int
    assignment_revision: int
    source_index: int
    source: dict
    generation: int
    current: object
    instance: object

    @property
    def actor(self):
        """The host on this synth's Home for the recipient, or the recipient on any other Space."""
        person = PrincipalRef("human", self.link.owner_user_id)
        return agent_access.area(self.instance, person) if self.source["space_id"] == self.instance.home_id else person

    def _current(self):
        if (
            self.current() is not True
            or getattr(self.reader.authority.app.state, "agent_instances", None) is not self.reader.work.agents
            or self.reader.work.agents.files is not self.files
            or getattr(self.reader.authority.app.state, "storage_spaces", None) is not self.files
        ):
            raise ProductSourceRetired()

    async def _admit(self, admission, writer, rows, *, check_delivery=None, protect_content=None, projection=None, require_write=False):
        self._current()
        admitted = rows.get(self.source["space_id"])
        if admitted is None or admitted[0].generation != self.generation:
            raise SpaceDenied("The original result file is unavailable")
        if check_delivery is not None:
            await check_delivery(writer)
        held, _target = await admission(session=writer, projection=_WorkFileProjection(self, protect_content, projection))
        if require_write and "agents:write" not in held:
            raise ProductSourceRetired()
        self._current()

    async def authorize(self, *, check_delivery=None, protect_content=None, projection=None, require_write=False):
        if type(require_write) is not bool or protect_content is not None and type(protect_content) is not bool or check_delivery is not None and not callable(check_delivery):
            raise ValueError("work-file-dispatch-required")

        async def perform():
            self._current()
            admission = await prepare_attention(self.reader, self.link)
            async with self.files.registry.admitted(actor=self.actor, requests={self.source["space_id"]: (Permission.READ | Permission.EXPORT, self.generation)}) as (writer, rows):
                await self._admit(admission, writer, rows, check_delivery=check_delivery, protect_content=protect_content, projection=projection, require_write=require_write)
            self._current()

        return await await_drained(perform())

    async def read(self, *, max_bytes, check_delivery=None, projection=None, require_write=False):
        if type(require_write) is not bool or type(max_bytes) is not int or not 0 < max_bytes <= 50_000_000 or check_delivery is not None and not callable(check_delivery):
            raise ValueError("work-file-export-limit")

        async def perform():
            self._current()
            admission = await prepare_attention(self.reader, self.link)

            path, home_id = self.source["path"], self.instance.home_id
            earlier = False
            if self.source["space_id"] == home_id:
                record = await require_moved(self.files, home_id)
                path, earlier = resolve(record, path), moved(record, path)
                if not earlier and not for_everyone(path):
                    raise SpaceDenied("The original result file is unavailable")

            async def admitted(writer, rows):
                await self._admit(admission, writer, rows, check_delivery=check_delivery, projection=projection, require_write=require_write)
                # What the synth held before the upgrade is for its owner only.
                if earlier and not agent_access.manages(await agent_access.access(writer, self.instance.id, self.link.owner_user_id)):
                    raise SpaceDenied("The original result file is unavailable")

            result = None
            try:
                result = await self.files.export_file(actor=self.actor, space_id=self.source["space_id"], path=path, max_bytes=max_bytes, follow_symlinks=False, controller_admission=admitted)
                self._current()
                return result
            finally:
                result = None

        return await await_drained(perform())


class _WorkFileProjection:
    def __init__(self, export, protect_content=None, delivery=None):
        self.export, self.protect_content, self.delivery = export, protect_content, delivery

    def extend(self, query):
        value = self.export
        work, space, grant = aliased(AgentWorkRow), aliased(SpaceRow), aliased(SpaceGrantRow)
        self.column = len(query.column_descriptions)
        result = (
            query.add_columns(work, space, agent_access.file_rights(space.id, value.link.owner_user_id, grant.permissions))
            .join(work, and_(work.instance_id == value.link.agent_ref, work.id == value.work_id))
            .join(space, space.id == value.source["space_id"])
            .outerjoin(grant, and_(grant.space_id == space.id, grant.principal_kind == "human", grant.subject_id == value.link.owner_user_id))
        )
        # A result may name a file of another task, which the reader of this one may not read.
        task = task_of(value.source["path"]) if value.source["space_id"] == value.instance.home_id else None
        self.another = timed_tasks.SYNTH_TASKS_READY and task not in {None, value.work_id}
        if self.another:
            result = result.add_columns(task_access.may_read_now(task, value.link.owner_user_id))
        return self.delivery.extend(result) if self.delivery is not None else result

    def check(self, rows):
        self._check_source(rows)
        if self.delivery is not None:
            self.delivery.check(rows)

    def check_with_permissions(self, rows, held):
        self._check_source(rows)
        if self.delivery is not None:
            qualified = getattr(self.delivery, "check_with_permissions", None)
            if qualified is not None:
                qualified(rows, held)
            else:
                self.delivery.check(rows)

    def _check_source(self, rows):
        value = self.export
        value._current()
        work, space, permission = rows[0][self.column : self.column + 3]
        if self.another and not rows[0][self.column + 3]:
            raise SpaceDenied("The original result file is unavailable")
        try:
            outcome = WorkOutcome.model_validate(work.outcome).model_dump()
        except ValueError:
            raise ProductSourceRetired() from None
        sources = outcome["sources"]
        if (
            work.status not in {"submitted", "completed"}
            or (work.outcome_id, work.assignment_revision, work.outcome_assignment_revision) != (value.outcome_id, value.assignment_revision, value.assignment_revision)
            or (outcome.get("id"), outcome.get("evidence_revision"), outcome.get("assignment_revision")) != (value.outcome_id, value.evidence_revision, value.assignment_revision)
            or type(outcome.get("evidence_revision")) is not int
            or value.source_index >= len(sources)
            or not same_body(sources[value.source_index], value.source)
        ):
            raise ProductSourceRetired()
        if (
            space.status not in {"active", "archived"}
            or space.generation != value.generation
            or permission is None
            or value.files.registry._view(space, permission).permissions & (Permission.READ | Permission.EXPORT) != Permission.READ | Permission.EXPORT
        ):
            raise SpaceDenied("The original result file is unavailable")
        if rows[0][3] == "protected" and self.protect_content is False:
            raise DeliveryClaimRetired()


async def prepare_work_file_export(reader, link, *, work_id, outcome_id, evidence_revision, source_index, current):
    if type(source_index) is not int or not 0 <= source_index < 16 or type(evidence_revision) is not int or evidence_revision < 1 or not callable(current):
        raise ValueError("work-file-source-required")

    async def perform():
        files = reader.work.agents.files
        if type(files) is not SpaceFiles or files.registry._sf.kw.get("bind") is not reader.links.session_factory.kw.get("bind") or getattr(reader.authority.app.state, "storage_spaces", None) is not files or current() is not True:
            raise ProductSourceRetired()
        admission = await prepare_attention(reader, link)
        await admission()
        record = await reader.work.get(actor=PrincipalRef("human", link.owner_user_id), instance_id=link.agent_ref, work_id=work_id)
        outcome = record.get("outcome") or {}
        if record.get("outcome_id") != outcome_id or outcome.get("evidence_revision") != evidence_revision or source_index >= len(outcome.get("sources") or []):
            raise ProductSourceRetired()
        supplied = outcome["sources"][source_index]
        if supplied.get("kind") != "space_file":
            raise SpaceDenied("The result file is unavailable")
        source = WorkSource.model_validate({key: val for key, val in supplied.items() if key != "current_contents"}).model_dump()
        person = PrincipalRef("human", link.owner_user_id)
        instance = await reader.work.agents.get(actor=person, instance_id=link.agent_ref)
        actor = agent_access.area(instance, person) if source["space_id"] == instance.home_id else person
        space = await files.registry.get(actor=actor, space_id=source["space_id"], permission=Permission.READ | Permission.EXPORT)
        export = _WorkFileExport(reader, deepcopy(link), files, work_id, outcome_id, evidence_revision, record["assignment_revision"], source_index, source, space.generation, current, instance)
        await admission(projection=_WorkFileProjection(export))
        return export

    return await await_drained(perform())


async def authorize_work_file_batch(exports, *, check_delivery, protect_content, projection, require_write=False):
    """Admit all album Spaces before one final combined source/claim snapshot."""
    if (
        type(exports) not in {tuple, list}
        or not 1 <= len(exports) <= 10
        or any(type(value) is not _WorkFileExport for value in exports)
        or type(require_write) is not bool
        or type(protect_content) is not bool
        or not callable(check_delivery)
    ):
        raise ValueError("work-file-batch-required")
    first = exports[0]
    fields = ("work_id", "outcome_id", "evidence_revision", "assignment_revision", "link")
    if len({value.source_index for value in exports}) != len(exports) or any(value.reader is not first.reader or value.files is not first.files or any(getattr(value, key) != getattr(first, key) for key in fields) for value in exports):
        raise ValueError("work-file-batch-source-conflict")

    async def perform():
        requests, actors = {}, {}
        combined = projection
        for value in reversed(exports[1:]):
            combined = _WorkFileProjection(value, protect_content, combined)
        for value in exports:
            value._current()
            identity = value.source["space_id"]
            request = Permission.READ | Permission.EXPORT, value.generation
            if identity in requests and requests[identity] != request:
                raise ProductSourceRetired()
            requests[identity], actors[identity] = request, value.actor
        admission = await prepare_attention(first.reader, first.link)
        registry = first.files.registry
        head, *rest = sorted(requests)
        async with registry.admitted(actor=actors[head], requests={head: requests[head]}) as (writer, rows):
            # The Home and any other Space are admitted as different actors, in one lock order.
            for identity in rest:
                rows |= await registry.admit_in_session(writer, actor=actors[identity], requests={identity: requests[identity]})
            await first._admit(admission, writer, rows, check_delivery=check_delivery, protect_content=protect_content, projection=combined, require_write=require_write)
        for value in exports:
            value._current()

    return await await_drained(perform())
