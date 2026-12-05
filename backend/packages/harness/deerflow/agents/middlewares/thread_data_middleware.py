import logging
from datetime import UTC, datetime
from typing import override

from langchain.agents import AgentState
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import HumanMessage
from langgraph.config import get_config
from langgraph.runtime import Runtime

from deerflow.agents.thread_state import ThreadDataStateField
from deerflow.config.paths import Paths, get_paths
from deerflow.persistence.thread_meta.directory_upgrade import StorageLayout, ThreadStorageAdmission
from deerflow.runtime.user_context import resolve_runtime_user_id

logger = logging.getLogger(__name__)


class ThreadDataMiddlewareState(AgentState):
    """Compatible with the `ThreadState` schema."""

    thread_data: ThreadDataStateField


class ThreadDataMiddleware(AgentMiddleware[ThreadDataMiddlewareState]):
    """Create thread data directories for each thread execution.

    Creates workspace, uploads and outputs under the selected thread directory.

    Lifecycle Management:
    - With lazy_init=True (default): Only compute paths, directories created on-demand
    - With lazy_init=False: Eagerly create directories in before_agent()
    """

    state_schema = ThreadDataMiddlewareState

    def __init__(self, base_dir: str | None = None, lazy_init: bool = True):
        """Initialize the middleware.

        Args:
            base_dir: Base directory for thread data. Defaults to Paths resolution.
            lazy_init: If True, defer directory creation until needed.
                      If False, create directories eagerly in before_agent().
                      Default is True for optimal performance.
        """
        super().__init__()
        self._paths = Paths(base_dir) if base_dir else get_paths()
        self._storage_admission = ThreadStorageAdmission(StorageLayout(self._paths.base_dir)) if base_dir else None
        self._lazy_init = lazy_init

    def _invocation_paths(self):
        from deerflow.spaces.chat_paths import ChatStoragePaths

        current = get_paths()
        if self._storage_admission is None and isinstance(current, ChatStoragePaths):
            return current
        return self._paths

    def _get_thread_paths(self, thread_id: str, user_id: str | None = None) -> dict[str, str]:
        """Get the paths for a thread's data directories.

        Args:
            thread_id: The thread ID.
            user_id: Optional user ID for per-user path isolation.

        Returns:
            Dictionary with workspace_path, uploads_path, outputs_path,
            files_path and shared_path: the first three are the thread's,
            ``files_path`` is the person's, the same on every thread of
            theirs, and ``shared_path`` is the company's, the same on every
            thread of everyone. A caller that passes no user (the legacy
            thread layout) gets no files entry.
        """
        from deerflow.spaces.chat_paths import ChatStoragePaths

        locations = self._invocation_paths()
        if isinstance(locations, ChatStoragePaths):
            locations.check_thread_capacity(thread_id, user_id=user_id)
            return locations.thread_data(thread_id, user_id=user_id)
        paths = {
            "workspace_path": str(locations.sandbox_work_dir(thread_id, user_id=user_id)),
            "uploads_path": str(locations.sandbox_uploads_dir(thread_id, user_id=user_id)),
            "outputs_path": str(locations.sandbox_outputs_dir(thread_id, user_id=user_id)),
        }
        if user_id is not None:
            paths["files_path"] = str(locations.user_files_dir(user_id))
        paths["shared_path"] = str(locations.shared_dir())
        return paths

    def _create_thread_directories(self, thread_id: str, user_id: str | None = None) -> dict[str, str]:
        """Create the thread data directories.

        Args:
            thread_id: The thread ID.
            user_id: Optional user ID for per-user path isolation.

        Returns:
            Dictionary with the created directory paths.
        """
        from deerflow.spaces.chat_paths import ChatStoragePaths

        locations = self._invocation_paths()
        if isinstance(locations, ChatStoragePaths):
            if locations.mounts(thread_id, user_id=user_id).user is not None:
                locations.ensure_thread_dirs(thread_id, user_id=user_id)
            return locations.thread_data(thread_id, user_id=user_id)
        locations.ensure_thread_dirs(thread_id, user_id=user_id)
        locations.ensure_shared_dir()
        return self._get_thread_paths(thread_id, user_id=user_id)

    @override
    async def abefore_agent(self, state: ThreadDataMiddlewareState, runtime: Runtime) -> dict | None:
        from deerflow.utils.file_io import await_drained, run_file_io

        return await await_drained(run_file_io(self.before_agent, state, runtime))

    @override
    def before_agent(self, state: ThreadDataMiddlewareState, runtime: Runtime) -> dict | None:
        context = runtime.context or {}
        thread_id = context.get("thread_id")
        if thread_id is None:
            config = get_config()
            thread_id = config.get("configurable", {}).get("thread_id")

        if thread_id is None:
            raise ValueError("Thread ID is required in runtime context or config.configurable")

        from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, AgentExecution

        execution = context.get(AGENT_EXECUTION_CONTEXT_KEY)
        user_id = resolve_runtime_user_id(runtime)

        if isinstance(execution, AgentExecution):
            paths = execution.thread_paths
        else:
            if self._storage_admission is not None:
                self._storage_admission.ensure()
            if self._lazy_init:
                paths = self._get_thread_paths(thread_id, user_id=user_id)
            else:
                paths = self._create_thread_directories(thread_id, user_id=user_id)
                logger.debug("Created thread data directories for thread %s", thread_id)

        messages = list(state.get("messages", []))
        last_message = messages[-1] if messages else None

        if last_message and isinstance(last_message, HumanMessage):
            messages[-1] = last_message.model_copy(
                update={
                    "name": last_message.name or "user-input",
                    "additional_kwargs": {
                        **last_message.additional_kwargs,
                        "run_id": context.get("run_id"),
                        "timestamp": datetime.now(UTC).isoformat(),
                    },
                },
            )

        return {
            "thread_data": {
                **paths,
            },
            "messages": messages,
        }
