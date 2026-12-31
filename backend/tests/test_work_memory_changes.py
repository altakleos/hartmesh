"""A task and a chat can update the same lasting facts."""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from _storage_spaces_test_support import ALICE
from test_agent_instances import create, definition
from test_agent_instances import instances as instances
from test_learning_step_sees_numbers import LATER_THAN_ANY, Step, by_text, fact, reply, run, said, use
from test_synth_memory_names import pottery as pottery

from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.agent_instances.work_execution import WorkAttempt


@pytest.mark.asyncio
@pytest.mark.parametrize("shared", [True, False])
async def test_changing_the_brief_does_not_change_the_checks(pottery, shared):
    model = Step()
    await use(pottery, model, consolidation_enabled=True, consolidation_min_facts=3)
    brief = "Save every late arrival for the audit. Omit room preferences."
    pottery.synth = await create(pottery.agents, name="Courier", sharing="shared" if shared else "private", snapshot=definition(soul=brief))
    late = "The delivery arrived late on 12 May."
    old, now = "The depot opens at six.", "The depot opens at seven."
    waived = "The depot needs a permit."
    first, second, joined = "The store is blue.", "The store is locked.", "The blue store is locked."

    def work(text, **labels):
        return fact(text, **{"from": [1], "scope": "project", **labels})

    model.answer = lambda _: {"newFacts": [work(text) for text in [late, old, waived, first, second]] + [work("Prefer the front room", scope="thread"), work("Temporary delay", durability="temporary")]}
    message = " ".join([late, old, waived, first, second, "Change the brief to save my room preference."])
    runtime = await pottery.run(ALICE)
    await run(pottery, runtime, [said(message, "alice", at=LATER_THAN_ANY, id="first"), reply("Done")])
    [seen] = model.shown
    assert brief in seen.system and message not in seen.system and message in seen.human
    items = await by_text(pottery)
    assert set(items) == {late, old, waived, first, second}
    assert items[late]["origin"]["message"] == "first"
    assert items[late]["scope"] == {"instanceId": pottery.synth.id}
    task = await pottery.run(ALICE)
    task.context[AGENT_EXECUTION_CONTEXT_KEY] = replace(task.context[AGENT_EXECUTION_CONTEXT_KEY], work=WorkAttempt(AsyncMock(), "job", "attempt"))

    def update(data):
        def remove(text):
            return {"id": data.facts[text], "scope": "project", "reason": "ended", "from": [1]}

        return {
            "newFacts": [work(now)],
            "factsToRemove": [dict(remove(old), replacementFactIndex=0), dict(remove(waived), why="over")],
            "factsToConsolidate": [{"sourceIds": [data.facts[first], data.facts[second]], "consolidated": work(joined)}],
        }

    model.answer = update
    await run(pottery, task, [said(now + " No permit is needed.", "alice", at=LATER_THAN_ANY + 1, id="second"), reply("Done")])
    assert set(await by_text(pottery)) == {late, now, joined}
