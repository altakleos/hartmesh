"""The memory of a persistent instance in a backend that keeps each memory under a name.

``AdmittedMemory`` stands between a run or an owner's route and the backend. Every call asks
``InstanceMemory.admit`` first, which holds all checks for every backend. Its transaction has
ended before the backend is called, with a manager bound for this one call to the name the
memory has now. So a run can keep an ``AdmittedMemory``: it holds the epoch the run began with,
which a write must still find, and nothing bound.

Names no backend, and imports none: the owner's routes load it on the event loop.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from collections.abc import Callable, Sequence
from typing import Any, ClassVar

from langchain_core.messages import BaseMessage, HumanMessage
from pydantic import PrivateAttr

from deerflow.agent_instances import person_memory
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agents.memory.manager import InstanceMemoryName, MemoryManager, MemoryManagerError, MemoryReadError, PersonInstanceMemoryName, context_query_kwargs
from deerflow.utils.messages import SENDER_ID_KEY, SENDER_NAME_KEY

logger = logging.getLogger(__name__)

_UPLOADS_BEGIN, _UPLOADS_END = re.compile("<current_uploads>", re.IGNORECASE), re.compile("</current_uploads>", re.IGNORECASE)
_LINE_BREAKS = {chr(code): f"\\u{code:04x}" for code in (0x85, 0x2028, 0x2029)}  # those that JSON leaves in a string


def sender_label(message: BaseMessage) -> str:
    """Who a message is from, as data on one line, in the words of the default backend.

    That backend has a function of its own, since a backend's folder is not imported by the host.
    """
    sender_id, name = message.additional_kwargs.get(SENDER_ID_KEY), message.additional_kwargs.get(SENDER_NAME_KEY)
    if not (isinstance(sender_id, str) and sender_id and isinstance(name, str) and name.strip()):
        return "Person (name not recorded)"
    encoded = json.dumps({"name": name}, ensure_ascii=False)
    for character, escaped in _LINE_BREAKS.items():
        encoded = encoded.replace(character, escaped)
    return "Person " + html.escape(encoded, quote=False)


def _says_something(text: object) -> bool:
    """Whether there is text beside the blocks that list uploaded files."""
    if not isinstance(text, str):
        return False
    at = 0
    while (start := _UPLOADS_BEGIN.search(text, at)) and (end := _UPLOADS_END.search(text, start.end())):
        if text[at : start.start()].strip():
            return True
        at = end.end()
    return bool(text[at:].strip())


def _labelled(message: BaseMessage) -> BaseMessage:
    label, content = sender_label(message), message.content
    if isinstance(content, str):
        return message.model_copy(update={"content": f"{label}: {content}"}) if _says_something(content) else message
    for place, part in enumerate(content):
        text = part.get("text") if isinstance(part, dict) else part
        if _says_something(text):
            said = f"{label}: {text}"
            return message.model_copy(update={"content": [*content[:place], {**part, "text": said} if isinstance(part, dict) else said, *content[place + 1 :]]})
    return message


def with_senders(messages: Sequence[BaseMessage]) -> list[BaseMessage]:
    """Put before each person's text who wrote it: several people write to one instance.

    A message with nothing but uploaded files stays as it is, so that a backend still finds it empty.
    """
    return [_labelled(message) if isinstance(message, HumanMessage) else message for message in messages]


def _name(held: Any) -> InstanceMemoryName | PersonInstanceMemoryName:
    """What the admitted memory is called now: the instance's own, or its person's with it."""
    if held.memory.user_id:
        return PersonInstanceMemoryName(held.memory.user_id, held.memory.instance_id, held.row.number)
    return InstanceMemoryName(held.memory.instance_id, held.row.epoch)


class AdmittedMemory(MemoryManager):
    """An instance's memory, for whoever it was bound for by ``InstanceMemory``. Its calls are made off the event loop."""

    supports_search: ClassVar[bool] = True
    supports_agent_scoped_management: ClassVar[bool] = True

    _service: Any = PrivateAttr()
    _scope: Any = PrivateAttr()
    _backend: MemoryManager = PrivateAttr()

    @classmethod
    def of(cls, service, scope, backend: MemoryManager) -> AdmittedMemory:
        self = cls()
        self._service, self._scope, self._backend = service, scope, backend
        return self

    @classmethod
    def from_config(cls, backend_config, *, mode="middleware", **host_hooks):
        raise NotImplementedError("An instance's memory is made by its service, not from the configuration")

    @property
    def scope(self):
        """Who it is for, and the epoch and the time of the last clearing it was bound with."""
        return self._scope

    @property
    def read_failures_are_fatal(self) -> bool:
        return self._backend.read_failures_are_fatal

    def admitted(self, *, write: bool = False) -> MemoryManager:
        """Check everything, then give the backend's manager for one call. Raises ``AgentDenied`` if a check refuses it."""
        name = self._service.admit(self._scope, write=write, operation=lambda _session, held: _name(held))
        return self._backend.bind(write=name if write else None, read=(name,))

    def admitted_call(self, operation: str, *, write: bool = False) -> Callable[..., Any]:
        """Check everything, then give one call of the backend, which can be made on any thread.

        An import would have to give the memory a new name, and a clearing does so elsewhere
        (``reach.clear_instance``). So neither is asked of the backend.
        """
        manager = self.admitted(write=write)
        return getattr(self if operation in ("clear_memory", "import_memory") else manager, operation)

    def _to_read(self) -> MemoryManager:
        return self._reading(self.admitted)

    def _reading(self, admitted: Callable[[], Any]) -> Any:
        try:
            return admitted()
        except AgentDenied:
            raise
        except Exception as error:  # noqa: BLE001 -- whatever it was, nothing was read
            logger.warning("An instance's memory is not read now: whether it may be could not be found out (%s)", type(error).__name__)
            raise (MemoryReadError if self.read_failures_are_fatal else MemoryManagerError)("The memory could not be read.") from None

    # ── What a conversation hands over ───────────────────────────────────
    # A refusal costs the memory this conversation, and the run nothing.
    def _to_hand_over(self) -> MemoryManager | None:
        try:
            return self.admitted(write=True)
        except Exception as error:  # noqa: BLE001 -- a refusal too: the run goes on
            logger.warning("Nothing of this conversation is handed to memory: an instance's memory may not be changed now (%s)", type(error).__name__)
            return None

    def add(self, thread_id, messages, *, agent_name=None, user_id=None, trace_id=None) -> None:
        if (manager := self._to_hand_over()) is not None:
            manager.add(thread_id, with_senders(messages), agent_name=agent_name, user_id=user_id, trace_id=trace_id)

    async def aadd(self, thread_id, messages, *, agent_name=None, user_id=None, trace_id=None) -> None:
        await asyncio.to_thread(self.add, thread_id, messages, agent_name=agent_name, user_id=user_id, trace_id=trace_id)

    def add_nowait(self, thread_id, messages, *, agent_name=None, user_id=None) -> None:
        if (manager := self._to_hand_over()) is not None:
            manager.add_nowait(thread_id, with_senders(messages), agent_name=agent_name, user_id=user_id)

    # ── What is read ─────────────────────────────────────────────────────
    def get_context(self, user_id, *, agent_name=None, thread_id=None, query=None) -> str:
        manager = self._to_read()
        return manager.get_context(user_id, agent_name=agent_name, thread_id=thread_id, **context_query_kwargs(manager.get_context, query))

    def _names_to_read(self, with_person):
        """Admit both memories together. A missing state means the run reads only its own."""
        execution = self._scope.execution

        def names(session, held):
            state = person_memory.state_in(session, execution) if with_person else None
            return _name(held), state

        own, state = self._reading(lambda: self._service.admit(self._scope, write=False, operation=names))
        theirs = None if state is None else PersonInstanceMemoryName(execution.requester.subject_id, execution.instance.id, state.number)
        return own, theirs, state

    def look_up_with_person(self, query, limit):
        """The service ranks the memories in one request, identifying the source of each hit."""
        own, theirs, _ = self._names_to_read(True)
        if theirs is None:
            facts = self._backend.bind(write=None, read=(own,)).look_up(query, limit)
            return [(fact, False) for fact in facts], False
        facts = self._backend.search_memories(query, [own, theirs], top_k=limit)
        if any(fact.get("memory") not in (own, theirs) for fact in facts):
            raise MemoryReadError("The memory could not be read.")
        return [(fact, fact["memory"] == theirs) for fact in facts], False

    def contexts(self, user_id, *, agent_name=None, query=None, with_person=False):
        """The two texts and the state of the person's memory, if this run may use it."""
        own, theirs, state = self._names_to_read(with_person)

        def text_of(name):
            manager = self._backend.bind(write=None, read=(name,))
            return manager.get_context(user_id, agent_name=agent_name, **context_query_kwargs(manager.get_context, query))

        return text_of(own), text_of(theirs) if theirs is not None else "", state

    async def aget_context(self, user_id, *, agent_name=None, thread_id=None, query=None) -> str:
        return await asyncio.to_thread(self.get_context, user_id, agent_name=agent_name, thread_id=thread_id, query=query)

    def search(self, query, top_k=5, *, user_id=None, agent_name=None, category=None) -> list[dict[str, Any]]:
        return self._to_read().search(query, top_k, user_id=user_id, agent_name=agent_name, category=category)

    def look_up(self, query, top_k=10, *, user_id=None, agent_name=None) -> list[dict[str, Any]]:
        return self._to_read().look_up(query, top_k, user_id=user_id, agent_name=agent_name)

    async def asearch(self, query, top_k=5, *, user_id=None, agent_name=None, category=None) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self.search, query, top_k, user_id=user_id, agent_name=agent_name, category=category)

    def get_memory(self, *, user_id=None, agent_name=None) -> dict[str, Any]:
        return self._to_read().get_memory(user_id=user_id, agent_name=agent_name)

    def export_memory(self, *, user_id=None, agent_name=None) -> dict[str, Any]:
        return self._to_read().export_memory(user_id=user_id, agent_name=agent_name)

    # ── Changes of one fact, where the backend has them ──────────────────
    def create_fact(self, content, category="context", confidence=0.5, *, agent_name=None, user_id=None):
        return self.admitted(write=True).create_fact(content, category, confidence, agent_name=agent_name, user_id=user_id)

    def update_fact(self, fact_id, content=None, category=None, confidence=None, *, agent_name=None, user_id=None):
        return self.admitted(write=True).update_fact(fact_id, content, category, confidence, agent_name=agent_name, user_id=user_id)

    def delete_fact(self, fact_id, *, agent_name=None, user_id=None):
        return self.admitted(write=True).delete_fact(fact_id, agent_name=agent_name, user_id=user_id)
