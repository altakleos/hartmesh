"""One question to several memories that mem0 keeps.

The pottery of ``test_synth_memory_names``: Alice asks her main chat, her agent "tides" and her
synth "Kiln", which Bob works with too. mem0 is the stand-in.
"""

from __future__ import annotations

import asyncio
import itertools
import logging

import pytest
from _storage_spaces_test_support import ALICE, BOB
from test_agent_instances import create, owned_by
from test_agent_instances import instances as instances
from test_person_memory_names import MEM0
from test_synth_memory_names import pottery as pottery

from deerflow.agent_instances import memory_search
from deerflow.agent_instances.memory_search import MemorySearchRefused, search_memories
from deerflow.agents.memory import InstanceMemoryName, MemoryReadError, PersonMemoryName, reach
from deerflow.agents.memory.backends.deermem.deer_mem import _resolve_agent_name
from deerflow.agents.memory.backends.deermem.deermem.core.paths import validate_agent_name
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
    assert pottery.backend().search_memories(" ", [MAIN]) == pottery.backend().search_memories("glaze", []) == []
    with pytest.raises(ValueError):
        pottery.backend().search_memories("glaze", [MAIN, PersonMemoryName("*")])
    assert pottery.standin.calls == []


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
