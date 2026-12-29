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
5. Whatever has to make room goes last.

Equal texts are looked for in the whole memory, a person's in all of theirs, not only in what the model was shown. Ids,
times and equal texts decide, never what a text says. An entry on an item whose text has
changed since the model was shown it is left out: it was an answer to another text.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, func, not_, select
from sqlalchemy.orm import Session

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
    _now,
    _of,
    _old_texts,
    _one,
    _saying,
    _split,
    _store_one,
    _told,
    _when,
    _whole,
    add_item,
    as_of,
    change_item,
    deletions_of,
    drop_run_out,
    is_going,
    keep_short,
    lock,
    make_room,
    note_dropped,
    once_said,
    remove_item,
    review_again,
    takes_short_lived,
    where,
)

#: ``threads_meta.began_as`` of a conversation that a timed task starts.
LAUNCH = "launch"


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
        save = _Save(session, held, lesson, scope, began, began_as, placed or (lambda item_id: (held.memory, item_id)))
        # By how long each item was held before this save, which can itself make one a person's.
        going = save.may_go()
        for place, new in enumerate(lesson.new):
            save.take(place, new)
        for item_id, origin, over in going:
            if (row := save.find(item_id)) is not None:
                save.note(remove_item(session, save.holder(row), row.id, origin=origin, learned=True, over=over, judged=True).outcome)
        save.review()
        for merged in lesson.merged:
            save.merge(merged)
        save.done[STORED] += len(save.added) - save.give_way(limit, notes)
        if takes_short_lived(held.memory):
            keep_short(session, held)
        for one, before in save.held_by.values():
            one.row.revision = min(one.row.revision, before + 1)
        session.flush()
    return save.done


class _Save:
    def __init__(self, session: Session, held: Held, lesson: Any, scope: dict[str, str | None], began: datetime, began_as: str | None, placed: Callable[[str], tuple[Memory, str]]):
        self.session, self.held, self.lesson, self.scope, self.at = session, held, lesson, scope, _now()
        self.placed = placed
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
        one_cleared = getattr(shared, "one_cleared_at", None)
        self.one_cleared = one_cleared if one_cleared is not None and began < one_cleared else None
        # A timed task goes on in the conversation it began, and what it finds out after the clearing is new.
        self.launched = began_as == LAUNCH
        self.done: Counter[str] = Counter()
        #: The ids of new items by their places in the lesson, and those of them that are short-lived.
        self.added: dict[int, str] = {}
        self.short: set[str] = set()

    def origin(self, said: Any) -> Origin:
        """What no message states is from now, when it is this change's turn."""
        return Origin(**{**said._asdict(), "at": self.at.isoformat() if said.kind == UNKNOWN else said.at})

    def may_store(self, origin: Origin) -> bool:
        if self.one_cleared is not None and origin.kind != PERSON and not (self.launched and origin.kind != UNKNOWN and _when(origin.at) > self.one_cleared):
            return False
        return self.since is None or (origin.kind == PERSON and _when(origin.at) > self.since)

    def _hold(self, memory: Memory) -> Held | None:
        """This memory of the person's, held as well; none if its agent is being deleted."""
        if memory not in self.held_by:
            # The main chat's row is held with every memory of a person, so two saves never wait for each other.
            held = lock(self.session, memory)._replace(people=self.held.people, among_all=self.held.among_all)
            if is_going(self.session, memory):
                return None
            self.held_by[memory] = (held, held.row.revision)
        return self.held_by[memory][0]

    def find(self, item_id: str) -> MemoryItemRow | None:
        memory, plain = self.placed(item_id)
        return None if self._hold(memory) is None else _one(self.session, memory, MemoryItemRow.id == plain)

    def holder(self, row: MemoryItemRow) -> Held:
        """The memory *row* is in, held. One that is being deleted gives no row."""
        return self._hold(_of(row))

    def as_shown(self, item_id: str) -> MemoryItemRow | None:
        """The item, if it still says what the model was shown."""
        row = self.find(item_id)
        return row if row is not None and row.same == same_text(self.lesson.texts[item_id]) else None

    def note(self, outcome: str) -> bool:
        self.done[outcome] += 1
        return outcome in (STORED, MERGED)

    def change(self, row: MemoryItemRow, origin: Origin, **changes: Any) -> bool:
        held = self.holder(row)
        scope = self.scope if held is self.held else row.data.get("scope") or self.scope
        return self.note(change_item(self.session, held, row.id, origin=origin, scope=scope, learned=True, **changes).outcome)

    def join(self, targets: Iterable[MemoryItemRow], to: MemoryItemRow, origin: Origin) -> None:
        """These were to say what another item says now, so they go into it."""
        for row in targets:
            if row is not to:
                self.change(row, origin, content=to.text)

    def take(self, place: int, new: Any) -> None:
        """One new text, and the items it is to replace."""
        session, held, origin = self.session, self.held, self.origin(new.said)
        key, words = same_text(new.content), {"category": new.category, "confidence": new.confidence}
        more, ends = new.more, {}
        if new.short and takes_short_lived(held.memory):
            days = min(more.get("expected_valid_days") or SHORT_LIVED_DAYS, SHORT_LIVED_DAYS)
            more = {name: value for name, value in more.items() if name != "expected_valid_days"}
            ends = {EXPIRES_AT: (self.at + timedelta(days=days)).isoformat()}

        def as_it_lasts(row: MemoryItemRow) -> dict[str, Any]:
            """A lasting item stays one. A short-lived one that is learned as lasting becomes lasting."""
            if not ends:
                return {"more": more, "lasting": True}
            return {"more": {**more, **ends} if row.expires_at is not None else more}

        targets = [row for item_id in new.replaces if (row := self.as_shown(item_id)) is not None]

        there = _saying(session, held, key) if new.repeats is None else self.as_shown(new.repeats)
        if there is not None:
            self.note(add_item(session, self.holder(there), there.text, origin=origin, scope=there.data.get("scope") or self.scope, learned=True, more=ends, **words).outcome)
            if self.may_store(origin):
                self.join(targets, there, origin)
            return
        if new.repeats is not None:
            return
        if not self.may_store(origin):
            self.note(REFUSED)
            return

        # Found by its text, or else named by the model for a text in other words.
        corrected = once_said(session, held, key)
        if corrected is None and new.restates is not None and (corrected := self.as_shown(new.restates)) is None:
            return
        if corrected is not None:
            if not new.covered and self.change(corrected, origin, content=new.content, restates=True, **as_it_lasts(corrected), **words):
                self.join(targets, corrected, origin)
            return
        if new.replaces:
            # If nothing says any more what was corrected, there is nothing left to correct.
            for row in targets:
                self.change(row, origin, content=new.content, **as_it_lasts(row), **words)
            return
        if new.near is not None and (near := self.as_shown(new.near)) is not None:
            # It is another text, so it does not say who said this one, nor since when.
            if new.confidence > near.confidence and not near.by_hand:
                self.note(change_item(session, self.holder(near), near.id, origin=origin, scope=near.data.get("scope") or self.scope, confidence=new.confidence).outcome)
            near.used_at = self.at
            return
        self.added[place] = add_item(session, held, new.content, origin=origin, scope=self.scope, learned=True, fresh=True, more={**more, **ends}, **words).id
        if ends:
            self.short.add(self.added[place])

    def may_go(self) -> list[tuple[str, Origin, bool]]:
        going = []
        for removal in self.lesson.removed:
            row, origin = self.as_shown(removal.id), self.origin(removal.said)
            if row is None:
                continue
            if _held_against(_whole(row, row.data, row.earlier), origin):
                self.note(REFUSED)
            else:
                going.append((removal.id, origin, removal.over))
        return going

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

        What they say now is still true and does not count as an old text.
        """
        session, memory, row = self.session, self.held.memory, MemoryItemRow
        said = None if merged.said is None else self.origin(merged.said)
        if said is not None and not self.may_store(said):
            self.note(REFUSED)
            return
        key = same_text(merged.content)
        twin = _saying(session, self.held, key, not_(and_(where(memory), row.id.in_(merged.ids))))
        if self._unchanged(merged.ids) != set(merged.ids) or twin is not None or once_said(session, self.held, key) is not None:
            return
        rows = session.scalars(select(row).where(where(memory), row.id.in_(merged.ids)).order_by(row.n)).all()
        parts = [_whole(part, part.data, part.earlier) for part in rows]
        found = ([] if said is None else [_told(said, self.held)]) + [origin for part in parts for origin in (part["origin"], *part.get("origins", ()))]
        # A person or a page counts before a reply, and then the latest. Each one once.
        origins = sorted((origin for place, origin in enumerate(found) if origin not in found[:place]), key=lambda origin: (origin["kind"] in (PERSON, HAND), _when(origin["at"])))
        since = [part["heldSince"] for part in parts if "heldSince" in part] + ([said.at] if said is not None and said.kind == PERSON else [])
        earlier = sorted((old for part in parts for old in part.get("earlier", ())), key=lambda old: _when(old["changed"]["at"]))
        host = {"origin": origins[-1], "origins": origins[:-1][-OTHER_ORIGINS:], "earlier": _old_texts(*earlier, without=key), "heldSince": max(since, key=_when, default=None)}
        item = {**merged.more, "id": f"fact_{uuid.uuid4().hex}", "content": merged.content, "category": merged.category, "confidence": merged.confidence, "revision": 1, "source": "consolidation"}
        self._delete(merged.ids)
        _store_one(session, self.held, None, item, host, scope=self.scope, at=self.at)
        self.note(MERGED)

    def give_way(self, limit: int, notes: int) -> int:
        """Hold the limit, first in the order the installation's policy gave; how many of the new items went again.

        Nothing goes that somebody typed or that was changed since it was read.
        """
        row, memory = MemoryItemRow, self.held.memory
        over = self.session.scalar(select(func.count()).select_from(row).where(where(memory), row.expires_at.is_(None))) - limit
        if over <= 0:
            return 0
        # The short-lived take no part in the limit.
        new = set(self.added.values()) - self.short
        order = [self.added.get(key) if isinstance(key, int) else key for key in self.lesson.gives_way]
        free = self._unchanged([key for key in order if key is not None]) | new
        going = [key for key in order if key in free][:over]
        if going:
            self._delete(going)
            note_dropped(self.held, going, limit, most=notes)
        left = [key for key in self.added.values() if key in new and key not in going]
        # What has changed meanwhile can leave too little in that order.
        without = make_room(self.session, self.held, limit, new=left, notes=notes).without
        if without:
            self._delete(left[-without:])
        return len(new) - len(left) + without
