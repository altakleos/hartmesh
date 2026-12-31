"""What a person has with one synth, for that person: DeerMem's storage where people's memories are in the database.

It asks for the person's account alone, never whether they still have access to the synth,
and never for the synth's owner. So ``user_id`` must be the signed-in person's. A run takes
another way (``agent_instances/person_memory.py``).
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session

from deerflow.access import memory as memory_access
from deerflow.agents.memory.database_storage import require_account
from deerflow.agents.memory.item_storage import ItemStorage
from deerflow.agents.memory.manager import MemoryNotTheirs
from deerflow.persistence import memory_items, memory_words
from deerflow.persistence.memory_item_fields import for_person, for_run
from deerflow.persistence.memory_items import Held, of_person_with

if TYPE_CHECKING:
    from deerflow.agents.memory.database_storage import PeoplesMemories


class WithSynthStorage(ItemStorage):
    """One memory, whatever a call names. Only *changes* gives it to somebody who may change it, the person on a page."""

    # It is cleared as a whole, and has no summary.
    isolated_summaries = True

    def __init__(self, config: Any, people: PeoplesMemories, user_id: str, instance_id: str, *, changes: bool) -> None:
        self._config, self._people, self._changes = config, people, changes
        self._user_id, self._instance_id = user_id, instance_id
        self._memory = of_person_with(user_id, instance_id)

    # --- what ``ItemStorage`` asks --------------------------------------------------------

    @property
    def _typed(self) -> bool:
        return True

    @property
    def _thread(self) -> None:
        return None

    @property
    def _see(self) -> Callable[[Mapping[str, Any]], dict[str, Any]]:
        return for_person if self._changes else for_run

    def _actor(self, user_id: str | None) -> str:
        return self._user_id

    def _items_scope(self, agent_name: str | None, user_id: str | None) -> dict[str, str | None]:
        return {"userId": self._user_id, "instanceId": self._instance_id}

    def _require_theirs(self, user_id: str | None) -> None:
        if not memory_access.matches_owner(user_id, self._user_id):
            raise MemoryNotTheirs("This memory is another person's.")

    def _admitted(self, work: Callable[[Session, Held], Any], agent_name: str | None, user_id: str | None, *, write: bool, accounts: Collection[str] = ()) -> Any:
        self._require_theirs(user_id)
        if not write:

            def read(session: Session) -> Any:
                require_account(session, self._user_id)
                return work(session, Held(self._memory, None))

            return self._people.read(read)
        if not self._changes:
            raise MemoryNotTheirs("This memory is only read here.")

        def store(session: Session) -> Any:
            people = memory_items.hold_accounts(session, accounts)
            return work(session, memory_items.lock(session, self._memory)._replace(people=people))

        return self._people.write(self._user_id, store, with_synth=self._instance_id)

    def _read(self, agent_name: str | None, user_id: str | None, *, whole: bool) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        document = self._admitted(lambda session, held: memory_items.read_document(session, held.memory, whole=whole), agent_name, user_id, write=False)
        return document, document["facts"]

    def _listed(self, agent_name: str | None, user_id: str | None) -> Sequence[Any]:
        return self._admitted(lambda session, held: memory_items.text_rows(session, held.memory), agent_name, user_id, write=False)

    def _store_words(self, agent_name: str | None, user_id: str | None) -> None:
        pool = self._people.pool
        memory_words.store_behind(pool, self._memory, lambda work, *, write: pool.write(work) if write else pool.read(work))

    # --- the whole memory -----------------------------------------------------------------

    def load(self, agent_name: str | None = None, *, user_id: str | None = None) -> dict[str, Any]:
        return self._read(agent_name, user_id, whole=False)[0]

    def reload(self, agent_name: str | None = None, *, user_id: str | None = None) -> dict[str, Any]:
        return self.load(agent_name, user_id=user_id)

    def save(self, memory_data: dict[str, Any], agent_name: str | None = None, *, user_id: str | None = None, expected_revision: int | None = None) -> bool:
        raise NotImplementedError("What a person has with a synth is changed item by item")

    def replace_from_import(self, memory_data: Any, *, agent_name: str | None, user_id: str | None, updater: Any) -> dict[str, Any]:
        raise NotImplementedError("Nothing is imported into what a person has with a synth")

    def clear_all(self, *, user_id: str | None = None) -> dict[str, Any]:
        """Forget it, whether the person still has access or not. The person's other memories stay."""
        self._require_theirs(user_id)
        if not self._changes:
            raise MemoryNotTheirs("This memory is only read here.")

        def clear(session: Session) -> dict[str, Any]:
            held = memory_items.clear_with_synth(session, self._user_id, self._instance_id)
            return memory_items.document_without_items(held.row)

        # Clearing advances the name and may create a row. The person and synth must still exist.
        document = self._people.write(self._user_id, clear, with_synth=self._instance_id)
        self._people.pool.checkpoint()
        return document
