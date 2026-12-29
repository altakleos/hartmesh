"""One question to several memories that mem0 keeps.

The pottery of ``test_synth_memory_names``: Alice asks her main chat, her agent "tides" and her
synth "Kiln", which Bob works with too. mem0 is the stand-in.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import threading
from types import SimpleNamespace

import httpx
import pytest
from _storage_spaces_test_support import ALICE, BOB
from test_agent_instances import create, owned_by
from test_agent_instances import instances as instances
from test_person_memory_names import MEM0
from test_synth_memory_names import pottery as pottery

from app.gateway.routers import memory as memory_routes
from deerflow.agent_instances import memory_search
from deerflow.agent_instances.memory import InstanceMemory
from deerflow.agent_instances.memory_search import MemorySearchRefused, search_memories
from deerflow.agents.memory import InstanceMemoryName, MemoryReadError, PersonMemoryName, reach
from deerflow.agents.memory.backends.deermem.deer_mem import _resolve_agent_name
from deerflow.agents.memory.backends.deermem.deermem.core.paths import validate_agent_name
from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
from deerflow.config.paths import make_safe_user_id
from deerflow.persistence.memory_clearings import MemoryClearings

pytestmark = pytest.mark.asyncio
MAIN, TIDES = PersonMemoryName("alice"), PersonMemoryName("alice", "tides")
QUESTION = "kiln glaze"


async def asked(pottery, names, query=QUESTION, top_k=10, **options):
    return await asyncio.wait_for(search_memories(pottery.agents, query, names, top_k, actor=ALICE, **options), 20)


def searches(pottery):
    return [body for _params, body in pottery.standin.requests("POST", "/v3/memories/search/")]


def said(answer):
    return [(result["content"], result["memory"]) for result in answer]


async def filled(pottery, **config):
    """A fact in each of the three memories; the synth's matches best, the other two equally."""
    await pottery.use(MEM0, **config)
    synth = InstanceMemoryName(pottery.synth.id)
    pottery.standin.seed("The glaze is in the shed", user_id="alice")
    pottery.standin.seed("The kiln door sticks", user_id="alice.agent.tides.0")
    pottery.standin.seed("The kiln wants a slow glaze", user_id=pottery.named(1))
    pottery.standin.calls.clear()  # Building the backend asks once.
    return synth


async def test_one_search_answers_with_one_ranked_list_in_any_order_of_the_names(pottery):
    synth = await filled(pottery)
    pottery.standin.records[-1]["metadata"] = pottery.standin.records[0]["metadata"] = {"source": "chat-7"}
    names = [MAIN, TIDES, synth]
    answer = await asked(pottery, names)
    assert said(answer) == [("The kiln wants a slow glaze", synth), ("The glaze is in the shed", MAIN), ("The kiln door sticks", TIDES)]
    assert [result.get("source") for result in answer] == [None, "chat-7", ""]
    assert "source" not in answer[0]
    for order in itertools.permutations(names):
        assert await asked(pottery, list(order)) == answer
    expected = {"user_id": {"in": sorted(["alice", "alice.agent.tides.0", pottery.named(1)])}}
    assert [body["filters"] for body in searches(pottery)] == [expected] * 7
    assert len(pottery.standin.calls) == 7 and pottery.standin.rejected == []


async def test_a_single_name_is_sent_as_it_is_and_the_main_chat_alone_reads_no_agent(pottery):
    await filled(pottery)
    assert said(await asked(pottery, [MAIN])) == [("The glaze is in the shed", MAIN)]
    assert [body["filters"] for body in searches(pottery)] == [{"user_id": "alice"}]


async def test_spellings_of_one_memory_count_once_under_the_first(pottery):
    synth = await filled(pottery)
    upper, bucket = PersonMemoryName("alice", "Tides"), PersonMemoryName("alice", "__default__")
    again = InstanceMemoryName(synth.instance_id, 9)
    answer = await asked(pottery, [upper, bucket, again, TIDES, MAIN, synth])
    assert [result["memory"] for result in answer] == [again, bucket, upper]
    assert all(result["memory"] is name for result, name in zip(answer, (again, bucket, upper)))
    assert len(searches(pottery)[0]["filters"]["user_id"]["in"]) == 3


async def test_what_was_written_under_one_spelling_is_read_and_cleared_under_another(pottery):
    await pottery.use(MEM0)
    pottery.app.include_router(memory_routes.router)
    [question, answer] = pottery.turn("The kiln wants a slow glaze", "alice")
    runtime = SimpleNamespace(context={"thread_id": "desk", "user_id": "alice", "agent_name": "Tides"})
    await MemoryMiddleware(agent_name="Tides").aafter_agent({"messages": [question, answer]}, runtime)
    upper = PersonMemoryName("alice", "TIDES")
    assert ("The kiln wants a slow glaze", upper) in said(await asked(pottery, [upper]))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=pottery.app), base_url="http://test", cookies={"access_token": "fixture"}) as browser:
        read = await browser.get("/api/memory", params={"agent_name": "tIdEs"})
        assert "The kiln wants a slow glaze" in [fact["content"] for fact in read.json()["facts"]]
        assert (await browser.delete("/api/memory", params={"agent_name": "tiDES"})).status_code == 200
    assert await asked(pottery, [upper]) == [] == await asked(pottery, [TIDES])
    assert pottery.standin.records == []


async def test_after_a_clearing_nothing_from_before_is_found(pottery):
    synth = await filled(pottery)
    await pottery.clear()
    for agent in (None, "tides"):
        await MemoryClearings(pottery.sf).renew("alice", agent)
    # Whatever number a caller puts on a name, the present one is asked.
    names = [PersonMemoryName("alice", None, 0), PersonMemoryName("alice", "tides", 0), InstanceMemoryName(synth.instance_id, 1)]
    pottery.standin.seed("The kiln glaze of before", user_id="alice")
    pottery.standin.seed("The kiln glaze of before", user_id="alice.agent.tides.0")
    pottery.standin.seed("The kiln glaze of before", user_id=pottery.named(1))
    assert await asked(pottery, names) == []
    pottery.standin.seed("A new glaze", user_id=pottery.named(2))
    assert said(await asked(pottery, names)) == [("A new glaze", names[2])]


async def test_after_clearings_through_the_products_routes_only_the_present_names_are_asked(pottery):
    synth = await filled(pottery)
    pottery.app.include_router(memory_routes.router)
    await pottery.clear()  # The synth's page.
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=pottery.app), base_url="http://test", cookies={"access_token": "fixture"}) as browser:
        # The agent's memory alone, and then all of the person's.
        for params in ({"agent_name": "tides"}, {}):
            cleared = await browser.delete("/api/memory", params=params)
            assert cleared.status_code == 200, cleared.text
    before = ("alice", "alice.agent.tides.0", "alice.agent.tides.1", pottery.named(1))
    now = ["alice.agent.tides.2", "alice.main.1", pottery.named(2)]
    for name in before:  # Saved late.
        pottery.standin.seed("The kiln glaze of before", user_id=name)
    pottery.standin.calls.clear()
    assert await asked(pottery, [MAIN, TIDES, synth]) == []
    assert [body["filters"] for body in searches(pottery)] == [{"user_id": {"in": sorted(now)}}]


async def test_an_agent_without_a_record_is_asked_under_its_first_number_and_leaves_none(pottery):
    await pottery.use(MEM0)
    await MemoryClearings(pottery.sf).renew("alice", "other")
    assert await asked(pottery, [TIDES, PersonMemoryName("alice", "other")]) == []
    assert searches(pottery)[0]["filters"] == {"user_id": {"in": ["alice.agent.other.1", "alice.agent.tides.0"]}}
    assert await MemoryClearings(pottery.sf).names_so_far("alice", "tides", current=True) == (PersonMemoryName("alice", "tides", 0),)


async def test_the_backend_counts_two_spellings_once_under_the_first_it_was_given(pottery):
    await filled(pottery)
    upper, lower = PersonMemoryName("alice", "Tides", 0), PersonMemoryName("alice", "tides", 0)
    [result] = await asyncio.to_thread(pottery.backend().search_memories, QUESTION, [upper, lower])
    assert result["memory"] is upper
    assert [body["filters"] for body in searches(pottery)] == [{"user_id": "alice.agent.tides.0"}]


@pytest.mark.parametrize("other", ["person", "synth"])
async def test_a_memory_that_is_not_the_askers_refuses_the_question_and_mem0_is_not_asked(pottery, other):
    await filled(pottery)
    name = PersonMemoryName("bob") if other == "person" else InstanceMemoryName((await create(pottery.agents, name="Wheel", actor=BOB)).id)
    with pytest.raises(MemorySearchRefused):
        await asked(pottery, [MAIN, name])
    assert pottery.standin.calls == []


@pytest.mark.parametrize("when", ["before the search", "while mem0 searches"])
async def test_a_synth_taken_away_after_the_first_check_refuses_the_question(pottery, monkeypatch, when):
    synth = await filled(pottery)
    loop = asyncio.get_running_loop()
    if when == "before the search":
        original = reach.person_names

        async def read(*args):
            await owned_by(pottery.agents, pottery.synth, BOB)
            return await original(*args)

        monkeypatch.setattr(reach, "person_names", read)
    else:
        client = pottery.backend()._client
        original = client.search_memories

        def search(**kwargs):
            asyncio.run_coroutine_threadsafe(owned_by(pottery.agents, pottery.synth, BOB), loop).result(10)
            return original(**kwargs)

        monkeypatch.setattr(client, "search_memories", search)
    with pytest.raises(MemorySearchRefused):
        await asked(pottery, [MAIN, synth])
    assert len(searches(pottery)) == (when == "while mem0 searches")


def during_the_search(pottery, monkeypatch, happens, when="while mem0 searches"):
    """Let *happens* take place after the first check, before mem0 is asked or while it searches."""
    loop = asyncio.get_running_loop()
    if when == "before the search":
        original = reach.person_names

        async def read(*args):
            monkeypatch.setattr(reach, "person_names", original)
            await happens()
            return await original(*args)

        monkeypatch.setattr(reach, "person_names", read)
    else:
        client = pottery.backend()._client
        search = client.search_memories

        def held(**kwargs):
            asyncio.run_coroutine_threadsafe(happens(), loop).result(10)
            return search(**kwargs)

        monkeypatch.setattr(client, "search_memories", held)


@pytest.mark.parametrize("cleared", ["the synth", "all of the person's", "the person's agent"])
async def test_a_memory_cleared_while_mem0_searches_refuses_the_question(pottery, monkeypatch, cleared):
    synth = await filled(pottery)
    await MemoryClearings(pottery.sf).renew("alice", "tides")

    async def clear():
        if cleared == "the synth":
            await pottery.clear()
        else:
            await MemoryClearings(pottery.sf).renew("alice", None if cleared == "all of the person's" else "tides")

    during_the_search(pottery, monkeypatch, clear)
    with pytest.raises(MemorySearchRefused):
        await asked(pottery, [MAIN, TIDES, synth])


@pytest.mark.parametrize("when", ["before the search", "while mem0 searches"])
async def test_a_synth_renamed_during_the_question_is_still_searched(pottery, monkeypatch, when):
    synth = await filled(pottery)

    async def rename():
        now = await pottery.agents.get(actor=ALICE, instance_id=synth.instance_id)
        await pottery.agents.rename(actor=ALICE, instance_id=synth.instance_id, expected_generation=now.generation, name="Furnace")

    during_the_search(pottery, monkeypatch, rename, when)
    assert said(await asked(pottery, [synth])) == [("The kiln wants a slow glaze", synth)]


@pytest.mark.parametrize("payload", [b"", b"{}", b'{"detail": "no"}', b'{"results": null}', b'{"results": {}}', b'{"results": [{"id": "a", "user_id": "alice", "score": ' + b"9" * 5000 + b"}]}"])
async def test_an_answer_without_a_list_of_results_is_no_empty_answer(pottery, monkeypatch, payload):
    await filled(pottery, failure_policy={"read": "fail_open"})
    client = pottery.backend()._client
    monkeypatch.setattr(client, "_http", httpx.Client(base_url="https://mem0.invalid", transport=httpx.MockTransport(lambda request: httpx.Response(200, content=payload))))
    with pytest.raises(MemoryReadError):
        await asked(pottery, [MAIN])


@pytest.mark.parametrize("score", [10**400, float("inf")])
async def test_an_absurd_score_and_a_query_that_cannot_be_sent_fail_the_question(pottery, monkeypatch, score):
    await filled(pottery, failure_policy={"read": "fail_open"})
    with pytest.raises(MemoryReadError):
        await asked(pottery, [MAIN], "glaze \ud800")
    monkeypatch.setattr(pottery.backend()._client, "search_memories", lambda **kwargs: [{"id": "a", "user_id": "alice", "memory": "x", "score": score}])
    with pytest.raises(MemoryReadError):
        await asked(pottery, [MAIN])


async def test_a_record_sent_twice_counts_once_and_no_more_than_were_asked_for_come_back(pottery, monkeypatch):
    await filled(pottery)
    records = [{"id": key, "user_id": "alice", "memory": key, "score": score} for key, score in (("a", 0.2), ("b", 0.9), ("b", 0.9), ("c", 0.5))]
    records[2]["memory"] = "b, worded otherwise"
    monkeypatch.setattr(pottery.backend()._client, "search_memories", lambda **kwargs: records)
    assert [result["id"] for result in await asked(pottery, [MAIN])] == ["b", "c", "a"]
    assert [result["id"] for result in await asked(pottery, [MAIN], top_k=2)] == ["b", "c"]
    for record_id in (None, 7, ""):
        records[:] = [{"id": record_id, "user_id": "alice", "memory": "x", "score": 1.0}]
        with pytest.raises(MemoryReadError):
            await asked(pottery, [MAIN])


@pytest.mark.parametrize("fault", ["no user_id", "another's", "not a text", "down", "bad record"])
async def test_an_answer_that_cannot_be_used_fails_the_question_without_saying_any_of_it(pottery, monkeypatch, caplog, fault):
    synth = await filled(pottery, failure_policy={"read": "fail_open"})
    client = pottery.backend()._client
    if fault == "no user_id":
        pottery.standin.omit = {"user_id"}
    elif fault == "down":
        pottery.standin.down = True
    else:
        original = client.search_memories
        spoiled = {"another's": {"user_id": "carol"}, "not a text": {"user_id": ["alice"]}, "bad record": {"score": "The secret of carol"}}[fault]

        def search(**kwargs):
            first, *rest = original(**kwargs)
            return [*rest, {**first, "memory": "The secret of carol", **spoiled}]

        monkeypatch.setattr(client, "search_memories", search)
    caplog.set_level(logging.DEBUG, logger="deerflow")
    with pytest.raises(MemoryReadError) as caught:
        await asked(pottery, [MAIN, synth])
    assert caught.value.__cause__ is None
    logged = caplog.text + str(caught.value)
    for text in ("secret", "carol", "shed", "slow", "kiln glaze"):
        assert text not in logged


async def test_without_the_numbers_of_a_persons_memories_mem0_is_not_asked(pottery, monkeypatch):
    await filled(pottery, failure_policy={"read": "fail_open"})

    async def broken(*args, **kwargs):
        raise OSError("no database")

    monkeypatch.setattr(MemoryClearings, "names", broken)
    with pytest.raises(MemoryReadError):
        await asked(pottery, [MAIN])
    assert pottery.standin.calls == []


async def test_results_without_a_score_come_by_memory_and_id(pottery):
    synth = await filled(pottery)
    pottery.standin.seed("A second glaze", user_id="alice")
    pottery.standin.omit = {"score"}
    answer = await asked(pottery, [synth, TIDES, MAIN])
    # mem0 lists the newest first; the answer goes by the name a memory has in mem0, then by the record's id.
    expected = [record["memory"] for record in sorted(pottery.standin.records, key=lambda record: (record["user_id"], record["id"]))]
    assert [result["content"] for result in answer] == expected
    assert [result["confidence"] for result in answer] == [0.0] * 4


async def test_the_limit_the_category_and_the_threshold_go_to_mem0(pottery):
    synth = await filled(pottery, score_threshold=0.6)
    pottery.standin.records[0]["categories"] = ["goal"]
    assert said(await asked(pottery, [MAIN, synth], top_k=5000)) == [("The kiln wants a slow glaze", synth)]
    assert await asked(pottery, [MAIN, synth], category="goal") == []
    assert [(body["top_k"], body["threshold"]) for body in searches(pottery)] == [(1000, 0.6), (10, 0.6)]
    assert searches(pottery)[1]["filters"]["AND"][1] == {"categories": {"contains": "goal"}}
    assert pottery.standin.rejected == []


async def test_nothing_to_ask_asks_nothing(pottery):
    synth = await filled(pottery)
    assert await asked(pottery, []) == await asked(pottery, [MAIN, synth], " ") == await asked(pottery, [MAIN], top_k=0) == []
    assert pottery.backend().search_memories(" ", [MAIN]) == pottery.backend().search_memories("glaze", []) == pottery.backend().search_memories("glaze", [MAIN], 0) == []
    with pytest.raises(ValueError):
        pottery.backend().search_memories("glaze", [MAIN, PersonMemoryName("*")])
    assert pottery.standin.calls == []


@pytest.mark.parametrize("step", ["a person's names", "a synth's admission"])
async def test_a_cancelled_question_lets_the_look_that_is_running_finish(pottery, monkeypatch, step):
    synth = await filled(pottery)
    # The first binding is that of the check of who may ask; the second is made before mem0 is asked.
    owner, attribute, held_call = (reach, "person_names", 1) if step == "a person's names" else (InstanceMemory, "bind", 2)
    original, reached, release, calls, finished = getattr(owner, attribute), asyncio.Event(), asyncio.Event(), [], []

    async def held(*args, **kwargs):
        calls.append(None)
        if len(calls) == held_call:
            reached.set()
            await release.wait()
        result = await original(*args, **kwargs)
        finished.append(None)
        return result

    monkeypatch.setattr(owner, attribute, held)
    question = asyncio.create_task(asked(pottery, [MAIN, synth]))
    await asyncio.wait_for(reached.wait(), 20)
    question.cancel()
    await asyncio.sleep(0.05)
    assert not question.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await question
    assert len(finished) == held_call and searches(pottery) == []


async def test_mem0_is_asked_neither_on_the_loop_nor_on_the_threads_of_the_searches(pottery, monkeypatch):
    await filled(pottery)
    client, threads = pottery.backend()._client, []
    original = client.search_memories

    def search(**kwargs):
        threads.append(threading.current_thread())
        return original(**kwargs)

    monkeypatch.setattr(client, "search_memories", search)
    await asked(pottery, [MAIN])
    [thread] = threads
    assert thread is not threading.current_thread() and not thread.name.startswith("memory-search")


async def test_a_question_to_a_synth_alone_reads_no_persons_record(pottery, monkeypatch):
    synth = await filled(pottery)
    monkeypatch.setattr(reach, "person_names", lambda *args: pytest.fail("the person's record was read"))
    assert said(await asked(pottery, [synth])) == [("The kiln wants a slow glaze", synth)]


async def test_a_persons_names_carry_the_id_as_the_record_spells_it(pottery):
    await pottery.use(MEM0)
    raw = "ann@example.com"
    assert await reach.person_names(raw, [None, "tides"]) == [PersonMemoryName(make_safe_user_id(raw), agent, 0) for agent in (None, "tides")]


@pytest.mark.parametrize("error", ["transport", "value"])
async def test_what_an_error_quotes_is_in_no_log_and_no_error(pottery, monkeypatch, caplog, error):
    await filled(pottery)
    client = pottery.backend()._client

    def refuse(request):
        raise httpx.ConnectError("The secret of carol")

    if error == "transport":
        monkeypatch.setattr(client, "_http", httpx.Client(base_url="https://mem0.invalid", transport=httpx.MockTransport(refuse)))
    else:

        def search(**kwargs):
            raise ValueError("The secret of carol")

        monkeypatch.setattr(client, "search_memories", search)
    caplog.set_level(logging.DEBUG, logger="deerflow")
    with pytest.raises(MemoryReadError) as caught:
        await asked(pottery, [MAIN])
    assert "secret" not in caplog.text + str(caught.value) and caught.value.__cause__ is None


@pytest.mark.parametrize("name", ["tides", "Tides", "a-1", "__default__", "__DEFAULT__", None, "", " tides", "tides\n", "a_b", "a.b", "über"])
async def test_the_hosts_spelling_of_an_agent_is_the_default_backends(name):
    try:
        resolved = _resolve_agent_name(name)
        validate_agent_name(resolved)
    except ValueError:
        with pytest.raises(ValueError):
            memory_search._agent(name)
    else:
        assert memory_search._agent(name) == (None if resolved == "__default__" else resolved)
