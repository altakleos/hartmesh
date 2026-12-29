"""An import into a synth's memory counts as clearing: its old conversations teach it nothing afterwards."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from test_agent_instance_memory import stored_memory
from test_agent_instances import instances as instances
from test_cleared_synth_memory_stays_cleared import clear, contents, row
from test_synth_learns_once import BOXES, LABELS, MONDAYS, Synth, compact, said

from deerflow.agent_instances.memory import SqlMemoryStorage
from deerflow.agents.memory.manager import MemoryConflictError
from deerflow.persistence import memory_items


async def import_into(synth, *facts):
    owner = await synth.owner()
    document = {"facts": [{"id": f"i{number}", "content": fact, "createdAt": "2026-05-01T12:00:00Z"} for number, fact in enumerate(facts)]}
    return await asyncio.to_thread(owner.import_memory, document, agent_name="analyst", user_id="alice")


@pytest.mark.asyncio
@pytest.mark.parametrize("then", ["goes-on", "restarts", "is-compacted"])
async def test_what_was_said_before_an_import_is_not_learned_and_what_comes_after_is(instances, tmp_path, monkeypatch, then):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    history = said(LABELS, 1)  # Not learned yet, so no place in the conversation keeps it out.
    await import_into(synth, MONDAYS)
    if then == "restarts":
        synth.restart()
    later = said(BOXES, 2)
    if then == "is-compacted":
        new = said("Thanks.", 3)
        await compact(synth, chat, history + later, new, history + later + new)
    else:
        await synth.run(chat, history + later)
    assert synth.shown() == [[BOXES]] and await contents(synth) == sorted([BOXES, MONDAYS])


@pytest.mark.asyncio
async def test_the_time_and_the_epoch_are_recorded_with_the_import_or_not_at_all(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    await synth.facts()
    before = await row(synth)
    call, steps, loop = SqlMemoryStorage._call, [], asyncio.get_running_loop()

    async def seen():
        found = await row(synth)
        return found.epoch, found.cleared_at is not None, [fact["content"] for fact in (await stored_memory(synth.sf, synth.agent.id))["facts"]]

    def stepwise(storage, **options):
        result = call(storage, **options)
        if options["write"]:
            steps.append(asyncio.run_coroutine_threadsafe(seen(), loop).result(10))
        return result

    with patch.object(SqlMemoryStorage, "_call", stepwise):
        await import_into(synth, MONDAYS)
    assert steps == [(before.epoch + 1, True, [MONDAYS])]

    stored, change = await row(synth), memory_items.write_planned

    def changed_and_then_failed(*args, **options):
        change(*args, **options)
        raise ValueError("too late")

    with patch.object(memory_items, "write_planned", changed_and_then_failed), pytest.raises(ValueError, match="too late"):
        await import_into(synth, BOXES)
    kept = await row(synth)
    assert (kept.epoch, kept.cleared_at, await contents(synth)) == (stored.epoch, stored.cleared_at, [MONDAYS])


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["invalid", "changed-meanwhile"])
async def test_a_refused_import_leaves_no_time_and_the_old_conversation_is_still_learned(instances, tmp_path, monkeypatch, why):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    history = said(LABELS, 1)
    owner = await synth.owner()
    if why == "invalid":
        with pytest.raises(ValueError):
            await asyncio.to_thread(owner.import_memory, {"facts": [{"content": " "}]}, agent_name="analyst", user_id="alice")
    else:
        rows = SqlMemoryStorage._rows

        def stale(storage, *args, **scope):
            document, found = rows(storage, *args, **scope)
            return {**document, "revision": document["revision"] + 1}, found

        with patch.object(SqlMemoryStorage, "_rows", stale), pytest.raises(MemoryConflictError):
            await import_into(synth, MONDAYS)
    assert (await row(synth)).cleared_at is None
    await synth.run(chat, history)
    assert await contents(synth) == [LABELS]


@pytest.mark.asyncio
async def test_an_import_that_changes_nothing_records_no_time_and_ends_waiting_saves_as_before(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    await import_into(synth, MONDAYS)
    first = await row(synth)
    waiting = await synth.hand_over(chat, said(LABELS, 1))
    owner = await synth.owner()
    exported = await asyncio.to_thread(owner.get_memory, agent_name="analyst", user_id="alice")
    await asyncio.to_thread(owner.import_memory, exported, agent_name="analyst", user_id="alice")
    again = await row(synth)
    assert again.cleared_at == first.cleared_at and again.epoch == first.epoch + 1
    await synth.save(waiting)
    assert await contents(synth) == [MONDAYS]


@pytest.mark.asyncio
@pytest.mark.parametrize("facts", [(), (MONDAYS,)], ids=["emptied", "replaced"])
async def test_an_import_never_moves_the_time_back(instances, tmp_path, monkeypatch, facts):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    await import_into(synth, BOXES)
    ahead = datetime(2199, 1, 1, tzinfo=UTC)
    async with synth.sf() as session, session.begin():
        (await session.get(type(await row(synth)), synth.agent.id)).cleared_at = ahead
    await import_into(synth, *facts)
    assert (await row(synth)).cleared_at == ahead


@pytest.mark.asyncio
async def test_a_run_that_was_going_stores_nothing_after_an_import_and_the_next_one_learns_what_is_new(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    history = said(LABELS, 1)
    owner = await synth.owner()
    synth.model.during = lambda: owner.import_memory({"facts": [{"content": MONDAYS}]}, agent_name="analyst", user_id="alice")
    await synth.run(chat, history)
    assert await contents(synth) == [MONDAYS] and await synth.marks() == {}
    synth.shown()
    await synth.run(chat, history + said(BOXES, 2))
    assert synth.shown() == [[BOXES]] and await contents(synth) == sorted([BOXES, MONDAYS])


@pytest.mark.asyncio
async def test_a_clearing_and_an_import_each_count(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    await clear(synth)
    cleared = (await row(synth)).cleared_at
    await import_into(synth, MONDAYS)
    assert (await row(synth)).cleared_at > cleared
