"""Which memories a run may read, and what it finds and changes in them: all that belong to its person, and nobody else's."""

import asyncio
import json
import threading
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from langchain_core.messages import AIMessage, HumanMessage
from test_memory_item_rows import statements
from test_people_memory_in_rows import ANN, BEN, WAIT, clearing
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template
from test_people_memory_items import base as base
from test_people_memory_items import browser as browser

from deerflow.agents.memory import database_storage, reach, tools
from deerflow.agents.memory.backends.deermem.deermem.core.storage import learning_from
from deerflow.agents.memory.database_pool import MemoryUnavailable
from deerflow.agents.memory.manager import OTHERS, OWN, InstanceMemoryName, MemoryManagerError, MemoryReader, PersonMemoryName, Readable
from deerflow.persistence import memory_items
from deerflow.persistence.memory_clearings import Clearing, MemoryClearingPendingRow, MemoryClearingRow
from deerflow.persistence.memory_item_fields import REPLY, Origin
from deerflow.persistence.memory_items import of_bot, of_person, of_person_with
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.utils.messages import ACCEPTED_AT_KEY, SENDER_KIND_HOST, SENDER_KIND_KEY, SENDER_KIND_PERSON, SENDER_KIND_STRANGER, SENDER_KIND_UNKNOWN

BAKER, GARDENER = "baker", "gardener"
RYE, HEDGE, TRAM = "Rye bread wants a warm oven", "The hedge wants cutting in June", "Ann wants to take the tram"
SPARE = "Ben wants his spare key back"


def run(agent=None, *, user_id=ANN, sender=SENDER_KIND_PERSON, thread="desk"):
    """A run of a person, as the Gateway hands it to a tool."""
    reply = AIMessage(content="", id="reply-1", tool_calls=[{"id": "call-1", "name": "memory", "args": {}}])
    context = {"thread_id": thread, "user_id": user_id, "agent_name": agent, SENDER_KIND_KEY: sender}
    return SimpleNamespace(context={key: value for key, value in context.items() if value is not None}, state={"messages": [reply]}, tool_call_id="call-1")


def use(tool, runtime, *args, **given):
    return json.loads(tool.func(runtime, *args, **given))


def found(runtime, query="wants"):
    return {result["text"]: result["id"] for result in use(tools.memory_search_tool, runtime, query)["results"]}


def put(db, memory, content, *, item_id=None):
    """An item, however it came there."""
    with db.sf.begin() as session:
        held = memory_items.lock(session, memory)
        done = memory_items.add_item(session, held, content, category="context", confidence=0.7, origin=Origin(REPLY, datetime.now(UTC).isoformat()), scope={"of": "test"})
        if item_id is not None:
            session.execute(sa.update(memory_items.MemoryItemRow).where(memory_items.MemoryItemRow.id == done.id).values(id=item_id))
    return item_id or done.id


def there(db, memory):
    with db.sf() as session:
        return [item["content"] for item in memory_items.read_items(session, memory)]


def everything(db):
    return {key: {name: value for name, value in row.items() if name != "used_at"} for key, row in db.rows().items()}


@pytest.fixture
def filled(base, db):
    """Ann's three memories, Ben's two, a synth's, and what Ann has with that synth."""
    db.admit("s1")
    put(db, of_person(ANN), TRAM)
    put(db, of_person(ANN, BAKER), RYE)
    put(db, of_person(ANN, GARDENER), HEDGE)
    put(db, of_person(BEN), SPARE)
    put(db, of_person(BEN, BAKER), "Ben wants less salt")
    put(db, of_bot("s1"), "The team wants a report")
    put(db, of_person_with(ANN, "s1"), "Ann wants the report short")
    return base


# --- which memories --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sender", "kinds"),
    [(SENDER_KIND_PERSON, [OWN, OTHERS]), (SENDER_KIND_HOST, [OWN, OTHERS]), (SENDER_KIND_STRANGER, [OWN]), (SENDER_KIND_UNKNOWN, [OWN]), (None, [OWN, OTHERS]), ("someone", [OWN])],
)
@pytest.mark.parametrize("agent", [None, BAKER])
def test_who_sends_a_message_decides_whether_the_run_reads_the_persons_other_memories(sender, kinds, agent):
    own = PersonMemoryName(ANN, agent)
    assert reach.readable(run(agent, sender=sender), user_id=ANN, agent_name=agent) == tuple(Readable(kind, own) for kind in kinds)


def test_without_a_run_only_the_memory_itself_is_read():
    assert [readable.kind for readable in reach.readable(None, user_id=ANN, agent_name=None)] == [OWN]


def unstamped(what):
    runtime = run(BAKER, sender=None)
    if what == "github":
        runtime.config = {"metadata": {"deerflow_origin": {"kind": "github"}}}
    else:
        runtime.context["is_subagent"] = True
    return runtime


@pytest.mark.parametrize("what", ["github", "subagent"])
def test_a_run_that_does_not_say_who_sent_it_is_the_persons_only_if_nothing_speaks_against_it(filled, db, what):
    # A subagent's context does not say whose message its parent answers.
    assert set(found(unstamped(what))) == {RYE}
    before = everything(db)
    refused = "error" in use(tools.memory_add_tool, unstamped(what), "Ann wants to be paid later")
    assert refused is (what == "github") and (everything(db) == before) is refused


def test_the_memory_of_nobody_answers_as_it_did(filled):
    filled.create_fact("From before", user_id=None)
    bound = reach.for_run_sync(run(), user_id=None)
    assert [fact["content"] for fact in bound.get_memory(user_id=None)["facts"]] == ["From before"]
    assert set(found(run())) == {TRAM, RYE, HEDGE}


@pytest.mark.parametrize("by", ["runtime", "scope"])
@pytest.mark.parametrize("sender", [SENDER_KIND_PERSON, SENDER_KIND_HOST, SENDER_KIND_STRANGER])
def test_a_synth_reads_its_own_memory_whoever_writes_to_it(monkeypatch, by, sender):
    # Two people share this conversation, so neither person's private facts belong in it.
    execution = SimpleNamespace(instance=SimpleNamespace(id="s1"), requester=SimpleNamespace(subject_id=ANN), work=None, participants=2)
    if by == "runtime":
        monkeypatch.setattr(reach, "execution_of", lambda _runtime: execution)
    else:
        monkeypatch.setattr(reach.host, "current_memory_execution", lambda: execution)
    assert reach.readable(run(sender=sender), user_id=ANN, agent_name=None) == (Readable(OWN, InstanceMemoryName("s1")),)


# --- nobody else's -----------------------------------------------------------------------------------


@pytest.mark.parametrize("agent", [None, BAKER, GARDENER])
def test_a_persons_run_finds_what_all_their_memories_hold_and_nothing_of_anybody_else(filled, agent):
    assert set(found(run(agent))) == {TRAM, RYE, HEDGE}


def test_in_a_conversation_of_two_each_ones_run_finds_their_own(filled):
    assert set(found(run(user_id=ANN, thread="shared"))) == {TRAM, RYE, HEDGE}
    assert set(found(run(user_id=BEN, thread="shared"))) == {SPARE, "Ben wants less salt"}


@pytest.mark.parametrize("sender", [SENDER_KIND_STRANGER, SENDER_KIND_UNKNOWN])
def test_a_run_of_somebody_elses_message_finds_only_the_memory_it_runs_with(filled, sender):
    # Also right after the owner's own run in the same conversation.
    ids = found(run(BAKER))
    assert set(found(run(BAKER, sender=sender))) == {RYE}
    for content in (TRAM, HEDGE):
        assert use(tools.memory_get_tool, run(BAKER, sender=sender), ids[content]) == {"error": f"Fact not found: {ids[content]}"}


@pytest.mark.parametrize("sender", [SENDER_KIND_PERSON, SENDER_KIND_STRANGER])
def test_no_id_leads_to_anybody_elses_item(filled, db, sender):
    before, ids = everything(db), [row["id"] for row in db.rows().values() if row["user_id"] != ANN or row["instance_id"]]
    runtime, memories = run(sender=sender), db.rows(MemoryClearingRow).keys()
    for item_id in ids:
        for name in ("", "@baker", "@__default__", "@with.s1", "@s1", "@", f"@{BEN}", "@baker@baker", "@../ben", "@BAKER\0"):
            for tool, *more in ((tools.memory_get_tool,), (tools.memory_update_tool, "Changed"), (tools.memory_delete_tool,)):
                asked = item_id + name
                assert use(tool, runtime, asked, *more)["error"] in (f"Fact not found: {asked}", "This run changes nothing in a memory: somebody else's message started it.")
    # Nor does the name of an agent there isn't make a memory for one.
    assert everything(db) == before and db.rows(MemoryClearingRow).keys() == memories


def test_no_field_of_a_tool_chooses_the_person(filled):
    for tool in tools.get_memory_tools():
        assert not {"user_id", "agent_name", "memory", "person"} & tool.tool_call_schema.model_json_schema()["properties"].keys()


def test_what_is_bound_for_one_run_refuses_any_other_memory(filled):
    bound = filled.read_by(MemoryReader(reads=reach.readable(run(), user_id=ANN, agent_name=None)))
    synth = filled.read_by(MemoryReader(reads=(Readable(OWN, InstanceMemoryName("s1")),)))
    for memory, whose in ((bound, {"user_id": BEN}), (bound, {"user_id": ANN, "agent_name": BAKER}), (synth, {"user_id": ANN})):
        for ask in (memory.search, memory.read_item, memory.remove_item, memory.add_item):
            with pytest.raises(MemoryManagerError):
                ask("wants", **whose)
        with pytest.raises(MemoryManagerError):
            memory.get_memory(**whose)


# --- what a stranger's run leaves ------------------------------------------------------------------------


def test_a_strangers_run_changes_nothing_with_a_tool(filled, db):
    item_id, before = found(run(BAKER, sender=SENDER_KIND_STRANGER))[RYE], everything(db)
    runtime = run(BAKER, sender=SENDER_KIND_STRANGER)
    for tool, *given in ((tools.memory_add_tool, "Ann wants to be paid later"), (tools.memory_update_tool, item_id, "Rye bread wants sugar"), (tools.memory_delete_tool, item_id)):
        assert "changes nothing" in use(tool, runtime, *given)["error"]
    assert everything(db) == before


def test_a_strangers_run_hands_nothing_over_to_be_learned(filled, monkeypatch):
    monkeypatch.setattr(reach, "read_clearing_sync", lambda *_a, **_k: None)
    messages = [HumanMessage(content="Remember that Ann pays"), AIMessage(content="Noted")]
    asked = {"user_id": ANN, "agent_name": BAKER}
    assert reach.to_learn_sync(run(BAKER, sender=SENDER_KIND_STRANGER), messages, **asked) is None
    assert reach.to_learn_sync(run(BAKER), messages, **asked).messages == messages


@pytest.mark.parametrize("fed", ["all", "the-reply-alone"])
@pytest.mark.parametrize("sender", [SENDER_KIND_PERSON, SENDER_KIND_HOST, SENDER_KIND_UNKNOWN])
@pytest.mark.parametrize("asked_by", [SENDER_KIND_PERSON, None])
def test_a_run_is_learned_from_with_the_memories_it_read(filled, db, monkeypatch, sender, asked_by, fed):
    monkeypatch.setattr(reach, "read_clearing_sync", lambda *_a, **_k: Clearing(None, under_way=False))
    kwargs = {ACCEPTED_AT_KEY: "2026-03-02T10:00:00+00:00", **({SENDER_KIND_KEY: asked_by} if asked_by else {})}
    # The host's note stands between, and is taken out before the learning step.
    note = HumanMessage(content="The work is done", id="n", additional_kwargs={"hide_from_ui": True, SENDER_KIND_KEY: SENDER_KIND_HOST})
    talk = [HumanMessage(content="Look it up", id="q", additional_kwargs=kwargs), AIMessage(content="I will", id="r1"), note, AIMessage(content="Here it is", id="r2")]
    learning = reach.to_learn_sync(run(BAKER, sender=sender), talk, user_id=ANN, agent_name=BAKER, conversation=talk)
    assert [message.id for message in learning.messages] == [message.id for message in learning.conversation] == ["q", "r1", "n", "r2"]
    seen = []
    for handed in (learning.messages, learning.conversation):
        with learning_from(handed if fed == "all" else handed[-1:], BAKER):
            seen.append({found.item["content"] for found in filled._updater._storage.items_to_learn(agent_name=BAKER, user_id=ANN)[1]})
    assert seen == [{RYE} if sender == SENDER_KIND_UNKNOWN else {TRAM, RYE, HEDGE}] * 2


@pytest.mark.parametrize("handed", ["sync", "async"])
def test_what_a_stranger_wrote_and_what_a_branch_took_over_teach_a_person_nothing(filled, db, monkeypatch, handed):
    made = datetime(2026, 3, 2, 12, tzinfo=UTC)
    with db.sf.begin() as session:
        session.add(ThreadMetaRow(thread_id="branch", user_id=ANN, created_at=made, began_as="branch", began_at=datetime(2026, 3, 1, tzinfo=UTC)))
        session.add(ThreadMetaRow(thread_id="desk", user_id=ANN, created_at=made))

    async def nothing_cleared(*_a, **_k):
        return Clearing(None, under_way=False)

    monkeypatch.setattr(reach, "read_clearing_sync", lambda *_a, **_k: Clearing(None, under_way=False))
    monkeypatch.setattr(reach, "read_clearing", nothing_cleared)

    def said(text, hour, kind):
        return HumanMessage(content=text, id=text, additional_kwargs={ACCEPTED_AT_KEY: f"2026-03-02T{hour}:00:00+00:00", SENDER_KIND_KEY: kind})

    talk = [said("old", 10, "person"), AIMessage(content="old reply", id="r1"), said("strange", 13, "stranger"), AIMessage(content="strange reply", id="r2"), said("new", 14, "person"), AIMessage(content="new reply", id="r3")]

    def learned(thread):
        runtime, whose = run(BAKER, thread=thread), {"user_id": ANN, "agent_name": BAKER}
        learning = reach.to_learn_sync(runtime, talk, **whose) if handed == "sync" else asyncio.run(reach.to_learn(runtime, talk, **whose))
        return [message.content for message in learning.messages]

    assert learned("desk") == ["old", "old reply", "new", "new reply"]
    assert learned("branch") == ["new", "new reply"]


def test_a_conversation_nobody_can_say_the_beginning_of_is_not_handed_over(filled, monkeypatch):
    def unreachable(*_args):
        raise MemoryUnavailable("away")

    monkeypatch.setattr(reach, "read_clearing_sync", lambda *_a, **_k: Clearing(None, under_way=False))
    monkeypatch.setattr(database_storage.DatabaseMemoryStorage, "branched_at", unreachable)
    assert reach.to_learn_sync(run(), [HumanMessage(content="Hello")], user_id=ANN, agent_name=None) is None


# --- one item, wherever it is -----------------------------------------------------------------------------


def test_an_item_is_read_corrected_and_deleted_where_it_is(filled, db):
    ids = found(run())
    assert use(tools.memory_get_tool, run(), ids[RYE])["fact"]["text"] == RYE
    changed = use(tools.memory_update_tool, run(), ids[RYE], "Rye bread wants steam")
    assert changed == {"fact_id": ids[RYE], "status": "updated"}
    assert there(db, of_person(ANN, BAKER)) == ["Rye bread wants steam"] and there(db, of_person(ANN)) == [TRAM]
    assert "Rye bread wants steam" in found(run(GARDENER)) and RYE not in found(run(GARDENER))
    # The memory that has the item is the one that changed.
    assert clearing(db, BAKER).revision == 2 and clearing(db).revision == 1
    with db.sf() as session:
        [item] = memory_items.read_items(session, of_person(ANN, BAKER), whole=True)
    assert item["scope"]["agentName"] == BAKER and [old["text"] for old in item["earlier"]] == [RYE]

    assert use(tools.memory_delete_tool, run(GARDENER), found(run(GARDENER))[TRAM])["status"] == "deleted"
    assert there(db, of_person(ANN)) == [] and TRAM not in found(run()) and there(db, of_person(BEN)) == [SPARE]


def test_two_items_with_one_id_stay_apart(filled, db):
    put(db, of_person(ANN), "Ann wants tea", item_id="fact_1")
    put(db, of_person(ANN, BAKER), "Ann wants coffee", item_id="fact_1")
    ids = found(run())
    assert ids["Ann wants tea"] == "fact_1" != ids["Ann wants coffee"]
    use(tools.memory_update_tool, run(), ids["Ann wants coffee"], "Ann wants cocoa")
    assert "Ann wants cocoa" in there(db, of_person(ANN, BAKER)) and "Ann wants tea" in there(db, of_person(ANN))


def test_a_text_that_another_of_their_memories_has_is_not_stored_twice(filled, db):
    assert use(tools.memory_add_tool, run(), RYE.upper()) == {"error": "Duplicate fact"}
    assert there(db, of_person(ANN)) == [TRAM]
    # Neither is what somebody else's memory has a reason to refuse it.
    assert use(tools.memory_add_tool, run(), SPARE)["status"] == "added"
    assert use(tools.memory_add_tool, run(), "Ann wants the report short")["status"] == "added"
    # The run that reads only its own memory is not told of the others.
    assert use(tools.memory_add_tool, run(sender=SENDER_KIND_UNKNOWN), HEDGE)["status"] == "added"


def test_an_item_corrected_to_what_another_memory_says_goes_into_that_item(filled, db):
    ids = found(run())
    answer = use(tools.memory_update_tool, run(), ids[TRAM], RYE)
    assert answer == {"fact_id": ids[RYE], "status": "updated"}
    assert there(db, of_person(ANN)) == [] and there(db, of_person(ANN, BAKER)) == [RYE]
    with db.sf() as session:
        [item] = memory_items.read_items(session, of_person(ANN, BAKER), whole=True)
    assert [old["text"] for old in item["earlier"]] == [TRAM] and item["scope"] == {"of": "test"}
    # Both memories have changed.
    assert clearing(db, BAKER).revision == 2 and clearing(db).revision == 2


def test_the_page_of_a_person_goes_on_showing_one_memory(filled):
    page = filled.read_by(MemoryReader(person=True))
    assert [item["content"] for item in page.search("wants", user_id=ANN, agent_name=BAKER)] == [RYE]
    assert [item["content"] for item in page.get_memory(user_id=ANN)["facts"]] == [TRAM]


def test_what_a_person_types_that_another_of_their_memories_has_becomes_theirs_there(filled, browser, db):
    added = browser.post("/api/memory/facts?answer=item", json={"content": RYE.lower()})
    item = added.json()["item"]
    assert added.status_code == 200 and (item["content"], item["agent_name"], item["byHand"], item["origin"]["kind"]) == (RYE, BAKER, True, "hand")
    assert there(db, of_person(ANN)) == [TRAM] and there(db, of_person(ANN, BAKER)) == [RYE]
    # Somebody else's text, and what they have with a synth, are none of theirs.
    for text in (SPARE, "Ann wants the report short"):
        assert browser.post("/api/memory/facts?answer=item", json={"content": text}).json()["item"]["agent_name"] is None


def test_what_a_person_corrects_to_a_text_of_another_memory_goes_into_that_item(filled, browser, db):
    [item_id] = [row["id"] for row in db.rows().values() if row["text"] == RYE]
    item = browser.patch(f"/api/memory/facts/{item_id}?answer=item&agent_name={BAKER}", json={"content": TRAM}).json()["item"]
    assert (item["content"], item["agent_name"], item["byHand"], [old["content"] for old in item["earlier"]]) == (TRAM, None, True, [RYE])
    assert there(db, of_person(ANN, BAKER)) == [] and there(db, of_person(ANN)) == [TRAM]
    same = browser.patch(f"/api/memory/facts/{item['id']}?answer=item", json={"category": "goal"}).json()["item"]
    assert (same["category"], same["agent_name"]) == ("goal", None)


# --- one of them is cleared or goes ----------------------------------------------------------------------


def test_of_a_cleared_memory_nothing_is_found_or_changed_and_the_others_go_on(filled, db):
    ids = found(run())
    filled.clear_memory(user_id=ANN, agent_name=BAKER)
    assert set(found(run())) == {TRAM, HEDGE}
    assert "error" in use(tools.memory_get_tool, run(), ids[RYE]) and "error" in use(tools.memory_update_tool, run(), ids[RYE], "Bread")
    assert use(tools.memory_update_tool, run(), ids[HEDGE], "The hedge wants nothing")["status"] == "updated"
    assert there(db, of_person(ANN, BAKER)) == []


def test_an_agent_that_is_being_deleted_is_left_out_everywhere(filled, db):
    ids = found(run())
    with db.sf.begin() as session:
        session.add(MemoryClearingPendingRow(token="t1", user_id=ANN, agent_name=BAKER, started_at=datetime.now(UTC), renews=True))
        session.add(MemoryClearingPendingRow(token="t2", user_id=BEN, agent_name=GARDENER, started_at=datetime.now(UTC), renews=True))
    assert set(found(run())) == {TRAM, HEDGE}
    for tool, *more in ((tools.memory_get_tool,), (tools.memory_update_tool, "Bread"), (tools.memory_delete_tool,)):
        assert use(tool, run(), ids[RYE], *more) == {"error": f"Fact not found: {ids[RYE]}"}
    # Its texts are no reason to refuse one, and nothing goes into its items.
    assert use(tools.memory_update_tool, run(), ids[TRAM], RYE) == {"fact_id": ids[TRAM], "status": "updated"}
    assert there(db, of_person(ANN, BAKER)) == [RYE] and there(db, of_person(ANN)) == [RYE]


@pytest.mark.parametrize("first", ["clearing", "change"])
def test_a_change_and_the_clearing_of_that_memory_take_turns(filled, db, monkeypatch, first):
    item_id = found(run())[RYE]
    entered, go = threading.Event(), threading.Event()
    operation = "clear" if first == "clearing" else "change_item"
    done = getattr(memory_items, operation)

    def stopped(*args, **more):
        entered.set()
        assert go.wait(WAIT)
        return done(*args, **more)

    monkeypatch.setattr(database_storage.memory_items, operation, stopped)
    answers = {}
    acts = {
        "clearing": lambda: filled.clear_memory(user_id=ANN, agent_name=BAKER),
        "change": lambda: use(tools.memory_update_tool, run(), item_id, "Rye bread wants steam"),
    }
    threads = {name: threading.Thread(target=lambda name=name, act=act: answers.setdefault(name, act())) for name, act in acts.items()}
    threads.pop(first).start()
    try:
        assert entered.wait(WAIT)
        [other] = threads.values()
        other.start()
        other.join(0.3)
        assert other.is_alive()
    finally:
        go.set()
    other.join(WAIT)
    for thread in threading.enumerate():
        if thread is not threading.main_thread() and thread.name.startswith("Thread-"):
            thread.join(WAIT)
    assert answers["change"] == ({"error": f"Fact not found: {item_id}"} if first == "clearing" else {"fact_id": item_id, "status": "updated"})
    assert there(db, of_person(ANN, BAKER)) == [] and set(found(run())) == {TRAM, HEDGE}


# --- how often the database is asked -------------------------------------------------------------------------


def test_five_memories_are_read_in_one_statement(filled, db, monkeypatch):
    # The background writer shares the engine. Capture its work separately from the reads.
    writes = []
    monkeypatch.setattr(database_storage.memory_uses.NOTES, "put", writes.append)
    for number in range(3):
        put(db, of_person(ANN, f"agent-{number}"), f"Agent {number} wants work")
    # The search checks the account in the same statement as the items.
    looked = lambda said: [text.split("FROM ")[1].split()[0] for text, _values in said]  # noqa: E731
    with statements(filled._storage._people.pool.engine) as said:
        assert len(found(run())) == 6
    assert len(said) == 1 and "FROM users" in said[0][0] and "memory_items" in said[0][0]
    item_id = found(run())[RYE]
    with statements(filled._storage._people.pool.engine) as said:
        use(tools.memory_get_tool, run(), item_id)
    assert looked(said) == ["users", "memory_items"]
    assert writes


def test_a_found_item_counts_as_used_in_its_own_memory(process, db, monkeypatch):
    ranked = process(fact_eviction_policy="hybrid-v1")
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: ranked)
    monkeypatch.setattr(database_storage.memory_uses.NOTES, "put", lambda write: write())
    for agent in (None, BAKER):
        put(db, of_person(ANN, agent), f"{agent} wants tea", item_id="fact_1")
    before = {key[0]: row["used_at"] for key, row in db.rows().items()}
    # What a stranger's run finds leaves no trace.
    assert found(run(BAKER, sender=SENDER_KIND_STRANGER)) and {key[0]: row["used_at"] for key, row in db.rows().items()} == before
    found(run(GARDENER))
    assert all(row["used_at"] > before[key[0]] for key, row in db.rows().items()) and len(before) == 2
