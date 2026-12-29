"""A conversation's copy of the memory, and whether it still says what the memory says.

A conversation is given the memory once, as a message that stays in it. Beside it the
host keeps a note of what is in that message, by hashes. At each start of a run
``ConversationCopy.holds`` compares the note with the memory, by one small statement:

- a synth's memory in rows: each item in the copy by its text, the memory's epoch, and
  whether somebody new writes here. The same for one in a service, by its epoch alone.
  For a run that may use what the synth has with its person alone, that memory too, and
  whether the run still may, in the same statement;
- a person's memory in rows: each item in the copy, also those of the person's other
  memories, whether the run may still read these at all, and whether its own was cleared;
- a person's memory anywhere else: only whether it was cleared.

If it no longer holds, ``read`` gives the text for a new copy. What was learned since is
no reason to make one. The message itself is the middleware's
(``middlewares/dynamic_context_middleware.py``), and which items are given is said by
``backends/deermem/deermem/core/choose.py``.

Everything here is called off the event loop.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage

from deerflow.agent_instances.admitted_memory import AdmittedMemory
from deerflow.agent_instances.conversations import AgentExecution
from deerflow.agents.memory.backends.deermem.deermem.core.choose import OTHERS_TOO, Note, first_lines, from_working_with, out_of_date, same_items
from deerflow.agents.memory.clearings import clearing_for_copy, installation_takes_names
from deerflow.agents.memory.manager import OWN, MemoryManager, current_memory_execution
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence.engine import open_session_factory
from deerflow.persistence.memory_clearings import MemoryState, memory_name
from deerflow.utils.messages import SENDER_ID_KEY, SENDER_KIND_KEY, SENDER_KIND_PERSON, SENDER_NAME_KEY

# A clearing is recorded before the memory is emptied. A copy read so soon after it is
# looked at again with the next run, because it can still hold what goes.
_SETTLED_AFTER = timedelta(minutes=2)
# Before the name of a memory whose items are not in rows. Once they are, it has another name, and the copy is made anew.
_WHOLE = "~"
# How much a service may give of what a synth has with one person, beside the text of the synth's own memory.
_CHARS_OF_PERSON = 1200


def _writers(messages: Iterable[BaseMessage]) -> dict[str, str]:
    """Id and name of everybody who has written, who wrote last at the end."""
    found: dict[str, str] = {}
    for message in messages:
        if not isinstance(message, HumanMessage) or message.additional_kwargs.get(SENDER_KIND_KEY, SENDER_KIND_PERSON) != SENDER_KIND_PERSON:
            continue
        sender, name = message.additional_kwargs.get(SENDER_ID_KEY), message.additional_kwargs.get(SENDER_NAME_KEY)
        if isinstance(sender, str) and sender and isinstance(name, str) and name.strip():
            found.pop(sender, None)
            found[sender] = name
    return found


@dataclass
class ConversationCopy:
    """One conversation's copy at one start of a run. *noted* is the note it has, *held* whether it has a text.

    *in_rows*: a person's memory whose items are in the database. *tool_mode* counts for a synth alone.
    """

    execution: AgentExecution | None
    user_id: str
    agent_name: str | None
    tool_mode: bool
    noted: Any
    held: bool
    writers: Mapping[str, str] = field(default_factory=dict)
    in_rows: bool = False
    #: A person's run, which says whose message it answers and so which memories it reads.
    runtime: Any = None
    #: The note for the conversation, once there is a new one.
    note: dict[str, Any] | None = None
    #: The text in the conversation can stay as it is, although it was read again.
    same: bool = False
    #: A read was begun and did not end.
    unread: bool = False
    #: The text has something of what the synth has with the person of the run; nothing of the synth's own beside it.
    of_person: bool = False
    of_person_only: bool = False
    _marks: dict[str, str] = field(default_factory=dict)

    # ── A synth's memory ─────────────────────────────────────────────────

    def _look_at_synth(self, old: Note | None) -> tuple[str, ...]:
        from deerflow.agent_instances import person_memory
        from deerflow.agent_instances.memory import instance_memory_service
        from deerflow.agents.memory import reach

        named = installation_takes_names()
        if self.tool_mode and not named:
            # The run looks for the items itself, so its copy is made from no memory.
            return out_of_date(old, {}, memories=(), writers=(), cleared={})
        service, memory = instance_memory_service(self.execution.authority.instances), self.execution.instance.id
        name, theirs = (_WHOLE + memory, _WHOLE + person_memory.note_name(memory)) if named else (memory, person_memory.note_name(memory))
        ids, of_theirs = ([held.id for held in old.items if held.memory == one] if old and not named else [] for one in (name, theirs))
        if reach.may_have_persons(self.execution):
            found = service.look_at_both(self.execution, ids, of_theirs)
        else:
            found = person_memory.Held(*service.look_at_copy(self.execution, ids))
        cleared = {name: str(found.epoch), **({theirs: person_memory.mark(found.state)} if found.state else {})}
        rows = {(one, row.id): row for one, there in ((name, found.items), (theirs, found.theirs)) for row in there}
        reasons = out_of_date(
            old,
            {key: row.text for key, row in rows.items()},
            memories=tuple(cleared),
            writers=() if named else self.writers,
            cleared=cleared,
            avoid={key: row.avoid for key, row in rows.items() if row.avoid},
        )
        if not reasons:
            self.of_person = old.of_person
            used = {held.key for held in old.items if held.used}
            for one in (name, theirs):
                if given := {row.id: row.used_at for key, row in rows.items() if key in used and key[0] == one}:
                    service.note_given(self.execution, given, with_person=one == theirs)
        return reasons

    # ── A person's memory ────────────────────────────────────────────────

    def _look_at_persons_rows(self, old: Note | None) -> tuple[str, ...]:
        from deerflow.agents.memory import reach

        name, scope = memory_name(self.agent_name), {"agent_name": self.agent_name, "user_id": self.user_id}
        manager = reach.for_run_sync(self.runtime, **scope)
        cleared, rows = manager.look_at_copy([held.id for held in old.items] if old else [], **scope)
        found, noted = {row.id: row for row in rows}, old.items if old else ()
        present = {held.key: found[held.id] for held in noted if held.id in found}
        texts, avoid = {key: row.text for key, row in present.items()}, {key: row.avoid for key, row in present.items() if row.avoid}
        reasons = out_of_date(old, texts, memories=self._memories_now(name, old), writers=(), cleared={name: cleared}, avoid=avoid)
        if not reasons:
            used = {held.id for held in old.items if held.used}
            manager.note_given({row.id: row.used_at for row in rows if row.id in used}, **scope)
        return reasons

    def _memories_now(self, name: str, old: Note | None) -> tuple[str, ...]:
        """What a note has to say that it was made from. That the person has a further memory since is no reason for a new copy."""
        from deerflow.agents.memory import reach

        reads = reach.readable(self.runtime, user_id=self.user_id, agent_name=self.agent_name)
        if all(readable.kind == OWN for readable in reads):
            return (name,)
        return (name, OTHERS_TOO, *(old.memories if old else ()))

    def _look_at_person(self) -> bool:
        """Read into ``_marks`` what a clearing changes; whether there has been one."""
        state = clearing_for_copy(self.user_id, self.agent_name, named=installation_takes_names())
        numbers = [f"{name.agent_name or ''}={name.number}" for name in state.read if name.number] if isinstance(state, MemoryState) else []
        cleared_at = state.cleared_at
        name = _WHOLE + memory_name(self.agent_name)
        mark = " ".join([cleared_at.isoformat() if cleared_at else "", *numbers])
        unsettled = state.under_way or cleared_at is not None and cleared_at > datetime.now(UTC) - _SETTLED_AFTER
        # No note says "unsettled", so a copy with that mark never holds.
        self._marks = {name: "unsettled" if unsettled else mark}
        return unsettled or bool(mark)

    def _note_of_whole(self) -> Note:
        return Note(tuple(self._marks), cleared={name: mark for name, mark in self._marks.items() if mark != "unsettled"})

    # ── For the conversation ─────────────────────────────────────────────

    def holds(self) -> bool:
        """Whether the copy still says what the memory says. Raises if that cannot be found out."""
        old = Note.from_json(self.noted)
        if self.execution is not None:
            reasons = self._look_at_synth(old)
        elif self.in_rows:
            reasons = self._look_at_persons_rows(old)
        else:
            was_cleared = self._look_at_person()
            if old is None and not was_cleared:
                # From before there were notes, and nothing has gone since.
                self.note = self._note_of_whole().to_json()
                return True
            reasons = out_of_date(old, {}, memories=tuple(self._marks), writers=(), cleared=self._marks)
        return not reasons and (self.held or not old.items)

    def before_reading(self) -> None:
        """Read first when a person's memory was cleared: a clearing while the text is read is then found by the next look.

        One in rows is read together with that.
        """
        self.unread = True
        if self.execution is None and not self.in_rows:
            self._look_at_person()

    def read(self, manager: MemoryManager, query: str | None) -> str:
        """The text for the conversation. Sets ``note``, and ``same`` if it holds what the present copy holds."""
        old = Note.from_json(self.noted)
        if isinstance(manager, AdmittedMemory):
            text, note = self._of_service(manager, query), None
        else:
            text, note = manager.context_with_note(self.user_id, agent_name=self.agent_name, query=query, writers=self.writers, note=self.noted if old else None)
            chosen = Note.from_json(note)
            self.of_person = chosen is not None and chosen.of_person
            self.of_person_only = self.of_person and self.execution.instance.id not in {held.memory for held in chosen.items}
        if note is None:
            # Some of these backends answer a failed read with nothing. Where there was a text, the next
            # run asks again, until there is one.
            nothing = not text and (self.held or old is not None and old.missing)
            note = replace(self._note_of_whole(), missing=nothing, of_person=self.of_person).to_json()
        self.note, self.unread = note, False
        self.same = self.held and old is not None and not old.missing and same_items(old, Note.from_json(note))
        return text

    def _of_service(self, manager: AdmittedMemory, query: str | None) -> str:
        """The text of a synth's memory in a service, and behind it a part of what the synth has with this run's person, if the run may use that."""
        from deerflow.agent_instances import person_memory
        from deerflow.agents.memory import reach

        own, theirs, state = manager.contexts(self.user_id, agent_name=self.agent_name, query=query, with_person=reach.may_have_persons(self.execution))
        # The epoch it was bound with, which is never later than the one the text was read with.
        memory = self.execution.instance.id
        self._marks = {_WHOLE + memory: str(manager.scope.epoch)}
        if state is not None:
            self._marks[_WHOLE + person_memory.note_name(memory)] = person_memory.mark(state)
        theirs = first_lines(theirs, _CHARS_OF_PERSON)
        self.of_person, self.of_person_only = bool(theirs), bool(theirs) and not own.strip()
        if not theirs:
            return own
        return "\n\n".join(part for part in (own.strip(), f"{from_working_with(self.writers.get(self.user_id))}\n{theirs}") if part)


def copy_of_run(messages: Iterable[BaseMessage], config: MemoryConfig, *, user_id: str, agent_name: str | None, noted: Any, held: bool, runtime: Any = None) -> ConversationCopy | None:
    """The copy to look at when a run starts, or ``None`` without a database, where nothing says what has changed."""
    execution = current_memory_execution()
    if execution is None:
        if open_session_factory() is None:
            return None
        from deerflow.agents.memory.database_storage import storage_hook

        return ConversationCopy(None, user_id, agent_name, config.mode == "tool", noted, held, in_rows=bool(storage_hook(config)), runtime=runtime)
    agent_name = execution.definition.config["name"].lower()
    return ConversationCopy(execution, execution.requester.subject_id, agent_name, config.mode == "tool", noted, held, _writers(messages))
