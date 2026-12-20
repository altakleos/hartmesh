"""Regression tests for _find_usage_recorder callback shape handling.

Bytedance issue #3107 BUG-002: When LangChain passes ``config["callbacks"]`` as
an ``AsyncCallbackManager`` (instead of a plain list), the previous
``for cb in callbacks`` loop raised ``TypeError: 'AsyncCallbackManager' object
is not iterable``. ToolErrorHandlingMiddleware then converted the entire ``task``
tool call into an error ToolMessage, losing the subagent result.
"""

from types import SimpleNamespace

from langchain_core.callbacks import AsyncCallbackManager, CallbackManager

from deerflow.tools.builtins.task_tool import _find_usage_recorder


class _RecorderHandler:
    def record_external_llm_usage_records(self, records):
        self.records = records


class _OtherHandler:
    pass


def _make_runtime(callbacks):
    return SimpleNamespace(config={"callbacks": callbacks})


def test_find_usage_recorder_with_plain_list():
    recorder = _RecorderHandler()
    runtime = _make_runtime([_OtherHandler(), recorder])
    assert _find_usage_recorder(runtime) is recorder


def test_find_usage_recorder_with_async_callback_manager():
    """LangChain wraps callbacks in AsyncCallbackManager for async tool runs.

    The old implementation raised TypeError here. The recorder lives on
    ``manager.handlers``; we must look there too.
    """
    recorder = _RecorderHandler()
    manager = AsyncCallbackManager(handlers=[_OtherHandler(), recorder])
    runtime = _make_runtime(manager)
    assert _find_usage_recorder(runtime) is recorder


def test_find_usage_recorder_with_sync_callback_manager():
    """Sync flavor of the same wrapper used by some langchain code paths."""
    recorder = _RecorderHandler()
    manager = CallbackManager(handlers=[recorder])
    runtime = _make_runtime(manager)
    assert _find_usage_recorder(runtime) is recorder


def test_find_usage_recorder_returns_none_when_no_recorder():
    manager = AsyncCallbackManager(handlers=[_OtherHandler()])
    runtime = _make_runtime(manager)
    assert _find_usage_recorder(runtime) is None


def test_find_usage_recorder_handles_empty_manager():
    manager = AsyncCallbackManager(handlers=[])
    runtime = _make_runtime(manager)
    assert _find_usage_recorder(runtime) is None


def test_find_usage_recorder_returns_none_for_none_runtime():
    assert _find_usage_recorder(None) is None


def test_find_usage_recorder_returns_none_when_callbacks_is_none():
    runtime = _make_runtime(None)
    assert _find_usage_recorder(runtime) is None


def test_find_usage_recorder_returns_none_for_single_handler_object():
    """A single handler instance (not wrapped in a list or manager) should not crash.

    LangChain's contract is that ``config["callbacks"]`` is a list-or-manager,
    but we treat any other shape defensively rather than letting a ``for`` loop
    blow up at runtime.
    """
    runtime = _make_runtime(_RecorderHandler())
    assert _find_usage_recorder(runtime) is None


def test_find_usage_recorder_returns_none_when_config_not_dict():
    """Defensive: a runtime without a dict-shaped config should not raise."""
    runtime = SimpleNamespace(config="not-a-dict")
    assert _find_usage_recorder(runtime) is None


def test_a_subagents_stand_in_is_stored_once_in_its_parents_run_events():
    """Another model answered inside a subagent: the parent run's events say so, with the subagent's task id."""
    import asyncio

    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.journal import RunJournal
    from deerflow.tools.builtins.task_tool import _report_subagent_usage

    store = MemoryRunEventStore()
    journal = RunJournal("r-parent", "t-parent", store, flush_threshold=100)
    told = {"asked": "Asked Model", "answered": "Other Model", "reason": "limit_reached", "message_id": "lc_run--m1", "type": "llm.stand_in"}
    result = SimpleNamespace(task_id="execution-1", external_task_id="call-1", token_usage_records=[], usage_reported=False, stand_ins=[told])

    # Reported at each poll that sees the task end, and once more by the final report: stored once.
    _report_subagent_usage(_make_runtime([_OtherHandler(), journal]), result)
    _report_subagent_usage(_make_runtime([journal]), result, final=True)
    asyncio.run(journal.flush())
    events = asyncio.run(store.list_events("t-parent", "r-parent"))

    (event,) = [event for event in events if event["event_type"] == "llm.stand_in"]
    assert event["content"] == {"asked": "Asked Model", "answered": "Other Model", "reason": "limit_reached", "message_id": "lc_run--m1"}
    assert event["metadata"]["task_id"] == "call-1"
    assert event["category"] == "trace"
