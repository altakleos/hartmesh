"""A synth's items through its page, its tools, a file and a deleted account: where they come from, and who is told."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from _storage_spaces_test_support import ALICE, BOB
from langchain_core.messages import AIMessage
from sqlalchemy import event, func, insert, select, update
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_person_memory_names import DEFAULT, INVENTED
from test_synth_memory_names import pottery as pottery

from app.gateway.account_data.removal import Removal
from deerflow.agent_instances import memory as instance_memory
from deerflow.agent_instances import memory_search
from deerflow.agent_instances.memory import instance_memory_service
from deerflow.agents.memory import reach, tools
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.lookups import LOOKUPS_KEY, RUN_LOOKUPS_CONTEXT_KEY, RunLookups
from deerflow.agents.memory.manager import InstanceMemoryName, MemoryConflictError, MemoryReadError, PersonMemoryName
from deerflow.persistence import memory_items
from deerflow.persistence.agent_instances.model import AgentInstanceRow, AgentMemoryRow
from deerflow.persistence.memory_item_fields import PERSON, Origin
from deerflow.persistence.memory_items import MemoryItemRow, of_bot, read_items
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio
OPEN, SHUT, LATE = "The kiln is lit on Mondays", "The kiln is lit on Thursdays", "The kiln is lit at night"
LONG_AGO = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
SECRETS = ("alice", "bob", "Alicia", "example.com", "message", "reply-1")


async def whole(pottery, synth=None):
    """What the rows say, with everything only the host sees."""
    async with pottery.sf() as session:
        return await session.run_sync(read_items, of_bot((synth or pottery.synth).id), whole=True)


async def row(pottery, model=AgentMemoryRow):
    async with pottery.sf() as session:
        return await session.get(model, pottery.synth.id)


async def add(pottery, content, **more):
    response = await pottery.ask("POST", "/facts", json={"content": content, **more})
    assert response.status_code == 201, response.text
    return response.json()


async def learn(pottery, content, *, by="bob", at="2026-03-02T09:00:00+00:00", synth=None):
    """An item from what a person said, stored as the host does it."""
    synth = synth or pottery.synth
    storage = await instance_memory_service(pottery.agents).bind(actor=ALICE, instance_id=synth.id, management_write=True)
    origin = Origin(PERSON, at, by_id=by, thread="chat-of-bob", message="message-1")

    def store(session, held):
        return memory_items.add_item(session, held, content, category="context", confidence=0.8, origin=origin, scope={"instanceId": synth.id}, learned=True)

    return (await asyncio.to_thread(pottery.agents.memory_service.admit, storage.scope, write=True, operation=store, accounts=[by])).id


async def fill(pottery, count, synth=None, **columns):
    rows = [
        {
            "instance_id": (synth or pottery.synth).id,
            "user_id": "",
            "agent_name": "",
            "id": f"f{number}",
            "text": f"Shelf {number} holds jar {number}",
            "same": memory_items.same_text(f"Shelf {number} holds jar {number}"),
            "category": "context",
            "confidence": 0.5,
            "revision": 1,
            "made_at": LONG_AGO,
            "used_at": LONG_AGO,
            "data": {"createdAt": "2026-01-05T08:00:00Z", "updatedAt": "2026-01-05T08:00:00Z", "source": {"type": "conversation", "threadId": "chat-old"}},
            **columns,
        }
        for number in range(count)
    ]
    async with pottery.sf() as session, session.begin():
        await session.execute(insert(MemoryItemRow), rows)


@asynccontextmanager
async def statements(pottery):
    said, engine = [], pottery.database.sync_engine

    def noted(_connection, _cursor, statement, *_rest):
        said.append(statement)

    event.listen(engine, "before_cursor_execute", noted)
    try:
        yield said
    finally:
        event.remove(engine, "before_cursor_execute", noted)


def in_a_reply(runtime, call="call-1"):
    """The run as a tool finds it: the reply that calls is the last message."""
    reply = AIMessage(content="", id="reply-1", tool_calls=[{"id": call, "name": "memory", "args": {}}])
    return SimpleNamespace(context=runtime.context, state={"messages": [AIMessage(content="Before", id="reply-0"), reply]}, tool_call_id=call)


# --- the page ------------------------------------------------------------------------------------


async def test_what_the_owner_adds_and_corrects_is_theirs_and_the_page_names_nobody(pottery):
    await pottery.use(DEFAULT)
    learned = await learn(pottery, OPEN)
    fact_id = (await add(pottery, LATE))["fact_id"]
    response = await pottery.ask("PATCH", f"/facts/{learned}", json={"content": SHUT})
    assert response.status_code == 200, response.text
    corrected, added = await whole(pottery)
    assert added["id"] == fact_id and added["byHand"] is corrected["byHand"] is True
    for item in (added, corrected):
        assert item["origin"]["kind"] == "hand" and item["origin"]["by"] == {"id": "alice", "name": "alice@example.com"} and item["heldSince"] == item["origin"]["at"]
    assert corrected["earlier"][0]["origin"]["by"]["id"] == "bob"

    for answer in (response.json(), (await pottery.ask("GET")).json(), (await pottery.ask("GET", "/export")).json()):
        [shown, _added] = answer["facts"]
        assert (shown["content"], shown["source"], shown["byHand"]) == (SHUT, "manual", True)
        assert shown["earlier"] == [{"content": OPEN, "until": corrected["origin"]["at"], "source": "conversation"}]
        told = json.dumps(answer)
        assert not [secret for secret in (*SECRETS, "chat-of-bob", "origin", "heldSince") if secret in told]


async def test_nobody_sends_an_origin(pottery):
    await pottery.use(DEFAULT)
    lies = {"origin": {"kind": "hand", "at": "2020-01-01", "by": {"id": "bob", "name": "Bob"}}, "heldSince": "2020-01-01", "earlier": [{"content": LATE, "origin": {"by": {"id": "bob"}}}]}
    for method, path, body in (("POST", "/facts", {"content": OPEN, **lies}), ("PATCH", "/facts/x", {"content": OPEN, **lies})):
        assert (await pottery.ask(method, path, json=body)).status_code == 422
    assert await whole(pottery) == []
    # Nor through the storage.
    fact_id = (await add(pottery, OPEN))["fact_id"]
    [before] = await whole(pottery)
    storage = await instance_memory_service(pottery.agents).bind(actor=ALICE, instance_id=pottery.synth.id, management_write=True)
    await asyncio.to_thread(
        storage.apply_changes, {"upserts": [{"id": fact_id, "content": OPEN, "category": "context", "confidence": 0.1, "source": "manual", **lies}], "upsertRevisions": {fact_id: 1}}, agent_name="analyst", expected_manifest_revision=1
    )
    [after] = await whole(pottery)
    assert after["confidence"] == 0.1 and {key: after.get(key) for key in lies} == {key: before.get(key) for key in lies} and "earlier" not in after


async def test_a_file_is_the_owners_and_brings_old_texts_and_what_was_typed(pottery):
    await pottery.use(DEFAULT)
    learned = await learn(pottery, OPEN)
    await pottery.ask("PATCH", f"/facts/{learned}", json={"content": SHUT})
    await learn(pottery, LATE)
    download = (await pottery.ask("GET", "/export")).json()
    download["facts"][1]["origin"] = {"kind": "person", "at": "2020-01-01", "by": {"id": "bob", "name": "Bob"}}
    await pottery.clear()
    answer = (await pottery.ask("POST", "/import", json={"document": download})).json()
    typed, other = await whole(pottery)
    assert (typed["content"], typed.get("byHand"), [old["text"] for old in typed["earlier"]]) == (SHUT, True, [OPEN])
    assert "origin" not in typed["earlier"][0] and (other["content"], other.get("byHand")) == (LATE, None)
    for item in (typed, other):
        assert item["origin"]["kind"] == "import" and item["origin"]["by"]["id"] == "alice" and item["heldSince"] == item["origin"]["at"]
    assert answer == (await pottery.ask("GET")).json()
    assert answer["facts"][0]["earlier"] == [{**download["facts"][0]["earlier"][0], "source": "manual"}]


async def test_a_text_another_item_has_makes_one_of_the_two(pottery):
    await pottery.use(DEFAULT)
    stays, goes = await learn(pottery, OPEN), (await add(pottery, SHUT))["fact_id"]
    answer = await pottery.ask("PATCH", f"/facts/{goes}", json={"content": OPEN})
    assert answer.status_code == 200 and [fact["id"] for fact in answer.json()["facts"]] == [stays]
    # Adding what is there makes it the owner's, and is no error.
    again = await add(pottery, OPEN.upper())
    assert again["fact_id"] == stays and len(again["memory"]["facts"]) == 1


async def test_a_deletion_keeps_when_and_nothing_else(pottery):
    await pottery.use(DEFAULT)
    fact_id = (await add(pottery, OPEN))["fact_id"]
    response = await pottery.ask("DELETE", f"/facts/{fact_id}")
    assert response.status_code == 200 and response.json()["facts"] == [] and await whole(pottery) == []
    kept = await row(pottery)
    assert kept.deleted_at == kept.deleted_said_at is not None
    assert (await pottery.ask("DELETE", f"/facts/{fact_id}")).status_code == 404


async def test_a_full_memory_of_typed_items_says_that_nothing_was_added(pottery):
    await pottery.use(DEFAULT, max_facts=10)
    await fill(pottery, 10, by_hand=True)
    assert (await add(pottery, OPEN))["fact_id"] is None
    refused = await pottery.tool(await pottery.run(BOB), tools.memory_add_tool, OPEN)
    assert "full" in refused["error"] and "fact_id" not in refused
    async with pottery.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.id == "f4").values(by_hand=False))
    assert (await add(pottery, OPEN))["fact_id"]
    assert {item["id"] for item in await whole(pottery)} >= {f"f{number}" for number in range(10) if number != 4} and len(await whole(pottery)) == 10
    assert [note["ids"] for note in (await row(pottery)).dropped] == [["f4"]]


async def test_a_memory_that_never_changed_has_no_time_of_a_change(pottery):
    await pottery.use(DEFAULT)
    assert (await pottery.ask("GET")).json()["lastUpdated"] == ""
    await add(pottery, OPEN)
    assert datetime.fromisoformat((await pottery.ask("GET")).json()["lastUpdated"])


@pytest.mark.parametrize("odd", ["a notebook", {"place": "x"}, [{"content": 5}, "x"], 7], ids=repr)
async def test_one_item_with_an_odd_field_leaves_the_whole_memory_usable(pottery, odd):
    """A file could bring any field to an item before these had a meaning."""
    await pottery.use(DEFAULT)
    await fill(pottery, 3)
    async with pottery.sf() as session, session.begin():
        row = await session.scalar(select(MemoryItemRow).where(MemoryItemRow.id == "f1"))
        row.data = {**row.data, **dict.fromkeys(("origin", "origins", "earlier", "heldSince"), odd)}
    page, file = (await pottery.ask("GET")).json(), (await pottery.ask("GET", "/export")).json()
    assert page["facts"] == file["facts"] and [fact["source"] for fact in page["facts"]] == ["conversation"] * 3 and "earlier" not in page["facts"][1]

    runtime = in_a_reply(await pottery.run(BOB))
    assert (await pottery.tool(runtime, tools.memory_get_tool, "f1"))["fact"]["content"] == "Shelf 1 holds jar 1"
    assert (await pottery.tool(runtime, tools.memory_search_tool, "jar"))["count"] == 3 and "Shelf 1 holds" in await pottery.prompt(runtime)
    assert (await pottery.ask("POST", "/import", json={"document": file})).status_code == 200

    # The import has stored the item anew, so once more as it was.
    async with pottery.sf() as session, session.begin():
        row = await session.scalar(select(MemoryItemRow).where(MemoryItemRow.id == "f1"))
        row.data = {**row.data, **dict.fromkeys(("origin", "origins", "earlier", "heldSince"), odd)}
    assert (await add(pottery, OPEN))["fact_id"] and (await add(pottery, "Shelf 1 holds jar 1"))["fact_id"] == "f1"
    corrected = await pottery.ask("PATCH", "/facts/f1", json={"content": SHUT})
    assert corrected.status_code == 200 and corrected.json()["facts"][1]["earlier"][0]["content"] == "Shelf 1 holds jar 1"
    # A run from before the import may no longer write.
    runtime = in_a_reply(await pottery.run(BOB))
    assert (await pottery.tool(runtime, tools.memory_update_tool, "f1", LATE))["status"] == "updated"
    assert (await pottery.ask("DELETE", "/facts/f1")).status_code == 200


# --- a run ---------------------------------------------------------------------------------------


async def test_a_tool_says_in_which_reply_it_wrote_and_is_told_nothing_of_where_items_come_from(pottery):
    await pottery.use(DEFAULT)
    runtime = in_a_reply(await pottery.run(BOB))
    fact_id = (await pottery.tool(runtime, tools.memory_add_tool, OPEN))["fact_id"]
    [item] = await whole(pottery)
    assert item["origin"] == {"kind": "reply", "at": item["heldSince"], "thread": runtime.context["thread_id"], "message": "reply-1"} and "byHand" not in item
    assert await pottery.tool(runtime, tools.memory_add_tool, OPEN + " ") == {"error": "Duplicate fact"}
    assert await pottery.tool(runtime, tools.memory_update_tool, fact_id, SHUT) == {"fact_id": fact_id, "status": "updated"}
    [item] = await whole(pottery)
    assert item["content"] == SHUT and [old["text"] for old in item["earlier"]] == [OPEN]

    seen = {"id", "content", "category", "confidence", "createdAt"}
    assert (await pottery.tool(runtime, tools.memory_get_tool, fact_id))["fact"].keys() == seen
    [found] = (await pottery.tool(runtime, tools.memory_search_tool, "kiln"))["results"]
    assert found.keys() == seen
    assert (await pottery.tool(runtime, tools.memory_search_tool, "Mondays"))["count"] == 0
    prompt = await pottery.prompt(runtime)
    assert SHUT in prompt and OPEN not in prompt and "reply-1" not in prompt

    # Another item with the text stays, and the run hears which.
    other = (await pottery.tool(runtime, tools.memory_add_tool, LATE))["fact_id"]
    assert await pottery.tool(runtime, tools.memory_update_tool, other, SHUT) == {"fact_id": fact_id, "status": "updated"}
    assert await pottery.tool(runtime, tools.memory_delete_tool, fact_id) == {"fact_id": fact_id, "status": "deleted"}
    for call in ((tools.memory_get_tool, fact_id), (tools.memory_update_tool, fact_id, OPEN), (tools.memory_delete_tool, fact_id)):
        assert await pottery.tool(runtime, *call) == {"error": f"Fact not found: {fact_id}"}


async def test_what_a_run_looks_up_stays_in_the_run_and_says_only_what_a_run_may_read(pottery, monkeypatch):
    await pottery.use(DEFAULT)
    fact_id = await learn(pottery, OPEN)
    await pottery.ask("PATCH", f"/facts/{fact_id}", json={"content": SHUT})
    runtime = await pottery.run(BOB)
    lookups = RunLookups(shown=False)
    lookups.know([tools.memory_search_tool, tools.memory_get_tool])

    async def look(tool, call_id, **asked):
        reply = AIMessage(content="", id=f"reply-{call_id}", tool_calls=[{"id": call_id, "name": tool.name, "args": asked}])
        saved = lookups.take(reply)
        given = SimpleNamespace(context={**runtime.context, RUN_LOOKUPS_CONTEXT_KEY: lookups}, state={"messages": [saved]}, tool_call_id=call_id)
        result = await asyncio.to_thread(tool.func, given, **saved.tool_calls[0]["args"])
        assert result.content == "" and result.additional_kwargs == {LOOKUPS_KEY: [call_id]} and saved.additional_kwargs[LOOKUPS_KEY] == [call_id]
        assert not [said for said in (fact_id, "kiln", *asked.values()) if said in repr((saved, result))]
        return json.loads(lookups.restore([saved, result])[1].content)

    got, found = await look(tools.memory_get_tool, "c1", fact_id=fact_id), await look(tools.memory_search_tool, "c2", query="kiln")
    assert got["fact"] == found["results"][0] and got["fact"].keys() == {"id", "content", "category", "confidence", "createdAt"} and got["fact"]["content"] == SHUT
    assert (await look(tools.memory_get_tool, "c3", fact_id="gone-1"))["error"] == "Fact not found: gone-1"

    def away(*_args, **_kwargs):
        raise MemoryReadError("db.example is away")

    monkeypatch.setattr(DeerMem, "read_item", away)
    assert await look(tools.memory_get_tool, "c4", fact_id=fact_id) == {"error": "The memory could not be read."}


async def test_a_correction_takes_what_was_wrong_out_of_the_prompt(pottery):
    await pottery.use(DEFAULT)
    storage = await instance_memory_service(pottery.agents).bind(actor=ALICE, instance_id=pottery.synth.id, management_write=True)
    await asyncio.to_thread(storage.apply_changes, {"upserts": [{"id": "c", "content": SHUT, "category": "correction", "confidence": 0.9, "sourceError": OPEN}]}, agent_name="analyst", expected_manifest_revision=0)
    runtime = await pottery.run(BOB)
    assert OPEN in await pottery.prompt(runtime)
    await pottery.ask("PATCH", "/facts/c", json={"content": LATE})
    prompt = await pottery.prompt(runtime)
    assert LATE in prompt and OPEN not in prompt and SHUT not in prompt


async def test_a_search_of_several_memories_gives_no_old_text(pottery):
    await pottery.use(DEFAULT)
    fact_id = (await add(pottery, OPEN))["fact_id"]
    await pottery.ask("PATCH", f"/facts/{fact_id}", json={"content": SHUT})
    names = [PersonMemoryName("alice"), InstanceMemoryName(pottery.synth.id)]
    [found] = await memory_search.search_memories(pottery.agents, "kiln Mondays Thursdays", names, actor=ALICE)
    assert found.keys() == {"id", "content", "category", "confidence", "createdAt", "memory"} and found["content"] == SHUT


# --- one item by itself -----------------------------------------------------------------------------


async def one_call(pottery, operation, *, write=True, **given):
    manager, scope = await reach.of_instance(pottery.agents, ALICE, pottery.synth.id, write=write)
    return await reach.ask_instance(instance_memory.run_memory_call, manager, operation, write=write, **scope, **given)


async def test_one_item_is_changed_without_the_others(pottery, monkeypatch):
    await pottery.use(DEFAULT, max_facts=500)
    counts = {}
    for filled in (3, 400):
        await pottery.clear()
        await fill(pottery, filled)
        read, original = [], memory_items._whole
        with monkeypatch.context() as patched:
            patched.setattr(memory_items, "_whole", lambda row, *rest, read=read: (read.append(row.id), original(row, *rest))[1])
            patched.setattr(memory_items, "read_rows", lambda *_a, **_k: pytest.fail("the whole memory was read"))
            async with statements(pottery) as said:
                added = await one_call(pottery, "add_item", content=OPEN, category="preference", confidence=0.7)
                changed = await one_call(pottery, "change_item", item_id="f1", content=SHUT)
                shown = await one_call(pottery, "read_item", write=False, item_id="f1")
                removed = await one_call(pottery, "remove_item", item_id="f2")
        counts[filled] = len(said)
        assert (added.item["content"], added.item["category"], added.total) == (OPEN, "preference", filled + 1)
        assert (changed.item["id"], changed.item["content"], changed.item["earlier"][0]["content"], changed.revision) == ("f1", SHUT, "Shelf 1 holds jar 1", added.revision + 1)
        assert shown == changed.item and (removed.item, removed.total, removed.revision) == (None, filled, added.revision + 2)
        assert set(read) == {added.item["id"], "f1"}
    assert counts[3] == counts[400]


async def test_a_change_of_what_the_caller_did_not_see_is_refused(pottery):
    await pottery.use(DEFAULT)
    fact_id = (await add(pottery, OPEN))["fact_id"]
    # Without a revision the later of two changes holds, and the text of the first is kept.
    await asyncio.gather(*(one_call(pottery, "change_item", item_id=fact_id, content=text) for text in (SHUT, LATE)))
    [item] = await whole(pottery)
    assert item["revision"] == 3 and {item["content"], *(old["text"] for old in item["earlier"])} == {OPEN, SHUT, LATE} and item["content"] != OPEN
    # Both saw revision 3: the first gets through.
    answers = await asyncio.gather(*(one_call(pottery, "change_item", item_id=fact_id, content=text, revision=3) for text in ("One", "Two")), return_exceptions=True)
    assert sorted(type(answer).__name__ for answer in answers) == ["MemoryConflictError", "MemoryItemAnswer"]
    with pytest.raises(MemoryConflictError):
        await one_call(pottery, "remove_item", item_id=fact_id, revision=3)
    with pytest.raises(KeyError):
        await one_call(pottery, "change_item", item_id="none", content=OPEN)
    assert await one_call(pottery, "read_item", write=False, item_id="none") is None


async def test_of_two_changes_at_once_the_one_that_comes_later_has_the_later_time(pottery, monkeypatch):
    """Both are asked for before either has its turn, and the first one gets it last."""
    await pottery.use(DEFAULT)
    fact_id = (await add(pottery, OPEN))["fact_id"]
    memory, asked, done = pottery.agents.memory_service, threading.Event(), threading.Event()
    admit, first = memory.admit, []

    def in_turn(scope, *, write, **options):
        if write and not first:
            first.append(True)
            asked.set()
            assert done.wait(20)
        return admit(scope, write=write, **options)

    monkeypatch.setattr(memory, "admit", in_turn)
    earlier_asked = asyncio.create_task(one_call(pottery, "change_item", item_id=fact_id, content=SHUT))
    assert await asyncio.to_thread(asked.wait, 20)
    try:
        await one_call(pottery, "change_item", item_id=fact_id, content=LATE)
        between = datetime.now(UTC)
    finally:
        done.set()
    await earlier_asked
    [item] = await whole(pottery)
    assert item["content"] == SHUT and [old["text"] for old in item["earlier"]] == [OPEN, LATE]
    assert datetime.fromisoformat(item["heldSince"]) >= between


async def test_changes_of_different_items_at_once_are_both_there(pottery):
    await pottery.use(DEFAULT)
    await fill(pottery, 4)
    acts = [("change_item", {"item_id": "f0", "content": OPEN}), ("change_item", {"item_id": "f1", "content": SHUT}), ("remove_item", {"item_id": "f2"}), ("add_item", {"content": LATE})]
    await asyncio.gather(*(one_call(pottery, name, **given) for name, given in acts))
    assert {item["content"] for item in await whole(pottery)} == {OPEN, SHUT, "Shelf 3 holds jar 3", LATE} and (await row(pottery)).revision == 4


async def test_a_page_corrects_an_item_while_a_save_of_what_was_learned_is_under_way(pottery):
    """The save read the item before the correction. It is refused, and tries again from what is there."""
    await pottery.use(DEFAULT)
    fact_id = await learn(pottery, OPEN)
    storage = await instance_memory_service(pottery.agents).bind(actor=ALICE, instance_id=pottery.synth.id, management_write=True)
    seen = await asyncio.to_thread(storage.load, "analyst")
    await pottery.ask("PATCH", f"/facts/{fact_id}", json={"content": SHUT})
    changes = {"upserts": [{**seen["facts"][0], "confidence": 0.99}], "upsertRevisions": {fact_id: seen["facts"][0]["revision"]}}
    for rebase in (True, False):
        with pytest.raises(Exception, match="changed"):
            await asyncio.to_thread(storage.apply_changes, changes, agent_name="analyst", expected_manifest_revision=seen["revision"], allow_manifest_rebase=rebase)
    [item] = await whole(pottery)
    assert item["content"] == SHUT and item["confidence"] == 0.8


async def test_another_backend_does_one_item_with_what_it_has(pottery):
    await pottery.use(INVENTED)
    manager = pottery.backend()

    class Shelf(type(manager)):
        def create_fact(self, content, category="context", confidence=0.5, *, agent_name=None, user_id=None):
            return {"facts": [{"id": "a", "content": content}, {"id": "b", "content": "Other"}], "revision": 3}, "a"

        def get_memory(self, *, user_id=None, agent_name=None):
            return {"facts": [{"id": "a", "content": OPEN, "revision": 2}]}

        def update_fact(self, fact_id, content=None, category=None, confidence=None, *, agent_name=None, user_id=None):
            return {"facts": [{"id": fact_id, "content": content}]}

        def delete_fact(self, fact_id, *, agent_name=None, user_id=None):
            return {"facts": []}

    shelf = Shelf()
    assert (shelf.add_item(OPEN).item, shelf.add_item(OPEN).total, shelf.add_item(OPEN).revision) == ({"id": "a", "content": OPEN}, 2, 3)
    assert shelf.change_item("a", SHUT, revision=2).item["content"] == SHUT and shelf.remove_item("a").total == 0
    assert shelf.read_item("b") is None
    with pytest.raises(MemoryConflictError):
        shelf.change_item("a", SHUT, revision=1)
    with pytest.raises(KeyError):
        shelf.remove_item("b", revision=1)


# --- uses, the log, the order of the locks ------------------------------------------------------------


async def test_every_item_counts_as_used_when_it_was_last_used_or_written(pottery):
    """A row keeps a time and no count, so a choice by use goes by how long ago that was."""
    await pottery.use(DEFAULT, fact_eviction_policy="hybrid-v1", max_facts=10)
    await fill(pottery, 10)
    async with pottery.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.id != "f6").values(used_at=datetime.now(UTC)))
    storage = await instance_memory_service(pottery.agents).bind(actor=ALICE, instance_id=pottery.synth.id)
    usage = await asyncio.to_thread(storage.get_fact_usage, agent_name="analyst")
    assert {use["accessCount"] for use in usage.values()} == {1} and usage["f6"]["lastAccessedAt"] == LONG_AGO.isoformat()
    manager, _scope = await reach.of_instance(pottery.agents, ALICE, pottery.synth.id)
    facts = (await asyncio.to_thread(storage.load, "analyst"))["facts"]
    kept, _decision, _shadow = manager._updater._select_for_capacity([*facts, {**facts[0], "id": "new", "content": OPEN, "confidence": 0.9, "createdAt": datetime.now(UTC).isoformat()}], agent_name="analyst", user_id="alice", usage=usage)
    assert {fact["id"] for fact in facts} - {fact["id"] for fact in kept} == {"f6"}


async def test_an_account_is_held_before_the_synth_and_the_synth_before_its_memory(pottery):
    await pottery.use(DEFAULT)
    if pottery.database.dialect.name == "sqlite":
        pytest.skip("SQLite has one writer; PostgreSQL locks rows.")
    async with statements(pottery) as said:
        await add(pottery, OPEN)
    locks = [
        next(name for name in ("users", "agent_instance_memory", "agent_instances", "memory_items", "storage_spaces") if f"FROM {name}" in statement)
        for statement in said
        if "FOR " in statement and ("UPDATE" in statement.split("FOR ")[-1] or "SHARE" in statement.split("FOR ")[-1])
    ]
    # The binding and the read at the end name nobody; only the change between them does.
    assert locks.count("users") == 1 and locks[locks.index("users") - 1 :][:4] == ["storage_spaces", "users", "agent_instances", "agent_instance_memory"], locks


# --- a deleted account -------------------------------------------------------------------------------------


async def released(pottery, account_id):
    """As the deletion of an account does it."""
    async with pottery.sf() as session, session.begin():
        (await session.get(UserRow, account_id, with_for_update=True)).released_at = datetime.now(UTC)


async def test_a_deleted_person_goes_out_of_every_synths_items_and_out_of_no_text(pottery, caplog):
    await pottery.use(DEFAULT)
    other = await create(pottery.agents, name="Wheel", shared_with=BOB)
    for synth in (pottery.synth, other):
        await learn(pottery, OPEN, synth=synth)
        await learn(pottery, "Bob likes the green glaze", by="alice", synth=synth)
    await pottery.ask("PATCH", f"/facts/{(await whole(pottery))[0]['id']}", json={"content": SHUT})
    before = [[item["content"] for item in await whole(pottery, synth)] for synth in (pottery.synth, other)]
    await released(pottery, "bob")
    removal = Removal(SimpleNamespace(state=SimpleNamespace()), pottery.sf)
    with caplog.at_level(logging.DEBUG):
        assert await removal._out_of_synths("bob") == 2
        assert await removal._out_of_synths("bob") == 0
    assert [[item["content"] for item in await whole(pottery, synth)] for synth in (pottery.synth, other)] == before
    stored = json.dumps([await whole(pottery, synth) for synth in (pottery.synth, other)])
    assert '"bob"' not in stored and "bob@example.com" not in stored and stored.count('"alice"') == 4 and OPEN in stored
    assert not [secret for secret in ("bob@example.com", OPEN, SHUT, "green") if secret in caplog.text]


async def test_a_save_at_the_moment_of_the_deletion_leaves_no_name_behind(pottery):
    """The save holds the account until it ends, so the look that comes after the deletion finds the name."""
    await pottery.use(DEFAULT)
    if pottery.database.dialect.name == "sqlite":
        pytest.skip("SQLite has one writer; PostgreSQL locks rows.")
    holding, go = asyncio.Event(), asyncio.Event()
    storage = await instance_memory_service(pottery.agents).bind(actor=ALICE, instance_id=pottery.synth.id, management_write=True)

    async def save(session, held):
        holding.set()
        await go.wait()
        assert held.people == {"bob": "bob@example.com"}
        origin = Origin(PERSON, "2026-03-02T09:00:00+00:00", by_id="bob")
        return await session.run_sync(memory_items.add_item, held, OPEN, category="context", confidence=0.8, origin=origin, scope={"instanceId": pottery.synth.id}, learned=True)

    saving = asyncio.create_task(asyncio.to_thread(pottery.agents.memory_service.admit, storage.scope, write=True, in_session=save, accounts=["bob"]))
    async with asyncio.timeout(20):
        await holding.wait()
        deleting = asyncio.create_task(released(pottery, "bob"))
        await asyncio.sleep(0.3)
        assert not deleting.done()
        go.set()
        await asyncio.gather(saving, deleting)
    assert '"bob"' in json.dumps(await whole(pottery))
    assert await Removal(SimpleNamespace(state=SimpleNamespace()), pottery.sf)._out_of_synths("bob") == 1
    # One that was queued before and stored only now names nobody.
    await learn(pottery, SHUT)
    assert '"by"' not in json.dumps(await whole(pottery)) and len(await whole(pottery)) == 2


async def test_the_deletion_waits_for_whoever_changes_the_synths_memory(pottery):
    await pottery.use(DEFAULT)
    if pottery.database.dialect.name == "sqlite":
        pytest.skip("SQLite has one writer; PostgreSQL locks rows.")
    await learn(pottery, OPEN)
    await released(pottery, "bob")
    async with asyncio.timeout(20):
        async with pottery.sf() as session, session.begin():
            await session.execute(select(AgentInstanceRow.id).where(AgentInstanceRow.id == pottery.synth.id).with_for_update())
            removing = asyncio.create_task(Removal(SimpleNamespace(state=SimpleNamespace()), pottery.sf)._out_of_synths("bob"))
            await asyncio.sleep(0.3)
            assert not removing.done()
        assert await removing == 1
    async with pottery.sf() as session:
        assert await session.scalar(select(func.count()).select_from(MemoryItemRow)) == 1
