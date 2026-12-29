"""Where an item of a memory comes from, what it said before, and who may change it, on SQLite and PostgreSQL."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from test_memory_item_rows import BOT, PERSON, contents, fact, store
from test_memory_item_rows import db as db
from test_memory_item_rows import with_synths as with_synths

from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryFactRevisionConflict
from deerflow.persistence import memory_item_fields
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.memory_item_fields import HAND, HOST_FIELDS, IMPORT, REPLY, UNKNOWN, Origin, for_owner, for_person, for_run, stored_origin, texts_of_file
from deerflow.persistence.memory_item_fields import PERSON as SAID
from deerflow.persistence.memory_items import (
    FULL,
    MERGED,
    REFUSED,
    REMOVED,
    STORED,
    THERE,
    MemoryItemRow,
    add_item,
    apply_changes,
    change_item,
    hold_accounts,
    items_of,
    lock,
    make_room,
    read_items,
    read_rows,
    remove_item,
    synths_naming,
    take_out_person,
)
from deerflow.persistence.user.model import UserRow

SCOPE = {"of": "test"}
MONDAY, TUESDAY, FRIDAY = "The van comes on Monday", "The van comes on Tuesday", "The van comes on Friday"
START = datetime(2026, 3, 2, 9, 0, tzinfo=UTC)
OLA, RUI = "0b1c-ola", "7f2d-rui"


def on(day, kind=SAID, by=None):
    """What happened on that day: a message, unless *kind* says otherwise."""
    return Origin(kind, (START + timedelta(days=day)).isoformat(), by_id=by, thread=None if kind == HAND else f"chat-{day}", message=None if kind == HAND else f"message-{day}")


@pytest.fixture
def people(db):
    with db.sf.begin() as session:
        session.add_all(UserRow(id=id_, email=f"{name}@example.com", display_name=name.title(), system_role="user") for id_, name in ((OLA, "ola"), (RUI, "rui")))
    return db


def held(session, memory=BOT, *accounts):
    named = hold_accounts(session, accounts)
    return lock(session, memory)._replace(people=named)


def add(session, content, origin, *accounts, **more):
    return add_item(session, held(session, BOT, *accounts), content, category="context", confidence=0.8, origin=origin, scope=SCOPE, **more)


def change(session, item_id, origin, *accounts, **more):
    return change_item(session, held(session, BOT, *accounts), item_id, origin=origin, scope=SCOPE, **more)


def whole(session, item_id=None):
    found = read_items(session, BOT, whole=True)
    return found[0] if item_id is None else next(item for item in found if item["id"] == item_id)


def old_texts(item):
    return [old["text"] for old in item.get("earlier", [])]


# --- the origin ------------------------------------------------------------------------------


def test_an_item_says_where_it_comes_from_and_only_a_held_account_is_named(people):
    with people.sf.begin() as session:
        item = add(session, MONDAY, on(1, HAND, OLA), OLA)
        assert item.outcome == STORED and len(item.id) == len("fact_") + 32
        assert add(session, TUESDAY, on(1, HAND, RUI)).outcome == STORED
        known, unnamed = read_items(session, BOT, whole=True)
    assert known["origin"] == {"kind": HAND, "at": on(1).at, "by": {"id": OLA, "name": "Ola"}}
    assert known["heldSince"] == on(1).at and known["byHand"] is True
    assert unnamed["origin"] == {"kind": HAND, "at": on(1).at}


def test_a_deleted_account_is_not_held_and_the_identity_without_one_has_no_name(people):
    with people.sf.begin() as session:
        session.get(UserRow, RUI).released_at = START
        session.flush()
        assert hold_accounts(session, [RUI, OLA, "nobody", "default", OLA]) == {OLA: "Ola", "default": None}
        assert hold_accounts(session, []) == {}


def test_the_contract_never_gives_an_origin_and_takes_none(db):
    lies = {"origin": {"kind": HAND, "at": "2026-01-01", "by": {"id": OLA, "name": "Ola"}}, "origins": [{"kind": HAND}], "earlier": [{"content": MONDAY}], "heldSince": "2030-01-01T00:00:00+00:00"}
    with db.sf.begin() as session:
        store(session, BOT, fact(1, source="chat-1", **lies))
        [item], [stored] = read_items(session, BOT), read_items(session, BOT, whole=True)
        assert not lies.keys() & item.keys()
        assert stored["origin"] == {"kind": UNKNOWN, "at": item["createdAt"], "thread": "chat-1"}
        assert not {"origins", "earlier", "heldSince"} & stored.keys()

        added = add(session, MONDAY, on(1), learned=True, more={**lies, "id": "mine", "byHand": True, "expected_valid_days": 9})
        stored = whole(session, added.id)
        assert stored["origin"] == on(1).to_json() and stored["expected_valid_days"] == 9
        assert "earlier" not in stored and "byHand" not in stored

        # One that is there keeps its own, whatever is sent with it.
        store(session, BOT, {**read_items(session, BOT, {added.id})[0], "confidence": 0.1, **lies})
        assert whole(session, added.id)["origin"] == on(1).to_json()
        assert whole(session, added.id)["heldSince"] == on(1).at


@pytest.mark.parametrize(("source", "kind", "is_held"), [("manual", HAND, True), ("import", IMPORT, False), ("chat-9", UNKNOWN, False), ("consolidation", UNKNOWN, False)])
def test_an_item_from_before_says_what_is_known_of_it_and_keeps_that(db, source, kind, is_held):
    with db.sf.begin() as session:
        store(session, BOT, fact(1, source=source))
        first = whole(session)
        assert first["origin"]["kind"] == kind and first["origin"].get("thread") == ("chat-9" if source == "chat-9" else None)
        assert first.get("heldSince") == (first["updatedAt"].replace("Z", "+00:00") if is_held else None)
        # What the learning step changes of it moves neither.
        store(session, BOT, {**read_items(session, BOT)[0], "confidence": 0.3})
        again = whole(session)
        assert (again["origin"], again.get("heldSince")) == (first["origin"], first.get("heldSince")) and again["confidence"] == 0.3


def test_an_id_that_is_too_long_is_left_out_and_not_cut():
    found = Origin(SAID, "2026-01-01", thread="t" * 256, message="m" * 1025).to_json()
    assert found == {"kind": SAID, "at": "2026-01-01"}
    kept = Origin(SAID, "2026-01-01", "a", "A", "t" * 255, "m" * 1024)
    assert Origin.from_json(kept.to_json()) == kept
    with pytest.raises(ValueError):
        Origin("guess", "2026-01-01")


# --- another text ------------------------------------------------------------------------------


def test_a_correction_keeps_the_item_and_its_old_text(people):
    with people.sf.begin() as session:
        added = add(session, MONDAY, on(1), learned=True, more={"sourceError": "Not on Sunday"})
        session.execute(sa.update(MemoryItemRow).values(review_at=START, made_at=START))
        before = whole(session)
        assert change(session, added.id, on(5, HAND, OLA), OLA, content=TUESDAY) == (STORED, added.id, ())
        after = whole(session)
        row = session.scalars(sa.select(MemoryItemRow)).one()
    assert after["content"] == after["title"] == TUESDAY and after["revision"] == 2 and "sourceError" not in after
    assert after["createdAt"] > before["createdAt"] and row.made_at > START and row.review_at is None
    assert after["origin"] == {"kind": HAND, "at": on(5).at, "by": {"id": OLA, "name": "Ola"}} and after["byHand"] is True
    [old] = after["earlier"]
    assert (old["text"], old["origin"], old["changed"]) == (MONDAY, on(1).to_json(), after["origin"])
    assert after["source"] == {"type": "manual", "threadId": None}


def test_the_last_five_old_texts_stay_and_one_that_is_true_again_is_no_old_text(db):
    with db.sf.begin() as session:
        item_id = add(session, "Version 0", on(0, REPLY)).id
        for day in range(1, 8):
            change(session, item_id, on(day, REPLY), content=f"Version {day}")
        assert old_texts(whole(session)) == [f"Version {day}" for day in range(2, 7)]
        change(session, item_id, on(8, REPLY), content="version 4 ")
        assert whole(session)["content"] == "version 4"
        assert old_texts(whole(session)) == ["Version 2", "Version 3", "Version 5", "Version 6", "Version 7"]


def test_the_text_replaced_last_is_the_last_old_one_whatever_the_times_say(db):
    with db.sf.begin() as session:
        item_id = add(session, MONDAY, on(0, REPLY)).id
        change(session, item_id, on(5, REPLY), content=TUESDAY)
        change(session, item_id, on(4, REPLY), content=FRIDAY)
        assert old_texts(whole(session)) == [MONDAY, TUESDAY]


BY = {"id": RUI, "name": "Rui"}
NO_ORIGINS = ["a notebook", 7, True, ["person"], {"place": "x"}, {"kind": "person"}, {"kind": ["person"], "at": "x"}, {"kind": "guess", "at": "x"}, {"kind": "person", "at": 5}]


@pytest.mark.parametrize("odd", NO_ORIGINS, ids=repr)
def test_an_origin_nobody_can_read_counts_as_not_known(db, odd):
    with db.sf.begin() as session:
        item_id = add(session, MONDAY, on(1), learned=True).id
        row = session.scalars(sa.select(MemoryItemRow)).one()
        row.data = {**row.data, "origin": odd, "origins": [odd, on(1).to_json()], "earlier": odd, "heldSince": odd, "source": {"type": odd, "threadId": 7}}
        row.held_since = None
        session.flush()
        item = whole(session)
        assert item["origin"]["kind"] == UNKNOWN and item["origins"] == [on(1).to_json()] and "earlier" not in item and "heldSince" not in item
        assert HOST_FIELDS.isdisjoint(read_items(session, BOT)[0])
        assert for_owner(item)["source"] == "unknown" and for_run(item)["content"] == MONDAY
        # A change works, and leaves nothing of it.
        change(session, item_id, on(2, HAND), content=TUESDAY)
        assert old_texts(whole(session)) == [MONDAY] and row.data["origin"] == on(2, HAND).to_json() and not {"earlier", "heldSince"} & row.data.keys()


@pytest.mark.parametrize("odd", ["a notebook", 5, {"a": 1}], ids=repr)
def test_only_what_is_odd_in_an_origin_is_left_out(odd):
    assert stored_origin({"kind": SAID, "at": "x", "by": odd, "thread": odd if odd != "a notebook" else 1, "message": "m", "more": 1}) == {"kind": SAID, "at": "x", "message": "m"}
    assert stored_origin({"kind": SAID, "at": "x", "by": {**BY, "name": 5}}) == {"kind": SAID, "at": "x", "by": {"id": RUI, "name": None}}


def test_an_old_text_of_a_file_did_not_end_in_the_future():
    file = [{"content": f"Old {year}", "until": until} for year, until in enumerate(["2900-01-01T00:00:00+00:00", "2900-01-01", "9999-12-31T23:59:59-12:00", "2026-01-01T10:00:00"])]
    *later, past = [datetime.fromisoformat(old["changed"]["at"]) for old in texts_of_file(file)]
    assert past == datetime(2026, 1, 1, 10, tzinfo=UTC) and max(later) <= datetime.now(UTC)


def test_of_a_long_list_of_old_texts_only_the_last_ones_are_worked_on(monkeypatch):
    done = []
    monkeypatch.setattr(memory_item_fields, "same_text", lambda text: done.append(text) or "x")
    assert [old["text"] for old in texts_of_file([{"content": f"Old {number}"} for number in range(1000)] + [{"content": " "}, 5])] == [f"Old {number}" for number in range(995, 1000)]
    assert len(done) == 5


def test_only_another_text_is_a_correction(people):
    with people.sf.begin() as session:
        item_id = add(session, MONDAY, on(1), learned=True).id
        before = whole(session)
        assert change(session, item_id, on(5, HAND, OLA), OLA, content=MONDAY, category="preference", confidence=0.4).outcome == STORED
        after = whole(session)
        for field in ("origin", "heldSince", "createdAt", "source"):
            assert after[field] == before[field]
        assert "byHand" not in after and "earlier" not in after and (after["category"], after["confidence"]) == ("preference", 0.4)
        revision = session.get(AgentMemoryRow, "s1").revision
        assert change(session, item_id, on(6, HAND, OLA), OLA, content=MONDAY, category="preference").outcome == THERE
        assert session.get(AgentMemoryRow, "s1").revision == revision

        # Written otherwise, the text says the same: whoever typed it is its origin, and nothing was replaced.
        change(session, item_id, on(7, HAND, OLA), OLA, content=MONDAY.upper())
        after = whole(session)
        assert after["content"] == MONDAY.upper() and after["byHand"] is True and "earlier" not in after and after["createdAt"] == before["createdAt"]


@pytest.mark.parametrize(
    "later", [lambda s, i: change(s, i, on(9, REPLY), content=FRIDAY), lambda s, i: change(s, i, on(9), content=FRIDAY, learned=True), lambda s, i: add(s, TUESDAY, on(9), learned=True)], ids=["a tool", "a message", "said again"]
)
def test_an_item_typed_by_hand_stays_one(db, later):
    with db.sf.begin() as session:
        item_id = add(session, MONDAY, on(1), learned=True).id
        change(session, item_id, on(2, HAND), content=TUESDAY)
        later(session, item_id)
        assert whole(session)["byHand"] is True and whole(session)["origin"]["kind"] != HAND


def test_a_text_that_another_item_has_moves_there(people):
    with people.sf.begin() as session:
        stays, goes = add(session, MONDAY, on(1), learned=True).id, add(session, "Friday it is", on(2, HAND, OLA), OLA).id
        change(session, goes, on(3, HAND, OLA), OLA, content=TUESDAY)
        assert change(session, goes, on(4, HAND, RUI), RUI, content=MONDAY.lower()) == (MERGED, stays, ())
        [item] = read_items(session, BOT, whole=True)
        row = session.get(AgentMemoryRow, "s1", populate_existing=True)
        assert row.deleted_at is None
    assert item["id"] == stays and item["content"] == MONDAY and item["byHand"] is True
    assert item["origin"]["by"]["name"] == "Rui" and item["origins"] == [on(1).to_json()] and item["heldSince"] == on(4).at
    assert old_texts(item) == ["Friday it is", TUESDAY] and item["earlier"][1]["origin"]["by"]["name"] == "Ola"


def test_what_is_left_of_two_is_typed_by_hand_and_held_if_the_other_was(db):
    with db.sf.begin() as session:
        stays, goes = add(session, MONDAY, on(1, UNKNOWN), learned=True).id, add(session, TUESDAY, on(5, HAND)).id
        assert "heldSince" not in read_items(session, BOT, {stays}, whole=True)[0]
        assert change(session, goes, on(2, REPLY), content=MONDAY) == (MERGED, stays, ())
        [item] = read_items(session, BOT, whole=True)
        assert item["byHand"] is True and item["heldSince"] == on(5).at and item["origin"]["kind"] == UNKNOWN


def test_a_merge_by_a_reply_leaves_the_others_origin_and_the_latest_time_it_is_held(db):
    with db.sf.begin() as session:
        stays, goes = add(session, MONDAY, on(5, HAND)).id, add(session, TUESDAY, on(1, REPLY)).id
        assert change(session, goes, on(3, REPLY), content=MONDAY, confidence=0.2) == (MERGED, stays, ())
        item = whole(session)
        assert item["origin"]["kind"] == HAND and item["heldSince"] == on(5).at and item["confidence"] == 0.2 and "origins" not in item


# --- who may ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("origin", "text", "outcome", "now"),
    [
        (on(12), FRIDAY, STORED, FRIDAY),
        (on(9), FRIDAY, REFUSED, TUESDAY),
        (on(10), FRIDAY, REFUSED, TUESDAY),
        (on(12, REPLY), FRIDAY, REFUSED, TUESDAY),
        (on(12, UNKNOWN), FRIDAY, REFUSED, TUESDAY),
    ],
    ids=["said later", "said before and learned later", "said at that moment", "a reply", "nobody knows who"],
)
def test_what_was_typed_on_a_day_is_changed_only_by_what_a_person_says_later(db, origin, text, outcome, now):
    with db.sf.begin() as session:
        item_id = add(session, MONDAY, on(1), learned=True).id
        change(session, item_id, on(10, HAND), content=TUESDAY)
        assert change(session, item_id, origin, content=text, learned=True).outcome == outcome
        assert whole(session)["content"] == now
        assert whole(session)["heldSince"] == (origin.at if outcome == STORED else on(10).at)
        assert old_texts(whole(session)) == ([MONDAY, TUESDAY] if outcome == STORED else [MONDAY])


def test_a_free_item_is_changed_by_a_reply_and_stays_free(db):
    with db.sf.begin() as session:
        item_id = add(session, MONDAY, on(1, REPLY), learned=True).id
        assert "heldSince" not in whole(session)
        assert change(session, item_id, on(0, REPLY), content=TUESDAY, learned=True).outcome == STORED
        assert "heldSince" not in whole(session) and whole(session)["source"] == {"type": "conversation", "threadId": "chat-0"}


@pytest.mark.parametrize("on_the_page", [True, False])
def test_a_page_and_a_tool_are_held_back_by_nothing(db, on_the_page):
    with db.sf.begin() as session:
        item_id = add(session, MONDAY, on(10, HAND)).id
        assert change(session, item_id, on(2, HAND if on_the_page else REPLY), content=TUESDAY).outcome == STORED


def test_a_text_said_again(db):
    with db.sf.begin() as session:
        item_id = add(session, MONDAY, on(3, HAND)).id
        session.execute(sa.update(MemoryItemRow).values(used_at=START))
        revision = session.get(AgentMemoryRow, "s1", populate_existing=True).revision
        # In a reply, or before: a use, and nothing else.
        for origin in (on(5, REPLY), on(2)):
            assert add(session, MONDAY, origin, learned=True) == (THERE, item_id, ())
            assert whole(session)["origin"]["kind"] == HAND
        assert session.scalar(sa.select(MemoryItemRow.used_at)) > START and session.get(AgentMemoryRow, "s1", populate_existing=True).revision == revision
        # A tool changes nothing at all; a person's newer message makes it theirs.
        assert add(session, MONDAY, on(6, REPLY)) == (THERE, item_id, ()) and whole(session)["origin"]["kind"] == HAND
        assert add(session, MONDAY, on(7), learned=True).outcome == THERE
        assert whole(session)["origin"] == on(7).to_json() and whole(session)["heldSince"] == on(7).at
        # So does whoever adds it on the page.
        assert add(session, MONDAY + " ", on(8, HAND)) == (THERE, item_id, ()) and whole(session)["origin"]["kind"] == HAND
        assert len(contents(session, BOT)) == 1


@pytest.mark.parametrize(
    ("origin", "covered", "outcome", "now"),
    [(on(12), False, STORED, MONDAY), (on(12), True, THERE, TUESDAY), (on(9), False, REFUSED, TUESDAY), (on(12, REPLY), False, REFUSED, TUESDAY)],
    ids=["a person again", "only a part of what it says", "said before", "a reply"],
)
def test_an_old_text_is_no_new_item_to_the_step_that_learns(db, origin, covered, outcome, now):
    with db.sf.begin() as session:
        item_id = add(session, MONDAY, on(1), learned=True).id
        change(session, item_id, on(10, HAND), content=TUESDAY)
        assert add(session, MONDAY, origin, learned=True, covered=covered) == (outcome, item_id, ())
        assert contents(session, BOT) == [now]
        assert old_texts(whole(session)) == ([TUESDAY] if outcome == STORED else [MONDAY])


def test_a_reply_brings_no_old_text_back_even_to_a_free_item(db):
    with db.sf.begin() as session:
        item_id = add(session, MONDAY, on(1, REPLY), learned=True).id
        change(session, item_id, on(2, REPLY), content=TUESDAY, learned=True)
        assert add(session, MONDAY, on(3, REPLY), learned=True).outcome == REFUSED
        assert contents(session, BOT) == [TUESDAY]


# --- taking it back ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("options", "origin", "said"),
    [({}, on(4, HAND), "now"), ({}, on(4, REPLY), "now"), ({"learned": True}, on(4), on(4).at), ({"learned": True, "over": True}, on(4), None), ({"learned": True}, on(4, REPLY), None)],
    ids=["page", "tool", "a person's message", "it is over", "a reply"],
)
def test_a_deletion_leaves_nothing_of_the_item_but_when(db, options, origin, said):
    with db.sf.begin() as session:
        free = options.get("learned") and origin.kind == REPLY
        item_id = add(session, MONDAY, on(1, REPLY if free else SAID), learned=True).id
        change(session, item_id, on(2, REPLY if free else SAID), content=TUESDAY, learned=True)
        before = datetime.now(UTC)
        assert remove_item(session, held(session), item_id, origin=origin, **options) == (REMOVED, item_id, ())
        assert session.scalar(sa.select(sa.func.count()).select_from(MemoryItemRow)) == 0
        row = session.get(AgentMemoryRow, "s1", populate_existing=True)
        assert (row.deleted_at is None) == (said is None) and (row.deleted_said_at is None) == (said is None)
        if said:
            assert row.deleted_at >= before and (row.deleted_said_at == datetime.fromisoformat(said) if said != "now" else row.deleted_said_at >= before)


def test_a_held_item_is_taken_back_only_by_what_a_person_says_later(db):
    with db.sf.begin() as session:
        item_id = add(session, MONDAY, on(3, HAND)).id
        for origin in (on(2), on(9, REPLY)):
            assert remove_item(session, held(session), item_id, origin=origin, learned=True).outcome == REFUSED
        assert remove_item(session, held(session), item_id, origin=on(4), learned=True).outcome == REMOVED


@pytest.mark.parametrize("item_id", ["fact_none", "with\0nul", "ünknown"])
def test_an_item_that_is_not_there_and_one_that_changed(db, item_id):
    with db.sf.begin() as session:
        there = add(session, MONDAY, on(1, HAND)).id
        for act in (lambda id_, **more: change(session, id_, on(2, HAND), content=TUESDAY, **more), lambda id_, **more: remove_item(session, held(session), id_, origin=on(2, HAND), **more)):
            with pytest.raises(KeyError):
                act(item_id)
            with pytest.raises(MemoryFactRevisionConflict):
                act(there, revision=7)
        assert contents(session, BOT) == [MONDAY]


@pytest.mark.parametrize("content", ["", " \n", "\0"])
def test_no_item_is_empty(db, content):
    with db.sf.begin() as session:
        with pytest.raises(ValueError):
            add(session, content, on(1, HAND))
        item_id = add(session, MONDAY, on(1, HAND)).id
        with pytest.raises(ValueError):
            change(session, item_id, on(1, HAND), content=content)


# --- room -----------------------------------------------------------------------------------------------


def test_the_longest_unused_makes_room_and_never_one_typed_by_hand(db):
    with db.sf.begin() as session:
        typed = add(session, "Typed", on(1, HAND)).id
        learned = add(session, "Learned", on(1), learned=True).id
        session.execute(sa.update(MemoryItemRow).where(MemoryItemRow.id == typed).values(used_at=START))
        added = add(session, "New", on(2, REPLY), limit=2)
        assert (added.outcome, added.dropped) == (STORED, (learned,)) and contents(session, BOT) == ["Typed", "New"]


def test_with_nothing_that_may_go_the_new_item_is_not_stored_and_the_caller_hears_it(db):
    with db.sf.begin() as session:
        for text in ("One", "Two"):
            add(session, text, on(1, HAND))
        row = session.get(AgentMemoryRow, "s1", populate_existing=True)
        revision = row.revision
        assert add(session, "Three", on(2, HAND), limit=2) == (FULL, None, ())
        assert contents(session, BOT) == ["One", "Two"] and row.revision == revision and row.dropped is None


def test_the_number_of_notes_is_the_callers(db):
    with db.sf.begin() as session:
        for number in range(4):
            add(session, f"Item {number}", on(number, REPLY))
        for limit in (3, 2, 1):
            make_room(session, held(session), limit, notes=2)
        assert [note["limit"] for note in session.get(AgentMemoryRow, "s1", populate_existing=True).dropped] == [2, 1]


# --- a file ------------------------------------------------------------------------------------------------


def test_an_import_says_who_made_it_and_takes_old_texts_without_an_origin(people):
    entry = {"content": MONDAY, "until": "2026-02-01T10:00:00+00:00", "source": "manual", "origin": {"kind": HAND, "by": {"id": RUI, "name": "Rui"}}, "changed": {"by": {"id": RUI}}}
    given = fact(1, content=TUESDAY, source="import", byHand=True, earlier=[entry, "no text", {"content": " "}], origin={"kind": SAID, "at": "x", "by": {"id": RUI, "name": "Rui"}}, heldSince="2020-01-01")
    changes = {"upserts": [given], "upsertRevisions": {}}

    def bring(session, day):
        now = held(session, BOT, OLA)
        return apply_changes(session, now, changes, scope=SCOPE, expected_revision=now.row.revision, take_by_hand=True, imported=Origin(IMPORT, on(day).at, by_id=OLA))

    with people.sf.begin() as session:
        bring(session, 1)
        item = whole(session)
        assert item["origin"] == {"kind": IMPORT, "at": on(1).at, "by": {"id": OLA, "name": "Ola"}} and item["heldSince"] == on(1).at and item["byHand"] is True
        assert [(old["text"], old["changed"]["at"], "origin" in old) for old in item["earlier"]] == [(MONDAY, "2026-02-01T10:00:00+00:00", False)]
        assert "Rui" not in json.dumps(item) and RUI not in json.dumps(item)

        # What isn't a time in the file isn't kept as one.
        assert [old["changed"]["at"] for old in texts_of_file([{"content": "Old", "until": "Rui said so"}, {"content": "\0 "}])] == [""]
        # Nor are more old texts than an item keeps.
        assert [old["text"] for old in texts_of_file([{"content": f"Old {number}"} for number in range(7)])] == [f"Old {number}" for number in range(2, 7)]

        # The same file once more changes nothing; with other old texts it does.
        changes["upsertRevisions"] = {"fact_1": 1}
        revision = session.get(AgentMemoryRow, "s1", populate_existing=True).revision
        bring(session, 2)
        assert whole(session) == item and session.get(AgentMemoryRow, "s1", populate_existing=True).revision == revision
        given["earlier"] = []
        bring(session, 3)
        assert "earlier" not in whole(session) and whole(session)["origin"]["at"] == on(3).at


def test_an_old_text_can_be_as_long_as_a_text_and_no_longer(db):
    with db.sf.begin() as session:
        now = held(session)
        long = [{"content": f"{number}" * 65536} for number in range(5)]
        apply_changes(session, now, {"upserts": [fact(1, earlier=long)]}, scope=SCOPE, expected_revision=0, take_by_hand=True, imported=on(1, IMPORT))
        assert len(old_texts(whole(session))) == 5
        with pytest.raises(ValueError, match="too long"):
            apply_changes(session, now, {"upserts": [fact(2, earlier=[{"content": "x" * 65537}])]}, scope=SCOPE, expected_revision=1, take_by_hand=True, imported=on(1, IMPORT))


# --- who sees what ---------------------------------------------------------------------------------------------


def test_each_reader_sees_the_fields_on_its_list_and_no_new_one(people):
    with people.sf.begin() as session:
        item_id = add(session, MONDAY, on(1, SAID, RUI), RUI, learned=True, more={"tomorrowsField": "secret"}).id
        change(session, item_id, on(2, HAND, OLA), OLA, content=TUESDAY)
        item = whole(session)
        assert items_of(read_rows(session, BOT, whole=True), whole=True) == [item]
        assert items_of(read_rows(session, BOT)) == read_items(session, BOT)
    assert item["tomorrowsField"] == "secret"
    run, owner, person = for_run(item), for_owner(item), for_person(item)
    assert run.keys() == {"id", "content", "category", "confidence", "createdAt"}
    assert owner["earlier"] == [{"content": MONDAY, "until": on(2).at, "source": "chat-1"}] and owner["source"] == "manual" and owner["byHand"] is True
    told = json.dumps(owner)
    assert not any(secret in told for secret in ("secret", OLA, RUI, "Ola", "Rui", "message-1", "scope"))
    assert person["origin"]["by"]["name"] == "Ola" and person["earlier"][0]["origin"]["by"]["name"] == "Rui" and "secret" not in json.dumps(person)


# --- a deleted account ------------------------------------------------------------------------------------------------


def test_a_person_goes_out_of_every_origin_and_the_texts_stay(people):
    with people.sf.begin() as session:
        for number in range(450):
            add(session, f"Shelf {number}", on(1, SAID, OLA if number % 2 else RUI), OLA, RUI, learned=True)
        both = add(session, MONDAY, on(1, SAID, OLA), OLA, learned=True).id
        change(session, both, on(2, HAND, RUI), RUI, content=TUESDAY)
        change(session, both, on(3, HAND, OLA), OLA, content=FRIDAY)
        add(session, f"The number of the key is {OLA}", on(1, HAND, RUI), RUI)
        revision, before = session.get(AgentMemoryRow, "s1", populate_existing=True).revision, contents(session, BOT)
        store(session, PERSON, fact(1, source=OLA))
    with people.sf.begin() as session:
        assert synths_naming(session, OLA) == ["s1"] and synths_naming(session, "0b1c%") == []
        after, steps, changed = 0, 0, 0
        while after is not None:
            after, number = take_out_person(session, held(session), OLA, after=after)
            steps, changed = steps + 1, changed + number
        assert (steps, changed) == (2, 226)
    with people.sf.begin() as session:
        assert contents(session, BOT) == before and session.get(AgentMemoryRow, "s1").revision == revision
        items = read_items(session, BOT, whole=True)
        assert '"Ola"' not in json.dumps(items) and f'"{OLA}"' not in json.dumps(items) and json.dumps(items).count('"Rui"') == 228
        item = whole(session, both)
        assert item["origin"] == {"kind": HAND, "at": on(3).at} and old_texts(item) == [MONDAY, TUESDAY] and item["earlier"][0]["origin"] == on(1).to_json()
        assert synths_naming(session, OLA) == []


@pytest.mark.parametrize("deleted_first", [True, False])
def test_a_deletion_and_a_change_that_names_the_person_take_turns(people, deleted_first):
    """Whichever comes first: the change is there, and nothing names the account that is gone."""
    if people.dialect == "sqlite":
        pytest.skip("SQLite has one writer; PostgreSQL locks rows.")
    first_is_in, go = threading.Event(), threading.Event()

    def delete():
        with people.sf.begin() as session:
            session.get(UserRow, OLA, with_for_update=True).released_at = START
            session.flush()
            if deleted_first:
                first_is_in.set()
                assert go.wait(10)

    def save():
        with people.sf.begin() as session:
            now = held(session, BOT, OLA)
            if not deleted_first:
                first_is_in.set()
                assert go.wait(10)
            add_item(session, now, MONDAY, category="context", confidence=0.8, origin=on(1, SAID, OLA), scope=SCOPE, learned=True)

    one, two = (delete, save) if deleted_first else (save, delete)
    threads = [threading.Thread(target=one), threading.Thread(target=two)]
    threads[0].start()
    assert first_is_in.wait(10)
    threads[1].start()
    threads[1].join(0.4)
    assert threads[1].is_alive()
    go.set()
    for thread in threads:
        thread.join(10)
    with people.sf.begin() as session:
        named = "by" in whole(session)["origin"]
        assert named is not deleted_first
        if named:
            assert synths_naming(session, OLA) == ["s1"] and take_out_person(session, held(session), OLA) == (None, 1)
        assert contents(session, BOT) == [MONDAY] and "by" not in whole(session)["origin"]
