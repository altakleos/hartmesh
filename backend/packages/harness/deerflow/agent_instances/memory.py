"""An instance's memory: every check before a use of it, and SQL platform memory through DeerMem's portable storage port.

``InstanceMemory.admit`` holds the checks for every backend. For one that keeps memories
under names, ``admitted_memory.py`` calls it before each use; the rest here is DeerMem's.

This is not a Home filesystem writer. Resource READ admission checks the
current audience and lifecycle; native Home writes keep their existing fence.
Model calls occur between transactions. Queued storage objects retain their
original epoch even when the updater reloads after a revision conflict.

Each fact is a row of ``persistence/memory_items.py``, whose functions run in the
admitted transaction. A synth keeps no summary: none is stored, whoever sends one.
"""

import asyncio
import atexit
import contextvars
import json
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial

from sqlalchemy import select

from deerflow.agent_instances import agent_access
from deerflow.agent_instances.admitted_memory import AdmittedMemory
from deerflow.agent_instances.contract import AgentDenied, InstanceIdentity
from deerflow.agent_instances.conversations import AgentExecution
from deerflow.agents.memory.backends.deermem.deermem.core.choose import Item, Stored, digest
from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryStorage, MemoryStorageCorruption, handed_over_at, normalize_memory_data
from deerflow.agents.memory.removals import class_takes_names, takes_names
from deerflow.persistence import memory_items, memory_uses
from deerflow.persistence.agent_instances import memory_marks
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentInstanceRow, AgentMemoryRow
from deerflow.persistence.memory_clearings import Clearing
from deerflow.persistence.memory_item_fields import HAND, IMPORT, REPLY, Origin, for_owner, for_run, known_origin
from deerflow.persistence.memory_items import MemoryItemRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.spaces.contract import Permission, SpaceDenied
from deerflow.utils.file_io import FileWorkerCannotWait, await_drained, refuse_file_worker

MAX_IMPORT_BYTES = 4 * 1024 * 1024
MAX_EPOCH = 2**31 - 1
MAX_MARK_CHARS = 1024  # a message's id, which its sender can choose
# How long the thread that notes uses waits for one of them.
_USE_NOTED_WITHIN = 60
# How many facts of one change the host's loop works on before it serves others.
_AT_ONCE = 200
# How many facts a read for a run brings to the host's loop at once.
_READ_AT_ONCE = 500
_replacement = ContextVar("instance_memory_replacement", default=None)

# The owner's routes wait here for the host's loop. To answer, the loop can need
# a file-pool thread (the settings about sign-in) and one of the default pool
# (the address of the database, for a new connection). So these threads are no other
# work's, and nothing an admission waits for may run on them. Each holds at most one
# database connection, so four leave most of the database's pool to everybody else.
_MEMORY_CALLS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="instance-memory")
atexit.register(partial(_MEMORY_CALLS.shutdown, wait=False, cancel_futures=True))


async def run_memory_call(func, /, *args, **kwargs):
    """Run a synchronous call on a bound memory for a route, on threads where it may wait for the host's loop."""
    call = partial(func, *args, **kwargs)
    return await asyncio.get_running_loop().run_in_executor(_MEMORY_CALLS, contextvars.copy_context().run, call)


def _held(session, instance_id, *, write):
    """The memory's row, made with its first use. A write locks it; before a read the synth's own row is held, which every use takes."""
    memory = memory_items.of_bot(instance_id)
    try:
        row = memory_items.lock(session, memory).row if write else session.get(AgentMemoryRow, instance_id)
    except LookupError:
        row = None
    if row is None:
        row = AgentMemoryRow(instance_id=instance_id, epoch=1)
        session.add(row)
        session.flush()
    return memory_items.Held(memory, row)


def _parts(change_set):
    """A large change set as several of at most ``_AT_ONCE`` facts, so that the host's loop can do something else in between."""
    upserts, deletes = change_set.get("upserts") or [], change_set.get("deletes") or []
    if not isinstance(upserts, list) or not isinstance(deletes, list) or len(upserts) + len(deletes) <= _AT_ONCE:
        return [change_set]
    # No part sees that another one names the same fact.
    ids = [str(fact["id"]) for fact in upserts if isinstance(fact, dict) and fact.get("id")] + [str(id_) for id_ in deletes]
    if len(set(ids)) < len(ids):
        raise ValueError("Two changes to one fact")
    return [
        {**change_set, "upserts": [], "deletes": [], name: facts[start : start + _AT_ONCE]}
        # What goes makes room first, as in one change set.
        for name, facts in (("deletes", deletes), ("upserts", upserts))
        for start in range(0, len(facts), _AT_ONCE)
    ]


def _start_anew(row):
    """What the memory held is replaced: whatever still waits to be saved was bound to an earlier epoch and is refused."""
    if row.epoch >= MAX_EPOCH:
        raise AgentDenied("Memory epoch is exhausted")
    row.epoch += 1
    row.dropped = None


def _forget_what_was_said(row):
    now = datetime.now(UTC)
    row.cleared_at = max(row.cleared_at or now, now)


@dataclass(frozen=True)
class MemoryScope:
    actor: object
    instance: InstanceIdentity
    home_generation: int
    epoch: int
    owner_loop: object
    agent_name: str
    execution: AgentExecution | None = None
    management_write: bool = False
    # Read with the epoch, so both are of one moment.
    cleared_at: datetime | None = None


class InstanceMemory:
    def __init__(self, agents):
        self.agents = agents
        self._managers = {}
        self._lock = threading.RLock()
        self._closed = False
        self._finished = set()
        self._building = {}
        self._closing = False

    async def bind(self, *, actor, instance_id, execution=None, management_write=False):
        """A run uses the memory for whoever it answers; only the owner reads or changes it."""
        if execution is not None:
            if not isinstance(execution, AgentExecution) or execution.requester != actor or execution.instance.id != instance_id:
                raise AgentDenied("Memory requires its admitted instance execution")
            await execution.validate()
        view = await self.agents.get(actor=actor, instance_id=instance_id, owner=execution is None or management_write)
        home = await self.agents.files.registry.get(actor=agent_access.area(view, actor), space_id=view.home_id)
        identity = InstanceIdentity(**{key: getattr(view, key) for key in InstanceIdentity.__dataclass_fields__})
        async with self.agents._sf() as session:
            definition = await self.agents._stored_definition(session, view.definition_revision)
        scope = MemoryScope(actor, identity, home.generation, 0, asyncio.get_running_loop(), definition.config["name"].lower(), execution, management_write)
        async with self._admitted(scope, write=False, check_epoch=False) as (_session, held):
            scope = replace(scope, epoch=held.row.epoch, cleared_at=held.row.cleared_at)
        return SqlMemoryStorage(self, scope)

    @asynccontextmanager
    async def _admitted(self, scope, *, write, check_epoch=True, accounts=()):
        from deerflow.config.agents_config import AgentConfig

        agents = self.agents
        if self._closed:
            raise AgentDenied("The instance memory service is closing")
        # No filesystem WRITE/ADMIN claim: native memory is SQL state.
        try:
            async with agents.files.registry.admitted(actor=agent_access.area(scope.instance, scope.actor), requests={scope.instance.home_id: (Permission.READ, scope.home_generation)}) as (session, homes):
                if scope.execution is not None:
                    thread = (await session.execute(select(ThreadMetaRow).where(ThreadMetaRow.thread_id == scope.execution.thread_id).with_for_update())).scalar_one_or_none()
                    binding = await session.get(AgentConversationRow, scope.execution.thread_id)
                    if thread is None or thread.incarnation != scope.execution.thread_incarnation or binding is None or binding.instance_id != scope.instance.id:
                        raise AgentDenied("Memory conversation authority changed")
                # Whoever is written into an item is held here: an account comes before the synth.
                people = await session.run_sync(memory_items.hold_accounts, accounts) if accounts else {}
                instance = (await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.id == scope.instance.id).with_for_update())).scalar_one_or_none()
                held = await agent_access.access(session, scope.instance.id, scope.actor.subject_id)
                try:
                    identity = InstanceIdentity.from_row(instance)
                except (AttributeError, TypeError, ValueError):
                    raise AgentDenied("Instance memory is unavailable") from None
                if identity != scope.instance or identity.status not in {"active", "suspended"}:
                    raise AgentDenied("Instance memory generation changed")
                if held is None or (scope.execution is None and not agent_access.manages(held)):
                    raise AgentDenied("Instance memory audience changed")
                # On the connection this transaction holds: callers that each hold one and ask for another can use up the pool, and then none of them ends.
                await agents._human(scope.actor, session=session)
                if await agents.directory.owner_gone(identity, session):
                    raise AgentDenied("The owner of this instance's memory is not a current person")
                if scope.execution is not None:
                    if identity.status != "active" or homes[identity.home_id][0].status != "active" or identity.definition_revision != scope.execution.definition.revision:
                        raise AgentDenied("Instance memory execution is inactive")
                    if AgentConfig.model_validate(scope.execution.definition.config).memory_enabled is False:
                        raise AgentDenied("Instance memory is disabled by its definition")
                elif write and (not scope.management_write or identity.status != "active"):
                    raise AgentDenied("Instance memory mutation requires active management admission")
                memory = await session.run_sync(_held, identity.id, write=write)
                if memory.row.revision < 0:
                    raise MemoryStorageCorruption("Invalid instance memory revision")
                if write and check_epoch and memory.row.epoch != scope.epoch:
                    raise AgentDenied("Queued memory belongs to a retired epoch")
                yield session, memory._replace(people=people)
        except SpaceDenied:
            raise AgentDenied("Instance memory Home audience is unavailable") from None

    def admit(self, scope, *, write, operation=None, in_session=None, check_epoch=True, accounts=()):
        """Every check before one use of a bound memory, whoever keeps it, and all of them. Called off-loop.

        In the admitted transaction, run ``operation`` on the plain session and the memory, or
        await ``in_session`` with the same two. Either runs on the host's loop, which serves everybody:
        what takes long for a large memory is done before or after, on the caller's thread, or in parts.
        A write needs the epoch it was bound to; only ``clear_all`` may
        pass a false ``check_epoch``. *accounts*: the ids of whom this use may write into an
        item; they are held for the transaction, and those that still exist are the memory's ``people``.
        """
        if scope.execution is not None:
            from deerflow.config.memory_config import get_memory_config

            if not execution_memory_enabled(scope.execution, get_memory_config()):
                raise AgentDenied("Instance memory is disabled")

        async def run():
            async with self._admitted(scope, write=write, check_epoch=check_epoch, accounts=accounts) as (session, memory):
                if in_session is not None:
                    return await in_session(session, memory)
                return await session.run_sync(operation, memory)

        async def owned():
            return await await_drained(run())

        return _bridge(scope.owner_loop, owned())

    def look_at_copy(self, execution, ids):
        """What the look at a conversation's copy needs, by one small statement. Called off-loop.

        No admission: it gives the model nothing it has not got, and whoever answers was
        admitted for this run. A copy that has to be made anew is read through ``admit``.
        """

        async def look():
            async with self.agents._sf() as session:
                return (await session.execute(memory_items.held_by_copy(execution.instance.id, ids, now=datetime.now(UTC)))).all()

        if self._closed:
            raise AgentDenied("The instance memory service is closing")
        rows = _bridge(execution.owner_loop, look())
        return (rows[0].epoch if rows else 0), [row for row in rows if row.id is not None]

    def note_given(self, scope, used):
        """Count that a run was given facts, each with the time of its last use. Within a day that says nothing new, and nothing is written.

        *scope* as in ``note_use``.
        """
        now = datetime.now(UTC)
        if ids := frozenset(id_ for id_, used_at in used.items() if used_at < now - memory_items.USED_AGAIN_AFTER):
            memory_uses.NOTES.put(partial(self.note_use, scope, ids, now, always=False))

    def note_use(self, scope, fact_ids, at, *, always=True):
        """Count a use of these facts, on the thread of ``memory_uses``. Their reader was admitted, and nothing but the time changes.

        *scope*: a run's execution will do as well. Without *always* a use of the last day is enough.
        """

        async def note():
            async with self.agents._sf() as session, session.begin():
                await session.run_sync(memory_items.count_use, memory_items.of_bot(scope.instance.id), fact_ids, at=at, always=always)

        async def owned():
            await await_drained(note())

        if self._closed or not scope.owner_loop.is_running():
            return
        asyncio.run_coroutine_threadsafe(owned(), scope.owner_loop).result(_USE_NOTED_WITHIN)

    def manager(self, execution, base):
        """Called off-loop. Keep a bounded set of independent run-bound queues.

        A backend that takes names queues nothing here: what is kept for its run is the epoch.
        """
        from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem

        if type(base) is not DeerMem and not takes_names(base):
            raise NotImplementedError("The configured memory backend has no qualified instance scope")
        retiring = []
        key = id(execution)
        with self._lock:
            if self._closed or self._closing:
                raise AgentDenied("The instance memory service is closing")
            if key in self._managers:
                return self._managers[key][1]
            for old_key, (_execution, manager) in list(self._managers.items()):
                if old_key in self._finished and (isinstance(manager, AdmittedMemory) or not manager._queue.pending_count and not manager._queue.is_processing):
                    del self._managers[old_key]
                    self._finished.discard(old_key)
                    retiring.append(manager)
            pending = self._building.get(key)
            creator = pending is None
            if creator and len(self._managers) + len(self._building) >= 1024:
                raise AgentDenied("Instance memory queue capacity is exhausted")
            if creator:
                pending = Future()
                self._building[key] = pending
        # Closing ports, host-loop admission and peer waits can never own the
        # mutex taken by synchronous finish() on the host event loop.
        for manager in retiring:
            manager.close()
        if not creator:
            return pending.result()
        try:
            storage = _bridge(execution.owner_loop, self.bind(actor=execution.requester, instance_id=execution.instance.id, execution=execution))
            if takes_names(base):
                manager = AdmittedMemory.of(self, storage.scope, base)
            else:
                # The synth's brief is the one this run was admitted with; a write made after the owner changed it is refused.
                manager = base.with_storage(storage, synth=True, brief=execution.definition.soul)
            with self._lock:
                if self._closed:
                    raise AgentDenied("The instance memory service is closed")
                self._managers[key] = (execution, manager)
                self._building.pop(key)
            pending.set_result(manager)
            return manager
        except BaseException as exc:
            with self._lock:
                self._building.pop(key, None)
                self._finished.discard(key)
            pending.set_exception(exc)
            raise

    def finish(self, execution):
        with self._lock:
            if id(execution) in self._managers or id(execution) in self._building:
                self._finished.add(id(execution))

    def shutdown_flush(self, timeout):
        deadline = time.monotonic() + timeout
        with self._lock:
            self._closing = True
            building = list(self._building.values())
        completed = True
        for pending in building:
            try:
                pending.result(timeout=max(0, deadline - time.monotonic()))
            except FutureTimeoutError:
                completed = False
            except Exception:
                # A rejected construction owns no queue to flush.
                pass
        with self._lock:
            managers = list(self._managers.values())
        for _execution, manager in managers:
            completed = manager.shutdown_flush(max(0, deadline - time.monotonic())) and completed
        with self._lock:
            self._closed = True
        return completed


def _bridge(loop, coroutine):
    try:
        refuse_file_worker()
    except FileWorkerCannotWait:
        coroutine.close()
        raise
    try:
        current = asyncio.get_running_loop()
    except RuntimeError:
        current = None
    if loop is None or not loop.is_running() or current is loop:
        coroutine.close()
        raise AgentDenied("Synchronous memory requires a live host loop and a worker thread")
    return asyncio.run_coroutine_threadsafe(coroutine, loop).result()


class SqlMemoryStorage(MemoryStorage):
    isolated_summaries = True
    keeps_items = True

    def __init__(self, service, scope):
        self.service, self.scope = service, scope
        self._config = None

    def configure(self, config):
        self._config = config

    def _scope_args(self, agent_name, user_id):
        # These compatibility parameters cannot select another storage domain.
        if user_id not in (None, self.scope.actor.subject_id) or agent_name not in (None, self.scope.agent_name):
            raise AgentDenied("Memory arguments cannot change the admitted instance scope")

    def _call(self, *, write, operation=None, in_session=None, check_epoch=True, accounts=()):
        return self.service.admit(self.scope, write=write, operation=operation, in_session=in_session, check_epoch=check_epoch, accounts=accounts)

    # ── For whom it is bound ─────────────────────────────────────────────
    # A run has an execution. Without one it is the owner, on the page, who types what is added.
    def as_shown(self, item):
        """An item as ``load`` gives it, or with the host's fields for the owner, with what this reader may see of it."""
        return for_run(item) if self.scope.execution is not None else for_owner(item if "origin" in item else {**item, "origin": known_origin(item)})

    def shown(self, agent_name=None, *, user_id=None):
        """The whole memory as this reader may see it."""
        document, items = self._read(agent_name, user_id, whole=self.scope.execution is None)
        return {**document, "facts": [self.as_shown(item) for item in items]}

    # ── One item ─────────────────────────────────────────────────────────
    def _act(self, operation, *args, message=None, **more):
        """Do one thing with one item now; the outcome, the item as this reader may see it, how many there are and the revision."""
        execution, actor = self.scope.execution, self.scope.actor.subject_id
        accounts = (actor,) if execution is None else ()

        def act(session, held):
            # Now that it is its turn: of two at once the later one has the later time.
            at = datetime.now(UTC).isoformat()
            origin = Origin(HAND, at, by_id=actor) if execution is None else Origin(REPLY, at, thread=execution.thread_id, message=message)
            done = operation(session, held, *args, origin=origin, **more)
            item = memory_items.read_items(session, held.memory, {done.id}, whole=True) if done.id else []
            return done.outcome, item, memory_items.count_items(session, held.memory), held.row.revision

        outcome, item, total, revision = self._call(write=True, operation=act, accounts=accounts)
        return outcome, self.as_shown(item[0]) if item else None, total, revision

    def _act_on(self, item_id, operation, **more):
        try:
            return self._act(operation, item_id, **more)[1:]
        except AgentDenied:
            # A paused synth's memory can be read and not changed. Whoever may read it is told
            # that an item is not there; the read refuses anybody else as the change did.
            if self.read_item(item_id) is None:
                raise KeyError(item_id) from None
            raise

    def add_item(self, content, category, confidence, *, message=None, agent_name=None, user_id=None):
        self._scope_args(agent_name, user_id)
        room = {"limit": self._config.max_facts, "notes": self._config.eviction_audit_max_entries}
        outcome, *answer = self._act(memory_items.add_item, content, category=category, confidence=confidence, scope=self._items_scope, message=message, **room)
        if outcome == memory_items.THERE and self.scope.execution is not None:
            raise ValueError("Duplicate fact")
        return answer

    def change_item(self, item_id, content, category, confidence, *, revision=None, message=None, agent_name=None, user_id=None):
        self._scope_args(agent_name, user_id)
        return self._act_on(item_id, memory_items.change_item, content=content, category=category, confidence=confidence, revision=revision, scope=self._items_scope, message=message)

    def remove_item(self, item_id, *, revision=None, message=None, agent_name=None, user_id=None):
        self._scope_args(agent_name, user_id)
        return self._act_on(item_id, memory_items.remove_item, revision=revision, message=message)

    def read_item(self, item_id, *, agent_name=None, user_id=None):
        self._scope_args(agent_name, user_id)
        found = self._call(write=False, operation=lambda session, held: memory_items.read_items(session, held.memory, memory_items.findable(item_id), whole=True))
        return self.as_shown(found[0]) if found else None

    @property
    def _items_scope(self):
        return {"instanceId": self.scope.instance.id}

    def before_extraction(self, user_id=None):
        self._call(write=True, operation=lambda _session, _memory: None)

    def _learns_from(self, thread_id):
        # Only the admission of a run holds its conversation, so that no place is kept of a deleted one.
        return self.scope.execution is not None and thread_id == self.scope.execution.thread_id

    def get_extraction_watermark(self, thread_id, *, agent_name, user_id=None):
        self._scope_args(agent_name, user_id)
        if not self._learns_from(thread_id):
            return None
        return self._call(write=False, in_session=lambda session, _memory: memory_marks.read_mark(session, self.scope.instance.id, thread_id))

    def set_extraction_watermark(self, thread_id, watermark, *, agent_name, user_id=None):
        """Keep the place learned up to, unless a later hand-over has set one. Clearing leaves it."""
        self._scope_args(agent_name, user_id)
        if watermark is None or not self._learns_from(thread_id) or sum(map(len, watermark)) > MAX_MARK_CHARS:
            return
        mark, handed_at = list(watermark), handed_over_at.get() or datetime.now(UTC)

        async def keep(session, _memory):
            await memory_marks.keep_mark(session, self.scope.instance.id, thread_id, mark, handed_at)
            if self._config.watermark_max_keys > 0:
                await memory_marks.drop_oldest_marks(session, self.scope.instance.id, self._config.watermark_max_keys)

        self._call(write=True, in_session=keep)

    def _read(self, agent_name, user_id, *, whole):
        self._scope_args(agent_name, user_id)

        def read(session, held):
            rows = memory_items.read_rows(session, held.memory, whole=whole) if agent_name is not None else []
            return memory_items.document_without_items(held.row), rows

        document, rows = self._call(write=False, operation=read)
        return document, memory_items.items_of(rows, whole=whole)

    def load(self, agent_name=None, *, user_id=None):
        # An import answers with what it reads at its end, and its owner sees the host's fields too.
        document, items = self._read(agent_name, user_id, whole=_replacement.get() is self)
        return {**document, "facts": items}

    def to_choose(self, *, agent_name=None, user_id=None, earlier=False):
        """The items a run's choice is made from. The loop gets them in parts, and the caller's thread makes them ready."""
        self._scope_args(agent_name, user_id)

        async def read(session, held):
            found = await session.stream(memory_items.to_choose(held.memory, earlier=earlier), execution_options={"yield_per": _READ_AT_ONCE})
            return held.row.epoch, [row async for part in found.partitions() for row in part]

        epoch, rows = self._call(write=False, in_session=read)
        memory = self.scope.instance.id
        items = tuple(Item(memory, row.id, row.text, row.category, row.confidence, row.used_at, by_hand=row.by_hand, made_on=row.made_at.date(), expires_at=row.expires_at, words=row.words or None, cutter=row.cutter or None) for row in rows)
        avoid = {(memory, row.id): row.avoid for row in rows if row.avoid and row.avoid.strip()}
        old = {(memory, row.id): tuple(digest(text["text"]) for text in json.loads(row.earlier)) for row in rows if row.earlier} if earlier else {}
        return Stored(memory, items, str(epoch), avoid, old)

    def note_given(self, used):
        self.service.note_given(self.scope, used)

    def reload(self, agent_name=None, *, user_id=None):
        return self.load(agent_name, user_id=user_id)

    def apply_changes(self, change_set, *, agent_name=None, user_id=None, expected_manifest_revision=None, allow_manifest_rebase=False):
        """Store the facts that differ and return what was applied, as the storage in files does. Summaries are not stored."""
        self._scope_args(agent_name, user_id)
        if agent_name is None and (change_set.get("upserts") or change_set.get("deletes")):
            raise ValueError("Invalid fact changes")
        importing, parts = _replacement.get() is self, _parts(change_set)
        importer = self.scope.actor.subject_id
        imported = Origin(IMPORT, datetime.now(UTC).isoformat(), by_id=importer) if importing else None

        async def apply(session, held):
            if importing and not self.scope.management_write:
                raise AgentDenied("Memory replacement requires current management admission")
            row, before, stored = held.row, held.row.revision, []
            expected = expected_manifest_revision
            for part in parts:
                stored += await session.run_sync(
                    memory_items.apply_changes,
                    held,
                    part,
                    scope=self._items_scope,
                    expected_revision=expected,
                    rebase=allow_manifest_rebase,
                    # Only a file says which facts its owner typed. Any other caller sends facts as it read them.
                    take_by_hand=importing,
                    imported=imported,
                )
                expected = row.revision
            # One change, however many parts it had.
            row.revision = min(row.revision, before + 1)
            if importing:
                _start_anew(row)
                if row.revision != before:
                    _forget_what_was_said(row)
            state = memory_items.document_without_items(row)
            return {"complete": False, **{key: state[key] for key in ("version", "revision", "lastUpdated")}, "upsertedFacts": stored, "deletedFactIds": list(change_set.get("deletes") or [])}

        return self._call(write=True, in_session=apply, accounts=(importer,) if importing else ())

    def save(self, memory_data, agent_name=None, *, user_id=None, expected_revision=None):
        current = self.load(agent_name, user_id=user_id)
        if expected_revision is None:
            expected_revision = current["revision"]
        incoming = normalize_memory_data(memory_data)["facts"]
        there, kept = {fact["id"]: fact["revision"] for fact in current["facts"]}, {fact["id"] for fact in incoming}
        self.apply_changes(
            {
                "upserts": incoming,
                "upsertRevisions": {id_: there.get(id_) for id_ in kept},
                "deletes": [id_ for id_ in there if id_ not in kept],
                "deleteRevisions": there,
            },
            agent_name=agent_name,
            user_id=user_id,
            expected_manifest_revision=expected_revision,
        )
        return True

    def clear_all(self, *, user_id=None):
        """Empty the memory and record when, with a new epoch, in one transaction.

        It does not ask for the epoch it was bound to: of two clearings that overlap, both succeed.
        """
        self._scope_args(None, user_id)

        def clear(session, held):
            _start_anew(held.row)
            _forget_what_was_said(held.row)
            memory_items.clear(session, held)
            return memory_items.document_without_items(held.row), held.row.epoch, held.row.cleared_at

        document, epoch, cleared_at = self._call(write=True, operation=clear, check_epoch=False)
        self.scope = replace(self.scope, epoch=epoch, cleared_at=cleared_at)
        return document

    def replace_from_import(self, memory_data, *, agent_name, user_id, updater):
        """Validate/cap through the existing updater, then retire older jobs.

        An import brings facts and nothing else: no summary of anyone, and no conversation a fact was learned in.
        The thread ids of an export (or of anybody's document) are not kept; what the owner imports is the owner's.
        """
        if len(json.dumps(memory_data, ensure_ascii=False, allow_nan=False).encode("utf-8")) > MAX_IMPORT_BYTES:
            raise ValueError("The instance memory import exceeds 4 MiB")
        if isinstance(memory_data, dict):
            facts = memory_data.get("facts")
            memory_data = {
                **memory_data,
                "user": {},
                "history": {},
                **({"facts": [{**fact, "source": "import"} if isinstance(fact, dict) else fact for fact in facts]} if isinstance(facts, list) else {}),
            }
        token = _replacement.set(self)
        try:
            document = updater.import_memory_data(memory_data, agent_name=agent_name, user_id=user_id, replace_shared_summaries=True)
        finally:
            _replacement.reset(token)
        return {**document, "facts": [self.as_shown(item) for item in document["facts"]]}

    def get_fact_usage(self, *, agent_name, user_id=None):
        """When each fact was last used, as one use: a row keeps the time and no count."""
        self._scope_args(agent_name, user_id)

        def read(session, held):
            return session.execute(select(MemoryItemRow.id, MemoryItemRow.used_at).where(memory_items.where(held.memory))).all()

        return {id_: {"accessCount": 1, "accessHeat": 1.0, "lastAccessedAt": used_at.isoformat()} for id_, used_at in self._call(write=False, operation=read)}

    def record_fact_accesses(self, fact_ids, *, agent_name, user_id=None, accessed_at=None):
        """Handed to a thread of its own, so that whoever found the facts does not wait."""
        self._scope_args(agent_name, user_id)
        memory_uses.NOTES.put(partial(self.service.note_use, self.scope, frozenset(fact_ids), accessed_at or datetime.now(UTC)))

    def record_capacity_eviction(self, decision, *, max_facts, agent_name, user_id=None, occurred_at=None, shadow_decision=None):
        """Note the ids of what was dropped, as ``memory_items.make_room`` does."""
        self._scope_args(agent_name, user_id)
        most = min(memory_items.NOTES_OF_DROPPED, self._config.eviction_audit_max_entries)
        if not decision.evicted or most == 0:
            return
        ids = [item.fact_id for item in decision.evicted]
        self._call(write=True, operation=lambda _session, held: memory_items.note_dropped(held, ids, max_facts, most=most))


def instance_memory_service(agents):
    service = getattr(agents, "memory_service", None)
    if service is None:
        service = agents.memory_service = InstanceMemory(agents)
    return service


def _keeps_instance_memory(storage_class, retrieval_adapter) -> bool:
    """The storage settings of DeerMem under which an instance has a memory."""
    return storage_class in ("", "file", "markdown") and retrieval_adapter in ("", "fts5")


def _settings_keep_instance_memory(config) -> bool:
    return _keeps_instance_memory(config.backend_config.get("storage_class", ""), config.backend_config.get("retrieval_adapter", "fts5"))


def _keeps_instances(manager_class, config) -> bool:
    """Whether instances have a memory under this backend: one that takes names, or DeerMem with these settings."""
    from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem

    return class_takes_names(manager_class) or manager_class is DeerMem and _settings_keep_instance_memory(config)


def instance_memory_backend(host_factory):
    """The installation's backend if instances have a memory under it, otherwise None. Called off-loop.

    For the owner's routes and a search of several memories; runs ask
    ``execution_memory_enabled``. It looks at the settings and at the backend in
    use, which was built from the settings of its time.
    """
    from deerflow.agents.memory.manager import _resolve_manager_class
    from deerflow.config.memory_config import get_memory_config

    config = get_memory_config()
    manager_class = _resolve_manager_class(config.manager_class)
    if not _keeps_instances(manager_class, config):
        return None
    base = host_factory()
    if type(base) is not manager_class:
        return None
    return base if takes_names(base) or _keeps_instance_memory(base._config.storage_class, base._config.retrieval_adapter) else None


def execution_memory_enabled(execution, config):
    """Cheap class capability resolution during off-loop graph assembly."""
    from deerflow.agents.memory.manager import _resolve_manager_class

    if not isinstance(execution, AgentExecution) or not execution.execution_allowed or not config.enabled or execution.definition.config.get("memory_enabled", True) is False:
        return False
    if not agent_access.meets(getattr(execution.instance, "access", None)):
        return False
    return _keeps_instances(_resolve_manager_class(config.manager_class), config)


def get_instance_memory_manager(execution, host_factory):
    from deerflow.agents.memory.manager import _resolve_manager_class
    from deerflow.config.memory_config import get_memory_config

    config = get_memory_config()
    if not execution_memory_enabled(execution, config):
        raise NotImplementedError("Instance memory is disabled or the configured backend scope is unsupported")
    execution.validate_sync()
    base = host_factory()
    # The settings of now chose; the backend in use was built from those of its time.
    if type(base) is not _resolve_manager_class(config.manager_class):
        raise NotImplementedError("The configured memory backend is not the one in use")
    return instance_memory_service(execution.authority.instances).manager(execution, base)


def synth_clearing(manager) -> Clearing | None:
    """When a synth's memory was cleared, as it was bound; ``None`` for a memory that is not a synth's.

    A clearing since then has raised the epoch, so this binding stores nothing any more.
    """
    bound = manager if isinstance(manager, AdmittedMemory) else getattr(manager, "_storage", None)
    return Clearing(bound.scope.cleared_at, under_way=False) if isinstance(bound, AdmittedMemory | SqlMemoryStorage) else None


async def validate_memory_audience(execution):
    """Retire an already-injected context when its whole-memory audience changes."""
    from deerflow.config.memory_config import get_memory_config

    if not await asyncio.to_thread(lambda: execution_memory_enabled(execution, get_memory_config())):
        raise AgentDenied("The injected instance memory capability is no longer available")

    async def admit():
        await instance_memory_service(execution.authority.instances).bind(actor=execution.requester, instance_id=execution.instance.id, execution=execution)

    if asyncio.get_running_loop() is execution.owner_loop:
        await admit()
    elif execution.owner_loop is not None and execution.owner_loop.is_running():
        await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(admit(), execution.owner_loop))
    else:
        raise AgentDenied("The instance memory authority loop is unavailable")


def finish_execution_memory(execution):
    service = getattr(getattr(execution.authority, "instances", None), "memory_service", None)
    if service is not None:
        service.finish(execution)
