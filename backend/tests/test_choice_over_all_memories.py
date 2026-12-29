"""What a person's conversation is given at its start and keeps: of all their memories, and never of anybody else's."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage
from sqlalchemy import event, insert, select, update
from test_agent_instances import instances as instances
from test_conversation_memory_copy import LONG_AGO, Conversation, clear, until
from test_conversation_memory_copy import people as people
from test_synth_memory_names import pottery as pottery

from deerflow.agents.lead_agent import prompt
from deerflow.agents.memory import database_storage
from deerflow.agents.memory.backends.deermem.deermem.core.choose import OTHERS_TOO
from deerflow.agents.middlewares.dynamic_context_middleware import DynamicContextMiddleware
from deerflow.config import app_config
from deerflow.persistence import memory_uses
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.memory_clearings import MemoryClearingPendingRow, MemoryClearingRow
from deerflow.persistence.memory_items import MemoryItemRow, same_text
from deerflow.utils.messages import SENDER_KIND_HOST, SENDER_KIND_KEY, SENDER_KIND_PERSON, SENDER_KIND_STRANGER, SENDER_KIND_UNKNOWN

pytestmark = pytest.mark.asyncio

MAIN, BAKER, GARDENER = "", "baker", "gardener"
TRAM, RYE, HEDGE = "The tram stops at the mill", "Rye bread wants a warm oven", "The hedge is cut in June"
SPARE, ORDERS, SHORT = "Bob hides the spare key", "The team counts orders on Fridays", "Alice wants the report short"
HERS, NOT_HERS = {TRAM, RYE, HEDGE}, {SPARE, ORDERS, SHORT}


def item(id_, text, agent=MAIN, *, user="alice", synth="", **values):
    made = {"category": "context", "confidence": 0.5, "revision": 1, "made_at": LONG_AGO, "used_at": LONG_AGO, "data": {"createdAt": "2026-01-05T08:00:00Z"}, "expires_at": None}
    return {"instance_id": synth, "user_id": user, "agent_name": agent, "id": id_, "text": text, "same": same_text(text), **made, **values}


async def put(shop, *items):
    async with shop.sf() as session, session.begin():
        for values in items:
            await session.execute(insert(MemoryItemRow).values(values))


async def change(shop, statement):
    async with shop.sf() as session, session.begin():
        await session.execute(statement)


def of(agent, id_=None):
    this = [MemoryItemRow.user_id == "alice", MemoryItemRow.instance_id == "", MemoryItemRow.agent_name == agent]
    return this if id_ is None else [*this, MemoryItemRow.id == id_]


@pytest.fixture(params=["middleware", "tool"])
def mode(request):
    return request.param


@pytest.fixture
def memories(people):
    """Alice's three memories, each with an item ``f0``; Bob's, a synth's, and what Alice has with that synth."""

    async def make(**settings):
        shop, _ids = await people([], **settings)
        async with shop.sf() as session, session.begin():
            if await session.get(AgentMemoryRow, shop.synth.id) is None:
                session.add(AgentMemoryRow(instance_id=shop.synth.id, epoch=1))
        hers = [item("f0", TRAM), item("f0", RYE, BAKER), item("f0", HEDGE, GARDENER)]
        others = [item("f0", SPARE, user="bob"), item("f1", SPARE + " again", BAKER, user="bob"), item("f0", ORDERS, user="", synth=shop.synth.id), item("f0", SHORT, synth=shop.synth.id)]
        await put(shop, *hers, *others)
        return shop

    return make


class Chat(Conversation):
    """A conversation of a person, whose runs can answer different senders."""

    def __init__(self, shop, agent_name=None, user_id="alice"):
        super().__init__(shop, synth=False, agent_name=agent_name)
        self.user_id, self.sender = user_id, SENDER_KIND_PERSON

    async def runtime(self, _person):
        return SimpleNamespace(context={"user_id": self.user_id, SENDER_KIND_KEY: self.sender}), None

    async def turn(self, text="Good morning", *, sender=SENDER_KIND_PERSON, user_id=None):
        """Which of the texts it has once this run has started, and whether the start changed anything."""
        self.sender, self.user_id = sender, user_id or self.user_id
        changed = await self.start(text)
        given = self.given()
        self.answer()
        return given, changed is not None

    def given(self):
        held = json.dumps([message.model_dump(mode="json") for message in self.messages if message.id and "__memory" in str(message.id)])
        return {text for text in HERS | NOT_HERS if text in held}


# ── Whose ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("agent", [None, BAKER, GARDENER, "newcomer"])
async def test_a_persons_conversation_is_given_what_all_their_memories_hold(memories, mode, agent):
    shop = await memories(mode=mode)
    chat = Chat(shop, agent)
    assert await chat.turn() == (HERS, True)
    assert chat.note["names"][:2] == [agent or MAIN, OTHERS_TOO] and not any(text in json.dumps(chat.note) for text in HERS)
    # Ids are for the host alone.
    assert "f0" not in chat.copy and "@" not in chat.copy
    assert await chat.turn() == (HERS, False)


@pytest.mark.parametrize(("sender", "all_of_them"), [(SENDER_KIND_HOST, True), (SENDER_KIND_STRANGER, False), (SENDER_KIND_UNKNOWN, False), ("someone", False)])
async def test_who_sent_the_message_decides_what_a_conversation_is_given(memories, mode, sender, all_of_them):
    shop = await memories(mode=mode)
    assert (await Chat(shop, BAKER).turn(sender=sender))[0] == (HERS if all_of_them else {RYE})


@pytest.mark.parametrize("agent", [None, BAKER])
async def test_a_strangers_message_after_the_owners_has_no_copy_of_the_other_memories(memories, mode, monkeypatch, agent):
    shop = await memories(mode=mode)
    chat, own = Chat(shop, agent), {RYE if agent else TRAM}
    assert await chat.turn() == (HERS, True) and chat.thinking()
    assert await chat.turn(sender=SENDER_KIND_STRANGER) == (own, True)
    assert chat.note["names"] == [agent or MAIN]
    assert not (HERS - own) & {text for text in HERS if text in json.dumps([message.content for message in chat.messages])}
    with monkeypatch.context() as unread:
        unread.setattr(database_storage.memory_items, "to_choose", lambda *_args, **_options: pytest.fail("It still holds"))
        assert await chat.turn(sender=SENDER_KIND_STRANGER) == (own, False)
    assert await chat.turn() == (HERS, True)


async def test_a_strangers_message_takes_the_copy_out_where_the_own_memory_is_empty(memories):
    shop = await memories()
    chat = Chat(shop, "newcomer")
    assert await chat.turn() == (HERS, True)
    assert await chat.turn(sender=SENDER_KIND_STRANGER) == (set(), True) and chat.copy is None
    assert await chat.turn(sender=SENDER_KIND_STRANGER) == (set(), False)


async def test_a_conversation_that_goes_on_for_somebody_else_keeps_nothing_of_the_first(memories):
    shop = await memories()
    chat = Chat(shop, BAKER)
    await chat.turn()
    assert await chat.turn(user_id="bob") == ({SPARE}, True)
    assert await chat.turn(user_id="alice") == (HERS, True)


async def test_no_saved_note_leads_to_anybody_elses_item(memories):
    shop = await memories()
    chat = Chat(shop, BAKER)
    await chat.turn()
    for held in chat.note["items"]:
        held[1] = held[1].partition("@")[0] + "@bob"
    chat.note["names"].append("bob")
    assert await chat.turn() == (HERS, True)


# ── The shares ─────────────────────────────────────────────────────────────


def many(agent, start, **values):
    return [item(f"{start}{number}", f"The {start} number {number} stands in the cellar", agent, **values) for number in range(200)]


async def test_a_full_memory_leaves_room_for_the_others_and_theirs_for_it(memories):
    shop = await memories(max_injection_tokens=600)
    await put(shop, *many(MAIN, "jar"), *many(BAKER, "tin"), *many(GARDENER, "pot"))
    for agent, own, others in ((None, "jar", ("tin", "pot")), (BAKER, "tin", ("jar", "pot"))):
        chat = Chat(shop, agent)
        await chat.turn()
        given = {start: chat.copy.count(f"The {start} number") for start in ("jar", "tin", "pot")}
        assert given[own] > sum(given[other] for other in others) > 3


async def test_what_fits_the_message_is_found_in_a_full_memory_of_another_agent(memories, mode):
    shop = await memories(mode=mode, max_injection_tokens=600)
    await put(shop, *many(MAIN, "jar"), *many(BAKER, "tin"))
    assert HEDGE in (await Chat(shop, BAKER).turn("When is the hedge cut?"))[0]


async def test_what_is_guaranteed_comes_from_every_memory(memories, mode):
    shop = await memories(mode=mode, max_injection_tokens=600)
    rule = "Never write prices without tax"
    await put(shop, *many(MAIN, "jar"), *many(BAKER, "tin"), item("rule", rule, GARDENER, category="correction", data={"sourceError": "net prices"}, used_at=LONG_AGO - timedelta(days=9)))
    chat = Chat(shop, BAKER)
    await chat.turn()
    assert rule in chat.copy and "avoid: net prices" in chat.copy


async def test_a_synth_in_tool_mode_is_given_nothing_beside_its_person(memories):
    shop = await memories(mode="tool")
    chat = Conversation(shop)
    await chat.start()
    assert chat.copy is None and (await Chat(shop).turn())[0] == HERS


async def test_in_tool_mode_the_prompt_says_what_a_conversation_is_given(memories, monkeypatch):
    await memories(mode="tool")
    config = app_config.get_app_config()
    assert "holds the facts that were chosen" in prompt._build_memory_tool_section(app_config=config)
    monkeypatch.setattr(database_storage, "storage_hook", lambda _memory: {})
    assert "agent facts are not injected automatically" in prompt._build_memory_tool_section(app_config=config)


# ── What happens to one of the memories ────────────────────────────────────


@pytest.mark.parametrize("what", ["corrected", "deleted", "expired", "cleared", "main cleared", "going", "all cleared"])
async def test_what_goes_in_one_memory_goes_in_every_conversation_and_the_others_go_on(memories, mode, what):
    shop = await memories(mode=mode)
    chats = {agent: Chat(shop, agent) for agent in (None, BAKER, GARDENER)}
    for chat in chats.values():
        await chat.turn()
    left = HERS - {RYE}
    if what == "corrected":
        await change(shop, update(MemoryItemRow).where(*of(BAKER, "f0")).values(text="Rye wants a hot oven"))
    elif what == "deleted":
        await change(shop, MemoryItemRow.__table__.delete().where(*of(BAKER, "f0")))
    elif what == "expired":
        await change(shop, update(MemoryItemRow).where(*of(BAKER, "f0")).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    elif what == "cleared":
        await clear(shop, BAKER)
    elif what == "main cleared":
        await clear(shop, "__default__")
        left = HERS - {TRAM}
    elif what == "going":
        await change(shop, insert(MemoryClearingPendingRow).values(token="t", user_id="alice", agent_name=BAKER, started_at=datetime.now(UTC), renews=True))
    else:
        await clear(shop)
        left = set()
    for agent, chat in chats.items():
        # The agent that is being deleted has its own memory until it is gone.
        if what == "going" and agent == BAKER:
            continue
        assert await chat.turn() == (left, True)
        assert (what == "corrected") == ("Rye wants a hot oven" in (chat.copy or ""))
        assert await chat.turn() == (left, False)


async def test_an_item_that_went_into_one_of_another_memory_is_followed_there(memories):
    shop = await memories(max_injection_tokens=300)
    chat = Chat(shop, BAKER)
    await chat.turn()
    # Full by now, with items that were used later.
    await put(shop, *many(MAIN, "jar", used_at=datetime.now(UTC)), *many(BAKER, "tin", used_at=datetime.now(UTC)))
    await change(shop, MemoryItemRow.__table__.delete().where(*of(BAKER, "f0")))
    into = "Rye bread wants a warm oven and an hour of rest"
    await put(shop, item("f9", into, GARDENER, earlier=[{"text": RYE, "until": "2026-02-01T08:00:00+00:00"}]))
    await chat.turn()
    assert into in chat.copy


@pytest.mark.parametrize("what", ["learned", "another agent", "another agent cleared"])
async def test_what_the_copy_says_nothing_of_is_no_reason_for_a_new_one(memories, what):
    shop = await memories()
    chat = Chat(shop, BAKER)
    await chat.turn()
    if what == "learned":
        await put(shop, item("f5", "The mill opens at six", GARDENER))
    elif what == "another agent":
        await put(shop, item("f5", "Tents dry in the attic", "camper"))
    else:
        await clear(shop, "camper")
    assert await chat.turn() == (HERS, False)


async def test_what_is_given_counts_as_used_in_its_own_memory(memories, monkeypatch):
    shop = await memories()
    chat = Chat(shop, BAKER)

    async def used():
        async with shop.sf() as session:
            rows = (await session.execute(select(MemoryItemRow.text, MemoryItemRow.used_at))).all()
        return {row.text for row in rows if row.used_at > LONG_AGO}

    async def seen():
        return HEDGE in await used()

    for _first in (True, False):
        await change(shop, update(MemoryItemRow).values(used_at=LONG_AGO))
        await chat.turn("When is the hedge cut?")
        await until(seen)
        assert await used() == {HEDGE}
    await change(shop, update(MemoryItemRow).values(used_at=LONG_AGO))
    monkeypatch.setattr(memory_uses.NOTES, "put", lambda _write: pytest.fail("Somebody else's message uses nothing"))
    assert (await Chat(shop, GARDENER).turn("When is the hedge cut?", sender=SENDER_KIND_STRANGER))[0] == {HEDGE}


# ── What a start costs ─────────────────────────────────────────────────────


async def test_five_memories_cost_no_more_statements_than_one(memories, monkeypatch):
    shop = await memories()
    monkeypatch.setattr(memory_uses.NOTES, "put", lambda _write: None)
    counts = []

    def noted(_connection, _cursor, statement, *_rest):
        if "memory" in statement:
            counts[-1] += 1

    for agents in ((), ("camper", "sailor")):
        if agents:
            await put(shop, *(item("f0", f"The {agent} is at the lake", agent) for agent in agents))
        chat = Chat(shop, BAKER)
        await chat.turn()
        engine = shop.backend()._storage._people.pool.engine
        event.listen(engine, "after_cursor_execute", noted)
        try:
            for again in (False, True):
                counts.append(0)
                one = chat if again else Chat(shop, BAKER)
                one.messages = [*one.messages, HumanMessage(content="Hello", id="next")]
                runtime, _ = await one.runtime(None)
                changed = await DynamicContextMiddleware(BAKER, app_config=app_config.get_app_config()).abefore_agent({"messages": one.messages}, runtime)
                assert (changed is None) is again
        finally:
            event.remove(engine, "after_cursor_execute", noted)
    assert counts[:2] == counts[2:] and max(counts) <= 4, counts


async def test_a_clearing_leaves_no_row_of_the_other_memories_touched(memories):
    shop = await memories()
    await clear(shop, BAKER)
    async with shop.sf() as session:
        left = set(await session.scalars(select(MemoryItemRow.text)))
        assert left == (HERS | NOT_HERS | {SPARE + " again"}) - {RYE}
        assert (await session.get(MemoryClearingRow, ("alice", BAKER))).cleared_at is not None
    assert (await Chat(shop, GARDENER).turn())[0] == HERS - {RYE}
