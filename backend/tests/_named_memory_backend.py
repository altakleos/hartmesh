"""An invented memory backend with ``bind`` and ``remove``, which can store late.

Select it with ``manager_class=_named_memory_backend:NamedMemoryBackend``; the
built manager's ``store`` holds what it was handed, per memory text.

- ``store.hold = True`` keeps what is handed over waiting, as a service that works
  after the call has returned. ``store.store_late()`` then stores it under the
  name it was handed with, also when that name was removed in between.
- ``store.refuse(name, ...)`` makes ``remove`` leave these names, and
  ``store.refuse_all = True`` every name.
- ``store.calls`` records each call as ``(operation, bound, texts)``. A call that
  was not bound uses the first name of what ``user_id`` and ``agent_name`` say.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar

from pydantic import PrivateAttr

from deerflow.agents.memory.manager import MemoryManager, MemoryManagerError, MemoryName, MemoryNotRemoved, PersonMemoryName
from deerflow.agents.memory.names import memory_text


@dataclass
class Store:
    """What the service behind the backend holds; shared by every bound manager."""

    kept: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    waiting: list[tuple[str, list[dict[str, Any]]]] = field(default_factory=list)
    calls: list[tuple[str, bool, tuple[str, ...]]] = field(default_factory=list)
    refused: set[str] = field(default_factory=set)
    refuse_all: bool = False
    hold: bool = False
    handed: int = 0

    def refuse(self, *names: MemoryName) -> None:
        self.refused.update(memory_text(name) for name in names)

    def store_late(self) -> None:
        waiting, self.waiting = self.waiting, []
        for text, records in waiting:
            self.kept.setdefault(text, []).extend(records)

    def texts(self, text: str) -> list[str]:
        """What is kept under ``text``, as plain strings."""
        return [record["content"] for record in self.kept.get(text, [])]


class NamedMemoryBackend(MemoryManager):
    supports_search: ClassVar[bool] = True
    supports_agent_scoped_management: ClassVar[bool] = True

    _store: Store = PrivateAttr(default_factory=Store)
    # Both None on the backend itself.
    _write: str | None = PrivateAttr(default=None)
    _read: tuple[str, ...] | None = PrivateAttr(default=None)

    @classmethod
    def from_config(cls, backend_config, *, mode="middleware", **host_hooks):
        return cls(backend_config=backend_config or {}, mode=mode)

    @property
    def store(self) -> Store:
        return self._store

    def bind(self, *, write, read):
        if not read:
            raise ValueError("Nothing to read was named")
        texts = tuple(memory_text(name) for name in read)
        if len(set(texts)) < len(texts):
            raise ValueError("A memory to read was named twice")
        bound = type(self)(backend_config=self.backend_config, mode=self.mode)
        bound._store = self._store
        bound._write = None if write is None else memory_text(write)
        bound._read = texts
        return bound

    def remove(self, names):
        self._of_the_backend("remove")
        left = []
        for name in names:
            try:
                text = memory_text(name)
            except ValueError:  # also a kind of name that is not known here
                left.append(name)
                continue
            self._store.calls.append(("remove", False, (text,)))
            if self._store.refuse_all or text in self._store.refused:
                left.append(name)
            else:
                self._store.kept.pop(text, None)
        if left:
            raise MemoryNotRemoved(left)

    def add(self, thread_id, messages, *, agent_name=None, user_id=None, trace_id=None):
        if self._read is None:
            text = memory_text(PersonMemoryName(user_id, agent_name))
        elif self._write is not None:
            text = self._write
        else:
            raise MemoryManagerError("This manager is bound for reading only")
        self._store.calls.append(("add", self._read is not None, (text,)))
        records = []
        for message in messages:
            self._store.handed += 1
            records.append(
                {
                    "id": f"m{self._store.handed}",
                    "content": str(message.content),
                    "category": "context",
                    "confidence": 1.0,
                    "createdAt": "",
                    "source": thread_id,
                    "role": message.type,
                }
            )
        if self._store.hold:
            self._store.waiting.append((text, records))
        else:
            self._store.kept.setdefault(text, []).extend(records)

    def get_context(self, user_id, *, agent_name=None, thread_id=None, query=None):
        return "\n".join(fact["content"] for fact in self._facts("get_context", user_id, agent_name))

    def get_memory(self, *, user_id=None, agent_name=None):
        return {"facts": self._facts("get_memory", user_id, agent_name)}

    def export_memory(self, *, user_id=None, agent_name=None):
        return self.get_memory(user_id=user_id, agent_name=agent_name)

    def search(self, query, top_k=5, *, user_id=None, agent_name=None, category=None):
        facts = self._facts("search", user_id, agent_name)
        return [fact for fact in facts if query.lower() in fact["content"].lower() and category in (None, fact["category"])][:top_k]

    def close(self):
        self._of_the_backend("close")

    def shutdown_flush(self, timeout):
        self._of_the_backend("shutdown_flush")
        return True

    def forget_thread(self, thread_id):
        self._of_the_backend("forget_thread")
        return True

    def cancel_by_agent(self, agent_name=None, *, user_id=None):
        self._of_the_backend("cancel_by_agent")
        return 0

    def warm(self):
        self._of_the_backend("warm")
        return True

    def _of_the_backend(self, operation):
        if self._read is not None:
            raise MemoryManagerError(f"{operation} is asked of the backend, not of a bound manager")

    def _facts(self, operation, user_id, agent_name) -> list[dict[str, Any]]:
        texts = self._read or (memory_text(PersonMemoryName(user_id, agent_name)),)
        self._store.calls.append((operation, self._read is not None, texts))
        return [{key: value for key, value in record.items() if key != "role"} for text in texts for record in self._store.kept.get(text, [])]
