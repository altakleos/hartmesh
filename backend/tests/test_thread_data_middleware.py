from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import START, StateGraph
from langgraph.runtime import Runtime

from deerflow.agents.middlewares.thread_data_middleware import ThreadDataMiddleware
from deerflow.agents.thread_state import ThreadState
from deerflow.config.paths import Paths
from deerflow.persistence.thread_meta.directory_upgrade import DirectoryUpgradeRequired, StorageLayout, migrate_thread_storage


def _as_posix(path: str) -> str:
    return path.replace("\\", "/")


@pytest.mark.parametrize("user_id", [None, "alice"])
def test_restored_thread_data_rebinds_ordinary_paths_without_rewriting_checkpoint(tmp_path, user_id):
    graph = StateGraph(ThreadState)
    graph.add_node("noop", lambda _state: {})
    graph.add_edge(START, "noop")
    saver = InMemorySaver()
    compiled = graph.compile(checkpointer=saver)
    config = {"configurable": {"thread_id": "Daily-1"}}
    old_root = (tmp_path / "users" / user_id if user_id else tmp_path) / "threads" / "Daily-1" / "user-data"
    old_data = {f"{area}_path": str(old_root / area) for area in ("workspace", "uploads", "outputs")}
    old_data["shared_path"] = str(tmp_path / "shared")

    compiled.invoke({"thread_data": old_data}, config)

    current_root = Paths(tmp_path).sandbox_user_data_dir("Daily-1", user_id=user_id)
    restored = compiled.get_state(config).values["thread_data"]
    assert restored == {**old_data, **{f"{area}_path": str(current_root / area) for area in ("workspace", "uploads", "outputs")}}
    assert saver.get_tuple(config).checkpoint["channel_values"]["thread_data"] == old_data


class TestThreadDataMiddleware:
    @pytest.mark.anyio
    @pytest.mark.parametrize("lazy_init", [True, False])
    async def test_explicit_home_requires_qualification_before_selecting_files(self, tmp_path, lazy_init):
        home = tmp_path / "custom"
        middleware = ThreadDataMiddleware(base_dir=str(home), lazy_init=lazy_init)
        expected_paths = middleware._get_thread_paths("Daily", user_id="alice")
        assert not home.exists()
        original = home / "users/alice/threads/Daily/user-data/uploads/report.txt"
        original.parent.mkdir(parents=True)
        original.write_text("historical report")
        runtime = Runtime(context={"thread_id": "Daily", "user_id": "alice"})

        with pytest.raises(DirectoryUpgradeRequired):
            await middleware.abefore_agent({}, runtime)
        assert list((home / "users/alice/threads").iterdir()) == [original.parents[2]]

        migrate_thread_storage(StorageLayout(home), {"Daily": "alice"}, apply=True)
        state = await middleware.abefore_agent({}, runtime)
        assert state["thread_data"] == expected_paths
        assert (Path(state["thread_data"]["uploads_path"]) / "report.txt").read_text() == "historical report"

    def test_before_agent_returns_paths_when_thread_id_present_in_context(self, tmp_path):
        middleware = ThreadDataMiddleware(base_dir=str(tmp_path), lazy_init=True)

        result = middleware.before_agent(state={}, runtime=Runtime(context={"thread_id": "thread-123"}))

        assert result is not None
        assert _as_posix(result["thread_data"]["workspace_path"]).endswith("threads/thread-123/user-data/workspace")
        assert _as_posix(result["thread_data"]["uploads_path"]).endswith("threads/thread-123/user-data/uploads")
        assert _as_posix(result["thread_data"]["outputs_path"]).endswith("threads/thread-123/user-data/outputs")

    def test_before_agent_uses_runtime_user_bucket(self, tmp_path):
        middleware = ThreadDataMiddleware(base_dir=str(tmp_path), lazy_init=True)

        result = middleware.before_agent(
            state={},
            runtime=Runtime(
                context={
                    "thread_id": "thread-123",
                    "user_id": "runtime-user",
                }
            ),
        )

        assert result is not None
        assert "/users/runtime-user/threads/thread-123/" in _as_posix(result["thread_data"]["workspace_path"])

    def test_before_agent_uses_thread_id_from_configurable_when_context_is_none(self, tmp_path, monkeypatch):
        middleware = ThreadDataMiddleware(base_dir=str(tmp_path), lazy_init=True)
        runtime = Runtime(context=None)
        monkeypatch.setattr(
            "deerflow.agents.middlewares.thread_data_middleware.get_config",
            lambda: {"configurable": {"thread_id": "thread-from-config"}},
        )

        result = middleware.before_agent(state={}, runtime=runtime)

        assert result is not None
        assert _as_posix(result["thread_data"]["workspace_path"]).endswith("threads/thread-from-config/user-data/workspace")
        assert runtime.context is None

    def test_before_agent_uses_thread_id_from_configurable_when_context_missing_thread_id(self, tmp_path, monkeypatch):
        middleware = ThreadDataMiddleware(base_dir=str(tmp_path), lazy_init=True)
        runtime = Runtime(context={})
        monkeypatch.setattr(
            "deerflow.agents.middlewares.thread_data_middleware.get_config",
            lambda: {"configurable": {"thread_id": "thread-from-config"}},
        )

        result = middleware.before_agent(state={}, runtime=runtime)

        assert result is not None
        assert _as_posix(result["thread_data"]["uploads_path"]).endswith("threads/thread-from-config/user-data/uploads")
        assert runtime.context == {}

    def test_before_agent_handles_none_context_with_trailing_human_message(self, tmp_path, monkeypatch):
        # Regression: run_id was read via the unguarded `runtime.context`, so a None context plus a
        # trailing HumanMessage raised AttributeError (thread_id still resolves from config.configurable).
        middleware = ThreadDataMiddleware(base_dir=str(tmp_path), lazy_init=True)
        runtime = Runtime(context=None)
        monkeypatch.setattr(
            "deerflow.agents.middlewares.thread_data_middleware.get_config",
            lambda: {"configurable": {"thread_id": "thread-from-config"}},
        )

        result = middleware.before_agent(state={"messages": [HumanMessage(content="hello", id="m1")]}, runtime=runtime)

        assert result is not None
        assert runtime.context is None

    def test_before_agent_preserves_human_message_response_metadata(self, tmp_path):
        middleware = ThreadDataMiddleware(base_dir=str(tmp_path), lazy_init=True)
        message = HumanMessage(
            content="hello",
            id="message-1",
            response_metadata={"source": "gateway"},
        )

        result = middleware.before_agent(
            state={"messages": [message]},
            runtime=Runtime(
                context={
                    "thread_id": "thread-123",
                    "run_id": "run-123",
                },
            ),
        )

        assert result is not None
        updated_message = result["messages"][-1]
        assert updated_message.response_metadata == {"source": "gateway"}
        assert updated_message.name == "user-input"
        assert updated_message.additional_kwargs["run_id"] == "run-123"
        assert updated_message.additional_kwargs["timestamp"]

    def test_before_agent_raises_clear_error_when_thread_id_missing_everywhere(self, tmp_path, monkeypatch):
        middleware = ThreadDataMiddleware(base_dir=str(tmp_path), lazy_init=True)
        monkeypatch.setattr(
            "deerflow.agents.middlewares.thread_data_middleware.get_config",
            lambda: {"configurable": {}},
        )

        with pytest.raises(ValueError, match="Thread ID is required in runtime context or config.configurable"):
            middleware.before_agent(state={}, runtime=Runtime(context=None))
