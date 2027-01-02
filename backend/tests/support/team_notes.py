"""Synthetic collection registry and writer confined to this test's newly created instances."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import JSON, Column, MetaData, String, Table, select

from app.gateway.team_notes import TeamNotes
from deerflow.access.team_notes import Collection, Entry, Reader
from deerflow.access.teams import require
from deerflow.persistence import memory_items as items
from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceRow, AgentMemoryRow
from deerflow.persistence.memory_item_fields import HAND, PERSON, Origin
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.spaces.model import SpaceRow

# Separate metadata, created only in the disposable accounts database.
_registry = Table("fixture_collections", MetaData(), Column("id", String, primary_key=True), Column("facts", JSON))


def reader(user, *, visible=True):
    return dict(person=str(user.id), created=user.created_at.isoformat(), visible=visible)


class IsolatedNotes(TeamNotes):
    @classmethod
    async def open(cls, case):
        host = cls(case.db.sf, clock=lambda: case.now)
        host.case = case
        host.instances = {}
        async with case.db.engine.begin() as conn:
            await conn.run_sync(_registry.create)
        return host

    def restart(self):
        host = type(self)(self.sessions, clock=self.clock)
        host.case = self.case
        host.instances = self.instances.copy()
        return host

    async def collection(self, team, kind):
        key, bot, home = (uuid4().hex for _ in range(3))
        c = self.case
        owner = str(c.other.id)
        readers = [reader(user) for user in (c.first, c.lead, c.other, c.boss)]
        facts = dict(team=team, kind=kind, version=uuid4().hex, readers=readers, entries={})
        async with self._transaction() as session:
            session.add(SpaceRow(id=home, name=kind, mode="native", custody_kind="company", backing_handle=home))
            session.add(AgentDefinitionRevisionRow(revision=bot, owner_id=owner, config={}, soul=""))
            await session.flush()
            instance = AgentInstanceRow(
                id=bot,
                name=kind,
                principal_id=f"agent:{bot}",
                owner_id=owner,
                owner_set_how="created",
                creator_id=owner,
                creation_id=bot,
                creation_request={},
                definition_revision=bot,
                home_id=home,
                generation=1,
                sharing="shared",
                status="active",
            )
            session.add(instance)
            await session.flush()
            session.add(AgentMemoryRow(instance_id=bot, epoch=1))
            await session.execute(_registry.insert().values(id=key, facts=facts))
        self.instances[key] = bot
        return key

    async def _facts(self, session, key):
        require(key in self.instances)
        return await session.scalar(select(_registry.c.facts).where(_registry.c.id == key))

    async def _put(self, session, key, facts):
        await session.execute(_registry.update().where(_registry.c.id == key).values(facts=facts))

    async def alter(self, key, *, item=None, **changes):
        async with self._transaction() as session:
            facts = await self._facts(session, key)
            target = facts["entries"][item] if item else facts
            target["version"] = uuid4().hex
            target.update(changes)
            await self._put(session, key, facts)

    async def _evidence(self, session, key, item):
        facts = await self._facts(session, key)
        entry = facts.pop("entries").get(item)
        readers = tuple(Reader(**data) for data in facts.pop("readers"))
        return Collection(key, self.instances[key], 1, readers=readers, **facts), Entry(**entry) if entry else None

    async def add(self, key, words, *, kind="ordinary", reuse=None):
        bot = self.instances[key]
        person = str(self.case.first.id)
        thread = uuid4().hex
        async with self._transaction() as session:
            facts = await self._facts(session, key)
            people = await session.run_sync(items.hold_accounts, [person])
            await session.get(AgentInstanceRow, bot, with_for_update=True)
            held = await session.run_sync(items.lock, items.of_bot(bot))
            source = Origin(PERSON, datetime.now(UTC).isoformat(), person, thread=thread, message=thread)
            result = await session.run_sync(items.add_item, held._replace(people=people), words, category="context", confidence=0.8, origin=source, learned=True, scope={"instanceId": bot})
            assert result.outcome == items.STORED
            row = await session.scalar(select(items.MemoryItemRow).where(items.where(held.memory), items.MemoryItemRow.id == result.id))
            if reuse:
                row.id = reuse
            facts["entries"][row.id] = dict(collection=key, item=row.id, identity=uuid4().hex, version=uuid4().hex, kind=kind, number=row.n, revision=row.revision)
            session.add(RunEventRow(thread_id=thread, run_id=thread, user_id=person, event_type="message", category="message", content=words, seq=1, event_metadata={"item": row.id}))
            await self._put(session, key, facts)
            return row.id

    async def save(self, actor, review):
        async with self._checked(actor, review) as (session, held, current, person):
            assert self.instances[current.collection] == held.memory.instance_id
            facts = await self._facts(session, current.collection)
            entry = facts["entries"][current.item]
            origin = Origin(HAND, datetime.now(UTC).isoformat(), person)
            if current.action == "change_note":
                result = await session.run_sync(items.change_item, held, current.item, revision=current.revision, origin=origin, content=current.replacement, scope={"instanceId": held.memory.instance_id})
                require(result == items.Done(items.STORED, current.item))
                entry.update(revision=current.revision + 1, version=uuid4().hex)
            else:
                require(current.action == "remove_note")
                result = await session.run_sync(items.remove_item, held, current.item, revision=current.revision, origin=origin)
                require(result == items.Done(items.REMOVED, current.item))
                del facts["entries"][current.item]
            await self._put(session, current.collection, facts)

    async def rows(self):
        async with self.sessions() as session:
            return {row.id: row for row in await session.execute(select(items.MemoryItemRow.__table__))}

    async def memory(self, key):
        async with self.sessions() as session:
            return await session.get(AgentMemoryRow, self.instances[key])

    async def message(self, item):
        async with self.sessions() as session:
            return next(row.content for row in await session.scalars(select(RunEventRow)) if row.event_metadata.get("item") == item)
