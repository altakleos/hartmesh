"""Store what one learning step read out of a conversation, in one change of a memory whose items are rows.

``learn.py`` of the default backend has read the model's answer, and has put the ids of the
items and where the messages come from in place of its numbers (its ``Lesson``). Whether a
part of it may be stored is decided here, while the memory's row is held, so that nobody
changes the memory in between:

1. A text that is there is not stored twice. A person's newer message becomes its origin.
2. A conversation that began before an item was deleted or the memory was cleared stores
   nothing but what a person has said since.
3. A corrected text returns only with a person's message from after the correction.
4. Only a later message of a person can change or remove what one said or set down on a page.
   Merging items goes on without a message; one that rests on a message needs that too.
5. Whatever has to make room goes last.

Equal texts are looked for in the whole memory, a person's in all of theirs, not only in what the model was shown. Ids,
times and equal texts decide, never what a text says. An item can have changed or gone since
the model was shown it. What a person said later than that text holds all the same, for the
item as it is now or as a new one; anything else about it was an answer to another text and
is left out.
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from sqlalchemy import Text, and_, cast, delete, func, not_, or_, select, type_coerce
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from deerflow.persistence.clock import UtcDateTime
from deerflow.persistence.memory_clearings import MemoryClearingPendingRow
from deerflow.persistence.memory_item_fields import EXPIRES_AT, HAND, OTHER_ORIGINS, PERSON, SHORT_LIVED_DAYS, UNKNOWN, Origin, same_text
from deerflow.persistence.memory_items import (
    MERGED,
    REFUSED,
    STORED,
    Held,
    Memory,
    MemoryItemRow,
    _changed,
    _held_against,
    _held_from,
    _now,
    _of,
    _old_texts,
    _one,
    _replaced,
    _saying,
    _split,
    _store_one,
    _told,
    _when,
    _whole,
    add_item,
    all_of,
    as_of,
    change_item,
    deletions_of,
    drop_run_out,
    is_going,
    keep_short,
    lock,
    make_room,
    note_deletion,
    remove_item,
    review_again,
    takes_short_lived,
    where,
)

logger = logging.getLogger(__name__)

#: ``threads_meta.began_as`` of a conversation that a timed task starts.
LAUNCH = "launch"
#: If a save has more texts, the database does not look for them in the old ones: all those are read.
_LOOKED_FOR = 5


class _Place(NamedTuple):
    """Where an item is: two memories of a person can have the same id."""

    memory: Memory
    id: str


def store_lesson(session: Session, held: Held, lesson: Any, *, scope: dict[str, str | None], began: datetime, began_as: str | None, limit: int, notes: int, placed: Callable[[str], tuple[Memory, str]] | None = None) -> Counter[str]:
    """Store it; how often each outcome came about. The revision of each memory it writes to rises by one.

    *placed* says of the lesson's name for an item which memory it is in, and its id there: with
    ``Held.among_all`` a person's other memories take part. What is new goes into *held*,
    and only there anything is reviewed, merged or dropped. An item elsewhere is changed where it is.

    *began* and *began_as* are the conversation's (``thread_meta/beginning.py``). *limit* and *notes* as in ``make_room``.
    """
    # One moment for the whole round: an item that the model was shown is there until it is saved.
    with as_of(lesson.seen_at):
        # Also when there is nothing to learn: it goes with the next save.
        drop_run_out(session, held)
        held = held.for_many_steps()
        save = _Save(session, held, lesson, scope, began, began_as, placed or (lambda item_id: (held.memory, item_id)))
        # By how long each item was held before this save, which can itself make one a person's.
        for removal in lesson.removed:
            save.each(save.judge, removal)
        for place, new in enumerate(lesson.new):
            save.each(save.take, place, new)
        for removal in save.going:
            save.each(save.remove, *removal)
        save.each(save.review)
        for merged in lesson.merged:
            save.each(save.merge, merged)
        save.done[STORED] += len(save.added) - save.give_way(limit, notes)
        if takes_short_lived(held.memory):
            keep_short(session, held)
        for one, before in save.held_by.values():
            one.row.revision = min(one.row.revision, before + 1)
        session.flush()
    return save.done


def _deletion_under_way(session: Session, memory: Memory) -> datetime | None:
    """When the last deletion of a custom agent began that is not answered yet. Its items are hidden, and a reply may not bring them back meanwhile."""
    if not memory.user_id or memory.instance_id:
        return None
    row = MemoryClearingPendingRow
    return session.scalar(select(type_coerce(func.max(row.started_at), UtcDateTime)).where(row.user_id == memory.user_id, row.renews))


def _said_by_leaving(session: Session, memory: Memory, keys: set[str]) -> set[str]:
    """Which of these texts an item of a custom agent says that is being deleted. Nobody is shown it any more."""
    row, pending = MemoryItemRow, MemoryClearingPendingRow
    going = select(pending.agent_name).where(pending.user_id == memory.user_id, pending.renews)
    return set(session.scalars(select(row.same).where(row.instance_id == "", row.user_id == memory.user_id, row.agent_name.in_(going), row.same.in_(keys))))


def _place(row: MemoryItemRow) -> _Place:
    return _Place(_of(row), row.id)


class _Save:
    def __init__(self, session: Session, held: Held, lesson: Any, scope: dict[str, str | None], began: datetime, began_as: str | None, placed: Callable[[str], tuple[Memory, str]]):
        self.session, self.held, self.lesson, self.scope, self.at = session, held, lesson, scope, _now()
        #: The memories this save holds, and their revisions from before it.
        self.held_by = {held.memory: (held, held.row.revision)}
        # From before this save, so that what it deletes does not hold up what it stores.
        shared, own = deletions_of(session, held), held.row
        against = [shared.deleted_said_at or shared.deleted_at] if shared.deleted_at is not None and began < shared.deleted_at else []
        # Of a person's whole memory, of the main chat's alone or of this agent's alone.
        cleared = [own.cleared_at, shared.cleared_at, getattr(own, "main_cleared_at", None)]
        against += [at for at in cleared if at is not None and began < at and began_as != LAUNCH]
        self.since = max(against, default=None)
        # What one of their memories was cleared of, a reply in another one can still repeat.
        under_way = _deletion_under_way(session, held.memory)
        one_cleared = max(filter(None, (getattr(shared, "one_cleared_at", None), under_way)), default=None)
        self.one_cleared = one_cleared if one_cleared is not None and began < one_cleared else None
        # A timed task goes on in the conversation it began, and what it finds out after the clearing is new.
        self.launched = began_as == LAUNCH
        #: Where the items are that the lesson names, and what the model was shown of them.
        self.placed = lambda item_id: _Place(*placed(item_id))
        self.shown = {self.placed(item_id): text for item_id, text in lesson.texts.items()}
        self.done: Counter[str] = Counter()
        #: The ids of new items by their places in the lesson, and those of them that are short-lived.
        self.added: dict[int, str] = {}
        self.short: set[str] = set()
        #: What is to go: the item, for whom, and whether it is over.
        self.going: list[tuple[_Place, Origin, bool]] = []
        #: Which items say or said each text, by its hash, this memory's first. Read once, since a search for one old text reads every item.
        self.says: dict[str, list[_Place]] = {}
        self.said: dict[str, list[_Place]] = {}
        row = MemoryItemRow
        #: The items that have an end, which this save can make lasting.
        self.ends: dict[_Place, datetime] = {}
        if takes_short_lived(held.memory):
            ending = select(row.instance_id, row.user_id, row.agent_name, row.id, row.expires_at).where(all_of(held.memory) if held.among_all else where(held.memory), row.expires_at.is_not(None))
            self.ends = {_Place(_of(found), found.id): found.expires_at for found in session.execute(ending)}
        keys = {same_text(entry.content) for entry in (*lesson.new, *lesson.merged)}
        #: What only a person may say again, whenever the conversation began.
        self.leaving = _said_by_leaving(session, held.memory, keys) if keys and under_way is not None else set()
        if keys:
            # The hashes of a whole memory take long to send and to read, and most items have no old texts.
            once = or_(*(cast(row.earlier, Text).contains(key) for key in keys)) if len(keys) <= _LOOKED_FOR else row.earlier.is_not(None)
            asked = select(row.instance_id, row.user_id, row.agent_name, row.id, row.same, row.earlier).where(all_of(held.memory) if held.among_all else where(held.memory), or_(row.same.in_(keys), once))
            for found in session.execute(asked.order_by(row.agent_name != held.memory.agent_name, row.n)):
                self.keep(_Place(_of(found), found.id), found.same, found.earlier)

    def each(self, store: Callable[..., None], *entry: Any) -> None:
        """One entry of the answer, whole or not at all. If it cannot be stored, the others still are: refusing the answer would ask for it again."""
        done, held_by = self.done.copy(), dict(self.held_by)
        try:
            with self.session.begin_nested():
                store(*entry)
        except Exception as error:
            if isinstance(error, OSError) or (isinstance(error, SQLAlchemyError) and not isinstance(error, (DataError, IntegrityError))):
                # The database, not the entry: nothing is stored, and the step comes again.
                raise
            # What was locked for this entry alone is not any more.
            self.done, self.held_by = done, held_by
            # Its words, and those of the error, can be somebody's.
            logger.warning("Part of what a conversation teaches could not be stored (%s in %s)", type(error).__name__, store.__name__)

    def origin(self, said: Any) -> Origin:
        """What no message states is from now, when it is this change's turn."""
        return Origin(**{**said._asdict(), "at": self.at.isoformat() if said.kind == UNKNOWN else said.at})

    def may_store(self, origin: Origin | None, *, new_text: str | None = None) -> bool:
        """For a new text, also check its hash against pending deletions. A missing origin means no message says it."""
        if new_text in self.leaving and (origin is None or origin.kind != PERSON):
            return False
        if self.one_cleared is not None and (origin is None or origin.kind != PERSON) and not (self.launched and origin is not None and origin.kind != UNKNOWN and _when(origin.at) > self.one_cleared):
            return False
        return self.since is None or (origin is not None and origin.kind == PERSON and _when(origin.at) > self.since)

    def _hold(self, memory: Memory) -> Held | None:
        """This memory of the person's, held as well; none if its agent is being deleted."""
        if memory not in self.held_by:
            # The main chat's row is held with every memory of a person, so two saves never wait for each other.
            held = self.held._replace(memory=memory, row=lock(self.session, memory).row)
            if is_going(self.session, memory):
                return None
            self.held_by[memory] = (held, held.row.revision)
        return self.held_by[memory][0]

    def there(self, place: _Place) -> MemoryItemRow | None:
        return None if self._hold(place.memory) is None else _one(self.session, place.memory, MemoryItemRow.id == place.id)

    def cleared_since(self, place: _Place, origin: Origin) -> bool:
        """Whether the memory of this item was cleared after this was said, or its agent is being deleted."""
        if (held := self._hold(place.memory)) is None:
            return True
        cleared = (held.row.cleared_at, getattr(held.row, "main_cleared_at", None))
        return any(at is not None and _when(origin.at) <= at for at in cleared)

    def holder(self, row: MemoryItemRow) -> Held:
        """The memory *row* is in, held. One that is being deleted gives no row."""
        return self._hold(_of(row))

    def scope_of(self, row: MemoryItemRow) -> dict[str, str | None]:
        return self.scope if _of(row) == self.held.memory else row.data.get("scope") or self.scope

    def keep(self, place: _Place, same: str, earlier: Iterable[dict[str, Any]] | None) -> None:
        for found, key in ((self.says, same), *((self.said, old["same"]) for old in earlier or ())):
            places = found.setdefault(key, [])
            if place not in places:
                places.append(place)

    def that_says(self, key: str) -> MemoryItemRow | None:
        # This save can have changed or removed it since; the same below.
        return next((row for row in map(self.there, self.says.get(key, ())) if row is not None and row.same == key), None)

    def once_said(self, key: str) -> MemoryItemRow | None:
        """The item one of whose old texts this is."""
        rows = map(self.there, self.said.get(key, ()))
        return next((row for row in rows if row is not None and any(old["same"] == key for old in row.earlier or ())), None)

    def as_shown(self, row: MemoryItemRow | None) -> bool:
        """Whether the item still says what the model was shown."""
        shown = None if row is None else self.shown.get(_place(row))
        return shown is not None and row.same == same_text(shown)

    def meant(self, row: MemoryItemRow | None, origin: Origin) -> bool:
        """Whether an entry about this item counts: also a person's later word on a text that has changed."""
        return self.as_shown(row) or (row is not None and origin.kind == PERSON and not _held_against(_whole(row, row.data, row.earlier), origin))

    def note(self, outcome: str) -> bool:
        self.done[outcome] += 1
        return outcome in (STORED, MERGED)

    def change(self, item: MemoryItemRow, origin: Origin, **changes: Any) -> bool:
        place = _place(item)
        held, scope = self.holder(item), self.scope_of(item)
        done = change_item(self.session, held, place.id, origin=origin, scope=scope, learned=True, **changes)
        # It can have gone into an item of another memory.
        row = self.there(_Place(getattr(done, "memory", place.memory), done.id))
        self.keep(_place(row), row.same, row.earlier)
        return self.note(done.outcome)

    def join(self, targets: Iterable[_Place], to: _Place, origin: Origin) -> None:
        """These were to say what another item says now, so they go into it."""
        content = self.there(to).text
        for place in targets:
            if place != to:
                self.change(self.there(place), origin, content=content)

    def take(self, place: int, new: Any) -> None:
        """One new text, and the items it is to replace."""
        session, origin = self.session, self.origin(new.said)
        key, words = same_text(new.content), {"category": new.category, "confidence": new.confidence}
        more, ends = new.more, {}
        if new.short and takes_short_lived(self.held.memory):
            days = min(more.get("expected_valid_days") or SHORT_LIVED_DAYS, SHORT_LIVED_DAYS)
            more = {name: value for name, value in more.items() if name != "expected_valid_days"}
            ends = {EXPIRES_AT: (self.at + timedelta(days=days)).isoformat()}

        def as_it_lasts(row: MemoryItemRow) -> dict[str, Any]:
            """A lasting item stays one. A short-lived one that is learned as lasting becomes lasting."""
            if not ends:
                return {"more": more, "lasting": True}
            return {"more": {**more, **ends} if row.expires_at is not None else more}

        there = self.that_says(key)
        # Found by its text, or else named by the model for a text in other words.
        corrected = self.once_said(key) if there is None else None
        about = {item_id: self.there(self.placed(item_id)) for item_id in (*new.replaces, new.repeats, new.restates) if item_id is not None}
        targets = [self.placed(item_id) for item_id in new.replaces if self.meant(about[item_id], origin)]
        if there is None and corrected is None and new.repeats is not None:
            if self.as_shown(about[new.repeats]):
                there = about[new.repeats]
            elif self.meant(about[new.repeats], origin):
                # It repeats what the item said before, so the item says that again.
                targets.append(self.placed(new.repeats))
        if there is not None:
            to = _place(there)
            if there.expires_at is not None:
                self.ends.setdefault(to, there.expires_at)
            if to in targets and origin.kind == PERSON and self.may_store(origin) and new.content != there.text:
                # A person corrects how it is written, and says how long it holds.
                if self.change(there, origin, content=new.content, lasting=not ends, **words) and ends:
                    row = self.there(to)
                    if row.expires_at is not None:
                        row.expires_at = max(row.expires_at, datetime.fromisoformat(ends[EXPIRES_AT]))
            else:
                self.note(add_item(session, self.holder(there), there.text, origin=origin, scope=self.scope_of(there), learned=True, more=ends, **words).outcome)
            if self.may_store(origin):
                if new.restates is not None and origin.kind == PERSON and not new.covered and self.placed(new.restates) not in targets and self.meant(about[new.restates], origin):
                    targets.append(self.placed(new.restates))
                self.join(targets, to, origin)
            return
        if not self.may_store(origin, new_text=key):
            self.note(REFUSED)
            return

        if corrected is None and new.restates is not None and self.meant(about[new.restates], origin):
            corrected = about[new.restates]
        if corrected is not None:
            to = _place(corrected)
            # Only of the text it was shown can the model say that it covers this one.
            if not (new.covered and self.as_shown(corrected)) and self.change(corrected, origin, content=new.content, restates=True, **as_it_lasts(corrected), **words):
                self.join(targets, to, origin)
            return
        if targets:
            for index, target in enumerate(targets):
                # A preceding change can merge items. Only the first target is still known.
                item = next(row for row in about.values() if row is not None and _place(row) == target) if not index else self.there(target)
                self.change(item, origin, content=new.content, **as_it_lasts(item), **words)
            return
        if about and (origin.kind != PERSON or any(row is not None or self.cleared_since(self.placed(item_id), origin) for item_id, row in about.items())):
            # An answer to another text, held against this one, or about what was cleared.
            return
        if new.near is not None and self.as_shown(near := self.there(self.placed(new.near))):
            # It is another text, so it does not say who said this one, nor since when.
            if new.confidence > near.confidence and not near.by_hand:
                self.note(change_item(session, self.holder(near), near.id, origin=origin, scope=self.scope_of(near), confidence=new.confidence).outcome)
            near.used_at = self.at
            return
        # Instead of another text, though that one has gone: as in ``change_item``.
        more = {name: value for name, value in more.items() if name != "sourceError" or not (new.replaces or new.restates)}
        self.added[place] = add_item(session, self.held, new.content, origin=origin, scope=self.scope, learned=True, fresh=True, more={**more, **ends}, **words).id
        self.keep(_Place(self.held.memory, self.added[place]), key, None)
        if ends:
            self.short.add(self.added[place])

    def judge(self, removal: Any) -> None:
        """Whether the item may go."""
        row, origin = self.there(self.placed(removal.id)), self.origin(removal.said)
        if row is None and origin.kind == PERSON and not removal.over:
            # It went by itself, but now somebody wants it forgotten.
            note_deletion(self.session, self.held, at=self.at, said=_when(origin.at) if origin.at else self.at)
            _changed(self.session, self.held.row, self.at)
        if not self.meant(row, origin):
            return
        if _held_against(_whole(row, row.data, row.earlier), origin):
            self.note(REFUSED)
        else:
            self.going.append((_place(row), origin, removal.over))

    def remove(self, place: _Place, origin: Origin, over: bool) -> None:
        if (row := self.there(place)) is not None:
            self.note(remove_item(self.session, self.holder(row), row.id, origin=origin, learned=True, over=over, judged=True).outcome)

    def _unchanged(self, ids: Iterable[str]) -> set[str]:
        """Those that are as they were read before the model was asked. Typed ones were not up for any of this then, and typing one raises its revision."""
        row = MemoryItemRow
        found = self.session.execute(select(row.id, row.revision).where(where(self.held.memory), row.id.in_(list(ids)))).all()
        return {id_ for id_, revision in found if revision == self.lesson.revisions.get(id_)}

    def _delete(self, ids: Iterable[str]) -> None:
        row = MemoryItemRow
        self.session.execute(delete(row).where(where(self.held.memory), row.id.in_(list(ids))).execution_options(synchronize_session=False))
        _changed(self.session, self.held.row, self.at)

    def review(self) -> None:
        """Only of items as they were shown. What goes by age is no deletion that somebody asked for."""
        reviewed = self.lesson.reviewed
        if not self.lesson.outdated and not reviewed:
            return
        as_read = self._unchanged([*self.lesson.outdated, *reviewed])
        if gone := as_read.intersection(self.lesson.outdated):
            self._delete(gone)
            self.done["outdated"] += len(gone)
        for item_id, (_again, days) in reviewed.items():
            if days is not None and item_id in as_read:
                row = _one(self.session, self.held.memory, MemoryItemRow.id == item_id)
                item = {**_whole(row, row.data, row.earlier), "expected_valid_days": days}
                _store_one(self.session, self.held, row, *_split(item), scope=self.scope, at=row.used_at)
                _changed(self.session, self.held.row, self.at)
        review_again(self.session, self.held.memory, {item_id: again for item_id, (again, _days) in reviewed.items() if item_id in as_read})

    def merge(self, merged: Any) -> None:
        """Several items as a new one, which keeps who said them, what they said before, and the latest hold.

        What they say now is still true and does not count as an old text, unless it has changed since the
        model was shown them. Then only a person's later word merges them.
        """
        session, memory, row = self.session, self.held.memory, MemoryItemRow
        said = None if merged.said is None else self.origin(merged.said)
        key = same_text(merged.content)
        if not self.may_store(said, new_text=key):
            self.note(REFUSED)
            return
        twin = _saying(session, self.held, key, not_(and_(where(memory), row.id.in_(merged.ids))))
        if twin is not None or self.once_said(key) is not None:
            return
        rows = session.scalars(select(row).where(where(memory), row.id.in_(merged.ids)).order_by(row.n)).all()
        as_read = self._unchanged(merged.ids) == set(merged.ids)
        if not as_read and (said is None or said.kind != PERSON or any(part.by_hand or not self.meant(part, said) for part in rows)):
            return
        parts = [_whole(part, part.data, part.earlier) for part in rows]
        if said is not None and any(_held_against(part, said) for part in parts):
            self.note(REFUSED)
            return
        since_shown = [_replaced(part, _told(said, self.held)) for part, now in zip(parts, rows, strict=True) if not as_read and not self.as_shown(now)]
        found = ([] if said is None else [_told(said, self.held)]) + [origin for part in parts for origin in (part["origin"], *part.get("origins", ()))]
        for part in rows:
            # They go below, and SQLite gives a row's number again: the new one must not meet them here.
            session.expunge(part)
        # A person or a page counts before a reply, and then the latest. Each one once.
        origins = sorted((origin for place, origin in enumerate(found) if origin not in found[:place]), key=lambda origin: (origin["kind"] in (PERSON, HAND), _when(origin["at"])))
        since = [part["heldSince"] for part in parts if "heldSince" in part] + ([_held_from(said)] if said is not None and said.kind == PERSON else [])
        earlier = sorted((old for part in parts for old in part.get("earlier", ())), key=lambda old: _when(old["changed"]["at"]))
        host = {"origin": origins[-1], "origins": origins[:-1][-OTHER_ORIGINS:], "earlier": _old_texts(*earlier, *since_shown, without=key), "heldSince": max(since, key=_when, default=None)}
        more = merged.more if as_read else {name: value for name, value in merged.more.items() if name != "sourceError"}
        item = {**more, "id": f"fact_{uuid.uuid4().hex}", "content": merged.content, "category": merged.category, "confidence": merged.confidence, "revision": 1, "source": "consolidation"}
        self._delete(merged.ids)
        _store_one(session, self.held, None, item, host, scope=self.scope, at=self.at)
        self.keep(_Place(memory, item["id"]), key, host["earlier"])
        self.note(MERGED)

    def give_way(self, limit: int, notes: int) -> int:
        """Hold the limit by the rules of ``make_room``; how many of the new items there was no room for.

        One that had an end and is lasting now needs room as a new one does, and without any has its end again.
        """
        # Check all former temporary items together. A merge may have removed
        # some of them or made one in another memory permanent.
        candidates: dict[Memory, list[str]] = {}
        for place in self.ends:
            if place.memory in self.held_by:
                candidates.setdefault(place.memory, []).append(place.id)
        promoted = {}
        for memory, ids in candidates.items():
            query = select(MemoryItemRow).where(where(memory), MemoryItemRow.id.in_(ids), MemoryItemRow.expires_at.is_(None))
            promoted.update((_place(row), row) for row in self.session.scalars(query))
        lasting = [place for place in self.ends if place in promoted]
        # The short-lived take no part in the limit.
        added = [item_id for item_id in self.added.values() if item_id not in self.short]
        own = [place.id for place in lasting if place.memory == self.held.memory]
        without = make_room(self.session, self.held, limit, new=[*own, *added], notes=notes).without
        taken_back = [*own, *added][len(own) + len(added) - without :]
        # In another memory nothing is dropped for what is learned here.
        for memory in {place.memory for place in lasting} - {self.held.memory}:
            there = [place for place in lasting if place.memory == memory]
            over = self.session.scalar(select(func.count(MemoryItemRow.n)).where(where(memory), MemoryItemRow.expires_at.is_(None))) - limit
            for place in there[: max(over, 0)]:
                promoted[place].expires_at = self.ends[place]
        for place in lasting:
            if place.memory == self.held.memory and place.id in taken_back:
                promoted[place].expires_at = self.ends[place]
        if gone := [item_id for item_id in added if item_id in taken_back]:
            self._delete(gone)
        return len(gone)
