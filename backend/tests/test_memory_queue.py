import contextlib
import threading
import time
from unittest.mock import MagicMock, call, patch

import pytest

from deerflow.agents.memory.backends.deermem.deermem.config import DeerMemConfig
from deerflow.agents.memory.backends.deermem.deermem.core.queue import ConversationContext, MemoryUpdateQueue

_QUEUE_MODULE = "deerflow.agents.memory.backends.deermem.deermem.core.queue"


def _queue(updater: MagicMock | None = None) -> MemoryUpdateQueue:
    """A MemoryUpdateQueue with DI config + a (mock) updater; timer disabled."""
    return MemoryUpdateQueue(DeerMemConfig(), updater or MagicMock())


def test_queue_add_preserves_existing_correction_flag_for_same_thread() -> None:
    queue = _queue()
    with patch.object(queue, "_schedule_timer"):
        queue.add(thread_id="thread-1", messages=["first"], signals=frozenset({"correction"}))
        queue.add(thread_id="thread-1", messages=["second"], signals=frozenset())

    assert len(queue._items) == 1
    assert queue._items[0].messages == ["second"]
    assert "correction" in queue._items[0].signals


def test_process_queue_forwards_correction_flag_to_updater() -> None:
    mock_updater = MagicMock()
    mock_updater.update_memory.return_value = True
    queue = _queue(mock_updater)
    queue._items = [ConversationContext(thread_id="thread-1", messages=["conversation"], agent_name="lead_agent", signals=frozenset({"correction"}))]

    queue._process_queue()

    mock_updater.update_memory.assert_called_once_with(
        messages=["conversation"],
        thread_id="thread-1",
        agent_name="lead_agent",
        signals=frozenset({"correction"}),
        user_id=None,
        trace_id=None,
        bypass_watermark=False,
        judge=True,
    )


def test_queue_add_preserves_existing_reinforcement_flag_for_same_thread() -> None:
    queue = _queue()
    with patch.object(queue, "_schedule_timer"):
        queue.add(thread_id="thread-1", messages=["first"], signals=frozenset({"reinforcement"}))
        queue.add(thread_id="thread-1", messages=["second"], signals=frozenset())

    assert len(queue._items) == 1
    assert queue._items[0].messages == ["second"]
    assert "reinforcement" in queue._items[0].signals


def test_process_queue_forwards_reinforcement_flag_to_updater() -> None:
    mock_updater = MagicMock()
    mock_updater.update_memory.return_value = True
    queue = _queue(mock_updater)
    queue._items = [ConversationContext(thread_id="thread-1", messages=["conversation"], agent_name="lead_agent", signals=frozenset({"reinforcement"}))]

    queue._process_queue()

    mock_updater.update_memory.assert_called_once_with(
        messages=["conversation"],
        thread_id="thread-1",
        agent_name="lead_agent",
        signals=frozenset({"reinforcement"}),
        user_id=None,
        trace_id=None,
        bypass_watermark=False,
        judge=True,
    )


def test_flush_nowait_cancels_existing_timer_and_starts_immediate_timer() -> None:
    queue = _queue()
    existing_timer = MagicMock()
    queue._timer = existing_timer
    created_timer = MagicMock()

    with patch("deerflow.agents.memory.backends.deermem.deermem.core.queue.threading.Timer", return_value=created_timer) as timer_cls:
        queue.flush_nowait()

    existing_timer.cancel.assert_called_once_with()
    timer_cls.assert_called_once_with(0, queue._process_queue)
    assert created_timer.daemon is True
    created_timer.start.assert_called_once_with()
    assert queue._timer is created_timer


def test_add_nowait_cancels_existing_timer_and_starts_immediate_timer() -> None:
    queue = _queue()
    existing_timer = MagicMock()
    queue._timer = existing_timer
    created_timer = MagicMock()

    with patch("deerflow.agents.memory.backends.deermem.deermem.core.queue.threading.Timer", return_value=created_timer) as timer_cls:
        queue.add_nowait(thread_id="thread-1", messages=["conversation"], agent_name="lead-agent")

    existing_timer.cancel.assert_called_once_with()
    timer_cls.assert_called_once_with(0, queue._process_queue)
    assert queue.pending_count == 1
    assert queue._items[0].agent_name == "lead-agent"
    assert created_timer.daemon is True
    created_timer.start.assert_called_once_with()


def test_process_queue_defers_reprocess_when_already_processing() -> None:
    """When a timer fires while a worker is active, ``_process_queue`` must set the
    deferred-rerun flag instead of spinning up a tight 0-delay Timer chain.

    The old behavior re-scheduled a 0-delay Timer on every re-entry while busy,
    burning a fresh thread each time. The fix defers a single re-run via
    ``_reprocess_pending`` that the finishing worker honors once.
    """
    queue = _queue()
    queue._processing = True

    with patch("deerflow.agents.memory.backends.deermem.deermem.core.queue.threading.Timer") as timer_cls:
        queue._process_queue()

    timer_cls.assert_not_called()
    assert queue._reprocess_pending is True


def test_finishing_worker_reschedules_once_when_reprocess_pending() -> None:
    """A worker that finishes with ``_reprocess_pending`` set and work still queued
    schedules exactly one follow-up run (not a per-arrival timer spin)."""
    mock_updater = MagicMock()
    queue = _queue(mock_updater)
    queue._items = [ConversationContext(thread_id="thread-1", messages=["first"], agent_name="lead_agent")]
    queue._reprocess_pending = True
    created_timer = MagicMock()

    def _enqueue_more_while_processing(**_kwargs) -> bool:
        # Simulate a new update arriving mid-processing so the finally block sees
        # remaining work and reschedules exactly once.
        queue._items.append(ConversationContext(thread_id="thread-2", messages=["second"], agent_name="lead_agent"))
        return True

    mock_updater.update_memory.side_effect = _enqueue_more_while_processing

    with patch("deerflow.agents.memory.backends.deermem.deermem.core.queue.threading.Timer", return_value=created_timer) as timer_cls:
        queue._process_queue()

    timer_cls.assert_called_once_with(0.05, queue._process_queue)
    assert created_timer.daemon is True
    created_timer.start.assert_called_once_with()
    assert queue._reprocess_pending is False


def test_finishing_worker_does_not_reschedule_when_no_work_remains() -> None:
    """The deferred re-run is cleared even when nothing is left to process, so a
    stray flag never leaves a dangling ``_reprocess_pending``."""
    mock_updater = MagicMock()
    mock_updater.update_memory.return_value = True
    queue = _queue(mock_updater)
    queue._items = [ConversationContext(thread_id="thread-1", messages=["only"], agent_name="lead_agent")]
    queue._reprocess_pending = True

    with patch("deerflow.agents.memory.backends.deermem.deermem.core.queue.threading.Timer") as timer_cls:
        queue._process_queue()

    timer_cls.assert_not_called()
    assert queue._reprocess_pending is False


def test_flush_nowait_is_non_blocking() -> None:
    queue = _queue()
    started = threading.Event()
    finished = threading.Event()

    def _slow_process_queue() -> None:
        started.set()
        time.sleep(0.2)
        finished.set()

    queue._process_queue = _slow_process_queue

    start = time.perf_counter()
    queue.flush_nowait()
    elapsed = time.perf_counter() - start

    assert started.wait(0.1) is True
    assert elapsed < 0.1
    assert finished.is_set() is False
    assert finished.wait(1.0) is True


def test_queue_keeps_updates_for_different_agents_in_same_thread() -> None:
    queue = _queue()
    with patch.object(queue, "_rearm_timer_locked"):
        queue.add(thread_id="thread-1", messages=["agent-a"], agent_name="agent-a")
        queue.add(thread_id="thread-1", messages=["agent-b"], agent_name="agent-b")

    assert queue.pending_count == 2
    assert [context.agent_name for context in queue._items] == ["agent-a", "agent-b"]


def test_a_deleted_conversation_leaves_the_queue_and_the_others_stay() -> None:
    queue = _queue()
    with patch.object(queue, "_schedule_timer"):
        for thread_id, user_id in (("thread-1", "ann"), ("thread-2", "ann"), ("thread-1", None)):
            queue.add(thread_id=thread_id, messages=["words"], user_id=user_id)
        queue.add_nowait(thread_id="thread-1", messages=["words"], user_id="ann")
        assert queue.forget_thread("thread-1") is True
    assert [item.thread_id for item in queue._items] == ["thread-2"]


def test_a_batch_that_was_already_taken_skips_a_deleted_conversation_and_tells_of_one_it_is_writing() -> None:
    """The worker takes several at once; only the one whose update has begun can still write."""
    began, go_on, answers = threading.Event(), threading.Event(), []
    updater = MagicMock()

    def update(**_values):
        began.set()
        go_on.wait(5)
        return True

    updater.update_memory.side_effect = update
    queue = _queue(updater)
    with patch.object(queue, "_schedule_timer"):
        for thread_id in ("thread-1", "thread-2", "thread-3"):
            queue.add(thread_id=thread_id, messages=["words"], user_id="ann")
    worker = threading.Thread(target=lambda: queue.flush(skip_inter_item_delay=True), daemon=True)
    worker.start()
    assert began.wait(5)
    answers += [queue.forget_thread("thread-1"), queue.forget_thread("thread-2")]
    go_on.set()
    worker.join(5)
    assert answers == [False, True] and queue.forget_thread("thread-1") is True
    assert [entry.kwargs["thread_id"] for entry in updater.update_memory.call_args_list] == ["thread-1", "thread-3"]


def test_queue_still_coalesces_updates_for_same_agent_in_same_thread() -> None:
    queue = _queue()
    with patch.object(queue, "_schedule_timer"):
        queue.add(thread_id="thread-1", messages=["first"], agent_name="agent-a", signals=frozenset({"correction"}))
        queue.add(thread_id="thread-1", messages=["second"], agent_name="agent-a", signals=frozenset())

    assert queue.pending_count == 1
    assert queue._items[0].agent_name == "agent-a"
    assert queue._items[0].messages == ["second"]
    assert "correction" in queue._items[0].signals


def test_process_queue_updates_different_agents_in_same_thread_separately() -> None:
    queue = _queue()
    with patch.object(queue, "_rearm_timer_locked"):
        queue.add(thread_id="thread-1", messages=["agent-a"], agent_name="agent-a")
        queue.add(thread_id="thread-1", messages=["agent-b"], agent_name="agent-b")

    mock_updater = MagicMock()
    mock_updater.update_memory.return_value = True
    queue._updater = mock_updater

    with patch("deerflow.agents.memory.backends.deermem.deermem.core.queue.time.sleep"):
        queue.flush()

    assert mock_updater.update_memory.call_count == 2
    mock_updater.update_memory.assert_has_calls(
        [
            call(messages=["agent-a"], thread_id="thread-1", agent_name="agent-a", signals=frozenset(), user_id=None, trace_id=None, bypass_watermark=False, judge=True),
            call(messages=["agent-b"], thread_id="thread-1", agent_name="agent-b", signals=frozenset(), user_id=None, trace_id=None, bypass_watermark=False, judge=True),
        ]
    )


def test_process_queue_forwards_trace_id_to_updater() -> None:
    mock_updater = MagicMock()
    mock_updater.update_memory.return_value = True
    queue = _queue(mock_updater)
    queue._items = [ConversationContext(thread_id="thread-1", messages=["conversation"], agent_name="lead_agent", trace_id="trace-memory-1")]

    queue._process_queue()

    mock_updater.update_memory.assert_called_once_with(
        messages=["conversation"],
        thread_id="thread-1",
        agent_name="lead_agent",
        signals=frozenset(),
        user_id=None,
        trace_id="trace-memory-1",
        bypass_watermark=False,
        judge=True,
    )


# ---------------------------------------------------------------------------
# shutdown_flush / flush_sync (graceful-shutdown drain) — review carry-overs.
# The queue is a daemon-timer + in-memory buffer, so anything pending at
# process exit is lost. flush_sync waits, within a hard timeout, for whichever
# worker holds pending contexts and drains what no worker holds.
# ---------------------------------------------------------------------------

_QUEUE_MODULE = "deerflow.agents.memory.backends.deermem.deermem.core.queue"


def test_flush_sync_noop_on_empty_queue() -> None:
    """flush_sync short-circuits and returns True when there is nothing to drain."""
    queue = _queue()
    assert queue.pending_count == 0
    assert queue.flush_sync(timeout=5.0) is True


def test_flush_sync_drains_pending_queue_and_returns_true() -> None:
    """flush_sync runs the synchronous flush() and waits until the queue is idle."""
    mock_updater = MagicMock()
    mock_updater.update_memory.return_value = True
    queue = _queue(mock_updater)
    queue._items = [ConversationContext(thread_id="thread-1", messages=["conversation"], agent_name="lead_agent")]

    with (
        patch(_QUEUE_MODULE + ".MemoryUpdater", create=True),
        patch(_QUEUE_MODULE + ".time.sleep"),
    ):
        completed = queue.flush_sync(timeout=5.0)

    assert completed is True
    assert queue.pending_count == 0
    mock_updater.update_memory.assert_called_once_with(
        messages=["conversation"],
        thread_id="thread-1",
        agent_name="lead_agent",
        signals=frozenset(),
        user_id=None,
        trace_id=None,
        bypass_watermark=False,
        judge=False,
    )


def test_flush_sync_returns_false_when_flush_exceeds_timeout() -> None:
    """flush_sync does not block past ``timeout``; a slow flush returns False."""
    queue = _queue()
    queue._items = [ConversationContext(thread_id="thread-1", messages=["conversation"], agent_name="lead_agent")]
    release = threading.Event()

    def _slow_flush() -> None:
        # Block until the test releases us (well past the flush_sync timeout).
        release.wait(timeout=5.0)

    with patch.object(queue, "flush", side_effect=_slow_flush):
        completed = queue.flush_sync(timeout=0.1)

    assert completed is False
    # The queue was not drained because flush() never returned.
    assert queue.pending_count == 1
    # Release the daemon thread so it does not linger past the test.
    release.set()


def _run_inflight_worker(queue: MemoryUpdateQueue, release: threading.Event) -> threading.Thread:
    """Start a thread that mimics _process_queue's "pulled contexts, mid-LLM" state.

    It claims ``_processing`` (so the queue looks idle by ``pending_count`` but
    a worker is in flight), blocks on ``release``, then clears the flag and
    notifies waiters on the way out.
    """

    def _inflight() -> None:
        with queue._lock:
            queue._processing = True
        release.wait(timeout=5.0)
        with queue._changed:
            queue._processing = False
            queue._changed.notify_all()

    thread = threading.Thread(target=_inflight, name="fake-inflight-worker", daemon=True)
    thread.start()
    # Wait until the fake worker has claimed _processing.
    while not queue.is_processing:
        time.sleep(0.005)
    return thread


def test_flush_sync_waits_for_inflight_worker_and_returns_false_if_unfinished() -> None:
    """flush_sync must not report success while an in-flight _process_queue is
    still mid-LLM-call — the contexts it already pulled out would be lost on
    exit. It waits for the in-flight worker (bounded) and returns False when the
    worker does not finish within the budget (review comment #1)."""
    queue = _queue()
    release = threading.Event()
    inflight = _run_inflight_worker(queue, release)

    try:
        completed = queue.flush_sync(timeout=0.2)
    finally:
        release.set()
        inflight.join(timeout=5.0)

    assert completed is False


def test_flush_sync_returns_true_when_inflight_worker_finishes_in_budget() -> None:
    """When the in-flight worker finishes within the budget, flush_sync waits
    for it and reports success (review comment #1, positive case)."""
    queue = _queue()
    release = threading.Event()
    inflight = _run_inflight_worker(queue, release)

    # Let the in-flight worker finish well within the budget.
    release.set()

    completed = queue.flush_sync(timeout=5.0)
    inflight.join(timeout=5.0)

    assert completed is True
    assert queue.is_processing is False


def test_flush_sync_returns_false_when_flush_raises() -> None:
    """flush_sync reports failure (not success) when flush() raises, so the
    caller never logs a contradictory 'completed' next to the exception
    (review comment #2)."""
    queue = _queue()
    queue._items = [ConversationContext(thread_id="thread-1", messages=["conversation"], agent_name="lead_agent")]

    with patch.object(queue, "flush", side_effect=RuntimeError("boom")):
        completed = queue.flush_sync(timeout=5.0)

    assert completed is False


def test_flush_sync_skips_inter_item_delay_on_drain_path() -> None:
    """On the shutdown-drain path the per-item rate-limit sleep is skipped so
    the bounded timeout covers as many items as possible (review comment #5)."""
    mock_updater = MagicMock()
    mock_updater.update_memory.return_value = True
    queue = _queue(mock_updater)
    queue._items = [ConversationContext(thread_id=f"thread-{i}", messages=["conversation"], agent_name="lead_agent") for i in range(3)]

    with patch(_QUEUE_MODULE + ".time.sleep") as mock_sleep:
        completed = queue.flush_sync(timeout=5.0)

    assert completed is True
    assert queue.pending_count == 0
    # No inter-item rate-limit sleep on the drain path.
    mock_sleep.assert_not_called()
    assert mock_updater.update_memory.call_count == 3


def test_cancel_by_agent_drops_matching_pending_and_preserves_others() -> None:
    """#5037: deleting/clearing an agent must drop its debounce buffer only."""
    queue = _queue()
    with patch.object(queue, "_schedule_timer"):
        queue.add(thread_id="t1", messages=["keep"], agent_name="alice", user_id="u1")
        queue.add(thread_id="t2", messages=["drop"], agent_name="bob", user_id="u1")
        queue.add(thread_id="t3", messages=["other-user"], agent_name="bob", user_id="u2")

    existing_timer = MagicMock()
    queue._timer = existing_timer

    removed = queue.cancel_by_agent("bob", user_id="u1")

    assert removed == 1
    assert queue.pending_count == 2
    assert {(c.agent_name, c.user_id) for c in queue._items} == {("alice", "u1"), ("bob", "u2")}
    existing_timer.cancel.assert_not_called()


def test_cancel_by_agent_all_agents_for_user_cancels_timer_when_empty() -> None:
    queue = _queue()
    with patch.object(queue, "_schedule_timer"):
        queue.add(thread_id="t1", messages=["a"], agent_name="alice", user_id="u1")
        queue.add(thread_id="t2", messages=["b"], agent_name="bob", user_id="u1")
        queue.add(thread_id="t3", messages=["c"], agent_name="alice", user_id="u2")

    existing_timer = MagicMock()
    queue._timer = existing_timer

    removed = queue.cancel_by_agent(user_id="u1", all_agents=True)

    assert removed == 2
    assert queue.pending_count == 1
    assert queue._items[0].user_id == "u2"
    existing_timer.cancel.assert_not_called()

    removed_rest = queue.cancel_by_agent(user_id="u2", all_agents=True)
    assert removed_rest == 1
    assert queue.pending_count == 0
    existing_timer.cancel.assert_called_once_with()
    assert queue._timer is None


def test_cancel_by_agent_without_user_id_only_drops_legacy_scope() -> None:
    """user_id=None mirrors storage: legacy root only, not every user."""
    queue = _queue()
    with patch.object(queue, "_schedule_timer"):
        queue.add(thread_id="t1", messages=["legacy"], agent_name="bob", user_id=None)
        queue.add(thread_id="t2", messages=["alice"], agent_name="bob", user_id="u1")
        queue.add(thread_id="t3", messages=["other"], agent_name="alice", user_id=None)

    removed = queue.cancel_by_agent("bob", user_id=None)

    assert removed == 1
    assert {(c.agent_name, c.user_id) for c in queue._items} == {("bob", "u1"), ("alice", None)}


def test_cancel_all_agents_without_user_id_only_drops_legacy_scope() -> None:
    queue = _queue()
    with patch.object(queue, "_schedule_timer"):
        queue.add(thread_id="t1", messages=["legacy-a"], agent_name="a", user_id=None)
        queue.add(thread_id="t2", messages=["legacy-b"], agent_name="b", user_id=None)
        queue.add(thread_id="t3", messages=["named"], agent_name="a", user_id="u1")

    removed = queue.cancel_by_agent(user_id=None, all_agents=True)

    assert removed == 2
    assert queue.pending_count == 1
    assert queue._items[0].user_id == "u1"


def test_cancel_by_agent_does_not_touch_in_flight_batch() -> None:
    """Contexts already pulled out of `_items` keep running (#5037 residual)."""
    mock_updater = MagicMock()
    mock_updater.update_memory.return_value = True
    queue = _queue(mock_updater)
    with patch.object(queue, "_schedule_timer"):
        queue.add(thread_id="t1", messages=["in-flight"], agent_name="bob", user_id="u1")
        queue.add(thread_id="t2", messages=["still-pending"], agent_name="bob", user_id="u1")

    with queue._lock:
        in_flight = queue._items[:1]
        queue._items = queue._items[1:]
        queue._processing = True

    removed = queue.cancel_by_agent("bob", user_id="u1")
    assert removed == 1
    assert queue.pending_count == 0
    # Simulate the worker finishing the already-pulled context.
    mock_updater.update_memory(
        messages=in_flight[0].messages,
        thread_id=in_flight[0].thread_id,
        agent_name=in_flight[0].agent_name,
        signals=frozenset(),
        user_id=in_flight[0].user_id,
        trace_id=None,
        bypass_watermark=False,
        judge=True,
    )
    mock_updater.update_memory.assert_called_once()


# ---------------------------------------------------------------------------
# flush_sync beside other workers. Events force each order; the short joins only
# assert that a caller is still waiting.
# ---------------------------------------------------------------------------


class _HeldUpdater:
    """Holds every save until ``release``; ``saved`` lists the threads written."""

    def __init__(self, *, result: bool = True) -> None:
        self.saving = threading.Event()
        self.release = threading.Event()
        self.saved: list[str] = []
        self._result = result

    def update_memory(self, *, thread_id: str, **_kwargs) -> bool:
        self.saving.set()
        assert self.release.wait(timeout=10)
        if self._result:
            self.saved.append(thread_id)
        return self._result


def _flush_in_thread(queue: MemoryUpdateQueue, timeout: float = 30.0) -> tuple[threading.Thread, list]:
    """Call flush_sync on a thread; record what it returned and what was saved by then."""
    returned: list = []
    caller = threading.Thread(target=lambda: returned.append((queue.flush_sync(timeout), list(queue._updater.saved))), daemon=True)
    caller.start()
    return caller, returned


def _start(target) -> threading.Thread:
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread


def test_flush_sync_waits_for_a_timer_that_takes_the_work_before_the_drain() -> None:
    updater = _HeldUpdater()
    queue = _queue(updater)
    drained = threading.Event()
    real_flush = queue.flush
    timers = []

    def _timer_first(**kwargs) -> None:
        # flush_sync has seen no worker; the debounce timer now gets there first.
        timers.append(_start(lambda: queue._process_queue(due_only=False)))
        assert updater.saving.wait(timeout=10)
        real_flush(**kwargs)
        drained.set()

    with patch.object(queue, "_schedule_timer"), patch.object(queue, "flush", _timer_first):
        queue.add("t", ["m"])
        caller, returned = _flush_in_thread(queue)
        assert drained.wait(timeout=10)
        caller.join(timeout=0.5)
        waiting = caller.is_alive()
        updater.release.set()
        caller.join(timeout=10)
        timers[0].join(timeout=10)

    assert waiting
    assert returned == [(True, ["t"])]


def test_two_flush_sync_calls_both_wait_for_the_save() -> None:
    updater = _HeldUpdater()
    queue = _queue(updater)
    with patch.object(queue, "_schedule_timer"):
        queue.add("t", ["m"])
        first, first_returned = _flush_in_thread(queue)
        assert updater.saving.wait(timeout=10)
        second, second_returned = _flush_in_thread(queue)
        second.join(timeout=0.5)
        waiting = first.is_alive() and second.is_alive()
        updater.release.set()
        first.join(timeout=10)
        second.join(timeout=10)

    assert waiting
    assert first_returned == second_returned == [(True, ["t"])]


def test_flush_sync_does_not_wait_for_the_thread_that_saved_to_exit() -> None:
    updater = _HeldUpdater()
    queue = _queue(updater)
    leave = threading.Event()

    def _long_lived() -> None:
        # A pool thread: it outlives the flush it ran.
        queue.flush()
        leave.wait(timeout=60)

    with patch.object(queue, "_schedule_timer"):
        queue.add("t", ["m"])
        worker = _start(_long_lived)
        assert updater.saving.wait(timeout=10)
        caller, returned = _flush_in_thread(queue)
        updater.release.set()
        caller.join(timeout=10)
        returned_in_time = not caller.is_alive()
        leave.set()
        worker.join(timeout=10)

    assert returned_in_time
    assert returned == [(True, ["t"])]


@pytest.mark.parametrize("timeout", [0, -1])
def test_flush_sync_without_budget_starts_one_drain_and_returns_at_once(timeout: float) -> None:
    queue = _queue()
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    drains: list[str] = []

    def _held_flush(**_kwargs) -> None:
        drains.append("drain")
        started.set()
        assert release.wait(timeout=10)
        finished.set()

    with patch.object(queue, "_schedule_timer"), patch.object(queue, "flush", _held_flush):
        queue.add("t", ["m"])
        assert queue.flush_sync(timeout) is False
        # It came back while the drain was still held.
        assert not finished.is_set()
        assert started.wait(timeout=10)
        release.set()
        assert finished.wait(timeout=10)

    assert drains == ["drain"]


def _call_in_thread(queue: MemoryUpdateQueue) -> tuple[threading.Thread, list[bool]]:
    """flush_sync with a budget far longer than the test waits for the caller."""
    returned: list[bool] = []
    return _start(lambda: returned.append(queue.flush_sync(60))), returned


def test_flush_sync_returns_when_its_drain_ends_without_a_batch() -> None:
    queue = _queue()
    real_flush = queue.flush

    def _nothing_left(**kwargs) -> None:
        # The items go before the drain reaches them, so no batch ends and notifies.
        queue.cancel_by_agent(all_agents=True)
        real_flush(**kwargs)

    with patch.object(queue, "_schedule_timer"), patch.object(queue, "flush", _nothing_left):
        queue.add("t", ["m"])
        caller, returned = _call_in_thread(queue)
        caller.join(timeout=10)

    assert returned == [True]


def test_flush_sync_gives_up_as_soon_as_its_drain_raises() -> None:
    queue = _queue()

    with patch.object(queue, "_schedule_timer"), patch.object(queue, "flush", side_effect=RuntimeError("boom")) as flush:
        queue.add("t", ["m"])
        caller, returned = _call_in_thread(queue)
        caller.join(timeout=10)

    assert returned == [False]
    flush.assert_called_once()


def test_flush_sync_woken_during_its_drain_does_not_start_another() -> None:
    queue = _queue()
    real_flush, real_wait = queue.flush, queue._changed.wait
    release, waits = threading.Event(), threading.Semaphore(0)
    before = set(threading.enumerate())

    def _held_flush(**kwargs) -> None:
        assert release.wait(timeout=30)
        real_flush(**kwargs)

    def _counted_wait(timeout=None) -> bool:
        waits.release()  # Still locked: a notifier gets in only once this waits.
        return real_wait(timeout)

    with patch.object(queue, "_schedule_timer"), patch.object(queue, "flush", _held_flush), patch.object(queue._changed, "wait", _counted_wait):
        queue.add("t", ["m"])
        caller, returned = _call_in_thread(queue)
        assert waits.acquire(timeout=10)
        with queue._changed:
            queue._changed.notify_all()
        assert waits.acquire(timeout=10)
        drains = [thread for thread in set(threading.enumerate()) - before if thread.name == "memory-shutdown-flush"]
        release.set()
        caller.join(timeout=10)

    assert len(drains) == 1
    assert returned == [True]


def test_flush_sync_also_saves_what_is_added_while_it_drains() -> None:
    queue = _queue()

    def _update(*, thread_id: str, **_kwargs) -> bool:
        if thread_id == "first":
            queue.add("second", ["m"])
        return True

    queue._updater.update_memory.side_effect = _update
    with patch.object(queue, "_schedule_timer"):
        queue.add("first", ["m"])
        assert queue.flush_sync(10) is True

    assert [c.kwargs["thread_id"] for c in queue._updater.update_memory.call_args_list] == ["first", "second"]


@pytest.mark.parametrize(
    ("outcome", "taken_by"),
    [
        (False, "drain"),
        (False, "earlier worker"),
        (RuntimeError("boom"), "drain"),
        (RuntimeError("boom"), "earlier worker"),
        # Only from the other worker: in flush_sync's own thread it would end the run.
        (SystemExit(), "earlier worker"),
    ],
    ids=["refused-drain", "refused-worker", "raised-drain", "raised-worker", "killed-worker"],
)
def test_flush_sync_returns_false_when_a_save_fails(outcome, taken_by) -> None:
    saving, release = threading.Event(), threading.Event()
    queue = _queue()

    def _update(**_kwargs):
        saving.set()
        assert release.wait(timeout=10)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    def _worker() -> None:
        with contextlib.suppress(SystemExit):
            queue._process_queue(due_only=False)

    queue._updater.update_memory.side_effect = _update
    returned: list[bool] = []
    with patch.object(queue, "_schedule_timer"):
        queue.add("t", ["m"])
        if taken_by == "earlier worker":
            worker = _start(_worker)
            assert saving.wait(timeout=10)
        caller = _start(lambda: returned.append(queue.flush_sync(30)))
        assert saving.wait(timeout=10)
        caller.join(timeout=0.5)
        release.set()
        caller.join(timeout=10)
        if taken_by == "earlier worker":
            worker.join(timeout=10)

    assert returned == [False]
    # The failed update is gone; a later flush has nothing left to lose.
    assert queue.flush_sync(10) is True


# ---------------------------------------------------------------------------
# What arrives while a worker runs.
# ---------------------------------------------------------------------------


class _StepUpdater:
    """Holds the save of each thread id until its ``release`` event is set."""

    def __init__(self, *thread_ids: str) -> None:
        self.entered = {thread_id: threading.Event() for thread_id in thread_ids}
        self.release = {thread_id: threading.Event() for thread_id in thread_ids}
        self.saved: list[str] = []
        self.savers: dict[str, threading.Thread] = {}

    def update_memory(self, *, thread_id: str, **_kwargs) -> bool:
        self.savers[thread_id] = threading.current_thread()
        self.entered[thread_id].set()
        assert self.release[thread_id].wait(timeout=10)
        self.saved.append(thread_id)
        return True


def _idle(queue: MemoryUpdateQueue) -> bool:
    deadline = time.monotonic() + 10
    while queue.pending_count or queue.is_processing:
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


@pytest.mark.parametrize("asked_by", ["add_nowait", "flush_nowait"])
def test_what_is_asked_for_at_once_while_a_worker_runs_is_saved_when_it_ends(asked_by: str) -> None:
    updater = _StepUpdater("first", "second")
    queue = _queue(updater)  # Debounce is 30 seconds: only the forced deadline saves in time.
    try:
        queue.add_nowait(thread_id="first", messages=["m"])
        assert updater.entered["first"].wait(timeout=10)
        if asked_by == "add_nowait":
            queue.add_nowait(thread_id="second", messages=["m"])
        else:
            queue.add(thread_id="second", messages=["m"])
            queue.flush_nowait()
        # No timer of its own; the queue still says that work waits.
        assert queue._timer is None
        assert (queue.pending_count, queue.is_processing) == (1, True)

        updater.release["first"].set()
        assert updater.entered["second"].wait(timeout=10)
        assert queue.is_processing
        updater.release["second"].set()
        assert _idle(queue)
        assert updater.saved == ["first", "second"]
    finally:
        for event in updater.release.values():
            event.set()
        queue.clear()


def test_flush_sync_waits_for_rearmed_worker_that_races_shutdown_drain() -> None:
    """A re-armed timer that claims the queued work before ``flush_sync`` looks again is waited for."""
    updater = _StepUpdater("thread-1", "thread-2")
    queue = _queue(updater)
    real_wait = queue._changed.wait
    waiting = threading.Event()

    def _wait(timeout=None) -> bool:
        waiting.set()
        woken = real_wait(timeout)
        # Each short wait gives up the lock, so the re-armed timer claims the follow-up first.
        deadline = time.monotonic() + 10
        while queue._items and time.monotonic() < deadline:
            real_wait(0.01)
        return woken

    try:
        queue.add_nowait(thread_id="thread-1", messages=["turn-1"])
        assert updater.entered["thread-1"].wait(timeout=10)
        queue.add_nowait(thread_id="thread-2", messages=["pre-compaction"])
        with patch.object(queue._changed, "wait", _wait):
            caller, returned = _flush_in_thread(queue)
            assert waiting.wait(timeout=10)
            updater.release["thread-1"].set()
            assert updater.entered["thread-2"].wait(timeout=10)
            caller.join(timeout=0.5)
            still_waiting = caller.is_alive()
            updater.release["thread-2"].set()
            caller.join(timeout=10)

        assert still_waiting
        assert returned == [(True, ["thread-1", "thread-2"])]
        assert isinstance(updater.savers["thread-2"], threading.Timer)
        assert (queue.pending_count, queue.is_processing) == (0, False)
    finally:
        for event in updater.release.values():
            event.set()
        queue.clear()


def test_flush_sync_drains_items_arriving_during_shutdown_flush() -> None:
    """Items that arrive while a shutdown drain is running must not be left
    behind with a debounce timer armed."""
    processed: list[str] = []
    mock_updater = MagicMock()
    queue = _queue(mock_updater)

    def _update_memory(*, thread_id: str, **_kwargs) -> bool:
        processed.append(thread_id)
        if thread_id == "thread-1":
            queue.add(thread_id="thread-2", messages=["late-arrival"])
        return True

    mock_updater.update_memory.side_effect = _update_memory
    queue._items = [ConversationContext(thread_id="thread-1", messages=["conversation"], agent_name="lead_agent")]

    try:
        completed = queue.flush_sync(timeout=2.0)
        assert completed is True
        assert processed == ["thread-1", "thread-2"]
        assert queue.pending_count == 0
        assert queue.is_processing is False
    finally:
        queue.clear()


def test_flush_sync_enforces_timeout_without_false_positive_on_followup() -> None:
    """flush_sync must loop to drain a follow-up item but still honor the hard
    timeout instead of reporting success while that item is still in flight."""
    item1_done = threading.Event()
    item2_started = threading.Event()
    release_item2 = threading.Event()
    mock_updater = MagicMock()
    queue = _queue(mock_updater)

    def _update_memory(*, thread_id: str, **_kwargs) -> bool:
        if thread_id == "thread-1":
            queue.add(thread_id="thread-2", messages=["slow-followup"])
            item1_done.set()
            return True
        if thread_id == "thread-2":
            item2_started.set()
            release_item2.wait(timeout=5.0)
            return True
        return True

    mock_updater.update_memory.side_effect = _update_memory
    queue._items = [ConversationContext(thread_id="thread-1", messages=["conversation"], agent_name="lead_agent")]

    timeout = 5.0
    start_now = 100.0
    deadline = start_now + timeout
    spawned: list[threading.Thread] = []
    real_thread = threading.Thread

    class _RecordingThread(real_thread):
        def start(self) -> None:
            super().start()
            spawned.append(self)

    real_wait = queue._changed.wait

    def _wait(timeout=None) -> bool:
        # flush_sync starts its drain holding the queue's lock, so the park is
        # here, where the lock is given up, not in Thread.start.
        if len(spawned) < 2:
            return real_wait(timeout)
        # Let the follow-up get item-2 in flight, then expire the deadline.
        limit = time.time() + 5.0
        while not item2_started.is_set() and time.time() < limit:
            real_wait(0.01)
        clock.return_value = deadline + 1.0
        return True

    try:
        with (
            patch(_QUEUE_MODULE + ".time.monotonic", return_value=start_now) as clock,
            patch(_QUEUE_MODULE + ".threading.Thread", _RecordingThread),
            patch.object(queue._changed, "wait", _wait),
        ):
            completed = queue.flush_sync(timeout=timeout)
        assert item2_started.is_set() is True
        assert completed is False
    finally:
        release_item2.set()
        queue.flush_sync(timeout=timeout)
        for worker in spawned:
            worker.join(timeout=5.0)
        queue.clear()


def test_flush_sync_still_starts_a_late_arrival_when_the_budget_expires_before_followup() -> None:
    """A budget that runs out as the first save ends still starts the late arrival.

    As in ``test_a_spent_budget_still_starts_the_personal_memory_update``, the items get a
    try; the arrival is not left to its debounce timer, which would die with the process.
    """
    updater = _StepUpdater("thread-1", "thread-2")
    queue = _queue(updater)
    updater.release["thread-2"].set()
    real_wait = queue._changed.wait
    real_update = updater.update_memory

    def _update(*, thread_id: str, **kwargs) -> bool:
        if thread_id == "thread-1":
            queue.add(thread_id="thread-2", messages=["late-arrival"])
            updater.release["thread-1"].set()
        return real_update(thread_id=thread_id, **kwargs)

    updater.update_memory = _update
    queue._items = [ConversationContext(thread_id="thread-1", messages=["conversation"], agent_name="lead_agent")]

    start_now = 100.0
    before = set(threading.enumerate())

    def _wait(timeout=None) -> bool:
        woken = real_wait(timeout)
        # Let the first drain end, then spend the budget.
        while any(thread.name == "memory-shutdown-flush" for thread in set(threading.enumerate()) - before):
            real_wait(0.01)
        clock.return_value = start_now + 6.0
        return woken

    try:
        with patch(_QUEUE_MODULE + ".time.monotonic", return_value=start_now) as clock, patch.object(queue._changed, "wait", _wait):
            completed = queue.flush_sync(timeout=5.0)
            assert completed is False
            assert updater.entered["thread-2"].wait(timeout=10)
        assert _idle(queue)
        assert updater.saved == ["thread-1", "thread-2"]
    finally:
        queue.clear()


def test_add_nowait_and_flush_nowait_defer_without_spawning_timer_while_processing() -> None:
    """While a worker is active, add_nowait and flush_nowait must defer to it
    instead of spawning a redundant 0-delay timer thread."""
    processed: list[str] = []
    mock_updater = MagicMock()
    queue = _queue(mock_updater)
    queue._items = [ConversationContext(thread_id="thread-1", messages=["conversation"], agent_name="lead_agent")]
    created_timer = MagicMock()
    observations: dict[str, object] = {}

    with patch(_QUEUE_MODULE + ".threading.Timer", return_value=created_timer) as timer_cls:

        def _update_memory(*, thread_id: str, **_kwargs) -> bool:
            processed.append(thread_id)
            if thread_id == "thread-1":
                observations["processing_during_thread1"] = queue._processing
                queue.add_nowait(thread_id="thread-2", messages=["pre-compaction"])
                observations["timer_calls_after_add_nowait"] = timer_cls.call_count
                observations["reprocess_after_add_nowait"] = queue._reprocess_pending

                queue._reprocess_pending = False
                queue.flush_nowait()
                observations["timer_calls_after_flush_nowait"] = timer_cls.call_count
                observations["reprocess_after_flush_nowait"] = queue._reprocess_pending
            return True

        mock_updater.update_memory.side_effect = _update_memory

        queue._process_queue()

        # _process_queue swallows updater exceptions, so assert what the
        # callback observed only after it returns.
        assert observations["processing_during_thread1"] is True
        assert observations["timer_calls_after_add_nowait"] == 0
        assert observations["reprocess_after_add_nowait"] is True
        assert observations["timer_calls_after_flush_nowait"] == 0
        assert observations["reprocess_after_flush_nowait"] is True
        assert queue._reprocess_pending is False
        timer_cls.assert_called_once_with(0.05, queue._process_queue)
        created_timer.start.assert_called_once_with()

        queue._process_queue()

    assert processed == ["thread-1", "thread-2"]
    assert queue.pending_count == 0
