"""What was cleared from a synth's memory is not learned again from its old conversations.

The scripted model keeps every sentence it is shown, so one that is back was handed over again.
"""

import asyncio
import functools
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
import sqlalchemy as sa
from _storage_spaces_test_support import ALICE, operation
from langchain_core.messages import AIMessage
from test_agent_instances import instances as instances
from test_agent_work_records import delegate
from test_agent_work_records import work as work
from test_message_times import gateway as gateway
from test_synth_learns_once import BOXES, LABELS, MONDAYS, Synth, compact, compaction, said

from app.gateway.work_execution import activate_work_run
from app.telegram_bots.authority import internal_request
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.agent_instances.memory import InstanceMemory, SqlMemoryStorage
from deerflow.agent_instances.work_execution import WorkExecution
from deerflow.agent_instances.work_execution_contract import ActivateWork
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.clearings import clearing_for_flush
from deerflow.agents.memory.summarization_hook import memory_flush_hook
from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.thread_meta.sql import ThreadMetaRepository


async def clear(synth):
    owner = await synth.owner()
    await asyncio.to_thread(owner.clear_memory, agent_name="analyst", user_id="alice")


async def contents(synth):
    return sorted(fact["content"] for fact in await synth.facts())


async def row(synth):
    async with synth.sf() as session:
        return await session.get(AgentMemoryRow, synth.agent.id)


@pytest.mark.asyncio
@pytest.mark.parametrize("then", ["goes-on", "restarts", "is-compacted"])
@pytest.mark.parametrize("learned", [True, False], ids=["learned-before", "never-learned"])
async def test_an_old_conversation_does_not_bring_it_back(instances, tmp_path, monkeypatch, then, learned):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    history = said(LABELS, 1)
    if learned:
        await synth.run(chat, history)
    await clear(synth)
    # Without its place nothing but the time of the clearing keeps the old turn out.
    async with synth.sf() as session, session.begin():
        await session.execute(sa.text("DELETE FROM agent_instance_memory_marks"))
    synth.shown()
    if then == "restarts":
        synth.restart()
    later = said(BOXES, 2)
    if then == "is-compacted":
        new = said("Thanks.", 3)
        await compact(synth, chat, history + later, new, history + later + new)
    else:
        await synth.run(chat, history + later)
    assert synth.shown() == [[BOXES]] and await contents(synth) == [BOXES]


@pytest.mark.asyncio
async def test_new_conversations_and_later_assignments_are_learned_after_a_clearing(instances, tmp_path, monkeypatch):
    """Nobody writes in an assignment's conversation: the host's own message carries the time."""
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    old, new = await synth.chat(), await synth.chat()
    history = said(LABELS, 1)
    await synth.run(old, history)
    await clear(synth)
    await synth.run(new, said(BOXES, 1))
    await synth.run(old, history + said(MONDAYS, 2))
    assert await contents(synth) == sorted([BOXES, MONDAYS])


@pytest.mark.asyncio
async def test_messages_without_a_time_are_older_only_once_the_memory_was_cleared(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat, other = await synth.chat(), await synth.chat()
    await synth.run(chat, said(LABELS, 1, stamped=False))
    assert await contents(synth) == [LABELS]
    await clear(synth)
    await synth.run(other, said(LABELS, 1, stamped=False))
    assert await contents(synth) == []


@pytest.mark.asyncio
async def test_a_run_that_was_going_stores_nothing_and_the_next_one_learns_what_is_new(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    history = said(LABELS, 1)
    synth.model.during = lambda: owner.clear_memory(agent_name="analyst", user_id="alice")
    owner = await synth.owner()
    await synth.run(chat, history)
    assert await contents(synth) == [] and await synth.marks() == {}
    waiting = await synth.hand_over(chat, history + said(BOXES, 2))
    await clear(synth)
    await synth.save(waiting)
    assert await contents(synth) == [] and await synth.marks() == {}
    synth.shown()
    await synth.run(chat, history + said(MONDAYS, 3))
    assert synth.shown() == [[MONDAYS]] and await contents(synth) == [MONDAYS]


@pytest.mark.asyncio
async def test_a_clearing_that_fails_leaves_its_time_and_raises_the_epoch_once(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    history = said(LABELS, 1)
    await synth.run(chat, history)
    before = await row(synth)
    assert before.cleared_at is None
    owner = await synth.owner()
    with patch("deerflow.agent_instances.memory.create_empty_memory", side_effect=OSError("no space")), pytest.raises(OSError):
        await asyncio.to_thread(owner.clear_memory, agent_name="analyst", user_id="alice")
    failed = await row(synth)
    assert failed.cleared_at is not None and failed.epoch == before.epoch + 1 and await contents(synth) == [LABELS]
    await clear(synth)
    cleared = await row(synth)
    assert cleared.cleared_at > failed.cleared_at and cleared.epoch == failed.epoch + 1
    assert cleared.document["revision"] == before.document["revision"] + 1 and await contents(synth) == []


@pytest.mark.asyncio
async def test_a_clearing_never_moves_the_time_back(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    ahead = datetime(2199, 1, 1, tzinfo=UTC)
    await clear(synth)
    async with synth.sf() as session, session.begin():
        (await session.get(AgentMemoryRow, synth.agent.id)).cleared_at = ahead
    await clear(synth)
    assert (await row(synth)).cleared_at == ahead


@pytest.mark.asyncio
async def test_removing_the_old_summaries_is_not_a_clearing(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    await synth.run(chat, said(LABELS, 1))
    owner = await synth.owner()
    await asyncio.to_thread(owner._storage.clear_summaries)
    assert (await row(synth)).cleared_at is None and await contents(synth) == [LABELS]


@pytest.mark.asyncio
@pytest.mark.parametrize("handed", ["after-a-run", "before-compacting"])
async def test_when_the_memory_cannot_be_read_the_run_goes_on_and_the_next_one_learns(instances, tmp_path, monkeypatch, caplog, handed):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    history = said(LABELS, 1)
    failing = sa.exc.OperationalError("SELECT", {}, Exception("gone"))
    with patch.object(type(synth.memory), "manager", side_effect=failing), caplog.at_level(logging.WARNING):
        if handed == "after-a-run":
            await MemoryMiddleware(agent_name="analyst").aafter_agent({"messages": history}, await synth.turn(chat))
        else:
            await asyncio.to_thread(memory_flush_hook, compaction(await synth.turn(chat), history[:1], history[1:], history))
    assert len([record for record in caplog.records if "handed to memory" in record.message]) == 1
    await synth.run(chat, history)
    assert await contents(synth) == [LABELS]


@pytest.mark.asyncio
async def test_a_refused_admission_is_still_an_error_of_the_run(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    with patch.object(type(synth.memory), "manager", side_effect=AgentDenied("closing")), pytest.raises(AgentDenied):
        await synth.hand_over(chat, said(LABELS, 1))


@pytest.mark.asyncio
async def test_a_synth_is_not_held_against_what_its_person_cleared(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    runtime = await synth.turn(await synth.chat())
    monkeypatch.setattr("deerflow.agents.memory.clearings.get_memory_config", lambda: MemoryConfig(enabled=True))
    with patch("deerflow.agents.memory.clearings.read_clearing", side_effect=AssertionError("a person's record")):
        assert await clearing_for_flush(runtime, "analyst") is None


@pytest.mark.asyncio
async def test_the_time_is_recorded_before_the_memory_is_emptied(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    await synth.run(chat, said(LABELS, 1))
    owner = await synth.owner()
    call, steps, loop = SqlMemoryStorage._call, [], asyncio.get_running_loop()

    def stepwise(storage, **options):
        if options["write"]:
            steps.append(asyncio.run_coroutine_threadsafe(row(synth), loop).result(10))
        return call(storage, **options)

    monkeypatch.setattr(SqlMemoryStorage, "_call", stepwise)
    await asyncio.to_thread(owner.clear_memory, agent_name="analyst", user_id="alice")
    assert [step.cleared_at is not None for step in steps] == [False, True]
    assert steps[1].document["facts"] and steps[1].epoch == steps[0].epoch + 1


@pytest.mark.asyncio
async def test_a_clearing_between_a_save_and_its_place_does_not_bring_the_old_turn_back(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    history, owner = said(LABELS, 1), await synth.owner()
    keep, stored = SqlMemoryStorage.set_extraction_watermark, []

    def cleared_first(storage, *args, **scope):
        stored.extend(fact["content"] for fact in owner.get_memory(agent_name="analyst", user_id="alice")["facts"])
        owner.clear_memory(agent_name="analyst", user_id="alice")
        keep(storage, *args, **scope)

    with patch.object(SqlMemoryStorage, "set_extraction_watermark", cleared_first):
        await synth.run(chat, history)
    assert stored == [LABELS] and await synth.marks() == {} and await contents(synth) == []
    synth.shown()
    await synth.run(chat, history + said(BOXES, 2))
    assert synth.shown() == [[BOXES]] and await contents(synth) == [BOXES]


@pytest.mark.asyncio
@pytest.mark.parametrize("bound", ["before-the-clearing", "after-it"])
async def test_a_run_admitted_before_a_clearing_that_compacts_after_it_brings_nothing_back(instances, tmp_path, monkeypatch, bound):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    history = said(LABELS, 1) + said(BOXES, 2)
    await synth.run(chat, history)
    marks = await synth.marks()
    runtime = await synth.turn(chat)
    execution = runtime.context[AGENT_EXECUTION_CONTEXT_KEY]
    if bound == "before-the-clearing":
        await asyncio.to_thread(synth.memory.manager, execution, synth.base)
    await clear(synth)
    synth.shown()
    # The marked answer goes, so its place would move back to the turn that stays.
    await asyncio.to_thread(memory_flush_hook, compaction(runtime, history[2:], history[:2], history))
    await synth.save(await asyncio.to_thread(synth.memory.manager, execution, synth.base))
    assert await contents(synth) == []
    if bound == "before-the-clearing":
        assert await synth.marks() == marks
    await synth.run(chat, history[:2] + said(MONDAYS, 3))
    assert synth.shown()[-1] == [MONDAYS] and await contents(synth) == [MONDAYS]


@pytest.mark.asyncio
async def test_a_compaction_that_cannot_read_the_place_leaves_out_what_is_older(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    history = said(LABELS, 1)
    await synth.run(chat, history)
    await clear(synth)
    synth.shown()
    new, last = said(BOXES, 2), said("Thanks.", 3)
    failing = sa.exc.OperationalError("SELECT", {}, Exception("gone"))
    with patch.object(SqlMemoryStorage, "get_extraction_watermark", side_effect=failing) as asked:
        await compact(synth, chat, history + new, last, history + new + last)
    assert asked.called and synth.shown() == [[BOXES]] and await contents(synth) == [BOXES]


@pytest.mark.asyncio
@pytest.mark.parametrize("between", ["recorded", "cleared", "imported", "stored"])
async def test_two_changes_that_overlap_both_succeed(instances, tmp_path, monkeypatch, between):
    """What comes between the two steps of a clearing: the first step of another one, a whole one, an import, or one item."""
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    await synth.run(chat, said(LABELS, 1))
    first, second = await synth.owner(), await synth.owner()
    call, writes, seen = SqlMemoryStorage._call, [], []
    names = {"agent_name": "analyst", "user_id": "alice"}

    def overlapping(storage, **options):
        writes.append(storage)
        if storage is first._storage and len([one for one in writes if one is storage]) == 2:
            if between == "stored":
                asyncio.run_coroutine_threadsafe(synth.owner(), loop).result(20).create_fact(BOXES, **names)
            elif between == "imported":
                importing = asyncio.run_coroutine_threadsafe(synth.owner(), loop).result(20)
                document = importing.get_memory(**names)
                kept = {**document, "facts": [{**document["facts"][0], "content": BOXES}]}
                importing.import_memory(kept, **names)
            elif between == "cleared":
                seen.append(second.clear_memory(**names))
        if between == "recorded" and storage is second._storage and len([one for one in writes if one is storage]) == 2:
            # The second one has recorded itself; now the first one takes its second step.
            recorded.set()
            assert emptied.wait(20)
        if between == "recorded" and storage is first._storage and len([one for one in writes if one is storage]) == 2:
            other.append(pool.submit(second.clear_memory, **names))
            assert recorded.wait(20)
        return call(storage, **options)

    loop = asyncio.get_running_loop()
    recorded, emptied, other = threading.Event(), threading.Event(), []
    monkeypatch.setattr(SqlMemoryStorage, "_call", overlapping)
    with ThreadPoolExecutor(1) as pool:
        try:
            seen.append(await asyncio.to_thread(first.clear_memory, **names))
        finally:
            emptied.set()
            # Here, also after a failure: the pool's own wait would hold the loop that they need.
            seen.extend(await asyncio.gather(*map(asyncio.wrap_future, other), return_exceptions=True))
    monkeypatch.setattr(SqlMemoryStorage, "_call", call)
    if between == "imported":
        assert await contents(synth) == [BOXES] == [fact["content"] for fact in seen[0]["facts"]]
    else:
        assert [answer["facts"] for answer in seen] == [[]] * (1 if between == "stored" else 2) and await contents(synth) == []


@pytest.mark.asyncio
async def test_a_sentence_that_was_cleared_is_learned_when_it_is_said_again(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    old, new = await synth.chat(), await synth.chat()
    history = said(LABELS, 1)
    await synth.run(old, history)
    for chat, told in ((old, history), (new, [])):
        await clear(synth)
        assert await contents(synth) == []
        await synth.run(chat, told + said(LABELS, len(told) // 2 + 1))
        assert await contents(synth) == [LABELS]


@pytest.mark.asyncio
async def test_a_save_that_waits_stores_nothing_when_another_service_clears(instances, tmp_path, monkeypatch):
    """The other memory service shares nothing with the one that holds the save but the database."""
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    waiting = await synth.hand_over(chat, said(LABELS, 1))
    other = InstanceMemory(synth.agents)
    owner = synth.base.with_storage(await other.bind(actor=ALICE, instance_id=synth.agent.id, management_write=True))
    await asyncio.to_thread(owner.clear_memory, agent_name="analyst", user_id="alice")
    await synth.save(waiting)
    assert await contents(synth) == [] and await synth.marks() == {}


@pytest.mark.asyncio
async def test_a_clearing_between_the_check_of_a_save_and_its_store_refuses_the_store(instances, tmp_path, monkeypatch):
    """The save was let in and the model has answered; the clearing comes as the save goes to store."""
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    owner = await synth.owner()
    store, stores = SqlMemoryStorage.apply_changes, []

    def cleared_first(storage, *args, **options):
        stores.append(len(synth.model.shown))
        owner.clear_memory(agent_name="analyst", user_id="alice")
        return store(storage, *args, **options)

    with patch.object(SqlMemoryStorage, "apply_changes", cleared_first):
        await synth.run(chat, said(LABELS, 1))
    assert stores == [1] and await contents(synth) == [] and await synth.marks() == {}


@pytest.mark.asyncio
async def test_after_a_clearing_that_failed_older_messages_are_not_learned(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    history = said(LABELS, 1)  # Not learned yet, so no place in the conversation keeps it out.
    owner = await synth.owner()
    with patch("deerflow.agent_instances.memory.create_empty_memory", side_effect=OSError("no space")), pytest.raises(OSError):
        await asyncio.to_thread(owner.clear_memory, agent_name="analyst", user_id="alice")
    await synth.run(chat, history + said(BOXES, 2))
    assert synth.shown() == [[BOXES]] and await contents(synth) == [BOXES]


@pytest.mark.asyncio
async def test_older_messages_are_still_learned_after_the_old_summaries_are_removed(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    history = said(LABELS, 1)  # Not learned yet.
    owner = await synth.owner()
    await asyncio.to_thread(owner._storage.clear_summaries)
    await synth.run(chat, history)
    assert await contents(synth) == [LABELS]


@pytest.mark.asyncio
async def test_a_message_that_a_running_run_compacts_away_after_a_clearing_is_not_learned(instances, tmp_path, monkeypatch):
    """A limit: a run that had its memory before the clearing stores nothing. What it is told
    afterwards is learned when the conversation next runs, unless that same run compacts the
    message away first. Then the synth does not learn it.
    """
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    runtime = await synth.turn(chat)
    execution = runtime.context[AGENT_EXECUTION_CONTEXT_KEY]
    running = await asyncio.to_thread(synth.memory.manager, execution, synth.base)
    await clear(synth)
    given, later = said(LABELS, 1), said(BOXES, 2)
    add, handed = DeerMem.add_nowait, []

    @functools.wraps(add)
    def noted(memory, thread_id, messages, **options):
        handed.append([message.id for message in messages])
        add(memory, thread_id, messages, **options)

    monkeypatch.setattr(DeerMem, "add_nowait", noted)
    await asyncio.to_thread(memory_flush_hook, compaction(runtime, given, later[:1], given + later[:1]))
    await synth.save(running)
    assert handed == [["q1", "a1"]] and synth.shown() == [] and await contents(synth) == []
    await synth.run(chat, later)  # What the conversation holds now.
    assert await contents(synth) == [BOXES]


@pytest.mark.asyncio
async def test_an_assignment_started_after_a_clearing_is_learned_from(work, instances, gateway, tmp_path, monkeypatch):
    """Nobody writes in it: the host's own message starts the run, and admission gives it its time."""
    service, instance, _sf = work
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    synth.agent = instance
    record = await delegate(service, instance)
    await clear(synth)
    conversation = await synth.authority.assignment(actor=ALICE, instance_id=instance.id, work_id=record["id"])
    admitted = await synth.authority.execution(actor=ALICE, thread_id=conversation["thread_id"])
    gateway.app.state.agent_instances, gateway.app.state.agent_conversations = synth.agents, synth.authority
    gateway.app.state.thread_store = ThreadMetaRepository(synth.sf, instance_authority=synth.authority)
    start = ActivateWork(operation_id=operation(), expected_revision=record["revision"], expected_assignment_revision=record["assignment_revision"])
    started, running = [], asyncio.Event()

    async def run_agent(*_args, graph_input, **_options):
        started.extend(graph_input["messages"])
        running.set()

    # The accounts are not the subject here.
    monkeypatch.setattr("app.gateway.services._refuse_launch_for_refused_owner", AsyncMock())
    with patch("app.gateway.services.resolve_agent_factory", return_value=object()), patch("app.gateway.services.run_agent", side_effect=run_agent):
        await activate_work_run(internal_request(gateway.app, "alice"), WorkExecution(service), admitted, record["id"], start)
        await asyncio.wait_for(running.wait(), 20)
    [message] = started
    await synth.run(conversation["thread_id"], [message, AIMessage(content=LABELS, id="answer")])
    assert await contents(synth) == [LABELS]
