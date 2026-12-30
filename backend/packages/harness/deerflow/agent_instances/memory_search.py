"""Search memories of a person and of persistent instances together.

Backends authorize nobody, so host code goes through ``search_memories`` here and
never to a backend directly. It decides for every memory named whether ``actor``
may read it, and only then hands the query on. Three duties stay with the caller:

- admit the request like the owner's memory route: scopes ``agents:read`` and
  ``memory:read``, personal access tokens turned away;
- call on the host's event loop, on which the storage bound here is admitted;
- pass the signed-in person as ``actor``, never somebody a request names.
"""

import asyncio
import atexit
import contextvars
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from deerflow.agent_instances.contract import AgentDenied, NotOwner, Ownerless
from deerflow.agent_instances.memory import instance_memory_service
from deerflow.agent_instances.owner_gate import require_owner
from deerflow.agent_instances.service import AgentInstances
from deerflow.agents.memory import reach
from deerflow.agents.memory.manager import QUESTION_CHARS, InstanceMemoryName, PersonInstanceMemoryName, PersonMemoryName
from deerflow.agents.memory.removals import takes_names
from deerflow.config.agents_api_config import get_agents_api_config
from deerflow.config.agents_config import validate_agent_name
from deerflow.config.paths import make_safe_user_id
from deerflow.persistence.memory_clearings import numbers_with
from deerflow.persistence.memory_item_fields import for_run
from deerflow.spaces.contract import InvalidPrincipal, SpaceDenied
from deerflow.utils.file_io import await_drained, run_file_io

logger = logging.getLogger(__name__)

# What the host raises for an actor without a live account, or without a right to the memory.
_REFUSALS = (AgentDenied, NotOwner, Ownerless, SpaceDenied, InvalidPrincipal)
_INSTANCE_ID = re.compile(r"[0-9a-f]{32}")

# A read of an instance's memory holds its thread until the host's loop has
# admitted it, and that needs a thread of the file pool. So these threads are no
# other work's, and nothing an admission waits for may run on them: however many
# searches wait here, the ones that run can finish.
_SEARCHES = ThreadPoolExecutor(max_workers=4, thread_name_prefix="memory-search")
atexit.register(partial(_SEARCHES.shutdown, wait=False, cancel_futures=True))


class MemorySearchRefused(AgentDenied):
    """The one answer for every reason; it never tells which memory it was."""

    def __init__(self):
        super().__init__("These memories cannot be searched")


async def search_memories(agents, query, memories, top_k=5, *, actor, category=None):
    """The facts that match ``query`` in the memories named, ranked across them all.

    ``agents`` is the host's ``AgentInstances``, ``actor`` the person who asks and
    ``memories`` a list of ``PersonMemoryName``, ``InstanceMemoryName`` and
    ``PersonInstanceMemoryName``, which is always the actor's own. Raises
    ``MemorySearchRefused`` for the whole call when one of them is not the person's
    to read, and whatever went wrong when a memory cannot be read: never a part of
    the answer. Of a longer ``query`` the first ``QUESTION_CHARS`` count. Raises
    ``NotImplementedError`` without ``agents``, and where the configured backend has no
    ``search_memories`` of its own.

    A backend that takes names is asked for the names the memories have now, whatever
    numbers ``memories`` carry. After its answer everything is looked up once more: a memory
    that was cleared or taken away meanwhile refuses the call.

    A cancelled call first lets the check that is running finish: cut off in the
    middle, a check can lose its database connection to the pool for good.
    """
    if not isinstance(agents, AgentInstances):
        raise NotImplementedError("Searching several memories needs the persistent instances service")
    names = list(memories)
    try:
        await await_drained(agents._human(actor))
        if not names:
            return []
        base, readers = await _admitted(agents, actor, names)
        if not query or not query.strip() or top_k <= 0:
            return []
        query = query.strip()[:QUESTION_CHARS]

        def ask():
            # Never the backend of a run this may be called in.
            backend = reach.installation() if base is None else base
            if takes_names(backend):
                return backend, None
            return backend, backend.search_memories(query, names, top_k, category=category, instance_readers=readers)

        # From here on a cancelled caller leaves at once. A search still waiting for its
        # thread is dropped then; one that runs only reads, and its answer goes nowhere.
        backend, answer = await _on_a_search_thread(ask)
        if answer is None:
            answer = await _by_name(agents, backend, query, names, top_k, category, actor, sorted(readers))
        return answer
    except _REFUSALS as exc:
        kind = type(exc).__name__
    # Raised out here so that it does not carry the host's own answer, which names the instance.
    logger.info("Refused a search of several memories (%s)", kind)
    raise MemorySearchRefused


async def _on_a_search_thread(call):
    return await asyncio.get_running_loop().run_in_executor(_SEARCHES, contextvars.copy_context().run, call)


async def _by_name(agents, backend, query, names, top_k, category, actor, instance_ids):
    """Ask a backend that takes names; a result's ``memory`` is again what the caller named."""
    agent_names = [_agent(name.agent_name) for name in names if isinstance(name, PersonMemoryName)]
    with_synths = {name.instance_id for name in names if isinstance(name, PersonInstanceMemoryName)}

    async def now():
        """The names the memories have now. Binding an instance's admits it as the instance now is."""
        persons = await await_drained(reach.person_names(actor.subject_id, agent_names)) if agent_names else []
        numbers = await await_drained(_numbers_with(agents, actor, with_synths)) if with_synths else {}
        theirs = {instance_id: PersonInstanceMemoryName(make_safe_user_id(actor.subject_id), instance_id, number) for instance_id, number in numbers.items()}
        instances = {}
        for instance_id in instance_ids:
            storage = await await_drained(instance_memory_service(agents).bind(actor=actor, instance_id=instance_id))
            instances[instance_id] = InstanceMemoryName(instance_id, storage.scope.epoch)
        return persons, theirs, instances

    # Every memory is admitted before anything is sent.
    sent = persons, theirs, instances = await now()
    persons = iter(persons)
    used = {}
    for name in names:
        used.setdefault(next(persons) if isinstance(name, PersonMemoryName) else (theirs if isinstance(name, PersonInstanceMemoryName) else instances)[name.instance_id], name)
    # A service can be slow to answer, so not on the few threads of the searches.
    answer = await asyncio.to_thread(backend.search_memories, query, list(used), top_k, category=category)
    if await now() != sent:
        raise AgentDenied("A memory was cleared while it was searched")
    return [{**result, "memory": used[result["memory"]]} for result in answer]


async def _admitted(agents, actor, names):
    """Check every name. Return the backend that keeps the instances' memories, and a reader of each.

    Every name is looked at, also after one was refused, so that a refusal goes
    before a failure. An instance's row is locked only by the host's admission,
    which comes last and only when nothing has been refused.
    """
    refusals, failures = [], []

    async def look(check):
        try:
            return await await_drained(check)
        except _REFUSALS as exc:
            refusals.append(exc)
        except Exception as exc:
            failures.append(exc)

    instances = set()
    if with_synths := {name.instance_id for name in names if isinstance(name, PersonInstanceMemoryName) and _is_theirs_with(name, actor)}:
        await look(_exist(agents, actor, with_synths))
    for name in names:
        if isinstance(name, InstanceMemoryName) and isinstance(name.instance_id, str) and _INSTANCE_ID.fullmatch(name.instance_id):
            instances.add(name.instance_id)
        elif isinstance(name, PersonInstanceMemoryName) and _is_theirs_with(name, actor):
            continue
        elif not _is_own(name, actor):
            refusals.append(AgentDenied("Not a memory of this person"))

    base, owned, readers = None, [], {}
    if instances:
        base = await look(run_file_io(_instance_backend))
    for instance_id in sorted(instances):
        if await look(_owns(agents, actor, instance_id)):
            owned.append(instance_id)
    if not refusals:
        for instance_id in owned:
            storage = await look(instance_memory_service(agents).bind(actor=actor, instance_id=instance_id))
            readers[instance_id] = _Reader(base, storage)
    if refusals:
        raise refusals[0]
    if failures:
        raise failures[0]
    return base, readers


def _agent(agent_name: str | None) -> str | None:
    """A custom agent's one spelling, ``None`` for the main chat; ``ValueError`` for what can name neither."""
    if agent_name is None:
        return None
    spelled = agent_name.lower()
    return None if spelled == "__default__" else validate_agent_name(spelled)


def _is_own(name, actor) -> bool:
    """Whether this names a memory of the person who asks, by an agent name the backend accepts."""
    if not isinstance(name, PersonMemoryName) or name.user_id != actor.subject_id or not isinstance(name.agent_name, str | None):
        return False
    try:
        _agent(name.agent_name)
    except ValueError:
        return False
    return True


def _is_theirs_with(name, actor) -> bool:
    """Whether this is what the person who asks has with a synth. Their access to it makes no difference, and nobody else is let in."""
    return name.user_id == actor.subject_id and isinstance(name.instance_id, str) and _INSTANCE_ID.fullmatch(name.instance_id) is not None


async def _numbers_with(agents, actor, instance_ids) -> dict[str, int]:
    async with agents._sf() as session:
        found = await numbers_with(session, actor.subject_id, instance_ids)
    if found.keys() != set(instance_ids):
        raise AgentDenied("No such synth any more")
    return found


async def _exist(agents, actor, instance_ids) -> None:
    if not reach.keeps_with_synths(await run_file_io(reach.installation)):
        raise AgentDenied("People have no memory with a synth under these settings")
    await _numbers_with(agents, actor, instance_ids)


def _instance_backend():
    base = reach.instance_backend() if get_agents_api_config().enabled else None
    if base is None:
        raise AgentDenied("Instances have no memory under these settings")
    return base


async def _owns(agents, actor, instance_id) -> bool:
    # A transaction for each: on PostgreSQL one that failed answers nothing more.
    async with agents._sf() as session, session.begin():
        await require_owner(session, instance_id, actor.subject_id, lock=False)
    return True


class _Reader:
    """Reads an instance's memory, each time admitted anew.

    It gives what a run may see of each item: neither where it comes from nor what it said before.
    """

    def __init__(self, base, storage):
        self._base, self._storage = base, storage

    def __call__(self):
        manager, scope = reach.bound(self._base, self._storage)
        document = manager.get_memory(**scope)
        return {**document, "facts": [for_run(fact) for fact in document["facts"]]}

    def to_rank(self, *, model=None):
        """All items as ``rank_items`` takes them, with their stored words."""
        return self._storage.to_rank(model=model, agent_name=self._storage.scope.agent_name, user_id=self._storage.scope.actor.subject_id)

    def found(self, rows):
        return [for_run(fact) for fact in self._storage.found(rows)]
