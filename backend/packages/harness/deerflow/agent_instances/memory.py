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
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial

from sqlalchemy import select

from deerflow.agent_instances import agent_access, person_memory
from deerflow.agent_instances.admitted_memory import AdmittedMemory
from deerflow.agent_instances.contract import AgentDenied, InstanceIdentity
from deerflow.agent_instances.conversations import AgentExecution
from deerflow.agents.memory.backends.deermem.deermem.core import mixed
from deerflow.agents.memory.backends.deermem.deermem.core.relevance import cutter, rank_items
from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryStorageCorruption, handed_over_at, normalize_memory_data
from deerflow.agents.memory.item_storage import ItemStorage, at_its_turn
from deerflow.agents.memory.removals import class_takes_names, takes_names
from deerflow.persistence import memory_items, memory_uses, memory_words
from deerflow.persistence.agent_instances import memory_marks
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentInstanceRow, AgentMemoryRow
from deerflow.persistence.memory_clearings import SynthClearing
from deerflow.persistence.memory_item_fields import for_owner, for_run
from deerflow.persistence.thread_meta.beginning import beginning_of
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.spaces.contract import Permission, SpaceDenied
from deerflow.utils.file_io import FileWorkerCannotWait, await_drained, refuse_file_worker

# The proxies let as much through to the routes of a memory.
MAX_IMPORT_BYTES = 32 * 1024 * 1024
MAX_EPOCH = 2**31 - 1
MAX_MARK_CHARS = 1024  # a message's id, which its sender can choose
# How long the thread that notes uses waits for one of them.
_USE_NOTED_WITHIN = 60
# How many facts of one change the host's loop works on before it serves others.
_AT_ONCE = 200
# So many read a large memory of a synth for the start of a conversation at a time, as for people's.
# Many at once take longer altogether, above all on SQLite, and leave no connection to anybody else.
_READS_AT_ONCE = 3
# How many rows a read of the whole memory brings to the host's loop at once.
_READ_AT_ONCE = 500
# How many texts a search reads with one statement.
_SEARCHED_AT_ONCE = 1000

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


def _held(session, instance_id, *, write, measured=False):
    """The memory's row, made with its first use. A write locks it; before a read the synth's own row is held, which every use takes. *measured*: ask whether it is large as well."""
    memory = memory_items.of_bot(instance_id)
    row, large = None, False
    try:
        if write:
            row = memory_items.lock(session, memory).row
        elif not measured:
            row = session.get(AgentMemoryRow, instance_id)
        elif found := session.execute(select(AgentMemoryRow, memory_items.is_large(memory)).where(AgentMemoryRow.instance_id == instance_id)).one_or_none():
            row, large = found
    except LookupError:
        pass
    if row is None:
        row = AgentMemoryRow(instance_id=instance_id, epoch=1)
        session.add(row)
        session.flush()
    return memory_items.Held(memory, row, large=large)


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


async def _in_parts(session, statement):
    """Every row of a large read. The host's loop serves others between two parts."""
    found = await session.stream(statement, execution_options={"yield_per": _READ_AT_ONCE})
    return [row async for part in found.partitions() for row in part]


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
    # When the run's conversation was made, if it is a branch: what was said before then was said in another one.
    branched_at: datetime | None = None
    # What ``memory_items.is_large`` said then: whether a read of all items comes before its admission.
    large: bool = False
    # A run's memory of its person with the synth, not the synth's own; ``epoch`` is then its number.
    with_person: bool = False

    @property
    def memory(self):
        return memory_items.of_person_with(self.actor.subject_id, self.instance.id) if self.with_person else memory_items.of_bot(self.instance.id)


def _number(held):
    return held.row.number if held.memory.user_id else held.row.epoch


class InstanceMemory:
    def __init__(self, agents):
        self.agents = agents
        self._managers = {}
        self._lock = threading.RLock()
        self._closed = False
        self._finished = set()
        self._building = {}
        self._closing = False
        self._reading = asyncio.Semaphore(_READS_AT_ONCE)

    async def bind(self, *, actor, instance_id, execution=None, management_write=False, with_person=False):
        """A run uses the memory for whoever it answers; only the owner reads or changes it.

        *with_person* binds what that person and the synth have between them instead, for a run only (``person_memory.py``).
        """
        if with_person and execution is None:
            raise AgentDenied("What a person has with a synth is used by their runs")
        if execution is not None:
            if not isinstance(execution, AgentExecution) or execution.requester != actor or execution.instance.id != instance_id:
                raise AgentDenied("Memory requires its admitted instance execution")
            await execution.validate()
        view = await self.agents.get(actor=actor, instance_id=instance_id, owner=execution is None or management_write)
        home = await self.agents.files.registry.get(actor=agent_access.area(view, actor), space_id=view.home_id)
        identity = InstanceIdentity(**{key: getattr(view, key) for key in InstanceIdentity.__dataclass_fields__})
        async with self.agents._sf() as session:
            definition = await self.agents._stored_definition(session, view.definition_revision)
        scope = MemoryScope(actor, identity, home.generation, 0, asyncio.get_running_loop(), definition.config["name"].lower(), execution, management_write, with_person=with_person)
        async with self._admitted(scope, write=False, check_epoch=False, measured=execution is not None and not with_person) as (session, held):
            # Held by the admission, so this asks nothing.
            thread = await session.get(ThreadMetaRow, execution.thread_id) if execution is not None else None
            branched_at = beginning_of(None, thread.created_at) if thread is not None and thread.began_as == "branch" else None
            scope = replace(scope, epoch=_number(held), cleared_at=held.row.cleared_at, large=held.large, branched_at=branched_at)
        return SqlMemoryStorage(self, scope)

    @asynccontextmanager
    async def _admitted(self, scope, *, write, check_epoch=True, accounts=(), measured=False):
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
                if scope.with_person and write:
                    # Whose memory it is too, so that nothing is stored while the account is being deleted.
                    accounts = {*accounts, scope.actor.subject_id}
                people = await session.run_sync(memory_items.hold_accounts, accounts) if accounts else {}
                if scope.with_person and write and scope.actor.subject_id not in people:
                    raise AgentDenied("Nothing more is remembered of this person")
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
                if scope.with_person:
                    memory, state = await session.run_sync(person_memory.of_run, scope.execution, write=write)
                    # Before the first thing is kept there is no number to be raised, only the time.
                    current = state.number == scope.epoch and state.cleared_at == scope.cleared_at
                else:
                    memory = await session.run_sync(_held, identity.id, write=write, measured=measured)
                    current = memory.row.epoch == scope.epoch
                if memory.row.revision < 0:
                    raise MemoryStorageCorruption("Invalid instance memory revision")
                if write and check_epoch and not current:
                    raise AgentDenied("Queued memory belongs to a retired epoch")
                yield session, memory._replace(people=people)
        except SpaceDenied:
            raise AgentDenied("Instance memory Home audience is unavailable") from None

    @staticmethod
    def _refuse_if_disabled(scope):
        if scope.execution is not None:
            from deerflow.config.memory_config import get_memory_config

            if not execution_memory_enabled(scope.execution, get_memory_config()):
                raise AgentDenied("Instance memory is disabled")

    def admit(self, scope, *, write, operation=None, in_session=None, check_epoch=True, accounts=()):
        """Every check before one use of a bound memory, whoever keeps it, and all of them. Called off-loop.

        In the admitted transaction, run ``operation`` on the plain session and the memory, or
        await ``in_session`` with the same two. Either runs on the host's loop, which serves everybody:
        what takes long for a large memory is done before or after, on the caller's thread, or in parts.
        A write needs the epoch it was bound to; only ``clear_all`` may
        pass a false ``check_epoch``. *accounts*: the ids of whom this use may write into an
        item; they are held for the transaction, and those that still exist are the memory's ``people``.
        """
        self._refuse_if_disabled(scope)

        async def run():
            async with self._admitted(scope, write=write, check_epoch=check_epoch, accounts=accounts) as (session, memory):
                if in_session is not None:
                    return await in_session(session, memory)
                return await session.run_sync(operation, memory)

        async def owned():
            return await await_drained(run())

        return _bridge(scope.owner_loop, owned())

    def read_then_admit(self, scope, read):
        """The epoch and what ``await read(session, memory)`` finds, for a read that takes long. Called off-loop.

        Everybody who starts a conversation with the synth waits for the locks of an admission,
        on SQLite even everybody who starts one with any. So the read comes first, without them,
        and the admission after it: whoever was excluded before or during the read is refused and
        gets nothing of it. If the memory changed meanwhile, it is read once more, under the locks.
        """
        memory = memory_items.of_bot(scope.instance.id)

        async def run():
            async with self._reading, self.agents._sf() as session:
                asked = select(AgentMemoryRow.epoch, AgentMemoryRow.revision).where(AgentMemoryRow.instance_id == scope.instance.id)
                return (await session.execute(asked)).one_or_none(), await read(session, memory)

        async def owned():
            return await await_drained(run())

        async def still_so(session, held):
            return held.row.epoch, found if (held.row.epoch, held.row.revision) == was else await read(session, memory)

        self._refuse_if_disabled(scope)
        was, found = _bridge(scope.owner_loop, owned())
        return self.admit(scope, write=False, in_session=still_so)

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

    def look_at_both(self, execution, ids, theirs):
        """``look_at_copy`` for a run that may use what its person has with the synth: *theirs* are the ids of that memory. As one statement."""

        async def look():
            async with self.agents._sf() as session:
                return (await session.execute(person_memory.held_by_copy(execution, ids, theirs, now=datetime.now(UTC)))).all()

        if self._closed:
            raise AgentDenied("The instance memory service is closing")
        return person_memory.held(_bridge(execution.owner_loop, look()))

    def note_given(self, scope, used, *, with_person=False):
        """Count that a run was given facts, each with the time of its last use. Within a day that says nothing new, and nothing is written.

        *scope* and *with_person* as in ``note_use``.
        """
        now = datetime.now(UTC)
        if ids := frozenset(id_ for id_, used_at in used.items() if used_at < now - memory_items.USED_AGAIN_AFTER):
            memory_uses.NOTES.put(partial(self.note_use, scope, ids, now, always=False, with_person=with_person))

    def note_use(self, scope, fact_ids, at, *, always=True, with_person=False):
        """Count a use of these facts, on the thread of ``memory_uses``. Their reader was admitted, and nothing but the time changes.

        *scope*: a run's execution will do as well. Without *always* a use of the last day is enough.
        *with_person*: they are of what its person has with the synth.
        """
        if isinstance(scope, MemoryScope):
            memory = replace(scope, with_person=True).memory if with_person else scope.memory
        else:
            memory = memory_items.of_person_with(scope.requester.subject_id, scope.instance.id) if with_person else memory_items.of_bot(scope.instance.id)

        async def note():
            async with self.agents._sf() as session, session.begin():
                await session.run_sync(memory_items.count_use, memory, fact_ids, at=at, always=always)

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


class SqlMemoryStorage(ItemStorage):
    isolated_summaries = True

    def __init__(self, service, scope):
        self.service, self.scope = service, scope
        self._config = None
        self.synth_learning_prompt = None

    def configure(self, config):
        self._config = config
        # Only an admitted run can learn into the synth's own rows.
        if self.scope is not None and not self.scope.with_person and self.scope.execution is not None:
            from deerflow.config.app_config import peek_loaded_app_config
            from deerflow.config.prompt_pack import select_synth_prompt

            self.synth_learning_prompt = select_synth_prompt(peek_loaded_app_config(use_runtime_override=False), legacy=config.prompts_dir is not None)

    def _scope_args(self, agent_name, user_id):
        # These compatibility parameters cannot select another storage domain.
        if user_id not in (None, self.scope.actor.subject_id) or agent_name not in (None, self.scope.agent_name):
            raise AgentDenied("Memory arguments cannot change the admitted instance scope")

    def _call(self, *, write, operation=None, in_session=None, check_epoch=True, accounts=()):
        return self.service.admit(self.scope, write=write, operation=operation, in_session=in_session, check_epoch=check_epoch, accounts=accounts)

    # ── What ``ItemStorage`` asks ────────────────────────────────────────
    # A run has an execution. Without one it is the owner, on the page, who types what is added.
    @property
    def _typed(self):
        return self.scope.execution is None

    @property
    def _thread(self):
        return self.scope.execution.thread_id

    @property
    def _see(self):
        return for_owner if self._typed else for_run

    def _actor(self, user_id):
        return self.scope.actor.subject_id

    def _items_scope(self, agent_name, user_id):
        of_bot = {"instanceId": self.scope.instance.id}
        return {**of_bot, "userId": self.scope.actor.subject_id} if self.scope.with_person else of_bot

    def _admitted(self, work, agent_name, user_id, *, write, accounts=()):
        self._scope_args(agent_name, user_id)
        return self._call(write=write, operation=work, accounts=accounts)

    def _act_on(self, item_id, operation, *, agent_name, user_id, **more):
        self._scope_args(agent_name, user_id)
        try:
            return super()._act_on(item_id, operation, agent_name=agent_name, user_id=user_id, **more)
        except AgentDenied:
            # A paused synth's memory can be read and not changed. Whoever may read it is told
            # that an item is not there; the read refuses anybody else as the change did.
            if self.read_item(item_id) is None:
                raise KeyError(item_id) from None
            raise

    def _listed(self, agent_name, user_id):
        """Read a slice at a time, so the loop serves others between two."""
        self._scope_args(agent_name, user_id)

        async def read(session, held):
            listed, after = [], None
            while True:
                part = await session.run_sync(memory_items.text_rows, held.memory, after=after, limit=_SEARCHED_AT_ONCE)
                listed += part
                if len(part) < _SEARCHED_AT_ONCE:
                    return listed
                after = part[-1]

        return self._call(write=False, in_session=read)

    def before_extraction(self, user_id=None):
        self._call(write=True, operation=lambda _session, _memory: None)

    def _learns_from(self, thread_id):
        # Only the admission of a run holds its conversation, so that no place is kept of a deleted one.
        # The place is the synth's: for its memory with a person none is kept.
        return self.scope.execution is not None and not self.scope.with_person and thread_id == self.scope.execution.thread_id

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

    def _names(self, agent_name, user_id):
        return self.scope.memory

    def _rows(self, agent_name, user_id, *, whole, also=(), to_learn=False):
        """The loop gets the rows in parts, and the caller's thread makes items of them."""
        self._scope_args(agent_name, user_id)

        async def read(session, held):
            rows = await _in_parts(session, memory_items.every_row(held.memory, whole=whole, also=also)) if agent_name is not None else []
            return memory_items.document_without_items(held.row), rows

        return self._call(write=False, in_session=read)

    def load(self, agent_name=None, *, user_id=None):
        document, items = self._read(agent_name, user_id, whole=False)
        return {**document, "facts": items}

    def to_choose(self, *, agent_name=None, user_id=None, earlier=False, with_person=False, model=None):
        """Read both memories under the same conversation admission when the person is alone."""
        from deerflow.agents.memory import reach

        self._scope_args(agent_name, user_id)
        execution, name = self.scope.execution, self.scope.instance.id
        with_person = with_person and reach.may_have_persons(execution)

        async def read(session, memory, beside=None):
            statement = memory_items.to_choose(memory, earlier=earlier, beside=beside, model=model)
            return await _in_parts(session, statement) if model else await session.scalar(statement)

        async def read_admitted(session, held):
            state = await session.run_sync(person_memory.state_in, execution) if with_person else None
            if state is None:
                return _number(held), await read(session, held.memory), None
            beside = memory_items.of_person_with(execution.requester.subject_id, name)
            return _number(held), await read(session, held.memory, beside), state

        if self.scope.large and not with_person:
            number, rows = self.service.read_then_admit(self.scope, read)
            state = None
        else:
            number, rows, state = self._call(write=False, in_session=read_admitted)
        if state is None:
            return self._stored(name, rows, str(number), earlier=earlier)
        theirs = person_memory.note_name(name)
        stored = self._stored(name, rows, str(number), earlier=earlier, key=lambda row: (theirs if row.user_id else name, row.id))
        return replace(stored, others=(), persons=(theirs, person_memory.mark(state)))

    def look_up_with_person(self, query, limit):
        """One snapshot, including the person's facts only while the conversation is theirs alone."""
        execution = self.scope.execution

        async def read(session, held):
            allowed = await session.run_sync(person_memory.state_in, execution)
            where = memory_items.where(held.memory)
            if allowed is not None:
                where |= memory_items.where(memory_items.of_person_with(execution.requester.subject_id, execution.instance.id))
            row = memory_items.MemoryItemRow
            statement = select(*memory_items.row_columns(), row.n.label("key"), row.words, row.cutter, row.instance_id, row.user_id, row.agent_name).where(where)
            if call:
                statement = statement.add_columns(memory_items.vector_for(model)).order_by(row.n)
            return await _in_parts(session, statement)

        with mixed.reading(self._config, query) as (call, model):
            rows = self._call(write=False, in_session=read)
        self._want_words(rows, None, None)
        chosen = [row for _, row in rank_items([rows], query, limit=limit)]
        if not chosen and (literal := query.strip().lower()):
            chosen = sorted((row for row in rows if literal in row.text.lower()), key=lambda row: row.confidence, reverse=True)[:limit]
        chosen = mixed.ranked(call, rows, chosen, limit)
        results, partial_read = {}, False
        for private in (False, True):
            hits = [row for row in chosen if bool(row.user_id) == private]
            if not hits:
                continue
            try:
                facts = self.found(hits)
            except (ValueError, TypeError, KeyError):
                partial_read = True
                continue
            results.update((row.key, (fact, private)) for row, fact in zip(hits, facts, strict=True))
            ids = frozenset(row.id for row in hits)
            memory_uses.NOTES.put(partial(self.service.note_use, self.scope, ids, datetime.now(UTC), with_person=private))
        return [results[row.key] for row in chosen if row.key in results], partial_read

    def _want_words(self, rows, agent_name, user_id):
        # Two memories can be among these rows, and each is asked for its own.
        by, loop = cutter(), self.scope.owner_loop
        for with_person in {bool(row.user_id or self.scope.with_person) for row in rows if row.cutter != by}:
            memory_words.store_behind(loop, replace(self.scope, with_person=with_person).memory, memory_words.on_loop(self.service.agents._sf, loop))

    def _store_words(self, _agent_name=None, _user_id=None):
        loop = self.scope.owner_loop
        memory_words.store_behind(loop, self.scope.memory, memory_words.on_loop(self.service.agents._sf, loop))

    def note_given(self, used, *, agent_name=None, user_id=None, with_person=False):
        self.service.note_given(self.scope, used, with_person=with_person)

    def reload(self, agent_name=None, *, user_id=None):
        return self.load(agent_name, user_id=user_id)

    def _learned_in(self, thread_id):
        return self._thread if self.scope.execution is not None else None

    def apply_changes(self, change_set, *, agent_name=None, user_id=None, expected_manifest_revision=None, allow_manifest_rebase=False):
        """Store the facts that differ and return what was applied, as the storage in files does. Summaries are not stored."""
        self._scope_args(agent_name, user_id)
        if agent_name is None and (change_set.get("upserts") or change_set.get("deletes")):
            raise ValueError("Invalid fact changes")
        parts = _parts(change_set)

        async def apply(session, held):
            row, before, stored = held.row, held.row.revision, []
            expected = expected_manifest_revision
            for part in parts:
                stored += await session.run_sync(
                    memory_items.apply_changes,
                    held,
                    part,
                    scope=self._items_scope(agent_name, user_id),
                    expected_revision=expected,
                    rebase=allow_manifest_rebase,
                )
                expected = row.revision
            # One change, however many parts it had.
            row.revision = min(row.revision, before + 1)
            state = memory_items.document_without_items(row)
            return {"complete": False, **{key: state[key] for key in ("version", "revision", "lastUpdated")}, "upsertedFacts": stored, "deletedFactIds": list(change_set.get("deletes") or [])}

        return self._call(write=True, in_session=apply)

    def _put_in_place(self, planned, imported, revision, agent_name, user_id):
        async def store(session, held):
            if not self.scope.management_write:
                raise AgentDenied("Memory replacement requires current management admission")
            memory_items.begin_import(held, planned, at_its_turn(imported), revision)
            for part in planned.parts(_AT_ONCE):
                await session.run_sync(memory_items.write_planned, part)
            _start_anew(held.row)
            if planned.differs:
                await session.run_sync(memory_items.note_change, held, planned.at)
                _forget_what_was_said(held.row)
            return memory_items.document_without_items(held.row)

        return self._call(write=True, in_session=store, accounts={imported.by_id})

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
        if self.scope.with_person:
            raise AgentDenied("Only the person clears what they have with a synth")

        def clear(session, held):
            _start_anew(held.row)
            _forget_what_was_said(held.row)
            memory_items.clear(session, held)
            return memory_items.document_without_items(held.row), held.row.epoch, held.row.cleared_at

        document, epoch, cleared_at = self._call(write=True, operation=clear, check_epoch=False)
        self.scope = replace(self.scope, epoch=epoch, cleared_at=cleared_at)
        return document

    def replace_from_import(self, memory_data, *, agent_name, user_id, updater):
        facts = memory_data.get("facts") if isinstance(memory_data, dict) else None
        # One at a time: written at once, a large file would keep the interpreter from the loop.
        if isinstance(facts, list) and sum(len(json.dumps(fact, ensure_ascii=False, allow_nan=False).encode("utf-8")) for fact in facts) > MAX_IMPORT_BYTES:
            raise ValueError("The instance memory import exceeds 32 MiB")
        return super().replace_from_import(memory_data, agent_name=agent_name, user_id=user_id, updater=updater)

    def record_fact_accesses(self, fact_ids, *, agent_name, user_id=None, accessed_at=None):
        """Handed to a thread of its own, so that whoever found the facts does not wait."""
        self._scope_args(agent_name, user_id)
        memory_uses.NOTES.put(partial(self.service.note_use, self.scope, frozenset(fact_ids), accessed_at or datetime.now(UTC)))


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


def get_person_memory_manager(execution, host_factory):
    """What the person of this run has with its synth, bound for this run; ``AgentDenied`` if the run may not use it (``person_memory.py``).

    Whoever is given it makes single calls: no queue is kept for it. Nothing in the product learns into it.
    """
    from deerflow.agents.memory import reach
    from deerflow.config.memory_config import get_memory_config

    if not execution_memory_enabled(execution, get_memory_config()):
        raise NotImplementedError("Instance memory is disabled or the configured backend scope is unsupported")
    base = host_factory()
    if not reach.keeps_with_synths(base):
        raise NotImplementedError("People have no memory with an instance under the configured memory backend")
    service = instance_memory_service(execution.authority.instances)
    storage = _bridge(execution.owner_loop, service.bind(actor=execution.requester, instance_id=execution.instance.id, execution=execution, with_person=True))
    return AdmittedMemory.of(service, storage.scope, base) if takes_names(base) else base.with_storage(storage, synth=True, brief=execution.definition.soul)


def synth_clearing(manager) -> SynthClearing | None:
    """What a synth's memory may not learn from its run's conversation, as it was bound; ``None`` for a memory that is not a synth's.

    A clearing since then has raised the epoch, so this binding stores nothing any more.
    """
    bound = manager if isinstance(manager, AdmittedMemory) else getattr(manager, "_storage", None)
    if not isinstance(bound, AdmittedMemory | SqlMemoryStorage):
        return None
    return SynthClearing(bound.scope.cleared_at, under_way=False, branched_at=bound.scope.branched_at)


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
