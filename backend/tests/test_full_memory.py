"""How many items a memory in the database holds, what goes when it is full, and what is refused.

A pottery's synth and a person, ann. Each rule is tried on the page, with the memory tool
and through the step that learns from a conversation, wherever it has more than one way in.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from _storage_spaces_test_support import ALICE
from pydantic import ValidationError
from sqlalchemy import insert, select, update
from test_agent_instances import instances as instances
from test_learning_step_sees_numbers import Step, fact, said
from test_learning_step_sees_numbers import run as talk
from test_people_memory_in_rows import ANN
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template
from test_people_memory_items import use as run_tool
from test_person_memory_names import DEFAULT
from test_synth_memory_names import pottery as pottery
from test_synth_memory_origin import in_a_reply

from deerflow.agents.memory import tools
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.config import DeerMemConfig
from deerflow.agents.memory.backends.deermem.deermem.core.paths import DEFAULT_AGENT_BUCKET
from deerflow.agents.memory.manager import MemoryReader
from deerflow.persistence import memory_items, memory_uses
from deerflow.persistence.memory_items import MemoryItemRow, of_bot, of_person, same_text

LONG_AGO = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
NEW, OTHER = "The new shelf is blue", "The lamp is broken"
WAYS = ("page", "tool", "learning")


def rows_of(memory, texts, **columns):
    """Items by their texts, the first one unused for the longest time."""
    return [
        {
            **memory._asdict(),
            "id": f"f{number}",
            "text": text,
            "same": same_text(text),
            "category": "context",
            "confidence": 0.9,
            "revision": 1,
            "made_at": LONG_AGO,
            "used_at": LONG_AGO + timedelta(minutes=number),
            "data": {"createdAt": "2026-01-05T08:00:00Z", "updatedAt": "2026-01-05T08:00:00Z", "title": text, "topics": [], "source": {"type": "conversation", "threadId": "old"}},
            **columns,
        }
        for number, text in enumerate(texts)
    ]


def jars(count):
    return [f"Jar {number}" for number in range(count)]


class Synth:
    """The memory of a synth, as its owner's page, a run and the learning step use it."""

    limit = None

    def __init__(self, pottery):
        self.pottery, self.memory = pottery, of_bot(pottery.synth.id)

    async def begin(self, **settings):
        await self.pottery.use(DEFAULT, **settings)
        self.model = self.pottery.backend()._llm = Step()
        assert (await self.pottery.ask("GET")).status_code == 200  # Its own row is there.
        return self

    async def fill(self, texts, **columns):
        async with self.pottery.sf() as session, session.begin():
            await session.execute(insert(MemoryItemRow), rows_of(self.memory, texts, **columns))

    async def change(self, item_id, **columns):
        async with self.pottery.sf() as session, session.begin():
            await session.execute(update(MemoryItemRow).where(MemoryItemRow.id == item_id).values(**columns))

    async def items(self):
        async with self.pottery.sf() as session:
            return {row.text: row for row in await session.scalars(select(MemoryItemRow))}

    async def page(self, text):
        response = await self.pottery.ask("POST", "/facts?answer=item", json={"content": text})
        return response.status_code, response.json().get("detail")

    async def tool(self, tool, *args):
        runtime = in_a_reply(await self.pottery.run())
        return json.loads(await asyncio.to_thread(tool.func, runtime, *args))

    async def learning(self, *texts, answer=None):
        self.model.answer = answer or (lambda shown: {"newFacts": [fact(text, **{"from": [1]}) for text in texts]})
        await talk(self.pottery, await self.pottery.run(), [said("Look at this", "alice", at=1, id="m1")])

    async def bring(self, facts):
        response = await self.pottery.ask("POST", "/import", json={"document": {"facts": facts}})
        return response.status_code, response.json()

    async def limits(self):
        shown = (await self.pottery.ask("GET", "/items")).json()
        return shown["limit"], shown["full"]


class Person(Synth):
    """The same of a person's memory, which lies in the database only where a test puts it there."""

    def __init__(self, db, process, monkeypatch):
        self.db, self.process, self.monkeypatch, self.memory = db, process, monkeypatch, of_person(ANN)

    async def begin(self, **settings):
        self.backend = self.process(**settings)
        self.monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: self.backend)
        self.model = self.backend._updater._llm = Step()
        self.own = self.backend.read_by(MemoryReader(person=True))
        self.app = self._app()
        return self

    def _app(self):
        from _router_auth_helpers import make_authed_test_app

        from app.gateway.routers import memory as memory_routes

        self.monkeypatch.setattr(memory_routes, "_resolve_memory_user_id", lambda _request: ANN)
        app = make_authed_test_app()
        app.include_router(memory_routes.router)
        return app

    async def _ask(self, method, path, **options):
        import httpx

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test") as client:
            return await client.request(method, "/api/memory" + path, **options)

    async def fill(self, texts, **columns):
        with self.db.sf.begin() as session:
            session.execute(insert(MemoryItemRow), rows_of(self.memory, texts, **columns))

    async def change(self, item_id, **columns):
        with self.db.sf.begin() as session:
            session.execute(update(MemoryItemRow).where(MemoryItemRow.id == item_id).values(**columns))

    async def items(self):
        with self.db.sf() as session:
            return {row.text: row for row in session.scalars(select(MemoryItemRow))}

    async def page(self, text):
        response = await self._ask("POST", "/facts?answer=item", json={"content": text})
        return response.status_code, response.json().get("detail")

    async def tool(self, tool, *args):
        return await asyncio.to_thread(run_tool, tool, *args)

    async def learning(self, *texts, answer=None):
        self.model.answer = answer or (lambda shown: {"newFacts": [fact(text, **{"from": [1]}) for text in texts]})
        talk = [said("Look at this", ANN, at=1, id=f"m-{texts}")]
        await asyncio.to_thread(self.backend._updater.update_memory, talk, thread_id="desk", agent_name=DEFAULT_AGENT_BUCKET, user_id=ANN)

    async def bring(self, facts):
        response = await self._ask("POST", "/import", json={"facts": facts})
        return response.status_code, response.json()

    async def limits(self):
        shown = (await self._ask("GET", "/items")).json()
        return shown["limit"], shown["full"]


async def add(memory, way, text):
    """Add one text; whether there was room."""
    if way == "page":
        status, _detail = await memory.page(text)
        return status == 201 or status == 200
    if way == "tool":
        return "fact_id" in await memory.tool(tools.memory_add_tool, text)
    await memory.learning(text)
    return text in await memory.items()


async def noted():
    """Wait for earlier notes without blocking the loop that handles their writes."""
    done = asyncio.Event()
    loop = asyncio.get_running_loop()
    memory_uses.NOTES.put(lambda: loop.call_soon_threadsafe(done.set))
    await asyncio.wait_for(done.wait(), timeout=10)


def file_of(count, **more):
    return [{"id": f"i{number}", "content": f"Pot {number}", **more} for number in range(count)]


# --- the settings ---------------------------------------------------------------------------------


def test_a_memory_in_the_database_has_defaults_of_its_own():
    files = DeerMemConfig.from_backend_config({"max_facts": None})
    assert (files.max_facts, files.guaranteed_categories, files.guaranteed_token_budget) == (100, ["correction"], 500)
    rows = files.in_rows()
    assert (rows.max_facts, rows.guaranteed_categories, rows.guaranteed_token_budget) == (5000, ["correction", "preference"], 800)
    assert (files.max_facts, files.guaranteed_token_budget) == (100, 500) and rows.in_rows() == rows


@pytest.mark.parametrize(("named", "in_files"), [(10, 10), (100, 100), (500, 500), (501, 500), (10_000, 500)])
def test_what_somebody_named_holds_in_both_and_files_hold_no_more_than_they_did(named, in_files):
    config = DeerMemConfig.from_backend_config({"max_facts": named, "guaranteed_categories": ["goal"], "guaranteed_token_budget": 500})
    rows = config.in_rows()
    assert (config.max_facts, rows.max_facts, rows.in_rows().max_facts) == (in_files, named, named)
    assert (rows.guaranteed_categories, rows.guaranteed_token_budget) == (["goal"], 500)


@pytest.mark.parametrize("named", [9, 10_001])
def test_a_limit_beyond_reason_stops_the_start(named):
    with pytest.raises(ValidationError):
        DeerMemConfig.from_backend_config({"max_facts": named})


def test_files_keep_their_limit_and_say_so(tmp_path):
    memory = DeerMem(backend_config={"storage_path": str(tmp_path)})
    assert (memory.item_limit, memory.page(user_id=ANN).limit) == (100, 100)
    memory = DeerMem(backend_config={"storage_path": str(tmp_path), "max_facts": 5000})
    assert (memory.item_limit, memory.page(user_id=ANN).limit) == (500, 500)


def test_the_policies_that_files_have_are_said_to_have_no_part_in_the_database(tmp_path, caplog):
    caplog.set_level("INFO")
    DeerMem(backend_config={"storage_path": str(tmp_path)})
    assert "eviction" not in caplog.text
    DeerMem(backend_config={"storage_path": str(tmp_path), "fact_eviction_policy": "hybrid-v1"})
    assert "fact_eviction_*" in caplog.text


def test_what_belongs_to_nobody_is_in_files_and_has_their_limit(process):
    memory = process()
    assert (memory.page(user_id=None).limit, memory.page(user_id=ANN).limit) == (100, 5000)


# --- what goes ------------------------------------------------------------------------------------


# --- a file ---------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_what_a_file_calls_typed_by_hand_is_so_again(pottery):
    memory = await Synth(pottery).begin(max_facts=10)
    facts = file_of(10, byHand=True)
    facts[4].pop("byHand")
    facts[7]["byHand"] = "yes"
    assert (await memory.bring(facts))[0] == 200
    assert {text for text, row in (await memory.items()).items() if not row.by_hand} == {"Pot 4", "Pot 7"}


def test_a_memory_in_files_keeps_the_best_of_a_large_file_as_before(tmp_path):
    memory = DeerMem(backend_config={"storage_path": str(tmp_path), "max_facts": 10})
    assert len(memory.import_memory({"facts": file_of(12)}, user_id=ANN)["facts"]) == 10


# --- what goes, and what is refused ---------------------------------------------------------------


class Rules:
    """The same for a synth and for a person."""

    @pytest.mark.asyncio
    async def test_the_page_tells_the_limit_of_the_database(self, memory):
        await memory.begin()
        assert await memory.limits() == (5000, [])

    @pytest.mark.asyncio
    @pytest.mark.parametrize("way", WAYS)
    async def test_the_longest_unused_goes_however_certain_it_is(self, memory, way):
        await memory.begin(max_facts=10)
        await memory.fill(jars(10))
        await memory.change("f0", confidence=1.0)
        await memory.change("f5", confidence=0.1)
        assert await add(memory, way, NEW)
        assert set(await memory.items()) == {*jars(10)[1:], NEW}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("way", WAYS)
    async def test_a_lowered_limit_takes_ten_more_than_a_save_adds_and_not_everything_at_once(self, memory, way):
        await memory.begin(max_facts=10)
        await memory.fill(jars(60))
        for left, text in ((50, NEW), (40, OTHER)):
            assert await add(memory, way, text)
            assert len(await memory.items()) == left
        # What is new is there, and of the old ones the latest used.
        assert set(await memory.items()) == {*jars(60)[22:], NEW, OTHER}

    @pytest.mark.asyncio
    async def test_two_learned_at_once_take_ten_more_than_two(self, memory):
        await memory.begin(max_facts=10)
        await memory.fill(jars(60))
        await memory.learning(NEW, OTHER)
        assert len(await memory.items()) == 60 + 2 - 12

    @pytest.mark.asyncio
    @pytest.mark.parametrize("way", WAYS)
    async def test_what_somebody_typed_never_goes(self, memory, way):
        await memory.begin(max_facts=10)
        await memory.fill(jars(10), by_hand=True)
        before = await memory.items()
        assert not await add(memory, way, NEW)
        assert set(await memory.items()) == set(before)
        assert (await memory.limits())[1] == [{"agent_name": None, "only_by_hand": True}]

    @pytest.mark.asyncio
    async def test_a_full_memory_refuses_with_a_code_and_its_limit(self, memory):
        await memory.begin(max_facts=10)
        await memory.fill(jars(10), by_hand=True)
        status, detail = await memory.page(NEW)
        assert (status, detail["code"], detail["limit"]) == (409, "memory_full", 10)

    @pytest.mark.asyncio
    async def test_what_somebody_typed_stays_theirs_when_a_conversation_corrects_it(self, memory):
        await memory.begin(max_facts=10)
        assert await add(memory, "page", "The kiln is lit on Mondays")
        corrected = "The kiln is lit on Fridays"
        later = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()

        def answer(shown):
            [number] = shown.facts.values()
            return {"newFacts": [fact(corrected, **{"from": [1]})], "factsToRemove": [{"id": number, "scope": "user", "reason": "corrected", "replacementFactIndex": 0}]}

        message = said("Fridays, not Mondays", "alice" if isinstance(memory, Synth) and not isinstance(memory, Person) else ANN, at=1, id="m2")
        message.additional_kwargs["accepted_at"] = later
        memory.model.answer = answer
        if isinstance(memory, Person):
            await asyncio.to_thread(memory.backend._updater.update_memory, [message], thread_id="desk", agent_name=DEFAULT_AGENT_BUCKET, user_id=ANN)
        else:
            await talk(memory.pottery, await memory.pottery.run(ALICE), [message])
        assert (await memory.items())[corrected].by_hand
        await memory.change((await memory.items())[corrected].id, used_at=LONG_AGO - timedelta(days=1))
        await memory.fill(jars(9))
        assert await add(memory, "page", NEW)
        assert corrected in await memory.items() and "Jar 0" not in await memory.items()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("policy", ["confidence", "hybrid-v1"])
    async def test_what_a_run_found_or_wanted_to_add_again_counts_as_used(self, memory, policy):
        await memory.begin(max_facts=10, fact_eviction_policy=policy)
        await memory.fill(jars(10))
        assert (await memory.tool(tools.memory_search_tool, "0"))["count"] == 1
        await noted()
        assert await memory.tool(tools.memory_add_tool, "Jar 1") == {"error": "Duplicate fact"}
        assert await add(memory, "page", NEW)
        assert set(await memory.items()) == {"Jar 0", "Jar 1", *jars(10)[3:], NEW}

    @pytest.mark.asyncio
    async def test_what_had_to_go_can_be_learned_again(self, memory):
        await memory.begin(max_facts=10)
        await memory.fill(jars(10))
        assert await add(memory, "page", NEW) and "Jar 0" not in await memory.items()
        await memory.learning("Jar 0")
        assert {"Jar 0", NEW} < set(await memory.items()) and "Jar 1" not in await memory.items()

    @pytest.mark.asyncio
    async def test_a_file_with_more_than_there_is_room_for_is_refused_whole(self, memory):
        await memory.begin(max_facts=10)
        await memory.fill(jars(3))
        status, answer = await memory.bring(file_of(11))
        assert status == 422 and (answer["detail"]["code"], answer["detail"]["limit"]) == ("memory_too_large", 10)
        assert set(await memory.items()) == set(jars(3))
        status, _answer = await memory.bring(file_of(10))
        assert status == 200 and len(await memory.items()) == 10

    @pytest.mark.asyncio
    async def test_five_thousand_is_the_most_a_file_can_bring_without_a_setting(self, memory):
        await memory.begin()
        status, answer = await memory.bring(file_of(5001))
        assert (status, answer["detail"]["limit"]) == (422, 5000) and await memory.items() == {}

    @pytest.mark.asyncio
    async def test_an_import_answers_with_what_is_then_read_and_the_same_file_writes_nothing(self, memory):
        await memory.begin(max_facts=500)
        await memory.fill(jars(2))
        old = [{"content": "Pot 1 was red", "until": "2026-01-01T00:00:00+00:00"}]
        facts = [{"id": "f1", "content": "Jar 1", "createdAt": "2026-01-05T08:00:00Z"}, *file_of(300, category="goal", confidence=1, earlier=old, createdAt="2026-01-05T08:00:00Z")]
        status, answer = await memory.bring(facts)
        assert status == 200, answer
        read = (await memory._ask("GET", "")).json() if isinstance(memory, Person) else (await memory.pottery.ask("GET")).json()
        assert answer == read and [item["content"] for item in answer["facts"]] == [item["content"] for item in facts]
        before = {text: (row.n, row.revision, row.used_at) for text, row in (await memory.items()).items()}
        status, again = await memory.bring(answer["facts"])
        assert status == 200 and again["revision"] == answer["revision"]
        assert {text: (row.n, row.revision, row.used_at) for text, row in (await memory.items()).items()} == before

    @pytest.mark.asyncio
    @pytest.mark.parametrize("way", ["added again", "changed", "changed by a run", "learned"])
    async def test_an_item_that_loses_its_end_needs_room_like_a_new_one(self, memory, monkeypatch, way):
        await memory.begin(max_facts=10)
        await memory.fill(jars(11))
        await memory.change("f10", expires_at=SOON)
        monkeypatch.setattr(memory_items, "_columns", lasting)
        assert await keep(memory, way) in (200, 201, None)
        assert set(await memory.items()) == {*jars(11)[1:10], KEPT[way]}
        assert (await memory.items())[KEPT[way]].expires_at is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize("way", ["added again", "changed", "changed by a run", "learned"])
    async def test_an_item_keeps_its_end_and_all_it_says_if_nothing_may_go_for_it(self, memory, monkeypatch, way):
        await memory.begin(max_facts=10)
        await memory.fill(jars(11), by_hand=True)
        await memory.change("f10", expires_at=SOON, by_hand=False)
        monkeypatch.setattr(memory_items, "_columns", lasting)
        status = await keep(memory, way)
        items = await memory.items()
        assert len(items) == 11 and sum(row.expires_at is None for row in items.values()) == 10
        [kept] = (row for row in items.values() if row.id == "f10")
        assert kept.expires_at == SOON
        if way == "changed by a run":
            assert "full" in status
        elif way != "learned":
            assert (status[0], status[1]["code"], status[1]["limit"]) == (409, "memory_full", 10)
        if way != "learned":
            assert (kept.text, kept.by_hand, kept.revision) == ("Jar 10", False, 1)


KEPT = {"added again": "Jar 10", "changed": "Jar 10 is chipped", "changed by a run": "Jar 10 is chipped", "learned": "Jar 10"}
SOON = datetime(2090, 1, 1, tzinfo=UTC)
stored_as = memory_items._columns


def lasting(item, at, host):
    """As if every item that is written had no end."""
    return {**stored_as(item, at, host), "expires_at": None}


async def keep(memory, way):
    if way == "added again":
        status, detail = await memory.page("Jar 10")
    elif way == "changed":
        path, change = "/facts/f10?answer=item", {"json": {"content": KEPT[way]}}
        response = await (memory._ask("PATCH", path, **change) if isinstance(memory, Person) else memory.pottery.ask("PATCH", path, **change))
        status, detail = response.status_code, response.json().get("detail")
    elif way == "changed by a run":
        return (await memory.tool(tools.memory_update_tool, "f10", KEPT[way])).get("error")
    else:
        return await memory.learning("Jar 10")
    return status if detail is None else (status, detail)


@pytest.mark.asyncio
@pytest.mark.parametrize("short_source", [True, False])
@pytest.mark.parametrize("protected", [True, False])
async def test_merging_into_another_memory_needs_room_there(db, process, monkeypatch, short_source, protected):
    memory = await Person(db, process, monkeypatch).begin(max_facts=10)
    await memory.fill(jars(11), by_hand=protected)
    await memory.change("f10", expires_at=SOON, by_hand=False)
    with db.sf.begin() as session:
        session.execute(insert(MemoryItemRow), rows_of(of_person(ANN, "baker"), ["Cake"], expires_at=SOON if short_source else None))
    before = db.rows()
    answer = await memory._ask("PATCH", "/facts/f0?answer=item&agent_name=baker", json={"content": "Jar 10"})
    if protected:
        assert answer.status_code == 409 and answer.json()["detail"]["code"] == "memory_full"
        assert db.rows() == before
    else:
        assert answer.status_code == 200
        kept = await memory.items()
        assert set(kept) == set(jars(11)[1:])
        assert kept["Jar 10"].expires_at is None


@pytest.mark.asyncio
async def test_merging_into_a_lasting_item_under_a_lowered_limit_drops_no_other_item(db, process, monkeypatch):
    memory = await Person(db, process, monkeypatch).begin(max_facts=10)
    await memory.fill(jars(12))
    await memory.change("f11", expires_at=SOON)
    answer = await memory._ask("PATCH", "/facts/f11?answer=item", json={"content": "Jar 10"})
    assert answer.status_code == 200
    assert set(await memory.items()) == set(jars(11))


class TestSynth(Rules):
    @pytest.fixture
    def memory(self, pottery):
        return Synth(pottery)


class TestPerson(Rules):
    @pytest.fixture
    def memory(self, db, process, monkeypatch):
        return Person(db, process, monkeypatch)
