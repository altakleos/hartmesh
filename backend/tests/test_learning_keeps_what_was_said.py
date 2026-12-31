"""What learning from a conversation may do to a memory that is kept item by item.

``CASES`` is the table: an item that says pier 9 since its owner corrected it, pier 4 before,
and one conversation. ``Memory`` hides whose memory it is, so that another kind can go through
the same table: it needs a memory, a conversation in it and a way to read its rows.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB
from langchain_core.messages import HumanMessage
from sqlalchemy import select, update
from sqlalchemy.exc import DataError, IntegrityError, OperationalError
from test_agent_instances import instances as instances
from test_learning_step_sees_numbers import FORM, LATER_THAN_ANY, NEW_PIER, NOW, OLD_PIER, Step, fact, minute, reply, run, said, use
from test_synth_memory_names import pottery as pottery
from test_synth_memory_origin import add, fill, in_a_reply, statements, whole

from deerflow.agents.memory import tools
from deerflow.agents.memory.backends.deermem.deermem.core import learn, relevance
from deerflow.agents.memory.backends.deermem.deermem.core.relevance import cutter, stored_words
from deerflow.agents.memory.clearings import messages_to_learn
from deerflow.persistence import memory_items, memory_learned
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.memory_clearings import Clearing, SynthClearing
from deerflow.persistence.memory_item_fields import HAND, PERSON, REPLY, Origin
from deerflow.persistence.memory_items import MemoryItemRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.thread_meta.sql import ThreadMetaRepository
from deerflow.utils.messages import SENDER_KIND_HOST, SENDER_KIND_STRANGER, SENDER_KIND_UNKNOWN

THIRD_PIER = "The ferry leaves from pier 12"
SCALES = "The scales are new"
REMOVAL = {"scope": "user", "reason": "the conversation says so"}
LONG_BEFORE = NOW - timedelta(days=90)


class Synths:
    """A synth's memory, as the table uses it."""

    def __init__(self, pottery):
        self.pottery, self.model = pottery, Step()

    async def write(self, operation, *args, by="alice", **more):
        """One act outside a conversation, at the time its origin says."""
        storage = await self.pottery.agents.memory_service.bind(actor=ALICE, instance_id=self.pottery.synth.id, management_write=True)
        more = more if operation is memory_items.remove_item else {"scope": {"instanceId": self.pottery.synth.id}, **more}
        act = lambda session, held: operation(session, held, *args, **more)  # noqa: E731
        return (await asyncio.to_thread(self.pottery.agents.memory_service.admit, storage.scope, write=True, operation=act, accounts=[by])).id

    async def add(self, text, origin, **more):
        return await self.write(memory_items.add_item, text, category="context", confidence=0.8, origin=origin, by=origin.by_id or "alice", **more)

    async def items(self):
        return await whole(self.pottery)

    async def row(self):
        async with self.pottery.sf() as session:
            return await session.get(AgentMemoryRow, self.pottery.synth.id)

    async def set_row(self, **values):
        if await self.row() is None:
            first = await self.add("The first of all", Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
            await self.write(memory_items.remove_item, first, origin=Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
        async with self.pottery.sf() as session, session.begin():
            await session.execute(update(AgentMemoryRow).where(AgentMemoryRow.instance_id == self.pottery.synth.id).values(**values))

    async def talk(self, messages, answer, *, began=NOW - timedelta(days=1), began_as=None, made=None, read=None):
        """A conversation that began then, handed over and learned from. *read*: another one that was read in it."""
        runtime = await self.pottery.run(BOB)
        thread = runtime.context["thread_id"]
        async with self.pottery.sf() as session, session.begin():
            await session.execute(update(ThreadMetaRow).where(ThreadMetaRow.thread_id == thread).values(began_at=began, began_as=began_as, created_at=made or began))
        if read is not None:
            # As ``read_conversation`` does before it gives anything.
            assert await ThreadMetaRepository(self.pottery.sf).take_beginning_of(thread, read)
        during, failed = self.model.during, []

        def noting(step):
            def tried(*args):
                try:
                    return step(*args)
                except BaseException as error:
                    failed.append(error)
                    raise

            return tried

        # The save takes any error for a model that failed, and stores nothing.
        self.model.answer, self.model.during = noting(answer), during and noting(during)
        await run(self.pottery, runtime, messages)
        if failed:
            raise failed[0]
        return thread


def pier(shown):
    """The number of the item that says pier 9; one from the page or a tool is listed with a mark."""
    return shown.facts[NEW_PIER if NEW_PIER in shown.facts else f"[MANUAL] {NEW_PIER}"]


@pytest_asyncio.fixture(params=["synth"])
async def memory(request, pottery):
    made = Synths(pottery)
    await use(pottery, made.model)
    return made


async def corrected(memory):
    """Ana said pier 4 long before, and the owner made it pier 9 on the page at ``NOW``."""
    item_id = await memory.add(OLD_PIER, Origin(PERSON, LONG_BEFORE.isoformat(), by_id="alice", message="m0"), learned=True)
    await memory.write(memory_items.change_item, item_id, content=NEW_PIER, origin=Origin(HAND, NOW.isoformat(), by_id="alice"))
    return item_id


def during(memory, act):
    """Do this once while the model reads."""
    loop, left = asyncio.get_running_loop(), [act]
    memory.model.during = lambda: [asyncio.run_coroutine_threadsafe(left.pop()(), loop).result(30) for _ in left[:]]


# --- the table ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Case:
    messages: list[Any]
    # What the model answers to it, given the item's number.
    answer: Callable[[int], dict[str, Any]]
    # What the item says then, and before; ``None`` for an item that is gone.
    says: str | None = NEW_PIER
    before: tuple[str, ...] = (OLD_PIER,)
    # The message the text comes from now; ``None``: still from the page.
    message: str | None = None
    deleted: datetime | None = None
    more: dict[str, Any] = field(default_factory=dict)


def new(text, *numbers, **more):
    return fact(text, **{"from": list(numbers)}, **more)


def instead(text, *numbers, **more):
    return lambda item: {"newFacts": [new(text, *numbers, **more)], "factsToRemove": [{"id": item, **REMOVAL, "from": list(numbers), "replacementFactIndex": 0}]}


def only(text, *numbers, **more):
    return lambda item: {"newFacts": [new(text, *numbers, **{key: item if value is ... else value for key, value in more.items()})]}


def without(*numbers, **more):
    return lambda item: {"newFacts": [], "factsToRemove": [{"id": item, **REMOVAL, "from": list(numbers), **more}]}


def person(text, at=5, **more):
    return said(text, "bob", at=at, id="m1", **more)


CASES = {
    "a person corrects it": Case([person("No, 12"), reply("Fine")], instead(THIRD_PIER, 1), THIRD_PIER, (OLD_PIER, NEW_PIER), "m1"),
    "what a person said before the correction is learned later": Case([person("Pier 12", at=-5), reply("Fine")], instead(THIRD_PIER, 1)),
    "a person said it in the same moment": Case([person("Pier 12", at=0), reply("Fine")], instead(THIRD_PIER, 1)),
    "a person said it at an unknown time": Case([HumanMessage(content="Pier 12", id="m1"), reply("Fine")], instead(THIRD_PIER, 1)),
    "only the reply says another text": Case([person("Which pier?"), reply(THIRD_PIER)], instead(THIRD_PIER, 2)),
    "no message says it": Case([person("Which pier?"), reply("Hm")], instead(THIRD_PIER)),
    "no message says the old text": Case([person("Which pier?"), reply("Hm")], only(OLD_PIER)),
    "no message says the old text in other words": Case([person("Which pier?"), reply("Hm")], only("Pier 4 has the ferry", restates=...)),
    "no message says the old text instead": Case([person("Which pier?"), reply("Hm")], instead(OLD_PIER)),
    "a timed task still says the old text": Case([person(OLD_PIER, kind=SENDER_KIND_HOST), reply("Fine")], only(OLD_PIER, 1), more={"began_as": "launch"}),
    "a timed task corrects it to the old text": Case([person(OLD_PIER, kind=SENDER_KIND_HOST), reply("Fine")], instead(OLD_PIER, 1), more={"began_as": "launch"}),
    "the host says it": Case([person("Pier 12", kind=SENDER_KIND_HOST), reply("Fine")], instead(THIRD_PIER, 1)),
    "somebody unknown says it": Case([person("Pier 12", kind=SENDER_KIND_UNKNOWN), reply("Fine")], instead(THIRD_PIER, 1)),
    "the reply says the old text": Case([person("Which pier?"), reply(OLD_PIER)], only(OLD_PIER, 2)),
    "the reply says the old text in other words": Case([person("Which pier?"), reply("At pier 4")], only("Pier 4 has the ferry", 2, restates=...)),
    "the reply replaces it by the old text": Case([person("Which pier?"), reply(OLD_PIER)], instead(OLD_PIER, 2)),
    "a person says the old text is true after all": Case([person("It is 4 after all"), reply("Fine")], only(OLD_PIER, 1), OLD_PIER, (NEW_PIER,), "m1"),
    "a person says so and the model names the item": Case([person("It is 4 after all"), reply("Fine")], only("Pier 4 has the ferry", 1, restates=...), "Pier 4 has the ferry", (OLD_PIER, NEW_PIER), "m1"),
    "a person corrects only how it is written": Case([person("PIER 9"), reply("Fine")], instead(NEW_PIER.upper(), 1), NEW_PIER.upper(), message="m1"),
    "the reply writes it in another way": Case([person("Which pier?"), reply(NEW_PIER.upper())], instead(NEW_PIER.upper(), 2)),
    "a person wrote it in another way before": Case([person("PIER 9", at=-5), reply("Fine")], instead(NEW_PIER.upper(), 1)),
    "a person only repeats it in capitals": Case([person("PIER 9"), reply("Fine")], only(NEW_PIER.upper(), 1), message="m1"),
    "a person says so and the model replaces the item": Case([person("It is 4 after all"), reply("Fine")], instead(OLD_PIER, 1), OLD_PIER, (NEW_PIER,), "m1"),
    "a person denies the old text": Case([person("Not 4"), reply("Fine")], lambda _item: {"newFacts": []}),
    "a person said the old text before the correction": Case([person("It is 4", at=-5), reply("Fine")], only(OLD_PIER, 1)),
    "a person repeats what it says": Case([person("Yes, 9"), reply("Fine")], only(NEW_PIER, 1), message="m1"),
    "a person repeats it in other words": Case([person("Yes, 9"), reply("Fine")], only("Pier 9 has the ferry", 1, repeats=...), message="m1"),
    "the reply repeats what it says": Case([person("Which pier?"), reply(NEW_PIER)], only(NEW_PIER, 2)),
    "the reply repeats it in other words": Case([person("Which pier?"), reply("At pier 9")], only("Pier 9 has the ferry", 2, repeats=...)),
    "an earlier word repeats what it says": Case([person("Pier 9", at=-5), reply("Fine")], only(NEW_PIER, 1)),
    "a person says the old text and the model calls it a repeat": Case([person("It is 4 after all"), reply("Fine")], only(OLD_PIER, 1, repeats=...), OLD_PIER, (NEW_PIER,), "m1"),
    "the reply says the old text and the model calls it a repeat": Case([person("Which pier?"), reply(OLD_PIER)], only(OLD_PIER, 2, repeats=...)),
    "a person says it anew with a note on the error": Case([person("No, 12"), reply("Fine")], only(THIRD_PIER, 1, restates=..., sourceError="It was never 9"), THIRD_PIER, (OLD_PIER, NEW_PIER), "m1"),
    "what it says now covers a shorter text": Case([person("A ferry leaves there"), reply("Fine")], only("A ferry leaves there", 1, restates=..., covered=True)),
    "what it says now covers the old text": Case([person("It is 4"), reply("Fine")], only(OLD_PIER, 1, covered=True)),
    "a person wants it forgotten": Case([person("Forget that"), reply("Fine")], without(1, why="taken_back"), None, deleted=NOW + timedelta(minutes=5)),
    "a person takes it back and the model does not say why": Case([person("Not true"), reply("Fine")], without(1), None, deleted=NOW + timedelta(minutes=5)),
    "a person says it is over": Case([person("The ferry has stopped"), reply("Fine")], without(1, why="over"), None),
    "a person wanted it forgotten before the correction": Case([person("Forget that", at=-5), reply("Fine")], without(1, why="taken_back")),
    "the reply wants it forgotten": Case([person("Hm"), reply("That is wrong")], without(2, why="taken_back")),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES.values(), ids=CASES)
async def test_a_corrected_item_and_one_conversation(memory, case):
    item_id = await corrected(memory)
    [before] = await memory.items()
    thread = await memory.talk(case.messages, lambda shown: case.answer(pier(shown)), **case.more)
    items, row = await memory.items(), await memory.row()
    assert row.deleted_said_at == case.deleted and (row.deleted_at is None) is (case.deleted is None)
    if case.says is None:
        assert items == []
        return
    [item] = items
    assert (item["id"], item["content"], tuple(old["text"] for old in item["earlier"])) == (item_id, case.says, case.before)
    assert item["byHand"] is True, "what a page typed stays marked, whoever changes or repeats it"
    assert "sourceError" not in item
    if case.message is None:
        assert item == before
        return
    at = minute(5)
    assert item["origin"] == {"kind": "person", "at": at, "by": {"id": "bob", "name": "bob@example.com"}, "thread": thread, "message": case.message}
    assert item["heldSince"] == at
    if case.says.upper() != NEW_PIER.upper():
        last = item["earlier"][-1]
        assert last["text"] == NEW_PIER and last["origin"]["kind"] == "hand" and last["changed"]["message"] == "m1"


@pytest.mark.asyncio
async def test_what_a_tool_corrected_is_held_like_what_the_page_did(memory):
    item_id = await memory.add(OLD_PIER, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    await memory.write(memory_items.change_item, item_id, content=NEW_PIER, origin=Origin(REPLY, NOW.isoformat(), message="r0"))
    before = await memory.items()
    for case in ("what a person said before the correction is learned later", "only the reply says another text", "the reply says the old text", "the reply wants it forgotten"):
        await memory.talk(CASES[case].messages, lambda shown, case=case: CASES[case].answer(pier(shown)))
        assert await memory.items() == before
    await memory.talk(CASES["a person corrects it"].messages, lambda shown: CASES["a person corrects it"].answer(pier(shown)))
    [item] = await memory.items()
    assert (item["id"], item["content"], [old["text"] for old in item["earlier"]]) == (item_id, THIRD_PIER, [OLD_PIER, NEW_PIER])


# --- one correction --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_correction_keeps_the_item_and_begins_its_age_anew(memory):
    item_id = await memory.add(OLD_PIER, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True, more={"sourceError": "Read from a poster", "expected_valid_days": 3, "lastConfirmedAt": "2026-01-02T00:00:00Z"})
    async with memory.pottery.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).values(review_at=LONG_BEFORE, made_at=LONG_BEFORE))
    [before] = await memory.items()
    answer = instead(NEW_PIER, 2, category="place", confidence=0.95, expected_valid_days=40, sourceError="  The poster was old ")
    await memory.talk([person("Which pier?"), reply(NEW_PIER)], lambda shown: answer(shown.facts[OLD_PIER]))
    [item] = await memory.items()
    assert (item["id"], item["content"], item["category"], item["confidence"]) == (item_id, NEW_PIER, "place", 0.95)
    # From a reply: another one may correct it again.
    assert item["origin"]["kind"] == "reply" and "heldSince" not in item and item["earlier"][0]["text"] == OLD_PIER
    assert item["title"] != before["title"] and item["createdAt"] > before["createdAt"] and "lastConfirmedAt" not in item
    # A run is given such a note as something to avoid, and this one can hold the old text.
    assert "sourceError" not in item and item["expected_valid_days"] == 40
    async with memory.pottery.sf() as session:
        assert (await session.scalar(select(MemoryItemRow.review_at))) is None


@pytest.mark.asyncio
async def test_a_refused_correction_stores_its_text_nowhere_and_a_twin_takes_what_is_corrected(memory):
    await corrected(memory)
    free = await memory.add("The kiosk sells ice", Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    twin = await memory.add("The kiosk sells tea", Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)

    def answer(shown):
        numbers = {text.removeprefix("[MANUAL] "): number for text, number in shown.facts.items()}
        return {
            "newFacts": [new(THIRD_PIER, 2), new("The kiosk sells tea", 2)],
            "factsToRemove": [{"id": numbers[NEW_PIER], **REMOVAL, "replacementFactIndex": 0}, {"id": numbers["The kiosk sells ice"], **REMOVAL, "replacementFactIndex": 1}],
        }

    await memory.talk([person("What is there?"), reply("Pier 12, and tea")], answer)
    items = {item["id"]: item for item in await memory.items()}
    assert free not in items and sorted(item["content"] for item in items.values()) == ["The ferry leaves from pier 9", "The kiosk sells tea"]
    assert [old["text"] for old in items[twin]["earlier"]] == ["The kiosk sells ice"]


@pytest.mark.asyncio
async def test_what_a_person_corrected_to_the_text_of_a_replys_item_is_held_there(memory):
    twin = await memory.add(NEW_PIER, Origin(REPLY, LONG_BEFORE.isoformat(), message="r0"), learned=True)
    await memory.add(OLD_PIER, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    await memory.talk([person("It is 9"), reply("Fine")], lambda shown: instead(NEW_PIER, 1)(shown.facts[OLD_PIER]))
    before = await memory.items()
    assert [(item["id"], item["content"], item["heldSince"], [old["text"] for old in item["earlier"]]) for item in before] == [(twin, NEW_PIER, minute(5), [OLD_PIER])]
    for text in (OLD_PIER, THIRD_PIER):
        await memory.talk([person("Which pier?", at=1), reply(text)], lambda shown, text=text: instead(text, 2)(shown.facts[NEW_PIER]))
        assert await memory.items() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("number,says", [(1, SCALES.upper()), (2, SCALES)], ids=["a person", "a reply"])
async def test_only_a_person_changes_how_a_free_item_is_written(memory, number, says):
    await memory.add(SCALES, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    await memory.talk([person("Loud, please"), reply(SCALES.upper())], lambda shown: instead(SCALES.upper(), number)(shown.facts[SCALES]))
    assert [item["content"] for item in await memory.items()] == [says]


@pytest.mark.asyncio
async def test_two_items_that_one_text_replaces_become_one(memory):
    first = await memory.add(OLD_PIER, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    await memory.add("Pier 4 is the ferry's", Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    gone = lambda shown: [{"id": number, **REMOVAL, "replacementFactIndex": 0} for number in shown.facts.values()]  # noqa: E731
    await memory.talk([person("It is 9 now"), reply("Fine")], lambda shown: {"newFacts": [new(NEW_PIER, 1)], "factsToRemove": gone(shown)})
    [item] = await memory.items()
    assert (item["id"], item["content"], len(item["earlier"]), item["origin"]["message"]) == (first, NEW_PIER, 2, "m1")


@pytest.mark.asyncio
async def test_an_old_text_of_one_item_does_not_come_back_by_correcting_another(memory):
    """Equal texts are found in the whole memory, not only in what the model was shown."""
    await use(memory.pottery, memory.model, max_facts=500)
    await fill(memory.pottery, 300)
    await corrected(memory)
    await memory.pottery.ask("PATCH", "/facts/f7", json={"content": "Shelf 7 is empty"})
    before = {item["id"]: item for item in await memory.items()}

    def answer(shown):
        assert not [text for text in shown.facts if "ferry" in text]
        return {"newFacts": [new(OLD_PIER, 2), new("shelf 7 HOLDS jar 7 ", 2)], "factsToRemove": [{"id": shown.facts["Shelf 21 holds jar 21"], **REMOVAL, "replacementFactIndex": 0}]}

    await memory.talk([person("Where is jar 21, on shelf 21?"), reply("Something else")], answer)
    assert {item["id"]: item for item in await memory.items()} == before


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [only(OLD_PIER, 2), only("Pier 4 has the ferry", 2, restates=...), instead(OLD_PIER, 2)], ids=["again", "in other words", "instead"])
async def test_what_a_reply_corrected_another_reply_does_not_change_back(memory, answer):
    """Nobody holds this item, but its old text still needs a person."""
    item_id = await memory.add(OLD_PIER, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    await memory.talk([person("Which pier?"), reply(NEW_PIER)], lambda shown: instead(NEW_PIER, 2)(shown.facts[OLD_PIER]))
    before = await memory.items()
    await memory.talk([person("Which pier?", at=6), reply(OLD_PIER)], lambda shown: answer(shown.facts[NEW_PIER]))
    assert await memory.items() == before and (before[0]["id"], before[0]["content"]) == (item_id, NEW_PIER)


@pytest.mark.asyncio
async def test_an_old_text_leads_to_its_own_item_whatever_item_the_model_names(memory):
    item_id, other = await corrected(memory), await memory.add(SCALES, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    await memory.talk([person("It is 4 after all"), reply("Fine")], lambda shown: only(OLD_PIER, 1, restates=...)(shown.facts[SCALES]))
    assert {item["id"]: item["content"] for item in await memory.items()} == {item_id: OLD_PIER, other: SCALES}


@pytest.mark.asyncio
@pytest.mark.parametrize("number,covered,left", [(1, False, 1), (1, True, 2), (2, False, 2)], ids=["a person", "covered", "a reply"])
async def test_an_item_that_is_to_say_again_what_another_one_says_goes_into_that_one(memory, number, covered, left):
    item_id, twin = await corrected(memory), await memory.add("Pier 4 has the ferry", Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    await memory.talk([person("It is 4 after all"), reply("Fine")], lambda shown: only("Pier 4 has the ferry", number, restates=..., covered=covered)(pier(shown)))
    items = {item["id"]: item for item in await memory.items()}
    assert len(items) == left and items[twin]["content"] == "Pier 4 has the ferry"
    if left == 1:
        assert [old["text"] for old in items[twin]["earlier"]] == [OLD_PIER, NEW_PIER] and items[twin]["heldSince"] == minute(5)
    else:
        assert items[item_id]["content"] == NEW_PIER


@pytest.mark.asyncio
@pytest.mark.parametrize("number,left", [(1, 1), (2, 2)], ids=["a person", "a reply"])
async def test_an_item_may_be_named_twice_for_the_text_of_another_one(memory, number, left):
    """Both as the one that says it again and as the one it replaces, which is the same."""
    await corrected(memory)
    await memory.add("Pier 4 has the ferry", Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    await memory.talk([person("It is 4 after all"), reply("Fine")], lambda shown: instead("Pier 4 has the ferry", number, restates=pier(shown))(pier(shown)))
    assert len(await memory.items()) == left


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [ValueError("no"), DataError("no", None, Exception()), IntegrityError("no", None, Exception())], ids=["code", "data", "constraint"])
@pytest.mark.parametrize("fails", ["change_item", "add_item", "_held_against", "remove_item", "_store_one"])
async def test_one_entry_that_cannot_be_stored_leaves_the_others(memory, monkeypatch, caplog, fails, error):
    """The answer was paid for, and to refuse it whole would ask for it again."""
    await use(memory.pottery, memory.model, **MERGING)
    for text in (OLD_PIER, "The oven is cold", "The bell is loud", "Shelf one is full", "Shelf two is full", "Shelf three is full"):
        await memory.add(text, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    wanted, real = {"change_item": THIRD_PIER, "add_item": SCALES, "remove_item": "", "_held_against": "The bell is loud", "_store_one": "All full"}[fails], getattr(memory_learned, fails)

    def failing(session, held, *args, **more):
        done = real(session, held, *args, **more)
        if wanted in repr((session, args, more.get("content"))):
            raise error
        return done

    monkeypatch.setattr(memory_learned, fails, failing)

    def answer(shown):
        gone = [{"id": shown.facts[OLD_PIER], **REMOVAL, "replacementFactIndex": 0}, {"id": shown.facts["The bell is loud"], **REMOVAL, "from": [1], "why": "over"}]
        return {**merge("All full", "Shelf one is full", "Shelf two is full", "Shelf three is full")(shown), "newFacts": [new(THIRD_PIER, 1), new(SCALES, 1), new("The lamp is blue", 1)], "factsToRemove": gone}

    await memory.talk([person("All that"), reply("Fine")], answer)
    stored = {item["content"] for item in await memory.items()}
    expected = {THIRD_PIER, SCALES, "The lamp is blue", "The oven is cold", "All full"}
    without_it = {"change_item": {OLD_PIER}, "add_item": set(), "remove_item": {"The bell is loud"}, "_held_against": {"The bell is loud"}, "_store_one": {"Shelf one is full", "Shelf two is full", "Shelf three is full"}}[fails]
    assert stored == (expected - {wanted}) | without_it
    [line] = [record.getMessage() for record in caplog.records if "could not be stored" in record.getMessage()]
    assert type(error).__name__ in line and "pier 12" not in caplog.text and "The bell" not in caplog.text


@pytest.mark.asyncio
async def test_an_entry_that_fails_half_way_is_not_counted(memory, monkeypatch):
    texts = ("Shelf one is full", "Shelf two is full")
    ids = [await memory.add(text, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True) for text in texts]
    change, store, counts = memory_learned.change_item, memory_learned.store_lesson, []

    def failing(session, held, item_id, **more):
        if item_id == ids[1]:
            raise ValueError("no")
        return change(session, held, item_id, **more)

    monkeypatch.setattr(memory_learned, "change_item", failing)
    monkeypatch.setattr(memory_learned, "store_lesson", lambda *args, **more: counts.append(store(*args, **more)) or counts[-1])
    gone = lambda shown: [{"id": shown.facts[text], **REMOVAL, "replacementFactIndex": 0} for text in texts]  # noqa: E731
    await memory.talk([person("Both"), reply("Fine")], lambda shown: {"newFacts": [new("Both are full", 1), new(SCALES, 1)], "factsToRemove": gone(shown)})
    assert [item["content"] for item in await memory.items()] == [*texts, SCALES]
    assert counts == [{"stored": 1}]


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [OperationalError("locked", None, Exception()), ConnectionResetError()], ids=["locked", "gone"])
async def test_a_database_that_fails_leaves_nothing_of_the_answer(memory, monkeypatch, error):
    """So that the same step can come again."""
    await corrected(memory)
    before, real = await memory.items(), memory_learned.add_item

    def failing(session, held, content, **more):
        done = real(session, held, content, **more)
        if content == SCALES:
            raise error
        return done

    monkeypatch.setattr(memory_learned, "add_item", failing)
    await memory.talk([person("All that"), reply("Fine")], lambda _shown: {"newFacts": [new("The lamp is blue", 1), new(SCALES, 1)]})
    assert await memory.items() == before


@pytest.mark.asyncio
async def test_a_text_that_this_save_has_just_corrected_can_be_said_again_by_a_later_message(memory):
    item_id = await memory.add(SCALES, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    answer = lambda shown: {**instead("The scales are old", 1)(shown.facts[SCALES]), "newFacts": [new("The scales are old", 1), new(SCALES, 3)]}  # noqa: E731
    await memory.talk([person("They are old"), reply("Fine"), said("No, new", at=6, id="m2")], answer)
    [item] = await memory.items()
    assert (item["id"], item["content"], [old["text"] for old in item["earlier"]]) == (item_id, SCALES, ["The scales are old"])


async def words_beside(memory):
    async with memory.pottery.sf() as session:
        return {row.text: (row.words, row.cutter) for row in (await session.scalars(select(MemoryItemRow))).all()}


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [False, True])
async def test_the_words_of_each_text_stand_beside_it_however_it_was_learned(memory, monkeypatch, fails):
    await use(memory.pottery, memory.model, **MERGING)
    for text in ("Pier 7 is wet", "Pier 8 is wet", "Pots are blue", "The LAMP is new", "Shelf one is full", "Shelf two is full"):
        await memory.add(text, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    change = memory_learned.change_item

    def failing(session, held, item_id, **more):
        done = change(session, held, item_id, **more)
        if fails and more.get("content") == "Pots are red":
            raise ValueError("no")
        return done

    monkeypatch.setattr(memory_learned, "change_item", failing)

    def answer(shown):
        by = {"Pier 7 is wet": 0, "Pier 8 is wet": 0, "Pots are blue": 1, "The LAMP is new": 2}
        gone = [{"id": shown.facts[text], **REMOVAL, "replacementFactIndex": place} for text, place in by.items()]
        facts = [new("Both piers are dry", 1), new("Pots are red", 1), new("The lamp is new", 1), new(SCALES, 1)]
        return {**merge("Both shelves are full", "Shelf one is full", "Shelf two is full")(shown), "newFacts": facts, "factsToRemove": gone}

    await memory.talk([person("All that"), reply("Fine")], answer)
    texts = {"Both piers are dry", "Pots are blue" if fails else "Pots are red", "The lamp is new", SCALES, "Both shelves are full"}
    assert await words_beside(memory) == {text: (stored_words(text), cutter()) for text in texts}


@pytest.mark.asyncio
async def test_a_whole_save_cuts_no_more_than_any_other_change(memory, monkeypatch):
    """It runs on the host's loop. Whoever reads the memory next has the rest made."""
    facts = [f"Shelf {number} is full" for number in range(8)]
    monkeypatch.setattr(memory_items, "CUT_AT_ONCE", 3 * len(facts[0]))
    for _ in range(2):
        await memory.talk([person("All full"), reply("Fine")], lambda _shown: {"newFacts": [new(text, 1) for text in facts]})
        stored = await words_beside(memory)
        assert [text for text in facts if stored[text][1]] == facts[:3]
        assert all(stored[text] == ((stored_words(text), cutter()) if text in facts[:3] else ("", "")) for text in facts)


@pytest.mark.asyncio
async def test_what_a_model_is_shown_is_chosen_by_the_stored_words(memory, monkeypatch):
    texts = ("The bell is loud", "The lamp is blue", SCALES, "The oven is cold")
    for text in texts:
        await memory.add(text, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    seen, cut, shown_to = [], relevance._cut_folded, []
    monkeypatch.setattr(learn, "SHOWN_AT_MOST", 2)
    monkeypatch.setattr(relevance, "_cut_folded", lambda text: seen.append(text) or cut(text))
    await memory.talk([person("Clean the scales and the oven"), reply("Fine")], lambda shown: shown_to.append(set(shown.facts)) or {})
    assert shown_to == [{SCALES, "The oven is cold"}]
    assert seen and not {text.casefold() for text in texts} & {text.casefold() for text in seen}


def texts_of(items):
    return {item["content"]: [old["text"] for old in item.get("earlier", ())] for item in items}


@pytest.mark.asyncio
async def test_replies_do_not_push_out_what_a_person_corrected(memory):
    """Else the oldest of the five old texts could be learned as something new."""
    await corrected(memory)
    signs = [f"Sign {number} points to the ferry" for number in range(6)]
    for sign in signs:
        await memory.add(sign, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)

    def answer(shown):
        return {"newFacts": [new(NEW_PIER, 2)], "factsToRemove": [{"id": shown.facts[sign], **REMOVAL, "from": [2], "replacementFactIndex": 0} for sign in signs]}

    await memory.talk([person("Which pier?"), reply(NEW_PIER)], answer)
    assert texts_of(await memory.items()) == {NEW_PIER: [OLD_PIER, *signs[:4]]}
    # Nor when a person's own correction needs a place.
    await memory.talk([person("No, 12", at=6), reply("Fine")], lambda shown: instead(THIRD_PIER, 1)(pier(shown)))
    assert texts_of(await memory.items()) == {THIRD_PIER: [OLD_PIER, *signs[1:4], NEW_PIER]}
    before = await memory.items()
    await memory.talk([person("Which pier?", at=7), reply(OLD_PIER)], lambda _shown: {"newFacts": [new(OLD_PIER, 2)]})
    assert await memory.items() == before


def old_text(text, at, **more):
    return {"text": text, "same": memory_items.same_text(text), "origin": {"kind": "person", "at": minute(-9)}, "changed": {"kind": "hand", "at": minute(at)}, **more}


@pytest.mark.asyncio
async def test_an_old_text_that_both_items_have_takes_no_place_from_another(memory):
    """A reply makes one item of two, and the one that stays has one free place."""
    stay, go = [await memory.add(text, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True) for text in (NEW_PIER, "The ferry is at 9")]
    shared = [old_text(OLD_PIER, -8), *(old_text(f"Sign {number}", -7) for number in range(3))]
    async with memory.pottery.sf() as session, session.begin():
        for item_id, earlier in ((stay, shared), (go, [old_text(OLD_PIER, -6), old_text("Sign 9", -5)])):
            await session.execute(update(MemoryItemRow).where(MemoryItemRow.id == item_id).values(earlier=earlier))
    await memory.talk([person("Which pier?"), reply(NEW_PIER)], lambda shown: instead(NEW_PIER, 2)(shown.facts["The ferry is at 9"]))
    [item] = await memory.items()
    assert item["id"] == stay and texts_of([item]) == {NEW_PIER: [OLD_PIER, "Sign 0", "Sign 1", "Sign 2", "Sign 9"]}


def test_a_text_that_a_person_corrected_stays_a_persons_when_a_reply_corrected_it_too():
    others = [old_text(f"Sign {number}", number, free=True) for number in range(5)]
    for twice in ([old_text(OLD_PIER, -8), old_text(OLD_PIER, -7, free=True)], [old_text(OLD_PIER, -8, free=True), old_text(OLD_PIER, -7)]):
        kept = memory_items._old_texts(*twice, *others, without="")
        assert [old["text"] for old in kept] == [OLD_PIER, "Sign 1", "Sign 2", "Sign 3", "Sign 4"]


@pytest.mark.asyncio
async def test_a_reply_pushes_out_only_what_replies_corrected(memory):
    """An item that nobody holds: its first old text is a person's, so it stays."""
    item_id = await memory.add("Sign 0", Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    async with memory.pottery.sf() as session, session.begin():
        old = {"text": OLD_PIER, "same": memory_items.same_text(OLD_PIER), "origin": {"kind": "person", "at": minute(-9)}, "changed": {"kind": "hand", "at": minute(-8)}}
        await session.execute(update(MemoryItemRow).values(earlier=[old]))
    for number in range(1, 8):
        await memory.talk([person("Which?", at=number), reply(f"Sign {number}")], lambda shown, number=number: instead(f"Sign {number}", 2)(shown.facts[f"Sign {number - 1}"]))
    [item] = await memory.items()
    assert item["id"] == item_id and texts_of([item]) == {"Sign 7": [OLD_PIER, "Sign 3", "Sign 4", "Sign 5", "Sign 6"]}


@pytest.mark.asyncio
async def test_a_reply_does_not_lead_a_free_item_back_into_another_one(memory):
    item_id = await memory.add(OLD_PIER, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    await memory.write(memory_items.change_item, item_id, content=NEW_PIER, origin=Origin(REPLY, minute(1)), learned=True)
    twin = await memory.add("Pier 4 has the ferry", Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    await memory.talk([person("Which pier?"), reply("Pier 4")], lambda shown: only("Pier 4 has the ferry", 2, restates=...)(pier(shown)))
    assert [item["id"] for item in await memory.items()] == [item_id, twin]


@pytest.mark.asyncio
async def test_what_is_to_be_forgotten_goes_also_if_the_answer_says_it_anew(memory):
    """Whether it may go rests on how it was held before the save, which this message would hold anew."""
    await memory.add(SCALES, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    await memory.talk([person("Forget that the scales are new"), reply("Fine")], lambda shown: {"newFacts": [new(SCALES, 1)], **{"factsToRemove": without(1, why="taken_back")(shown.facts[SCALES])["factsToRemove"]}})
    assert await memory.items() == [] and (await memory.row()).deleted_said_at == NOW + timedelta(minutes=5)


#: What an answer to pier 4 makes of it, by the number of the message that says so: as the model was
#: shown the item, and if its text became another one meanwhile.
IN_OTHER_WORDS = "Pier 4 has the ferry"
MEANWHILE = {
    "over": (lambda *said: without(*said, why="over"), None, None),
    "taken back": (lambda *said: without(*said, why="taken_back"), None, None),
    "replaced": (lambda *said: instead(THIRD_PIER, *said), THIRD_PIER, THIRD_PIER),
    "restated": (lambda *said: only(THIRD_PIER, *said, restates=...), THIRD_PIER, THIRD_PIER),
    "covered": (lambda *said: only(IN_OTHER_WORDS, *said, restates=..., covered=True), OLD_PIER, IN_OTHER_WORDS),
    "repeated": (lambda *said: only(IN_OTHER_WORDS, *said, repeats=...), OLD_PIER, IN_OTHER_WORDS),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["on the page", "by the tool", "by a reply", None], ids=str)
@pytest.mark.parametrize("answer,then,then_too", MEANWHILE.values(), ids=MEANWHILE)
async def test_only_a_persons_later_words_count_for_a_text_that_changed_meanwhile(memory, answer, then, then_too, changed):
    """The first two answers were to another text. The message of the last one is later than any change here."""
    item_id = await memory.add(OLD_PIER, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    runtime, held = in_a_reply(await memory.pottery.run(BOB)), []

    async def change():
        if changed == "on the page":
            assert (await memory.pottery.ask("PATCH", f"/facts/{item_id}", json={"content": NEW_PIER})).status_code == 200
        elif changed == "by the tool":
            assert "error" not in await memory.pottery.tool(runtime, tools.memory_update_tool, item_id, NEW_PIER)
        elif changed:
            await memory.write(memory_items.change_item, item_id, content=NEW_PIER, origin=Origin(REPLY, minute(1)), learned=True)
        held[:] = await memory.items()

    messages = [person("It is 12", at=LATER_THAN_ANY), reply("Fine")]
    if changed:
        for numbers in ([2], []):
            during(memory, change)
            await memory.talk(messages, lambda shown, numbers=numbers: answer(*numbers)(next(iter(shown.facts.values()))))
            assert await memory.items() == held and held[0]["content"] == NEW_PIER
            async with memory.pottery.sf() as session, session.begin():
                await session.execute(update(MemoryItemRow).values(text=OLD_PIER, same=memory_items.same_text(OLD_PIER), earlier=None))
    during(memory, change)
    await memory.talk(messages, lambda shown: answer(1)(next(iter(shown.facts.values()))))
    items, says = await memory.items(), then_too if changed else then
    assert [item["content"] for item in items] == ([says] if says else [])
    if says and changed:
        assert items[0]["id"] == item_id and items[0]["earlier"][-1]["text"] == NEW_PIER


@pytest.mark.asyncio
async def test_what_somebody_said_between_two_words_of_a_person_does_not_hide_the_later_one(memory):
    """Two conversations are learned from at once, and the earlier word is stored first."""
    item_id = await memory.add(OLD_PIER, Origin(PERSON, LONG_BEFORE.isoformat(), by_id="alice"), learned=True)
    during(memory, lambda: memory.write(memory_items.change_item, item_id, content=NEW_PIER, origin=Origin(PERSON, minute(6), by_id="alice"), learned=True))
    # Said before that: it stays.
    await memory.talk([person("No, 12"), reply("Fine")], lambda shown: instead(THIRD_PIER, 1)(shown.facts[OLD_PIER]))
    assert [item["content"] for item in await memory.items()] == [NEW_PIER]
    during(memory, lambda: memory.write(memory_items.change_item, item_id, content=SCALES, origin=Origin(PERSON, minute(7), by_id="alice"), learned=True))
    await memory.talk([person("No, 12", at=8), reply("Fine")], lambda shown: instead(THIRD_PIER, 1)(shown.facts[NEW_PIER]))
    [item] = await memory.items()
    assert (item["id"], item["content"], [old["text"] for old in item["earlier"]]) == (item_id, THIRD_PIER, [OLD_PIER, NEW_PIER, SCALES])


@pytest.mark.asyncio
@pytest.mark.parametrize("number", [1, 2, None], ids=["a person", "a reply", "no message"])
@pytest.mark.parametrize("act", ["replaced", "restated", "repeated", "taken back", "over"])
async def test_a_persons_words_about_an_item_that_went_meanwhile_are_kept(memory, act, number):
    """It was over, so nobody asked to forget it."""
    item_id = await memory.add(OLD_PIER, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    during(memory, lambda: memory.write(memory_items.remove_item, item_id, origin=Origin(REPLY, minute(1)), learned=True, over=True))
    answer, _then, says = MEANWHILE[act]

    def with_a_note(shown):
        found = answer(*([number] if number else []))(shown.facts[OLD_PIER])
        for entry in found["newFacts"]:
            entry["sourceError"] = "It was never 4"
        return found

    await memory.talk([person("It is 12"), reply("Fine")], with_a_note)
    items = await memory.items()
    assert [item["content"] for item in items] == ([says] if says and number == 1 else [])
    assert (await memory.row()).deleted_said_at == (NOW + timedelta(minutes=5) if act == "taken back" and number == 1 else None)
    if items:
        assert items[0]["heldSince"] == minute(5) and ("sourceError" in items[0]) is (act == "repeated")


@pytest.mark.asyncio
async def test_a_deletion_meanwhile_holds_for_what_a_person_said_before_it(memory):
    item_id = await memory.add(OLD_PIER, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    during(memory, lambda: memory.write(memory_items.remove_item, item_id, origin=Origin(PERSON, minute(6), by_id="alice"), learned=True))
    await memory.talk([person("It is 12"), reply("Fine")], lambda shown: instead(THIRD_PIER, 1)(shown.facts[OLD_PIER]))
    assert await memory.items() == []


@pytest.mark.asyncio
async def test_what_a_person_said_at_an_unknown_time_only_a_later_person_changes(memory):
    """However it became theirs: as a new item, as a correction, by repeating it, by merging."""
    unknown = lambda text: [HumanMessage(content=text, id="m0"), reply("Fine")]  # noqa: E731
    await use(memory.pottery, memory.model, **MERGING)
    for text in ("The oven is cold", "The lamp is blue", "Shelf one is full", "Shelf two is full", "Shelf three is full"):
        await memory.add(text, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    await memory.talk(unknown(SCALES), lambda _shown: {"newFacts": [new(SCALES, 1), new("The lamp is blue", 1)]})
    await memory.talk(unknown("The oven is hot"), lambda shown: instead("The oven is hot", 1)(shown.facts["The oven is cold"]))
    await memory.talk(unknown("All full"), merge("All shelves are full", "Shelf one is full", "Shelf two is full", "Shelf three is full", **{"from": [1]}))
    before = await memory.items()
    assert {item["content"] for item in before} == {SCALES, "The lamp is blue", "The oven is hot", "All shelves are full"}
    assert all("heldSince" in item and "by" not in item["origin"] for item in before), "nor is it known who said it"
    for item in before:
        for messages in ([person("Hm?"), reply("It is not so")], [HumanMessage(content="Hm?", id="m1")] * 2):
            for answer in (instead("Not so", 2), without(2, why="taken_back")):
                await memory.talk(messages, lambda shown, answer=answer, text=item["content"]: answer(shown.facts[text]))
                assert await memory.items() == before
    await memory.talk([person("They are old"), reply("Fine")], lambda shown: instead("The scales are old", 1)(shown.facts[SCALES]))
    assert "The scales are old" in {item["content"] for item in await memory.items()}


@pytest.mark.asyncio
async def test_what_is_typed_while_the_model_reads_is_neither_reviewed_away_nor_merged(memory):
    """The text stays the same, so only that somebody typed it since says so."""
    settings = {"staleness_review_enabled": True, "staleness_min_candidates": 1, "staleness_age_days": 30, "consolidation_enabled": True, "consolidation_min_facts": 3}
    await use(memory.pottery, memory.model, **settings)
    texts = [f"Shelf {number} is blue" for number in range(4)]
    ids = [await memory.add(text, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True, more={"createdAt": LONG_BEFORE.isoformat()}) for text in texts]
    loop = asyncio.get_running_loop()

    async def typed():
        for item_id in ids[:3]:
            await add(memory.pottery, texts[ids.index(item_id)])

    def answer(shown):
        listed = {text.removeprefix("[MANUAL] "): number for text, number in shown.facts.items()}
        numbers = [listed[text] for text in texts]
        assert sorted(shown.review) == sorted(numbers)
        return {
            "newFacts": [],
            "staleFactsToRemove": [{"id": numbers[0], "reason": "old"}],
            "staleFactsToExtend": [{"id": numbers[1], "extend_by_days": 5, "reason": "holds"}],
            "factsToConsolidate": [{"sourceIds": numbers[2:], "consolidated": {**FORM, "content": "Two shelves are blue"}}],
        }

    memory.model.during = lambda: asyncio.run_coroutine_threadsafe(typed(), loop).result(30)
    await memory.talk([person("Hello"), reply("Hello")], answer)
    items = await memory.items()
    assert [item["id"] for item in items] == ids and all("expected_valid_days" not in item for item in items)
    async with memory.pottery.sf() as session:
        # Only the last one is as it was reviewed.
        assert [at is None for at in await session.scalars(select(MemoryItemRow.review_at).order_by(MemoryItemRow.n))] == [True, True, True, False]
    # Without that, all three happen.
    async with memory.pottery.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).values(by_hand=False, review_at=None))
    await memory.talk([person("Hello again", at=6), reply("Hello")], answer)
    items = await memory.items()
    assert [item["content"] for item in items] == [texts[1], "Two shelves are blue"] and items[0]["expected_valid_days"] > 5


@pytest.mark.asyncio
async def test_two_equal_new_texts_are_one_item_of_the_last_person_who_said_it(memory):
    messages = [person("The scales are new", at=1), reply("Yes"), said("Yes, new", "alice", at=3, id="m3")]
    await memory.talk(messages, lambda _shown: {"newFacts": [new(SCALES, 1), new(SCALES.upper(), 3), new(SCALES, 2), new("The lamp is blue")]})
    item, unknown = await memory.items()
    assert (item["content"], item["origin"]["message"], item["heldSince"]) == (SCALES, "m3", minute(3))
    # What no message states is from when it was stored.
    assert unknown["origin"]["kind"] == "unknown" and datetime.fromisoformat(unknown["origin"]["at"]) > NOW and "heldSince" not in unknown


@pytest.mark.asyncio
async def test_the_step_is_told_who_speaks_what_was_typed_and_what_to_look_at_twice(memory):
    told = []
    memory.pottery.backend()._config.extraction_callback = told.append
    await memory.add(OLD_PIER, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    await memory.talk([person("Hello", name="Robert"), reply("Hello")], lambda _shown: {"newFacts": [new(SCALES, 9), new(THIRD_PIER, 1, repeats=8), "x"]})
    plain = memory.model.shown[-1].human
    assert '"Robert"' in plain and "[MANUAL] are high-trust" not in plain and "lexical patterns" not in plain
    assert told[-1]["answer_left_out"] == {"not_shown": 2, "malformed": 1} and told[-1]["mutations_accepted"] == 1
    await add(memory.pottery, NEW_PIER)
    await memory.talk([person("No, that's wrong. Always write it in full.", at=6), reply("Fine")], lambda _shown: {"newFacts": []})
    hinted = memory.model.shown[-1].human
    data = json.loads(hinted.split("</durable_context_data>", 1)[0].removeprefix("<durable_context_data>"))
    assert any(item["manual"] and item["content"] == NEW_PIER for item in data["facts"])
    assert "correction" in data["signals"] and "answer_left_out" not in told[-1]


# --- what was deleted, in conversations from before -----------------------------------------------

DELETED = NOW + timedelta(minutes=10)
EARLIER, LATER = DELETED - timedelta(minutes=1), DELETED + timedelta(minutes=1)
OLD_CONVERSATIONS = {
    "only the reply says it": (EARLIER, None, reply(SCALES), 2, False),
    "no message says it": (EARLIER, None, reply(SCALES), None, False),
    "a person said it before the deletion was asked for": (EARLIER, None, person(SCALES, at=8), 1, False),
    "a person said it in that moment": (EARLIER, None, person(SCALES, at=9), 1, False),
    "a person said it at an unknown time": (EARLIER, None, HumanMessage(content=SCALES, id="m1"), 1, False),
    "it is said between the request to delete and the deletion": (EARLIER, None, person(SCALES, at=9.5), 1, True),
    "a person says it since": (EARLIER, None, person(SCALES, at=11), 1, True),
    "a branch of one from before": (EARLIER, "branch", reply(SCALES), 2, False),
    "a side chat of one from before": (EARLIER, "side_chat", reply(SCALES), 2, False),
    "a new conversation in which one from before was read": (EARLIER, None, reply(SCALES), 2, False),
    "a launch with a text from before": (EARLIER, "launch", person(SCALES, at=11, kind=SENDER_KIND_HOST), 1, False),
    "a new conversation": (LATER, None, reply(SCALES), 2, True),
    "a new conversation and no message": (LATER, None, reply(SCALES), None, True),
    "a launch with a later text": (LATER, "launch", person(SCALES, at=11, kind=SENDER_KIND_HOST), 1, True),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("began,began_as,message,number,learned", OLD_CONVERSATIONS.values(), ids=OLD_CONVERSATIONS)
async def test_what_was_deleted_is_not_learned_again_from_a_conversation_that_began_before(memory, began, began_as, message, number, learned):
    await memory.set_row(deleted_at=DELETED, deleted_said_at=NOW + timedelta(minutes=9))
    """Reading an earlier conversation moves ``began_at`` back (``test_where_a_conversation_begins.py``)."""
    messages = [message, reply("Fine")] if isinstance(message, HumanMessage) else [person("What is new?", at=11), message]
    await memory.talk(messages, lambda _shown: {"newFacts": [new(SCALES, *([number] if number else []))]}, began=began, began_as=began_as, made=LATER)
    assert [item["content"] for item in await memory.items()] == ([SCALES] if learned else [])


@pytest.mark.asyncio
@pytest.mark.parametrize("reads", [True, False])
async def test_a_new_chat_that_read_an_old_one_does_not_bring_back_what_was_deleted(memory, reads):
    old = await memory.talk([person("The scales?"), reply(SCALES)], lambda _shown: {"newFacts": [new(SCALES, 2)]}, began=EARLIER)
    [item] = await memory.items()
    assert (await memory.pottery.ask("DELETE", f"/facts/{item['id']}")).status_code == 200
    since = {"began": datetime.now(UTC), "read": old if reads else None}
    await memory.talk([person("What did we say?", at=LATER_THAN_ANY), reply(SCALES)], lambda _shown: {"newFacts": [new(SCALES, 2)]}, **since)
    assert [item["content"] for item in await memory.items()] == ([] if reads else [SCALES])
    await memory.talk([person("They are new", at=LATER_THAN_ANY), reply("Fine")], lambda _shown: {"newFacts": [new(SCALES, 1)]}, **since)
    assert [item["content"] for item in await memory.items()] == [SCALES]


@pytest.mark.asyncio
@pytest.mark.parametrize("began,began_as,learned", [(EARLIER, None, False), (EARLIER, "side_chat", False), (EARLIER, "launch", True), (LATER, None, True)])
async def test_after_a_clearing_only_a_launch_goes_on_teaching_without_a_persons_word(memory, began, began_as, learned):
    await memory.set_row(cleared_at=DELETED)
    messages = [person("What is new?", at=11), reply(SCALES), said("The lamp is blue", at=12, id="m2")]
    await memory.talk(messages, lambda _shown: {"newFacts": [new(SCALES, 2), new("The lamp is blue", 3)]}, began=began, began_as=began_as)
    assert {item["content"] for item in await memory.items()} == ({SCALES} if learned else set()) | {"The lamp is blue"}


@pytest.mark.asyncio
async def test_an_old_conversation_neither_corrects_nor_merges_but_repeats_and_removes(memory):
    texts = ("Shelf one is full", "Shelf two is full", "Shelf three is full", "The bell is loud")
    ids = [await memory.add(text, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True) for text in texts]
    await memory.set_row(deleted_at=DELETED, deleted_said_at=DELETED)

    def answer(shown):
        numbers = [shown.facts[text] for text in texts]
        return {
            # The last one would make one item of two.
            "newFacts": [new("Shelf one is empty", 2), new(texts[1], 1), new(texts[2], 2), new(texts[1], 2)],
            "factsToRemove": [{"id": numbers[0], **REMOVAL, "replacementFactIndex": 0}, {"id": numbers[2], **REMOVAL, "from": [2]}, {"id": numbers[3], **REMOVAL, "replacementFactIndex": 3}],
        }

    await memory.talk([person("Shelf two is full"), reply("And one is empty")], answer, began=EARLIER)
    items = {item["id"]: item for item in await memory.items()}
    assert [items[id_]["content"] if id_ in items else None for id_ in ids] == [texts[0], texts[1], None, texts[3]]
    assert items[ids[1]]["origin"]["kind"] == "person" and (await memory.row()).deleted_said_at == DELETED


@pytest.mark.asyncio
async def test_what_one_save_deletes_does_not_hold_up_what_it_stores(memory):
    await corrected(memory)
    removed = without(1, why="taken_back")
    await memory.talk([person("Forget the ferry"), reply(SCALES)], lambda shown: {**removed(next(iter(shown.facts.values()))), "newFacts": [new(SCALES, 2)]}, began=NOW - timedelta(days=3))
    assert [item["content"] for item in await memory.items()] == [SCALES] and (await memory.row()).deleted_at is not None
    # The next one of a conversation from before does not store it anew.
    await memory.talk([person("Which pier?", at=6), reply(NEW_PIER)], lambda _shown: {"newFacts": [new(NEW_PIER, 2)]})
    assert [item["content"] for item in await memory.items()] == [SCALES]


@pytest.mark.asyncio
async def test_a_deletion_while_a_save_waits_counts_for_it(memory):
    item_id = await memory.add(SCALES, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    loop = asyncio.get_running_loop()

    async def on_the_page():
        assert (await memory.pottery.ask("DELETE", f"/facts/{item_id}")).status_code == 200

    memory.model.during = lambda: asyncio.run_coroutine_threadsafe(on_the_page(), loop).result(30)
    await memory.talk([person("What is new?"), reply(SCALES)], lambda _shown: {"newFacts": [new(SCALES, 2)]})
    assert await memory.items() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["on the page", "by the tool", "by somebody in a conversation"])
async def test_what_was_deleted_is_nowhere_and_an_old_conversation_does_not_bring_it_back(memory, where):
    item_id = await corrected(memory)
    if where == "on the page":
        assert (await memory.pottery.ask("DELETE", f"/facts/{item_id}")).status_code == 200
    elif where == "by the tool":
        runtime = in_a_reply(await memory.pottery.run(BOB))
        assert (await memory.pottery.tool(runtime, tools.memory_delete_tool, item_id))["status"] == "deleted"
    else:
        await memory.talk([person("Forget the ferry"), reply("Fine")], lambda shown: without(1, why="taken_back")(pier(shown)))
    async with memory.pottery.sf() as session:
        for table in (MemoryItemRow.__table__, AgentMemoryRow.__table__):
            assert "ferry" not in repr((await session.execute(select(table))).all())
    old = [person("Pier 9, before that 4", at=1), reply("Pier 9, before that 4")]
    await memory.talk(old, lambda _shown: {"newFacts": [new(text, *numbers) for text in (NEW_PIER, OLD_PIER) for numbers in ([1], [2], [])]})
    assert await memory.items() == []
    await memory.talk([person("It is 9", at=LATER_THAN_ANY), reply("Fine")], lambda _shown: {"newFacts": [new(NEW_PIER, 1)]})
    assert [item["content"] for item in await memory.items()] == [NEW_PIER]


@pytest.mark.asyncio
async def test_a_free_item_that_only_a_reply_removes_is_no_deletion(memory):
    for numbers in ([2], []):
        await memory.add(SCALES, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
        await memory.talk([person("Hm"), reply("They are old")], lambda shown, numbers=numbers: without(*numbers)(shown.facts[SCALES]))
        assert await memory.items() == [] and (await memory.row()).deleted_at is None


# --- clocks ---------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_deletion_never_moves_back_and_typing_wins_whatever_the_clocks_say(memory):
    ahead = datetime.now(UTC) + timedelta(days=2)
    await memory.set_row(deleted_at=ahead, deleted_said_at=ahead)
    item_id = await memory.add(SCALES, Origin(HAND, NOW.isoformat(), by_id="alice"))
    await memory.write(memory_items.remove_item, item_id, origin=Origin(HAND, NOW.isoformat(), by_id="alice"))
    row = await memory.row()
    assert row.deleted_at == row.deleted_said_at == ahead
    # Corrected on the page to what another item says, whose origin is later by somebody's clock.
    twin = await memory.add(NEW_PIER, Origin(PERSON, ahead.isoformat(), by_id="bob"), learned=True)
    typed = await memory.add(OLD_PIER, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    assert await memory.write(memory_items.change_item, typed, content=NEW_PIER, origin=Origin(HAND, NOW.isoformat(), by_id="alice")) == twin
    [item] = await memory.items()
    assert item["byHand"] is True and item["origin"]["kind"] == "hand" and [origin["kind"] for origin in item["origins"]] == ["person"]
    assert item["heldSince"] == ahead.isoformat()


# --- merging and review ------------------------------------------------------------------------------

MERGING = {"consolidation_enabled": True, "consolidation_min_facts": 3, "staleness_review_enabled": False}


def merge(text, *texts, **more):
    return lambda shown: {"newFacts": [], "factsToConsolidate": [{"sourceIds": [shown.facts[source] for source in texts], "consolidated": {**FORM, "content": text}, **more}]}


async def three(memory, **settings):
    """Three items of one kind: said by Ana and then corrected by Bob, said by Bob, and by a reply."""
    await use(memory.pottery, memory.model, **{**MERGING, **settings})
    monday = await memory.add("Closed on Mondays", Origin(PERSON, minute(-60), by_id="alice", message="a1"), learned=True, more={"sourceError": "The sign was wrong"})
    await memory.write(memory_items.change_item, monday, content="Closed on Tuesdays", origin=Origin(PERSON, minute(-50), by_id="bob", message="b1"), by="bob", learned=True)
    noon = await memory.add("Open from noon", Origin(PERSON, minute(-40), by_id="bob", message="b2"), learned=True)
    late = await memory.add("Open late in July", Origin(REPLY, minute(-30), message="r1"), learned=True)
    return monday, noon, late


@pytest.mark.asyncio
async def test_a_merged_item_keeps_who_said_its_parts_their_old_texts_and_the_latest_hold(memory):
    ids = await three(memory)
    both = "Closed on Tuesdays, open from noon and late in July"
    await memory.talk([person("Hello"), reply("Hello")], merge(both, "Closed on Tuesdays", "Open from noon", "Open late in July"))
    [item] = await memory.items()
    assert item["content"] == both and item["consolidatedFrom"] == list(ids) and item["source"]["type"] == "consolidation"
    assert item["origin"]["message"] == "b2" and {origin["message"] for origin in item["origins"]} == {"b1", "r1"}
    assert [old["text"] for old in item["earlier"]] == ["Closed on Mondays"] and item["earlier"][0]["origin"]["by"]["id"] == "alice"
    assert item["heldSince"] == minute(-40) and "byHand" not in item
    # So a reply does not bring the old text back, and what somebody said earlier does not change it.
    await memory.talk([person("Closed on Mondays", at=-45), reply("Closed on Mondays")], lambda _shown: {"newFacts": [new("Closed on Mondays", 1, 2)]})
    assert [item["content"] for item in await memory.items()] == [both]


@pytest.mark.asyncio
async def test_a_merge_that_rests_on_a_message_names_it_and_only_joins_what_it_was_shown(memory):
    ids = await three(memory)
    loop = asyncio.get_running_loop()

    async def on_the_page():
        assert (await memory.pottery.ask("PATCH", f"/facts/{ids[1]}", json={"content": "Open from ten"})).status_code == 200

    memory.model.during = lambda: asyncio.run_coroutine_threadsafe(on_the_page(), loop).result(30)
    await memory.talk([person("Hello"), reply("Hello")], merge("All of it", "Closed on Tuesdays", "Open from noon"))
    assert {item["id"] for item in await memory.items()} == set(ids)
    await memory.add("Open from noon on", Origin(REPLY, minute(-20)), learned=True)
    # Nor does it bring an old text back, or say what another item says.
    for text in ("Closed on Mondays", "Open from ten"):
        await memory.talk([person("Hello"), reply("Hello")], merge(text, "Closed on Tuesdays", "Open late in July"))
        assert len(await memory.items()) == 4
    await memory.talk([person("And on Tuesdays the back door is open"), reply("Fine")], merge("Closed on Tuesdays but for the back door, open late in July", "Closed on Tuesdays", "Open late in July", **{"from": [1]}))
    item = next(item for item in await memory.items() if "back door" in item["content"])
    assert item["origin"]["message"] == "m1" and {origin["message"] for origin in item["origins"]} == {"b1", "r1"} and item["heldSince"] == minute(5)


@pytest.mark.asyncio
async def test_what_a_conversation_from_before_a_deletion_adds_to_a_merge_is_not_stored(memory):
    ids = await three(memory)
    await memory.set_row(deleted_at=DELETED, deleted_said_at=DELETED)
    texts = "Closed on Tuesdays", "Open late in July"
    for numbers in ({"from": [2]}, {"from": []}, {}):
        await memory.talk([person("Hello"), reply("The back door")], merge("Both, and the back door", *texts, **numbers), began=EARLIER)
        assert {item["id"] for item in await memory.items()} == set(ids)
    await memory.talk([person("And the back door", at=11), reply("Fine")], merge("Both, and the back door", *texts, **{"from": [1]}), began=EARLIER)
    assert {item["content"] for item in await memory.items()} == {"Open from noon", "Both, and the back door"}


@pytest.mark.asyncio
@pytest.mark.parametrize("number,at", [(2, 5), (1, -45)], ids=["a reply", "an earlier word"])
async def test_a_merge_does_not_reword_what_is_held_by_what_changes_it_in_no_other_way(memory, number, at):
    ids = await three(memory)
    await memory.talk([person("On Mondays?", at=at), reply("Closed on Mondays")], merge("Closed on Mondays, open from noon", "Closed on Tuesdays", "Open from noon", **{"from": [number]}))
    assert [item["id"] for item in await memory.items()] == list(ids)


@pytest.mark.asyncio
@pytest.mark.parametrize("meanwhile", ["one went", "both went", "one was repeated"])
@pytest.mark.parametrize("numbers", [{"from": [2]}, {}], ids=["a reply", "no message"])
async def test_no_reply_merges_what_was_not_left_as_it_was_shown(memory, caplog, meanwhile, numbers):
    texts = ("Shelf one is full", "Shelf two is full", "Shelf three is full")
    await use(memory.pottery, memory.model, **MERGING)
    ids = [await memory.add(text, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True) for text in texts]

    async def change():
        if meanwhile == "one was repeated":
            # In a way that leaves the text and the hold: only the revision says so.
            await memory.write(memory_items.change_item, ids[0], confidence=0.7, origin=Origin(REPLY, minute(1)), learned=True)
        for item_id in {"one went": ids[:1], "both went": ids[:2]}.get(meanwhile, ()):
            await memory.write(memory_items.remove_item, item_id, origin=Origin(PERSON, minute(1), by_id="alice"), learned=True, over=True)

    during(memory, change)
    await memory.talk([person("Hello"), reply("Both")], merge("One and two are full", *texts[:2], **numbers))
    left = {"one went": texts[1:], "both went": texts[2:], "one was repeated": texts}[meanwhile]
    assert tuple(item["content"] for item in await memory.items()) == left
    assert "could not be stored" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("number", [1, 2, None], ids=["a person", "a reply", "no message"])
async def test_a_merge_takes_in_what_a_person_said_though_a_part_changed_meanwhile(memory, number):
    """What the part said in between is kept as an old text, since what it became does not say it."""
    _monday, _noon, late = await three(memory)
    during(memory, lambda: memory.write(memory_items.change_item, late, content="Open late in August", origin=Origin(REPLY, minute(1)), learned=True))
    text = "Closed on Tuesdays but for the back door, open late in July"
    await memory.talk([person("The back door is open on Tuesdays"), reply("Fine")], merge(text, "Closed on Tuesdays", "Open late in July", **{"from": [number]} if number else {}))
    items = {item["content"]: item for item in await memory.items()}
    if number != 1:
        assert set(items) == {"Closed on Tuesdays", "Open from noon", "Open late in August"}
        return
    assert set(items) == {"Open from noon", text} and items[text]["heldSince"] == minute(5)
    assert [old["text"] for old in items[text]["earlier"]] == ["Closed on Mondays", "Open late in July", "Open late in August"]


@pytest.mark.asyncio
async def test_a_near_text_is_not_added_and_changes_nobodys_words(memory):
    await use(memory.pottery, memory.model, fact_dedup_enabled=True)
    said_so = await memory.add("The warehouse by the harbour closes at six", Origin(PERSON, minute(-60), by_id="alice", message="a1"), learned=True)
    near = "The warehouse by the harbour closes at six daily"
    await memory.talk([person(near), reply("Fine")], lambda _shown: {"newFacts": [new(near, 1, confidence=0.95)]})
    [item] = await memory.items()
    assert (item["id"], item["origin"]["message"], item["confidence"]) == (said_so, "a1", 0.95)
    # A less certain one takes nothing away, and still counts as a use.
    async with memory.pottery.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).values(used_at=LONG_BEFORE))
    await memory.talk([person(near), reply("Fine")], lambda _shown: {"newFacts": [new(near, 1, confidence=0.8)]})
    async with memory.pottery.sf() as session:
        [row] = (await session.scalars(select(MemoryItemRow))).all()
        assert row.confidence == 0.95 and row.used_at > LONG_BEFORE
    # Nor does it make what somebody typed any surer.
    await memory.pottery.ask("PATCH", f"/facts/{said_so}", json={"content": "The warehouse by the harbour closes at six, always", "confidence": 0.7})
    await memory.talk([person(near), reply("Fine")], lambda _shown: {"newFacts": [new(near, 1, confidence=0.95)]})
    assert [item["confidence"] for item in await memory.items()] == [0.7]


@pytest.mark.asyncio
async def test_parts_from_one_message_are_named_once_in_what_they_become(memory):
    await use(memory.pottery, memory.model, **MERGING)
    texts = ("Shelf one is full", "Shelf two is full", "Shelf three is full")
    for text in texts:
        await memory.add(text, Origin(PERSON, minute(-60), by_id="alice", message="a1"), learned=True)
    await memory.talk([person("Hello"), reply("Hello")], merge("All three shelves are full", *texts))
    [item] = await memory.items()
    assert item["origin"]["message"] == "a1" and "origins" not in item


# --- room -----------------------------------------------------------------------------------------------

LONG_UNUSED = datetime(2020, 1, 1, tzinfo=UTC)


@pytest.mark.asyncio
async def test_the_longest_unused_makes_room_never_what_was_typed_nor_what_was_just_corrected(memory):
    await use(memory.pottery, memory.model, max_facts=10)
    await add(memory.pottery, "Typed on the page", confidence=0.1)
    await fill(memory.pottery, 9)
    async with memory.pottery.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.text == "Typed on the page").values(used_at=LONG_UNUSED - timedelta(days=1)))
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.id == "f3").values(used_at=LONG_UNUSED))
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.id == "f5").values(used_at=LONG_UNUSED + timedelta(days=1)))
    answer = lambda shown: {  # noqa: E731
        "newFacts": [new(SCALES, 1), new("The lamp is blue", 1), new("Shelf 3 is empty", 1)],
        "factsToRemove": [{"id": shown.facts["Shelf 3 holds jar 3"], **REMOVAL, "replacementFactIndex": 2}],
    }
    await memory.talk([person("All that"), reply("Fine")], answer)
    items = {item["id"]: item["content"] for item in await memory.items()}
    assert len(items) == 10 and items["f3"] == "Shelf 3 is empty" and "f5" not in items
    assert {"Typed on the page", SCALES, "The lamp is blue"} <= set(items.values())
    assert [len(note["ids"]) for note in (await memory.row()).dropped] == [2]


@pytest.mark.asyncio
async def test_what_has_no_room_beside_typed_items_is_not_stored(memory):
    await use(memory.pottery, memory.model, max_facts=10)
    for number in range(10):
        await add(memory.pottery, f"Typed line {number}", confidence=0.1)
    await memory.talk([person(SCALES), reply("Fine")], lambda _shown: {"newFacts": [new(SCALES, 1)]})
    assert SCALES not in {item["content"] for item in await memory.items()} and len(await memory.items()) == 10


@pytest.mark.asyncio
@pytest.mark.parametrize("meanwhile,gone", [("removed", {"f3", "f9"}), ("changed", {"f0", "f5"}), ("all typed", set())])
async def test_who_makes_room_is_decided_by_what_is_there_when_it_is_stored(memory, meanwhile, gone):
    """f3 and f5 are the longest unused ones before the model answers."""
    await use(memory.pottery, memory.model, max_facts=10)
    await fill(memory.pottery, 10)
    async with memory.pottery.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.id == "f3").values(used_at=LONG_UNUSED))
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.id == "f5").values(used_at=LONG_UNUSED + timedelta(days=1)))
    loop = asyncio.get_running_loop()

    async def change():
        if meanwhile == "removed":
            assert (await memory.pottery.ask("DELETE", "/facts/f9")).status_code == 200
        for number in {"removed": [], "changed": [3], "all typed": range(10)}[meanwhile]:
            assert (await memory.pottery.ask("PATCH", f"/facts/f{number}", json={"content": f"Shelf {number} is mine"})).status_code == 200

    memory.model.during = lambda: asyncio.run_coroutine_threadsafe(change(), loop).result(30)
    await memory.talk([person("All that", at=LATER_THAN_ANY), reply("Fine")], lambda _shown: {"newFacts": [new(SCALES, 1), new("The lamp is blue", 1)]})
    items = {item["id"]: item["content"] for item in await memory.items()}
    assert {f"f{number}" for number in range(10)} - set(items) == gone and len(items) == 10
    assert ({SCALES, "The lamp is blue"} <= set(items.values())) is (meanwhile != "all typed")


# --- one save ----------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_one_save_is_one_change_and_an_empty_one_is_none(memory):
    await fill(memory.pottery, 3)
    before = (await memory.row()).revision if await memory.row() else 0
    await memory.talk([person("All that"), reply("Fine")], lambda shown: {"newFacts": [new(SCALES, 1), new("The lamp is blue", 1)], "factsToRemove": [{"id": shown.facts["Shelf 0 holds jar 0"], **REMOVAL}]})
    after = (await memory.row()).revision
    assert after == before + 1
    await memory.talk([person("Hello"), reply("Hello")], lambda _shown: {"newFacts": [new("lamp", 1, scope="task"), new("maybe", 1, durability="temporary"), {**new("unsure", 1), "confidence": 0.2}, new("\0", 1)]})
    assert (await memory.row()).revision == after and len(await memory.items()) == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [50, 2000])
async def test_the_statements_of_a_save_do_not_grow_with_the_memory(memory, count):
    await use(memory.pottery, memory.model, holds=6000)
    now = datetime.now(UTC)
    await fill(memory.pottery, count, used_at=now, made_at=now, data={"createdAt": now.isoformat(), "updatedAt": now.isoformat(), "source": {"type": "unknown"}})
    texts = [new(SCALES, 1), new("Shelf 0 is empty", 1)]
    async with statements(memory.pottery) as done:
        await memory.talk(
            [person("Shelf 0 holds jar 0, no?"), reply("Fine")],
            lambda shown: {"newFacts": texts, "factsToRemove": [{"id": shown.facts["Shelf 0 holds jar 0"], **REMOVAL, "replacementFactIndex": 1}]},
        )
    assert len([statement for statement in done if "memory_items" in statement]) <= 14


@pytest.mark.asyncio
async def test_old_texts_are_read_once_and_found_though_the_same_save_moves_them(memory):
    """A search for each new text would read every item each time, while nobody else can write."""
    first, second = await corrected(memory), await memory.add(SCALES, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    facts = [new(f"Shelf {number} is full", 1) for number in range(30)]

    def answer(shown):
        # The first becomes the second; then an old text of either one leads there.
        numbers = {"first": pier(shown), "second": shown.facts[SCALES]}
        gone = [{"id": numbers["first"], **REMOVAL, "from": [1], "replacementFactIndex": 0}, {"id": numbers["second"], **REMOVAL, "from": [3], "replacementFactIndex": 1}]
        return {"newFacts": [new(SCALES, 1), new("The scales are old", 3), new(NEW_PIER, 2), new(OLD_PIER, 2), new(SCALES, 2), *facts], "factsToRemove": gone}

    async with statements(memory.pottery) as done:
        await memory.talk([person("All that"), reply("Fine"), said("They are old", at=6, id="m2")], answer)
    items = {item["id"]: item for item in await memory.items()}
    assert first not in items and len(items) == 31
    assert items[second]["content"] == "The scales are old" and [old["text"] for old in items[second]["earlier"]] == [OLD_PIER, NEW_PIER, SCALES]
    # Those that look for an old text have it in their condition.
    assert len([statement for statement in done if "earlier" in statement.partition("WHERE")[2]]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [5, 6])
async def test_a_save_reads_only_what_can_have_its_texts(memory, monkeypatch, count):
    """Otherwise one new fact would take longer the more the memory holds."""
    item_id = await corrected(memory)
    await memory.add(SCALES, Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    for number in range(3):
        await memory.add(f"Shelf {number} is empty", Origin(REPLY, LONG_BEFORE.isoformat()), learned=True)
    # Its old text is asked for only by reading all of them.
    other = await memory.add("The oven is hot", Origin(HAND, LONG_BEFORE.isoformat(), by_id="alice"))
    await memory.write(memory_items.change_item, other, content="The oven is cold", origin=Origin(HAND, LONG_BEFORE.isoformat(), by_id="alice"))
    read, keep = [], memory_learned._Save.keep
    monkeypatch.setattr(memory_learned._Save, "keep", lambda save, item, same, earlier: read.append(same) or keep(save, item, same, earlier))
    facts = [new(f"Shelf {number} is full", 1) for number in range(count - 2)]
    await memory.talk([person("All that"), reply("Fine")], lambda _shown: {"newFacts": [new(OLD_PIER, 1), new(SCALES, 1), *facts]})
    before = [NEW_PIER, SCALES, *(["The oven is cold"] if count > 5 else [])]
    assert read[: len(before)] == [memory_items.same_text(text) for text in before] and len(read) == len(before) + 1 + len(facts)
    assert {item["id"]: item["content"] for item in await memory.items()}[item_id] == OLD_PIER


# --- before the step --------------------------------------------------------------------------------------------


def ids(messages):
    return [message.id for message in messages]


def test_a_strangers_words_and_their_replies_teach_nothing_up_to_the_next_persons():
    messages = [
        said("One", id="p1", at=1),
        reply("a", "a1"),
        said("Two", id="s1", at=2, kind=SENDER_KIND_STRANGER),
        reply("b", "a2"),
        said("Three", id="h1", at=3, kind=SENDER_KIND_HOST),
        reply("c", "a3"),
        said("Four", id="p2", at=4),
        reply("d", "a4"),
    ]
    of_synth = SynthClearing(None, False, None)
    assert ids(messages_to_learn(messages, of_synth)) == ["p1", "a1", "p2", "a4"]
    # In a part of a conversation the whole says whom a reply answers.
    assert ids(messages_to_learn([messages[3], messages[7]], of_synth, conversation=messages)) == ["a4"]
    assert ids(messages_to_learn(messages, Clearing(None, False))) == ids(messages)


def test_a_branch_teaches_only_what_was_said_in_it():
    messages = [HumanMessage(content="Long ago", id="p0"), said("One", id="p1", at=1), reply("a", "a1"), said("Two", id="p2", at=5), reply("b", "a2")]
    assert ids(messages_to_learn(messages, SynthClearing(None, False, NOW + timedelta(minutes=3)))) == ["p2", "a2"]
    assert ids(messages_to_learn(messages, SynthClearing(NOW + timedelta(minutes=5), False, NOW))) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("began_as,shown", [("branch", ["Two"]), (None, ["One", "Fine", "Two"])])
async def test_a_synths_run_leaves_out_what_its_branch_took_over_and_what_a_stranger_wrote(memory, began_as, shown):
    messages = [said("One", id="p1", at=1), reply("Fine", "a1"), said("Two", id="p2", at=5), said("Three", id="s1", at=6, kind=SENDER_KIND_STRANGER), reply("Go away", "a2")]
    await memory.talk(messages, lambda _shown: {"newFacts": []}, began_as=began_as, made=NOW + timedelta(minutes=3))
    assert list(memory.model.shown[-1].messages) == shown


@pytest.mark.asyncio
async def test_an_import_takes_its_time_when_it_is_its_turn(memory, monkeypatch):
    service = memory.pottery.agents.memory_service
    original, turns = service._admitted, []

    @asynccontextmanager
    async def admitted(scope, *, write, **more):
        async with original(scope, write=write, **more) as held:
            turns.append(datetime.now(UTC)) if write else None
            yield held

    await add(memory.pottery, SCALES)
    file = (await memory.pottery.ask("GET", "/export")).json()
    monkeypatch.setattr(service, "_admitted", admitted)
    response = await memory.pottery.ask("POST", "/import", json={"document": file})
    assert response.status_code == 200, response.text
    [item] = await memory.items()
    assert datetime.fromisoformat(item["origin"]["at"]) >= turns[0]
