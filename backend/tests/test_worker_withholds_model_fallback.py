"""DeerFlow's notice that a run moved to another entry never reaches a person's stream or stored events.

A model answered through another of its keys is the model the person chose:
nothing tells them, and no entry's name reaches them. The retry notices and
the final error read as they do with the key from the lists alone. Runs go
through the real worker, the real stream bridge
and run event store, and the graph a run builds for the product's own
configuration with the company's keys held (see ``test_company_keys``).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from test_company_keys import ANSWER, PROVIDER_KEY, agent, key, keys_asked, lists, stand_in  # noqa: F401 - fixtures
from test_worker_stream_subgraph_namespace import _RecordingStreamBridge

from deerflow.runtime import RunManager
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.runtime.runs import worker
from deerflow.runtime.runs.schemas import RunStatus
from deerflow.runtime.runs.worker import _publish_stream_item

THREAD = "thread-keys"


@pytest.fixture
def retried(lists):  # noqa: F811 - the imported fixture
    """Each key is tried twice before the next is asked, so a person is told it is tried again."""
    lists.path.write_text(lists.path.read_text(encoding="utf-8").replace("retry_max_attempts: 1", "retry_max_attempts: 2"), encoding="utf-8")
    return lists


def run(name: str, modes=("values", "messages-tuple", "custom")):
    graph = agent(name)
    bridge = _RecordingStreamBridge()
    events = MemoryRunEventStore()

    async def go():
        manager = RunManager()
        record = await manager.create(THREAD)
        await worker.run_agent(
            bridge,
            manager,
            record,
            ctx=worker.RunContext(checkpointer=InMemorySaver(), event_store=events),
            agent_factory=lambda config: graph,
            graph_input={"messages": [HumanMessage(content="hello")]},
            config={"configurable": {"thread_id": THREAD}},
            stream_modes=list(modes),
            stream_subgraphs=False,
        )
        return record

    record = asyncio.run(go())
    return SimpleNamespace(published=bridge.published, events=events, status=record.status, error=record.error)


def custom(published, kind: str) -> list[dict]:
    return [payload for event, payload in published if event == "custom" and payload.get("type") == kind]


def last_message(published) -> str:
    values = [payload for event, payload in published if event == "values"]
    return values[-1]["messages"][-1]["content"]


def assert_withheld(ran) -> None:
    told = repr(ran.published) + repr(ran.events._events)
    assert "llm_model_fallback" not in told
    assert "large~" not in told


def test_a_person_is_not_told_another_key_answered(retried, stand_in):  # noqa: F811
    # With the provider's key alone, refused: what a person reads.
    stand_in.refused = {PROVIDER_KEY}
    before = run("large-precise")
    retries_before = custom(before.published, "llm_retry")
    assert retries_before
    # One notice for each entry tried, the same words each time, naming none.
    (notice,) = {repr(item) for item in retries_before}
    asked_before = len(stand_in.seen)

    retried.hold(key("one", 1, "gpt-4.1"))
    stand_in.seen.clear()

    # The company key, second in the order, answers.
    answered = run("large")
    assert keys_asked(stand_in) == [PROVIDER_KEY, PROVIDER_KEY, "one-stand-in"]
    assert answered.status == RunStatus.success
    assert last_message(answered.published) == ANSWER
    assert [repr(item) for item in custom(answered.published, "llm_retry")] == [notice]
    assert_withheld(answered)

    # Every key refused: it ends as it ended with the provider's key alone, one notice more.
    stand_in.seen.clear()
    stand_in.refused = {PROVIDER_KEY, "one-stand-in"}
    failed = run("large")
    assert (failed.status, failed.error) == (before.status, before.error)
    assert last_message(failed.published) == last_message(before.published)
    assert [repr(item) for item in custom(failed.published, "llm_retry")] == [notice] * (len(stand_in.seen) // 2)
    assert len(stand_in.seen) == 2 * (asked_before // 2 + 1)
    assert_withheld(failed)


def test_a_run_streaming_custom_events_alone_is_not_told_either(retried, stand_in):  # noqa: F811
    stand_in.refused = {PROVIDER_KEY}
    retried.hold(key("one", 1, "gpt-4.1"))
    answered = run("large", modes=["custom"])
    assert answered.status == RunStatus.success
    assert keys_asked(stand_in) == [PROVIDER_KEY, PROVIDER_KEY, "one-stand-in"]
    assert custom(answered.published, "llm_retry")
    assert_withheld(answered)


@pytest.mark.asyncio
@pytest.mark.parametrize("namespace", [(), ("tools:call_1",)])
async def test_the_notice_is_dropped_for_a_subagent_too(namespace):
    published = []
    added = []

    class Bridge:
        async def publish(self, run_id, event, payload):
            published.append((event, payload))

    class Events:
        async def add(self, chunk):
            added.append(chunk)

    notice = {"type": "llm_model_fallback", "from_model": "large", "to_model": "large~one", "reason": "transient", "message": "Model 'large' is unavailable."}
    retry = {"type": "llm_retry", "attempt": 1, "max_attempts": 2, "wait_ms": 0, "reason": "transient", "message": "Retrying."}
    for chunk in (notice, retry):
        await _publish_stream_item(bridge=Bridge(), run_id="run-1", mode="custom", chunk=chunk, namespace=namespace, file_tool_chunk_batcher=None, subagent_events=Events())

    assert [payload for _, payload in published] == [retry]
    assert added == ([] if namespace else [retry])
