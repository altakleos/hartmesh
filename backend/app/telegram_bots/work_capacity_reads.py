"""Read capacity as its owner over HTTP, then qualify displayed foreign facts."""

from dataclasses import dataclass

from sqlalchemy import and_, false

from app.telegram_bots.attention import AttentionReader
from app.telegram_bots.attention_authority import current_attention, prepare_attention
from app.telegram_bots.authority import AuthorityUnavailable
from app.telegram_bots.gateway_client import ChannelExecutionProtocolError
from app.telegram_bots.statement_aliases import aliased
from app.telegram_bots.task_relations import BESIDE
from app.telegram_bots.work_capacity_text import Capacity
from app.telegram_bots.work_result_identity import digest
from deerflow.access import synths as agent_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.user.model import UserRow
from deerflow.utils.file_io import await_drained


@dataclass(frozen=True)
class CapacityRead:
    capacity: Capacity
    person: str | None
    signature: str
    scope: tuple


def capacity_scope(link):
    """An owner-redacted response belongs to exactly this captured binding."""
    return tuple(getattr(link, key) for key in ("id", "owner_user_id", "agent_kind", "agent_ref", "bot_id", "telegram_user_id", "chat_id", "binding_generation", "connection_id", "token_revision", "connect_conflict_epoch"))


class WorkCapacityReader(AttentionReader):
    def __init__(self, *, gateway, **kwargs):
        super().__init__(**kwargs)
        self.gateway = gateway

    async def read(self, link):
        async def perform():
            async def current():
                await self._current(link)

            try:
                value = await self.gateway.get_work_capacity(link.owner_user_id, instance_id=link.agent_ref, before_dispatch=current)
                capacity = Capacity.parse(value)
            except (ChannelExecutionProtocolError, ValueError):
                raise AuthorityUnavailable() from None
            projection = CapacityProjection(link, capacity)
            await current_attention(self, link, projection=projection)
            return projection.source

        return await await_drained(perform())

    async def prepare(self, link, source):
        """Borrowed proof of displayed facts; the HTTP budget stays advisory."""
        if type(source) is not CapacityRead or source.scope != capacity_scope(link):
            raise AuthorityUnavailable()
        admission = await prepare_attention(self, link)
        projection = CapacityProjection(link, source.capacity, expected=source)

        async def current(*, session=None):
            return await admission(session=session, projection=projection)

        return current


class CapacityProjection:
    """Revalidate the route's displayed record, never select extra occupants."""

    def __init__(self, link, capacity, *, expected=None):
        self.link, self.capacity, self.expected = link, capacity, expected
        self.occupant = capacity.running[0] if capacity.running else None
        self.source = None

    def extend(self, query):
        self.column = len(query.column_descriptions)
        # Whether the reader may read what the synth works on is asked below: it is not what the message is about.
        work, instance, grant, person = aliased(AgentWorkRow, name=BESIDE), aliased(AgentInstanceRow), agent_access.people(), aliased(UserRow)
        shown = self.occupant
        unread = shown is not None and shown.work_id is None
        self.reads = timed_tasks.SYNTH_TASKS_READY and shown is not None and not unread
        readable = (task_access.may_read_now(shown.work_id, self.link.owner_user_id),) if self.reads else ()
        return (
            query.add_columns(work, instance, grant.c.access, person.email, *readable)
            .outerjoin(work, work.id == shown.work_id if shown and not unread else false())
            .outerjoin(instance, instance.id == (shown.instance_id if unread else work.instance_id))
            .outerjoin(grant, and_(grant.c.instance_id == instance.id, grant.c.user_id == self.link.owner_user_id, instance.status != "deleted"))
            .outerjoin(person, person.id == shown.requester_id if shown and shown.requester_id else false())
        )

    def check(self, rows):
        if capacity_scope(rows[0][0]) != capacity_scope(self.link):
            raise AuthorityUnavailable()
        work, instance, permissions, person = rows[0][self.column : self.column + 4]
        shown = self.occupant
        if shown is not None:
            if instance is None or (instance.id, instance.name) != (shown.instance_id, shown.instance_name) or not agent_access.meets(permissions):
                raise AuthorityUnavailable()
            if shown.work_id is not None and (work is None or self.reads and not rows[0][self.column + 4] or (work.id, work.instance_id, work.objective) != (shown.work_id, shown.instance_id, shown.objective)):
                raise AuthorityUnavailable()
        scope = capacity_scope(self.link)
        source = CapacityRead(self.capacity, person, digest([scope, self.capacity.signature, person]), scope)
        if self.expected is not None and self.expected != source:
            raise AuthorityUnavailable()
        self.source = source
