"""Local, embedded terminal client and session lifecycle."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from deerflow.utils.thread_id import validate_thread_id

from . import SessionOnlyHistory
from .saved_threads import UNAVAILABLE, SavedThreads, require_local_context

if TYPE_CHECKING:
    from deerflow.client import DeerFlowClient
    from deerflow.persistence.thread_meta.terminal import TerminalRoot

    from .cli import LaunchPlan
    from .persistence import ThreadMetaWriter, _LoopThread


@dataclass
class Session:
    client: DeerFlowClient
    writer: ThreadMetaWriter | None = None
    _loop: _LoopThread | None = None
    isolated: bool = False
    _saved: SavedThreads | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        from deerflow.client import DeerFlowClient

        if isinstance(self.client, DeerFlowClient):
            self._saved = SavedThreads(self.client)

    def resolve_thread(self, plan: LaunchPlan) -> str | None:
        """Resolve the thread id to run against, honoring --resume / --continue."""
        if plan.thread_id is not None:
            return self.resolve_ref(plan.thread_id)
        if plan.continue_recent:
            threads = self.recent_threads(limit=1)
            if threads:
                return self.select_listed(threads[0]["thread_id"])
            raise ValueError("No saved conversations. Omit --continue to start a new chat.")
        return None

    def resolve_ref(self, ref: str) -> str:
        """An exact root id wins over any title, including outside the title window."""
        if self.isolated:
            raise SessionOnlyHistory()
        try:
            validate_thread_id(ref)
        except ValueError:
            valid_id = False
        else:
            valid_id = True
        if not ref.strip():
            raise ValueError(UNAVAILABLE)
        try:
            if valid_id:
                if self._saved is not None:
                    if self._saved.select(ref):
                        return ref
                elif hasattr(self.client, "has_thread") and self.client.has_thread(ref):
                    return ref
            threads = self.recent_threads(limit=100)
            if any(t["thread_id"] == ref for t in threads):
                return self.select_listed(ref)
            for thread in threads:
                if thread.get("title") == ref:
                    return self.select_listed(thread["thread_id"])
            if valid_id:
                allow_new = self._saved.allow_new_literal if self._saved is not None else getattr(self.client, "allow_new_literal", None)
                if allow_new is not None and allow_new(ref):
                    return ref
        except Exception as exc:
            # An unavailable exact index is not a miss. Do not try a title,
            # create a namespace, or echo backend errors into the terminal.
            raise ValueError(UNAVAILABLE) from exc
        if not valid_id:
            raise ValueError("This is not a valid thread id or an exact recent title. Check 'deerflow threads list' and try again.")
        raise ValueError(UNAVAILABLE)

    def recent_threads(self, limit: int = 20) -> list[dict]:
        if self.isolated:
            raise SessionOnlyHistory()
        try:
            if self._saved is not None:
                threads = self._saved.recent(limit)
            else:
                threads = self.client.list_threads(limit=limit, sort_by="updated_at")["thread_list"]
            for row in threads:
                validate_thread_id(row["thread_id"])
            return threads
        except Exception as exc:
            raise ValueError("Could not list saved conversations. Check the local database and try again.") from exc

    def list_threads(self, limit: int = 20) -> dict:
        return {"thread_list": self.recent_threads(limit)}

    def select_listed(self, thread_id: str) -> str:
        try:
            validate_thread_id(thread_id)
            if self._saved is not None and not self._saved.select(thread_id, listed=True):
                raise ValueError(UNAVAILABLE)
            return thread_id
        except Exception as exc:
            raise ValueError(UNAVAILABLE) from exc

    def check_selected(self, thread_id: str) -> bool:
        """Revalidate a resumed row before use. New chats need no saved row."""
        try:
            return self._saved is not None and self._saved.check_selected(thread_id)
        except Exception as exc:
            raise ValueError(UNAVAILABLE) from exc

    def title_target(self, thread_id: str) -> TerminalRoot | None:
        return self._saved.title_target(thread_id) if self._saved is not None else None

    def remember_created(self, thread_id: str, incarnation: str) -> None:
        try:
            if self._saved is not None:
                self._saved.remember_created(thread_id, incarnation)
        except Exception as exc:
            raise ValueError(UNAVAILABLE) from exc

    def close(self) -> None:
        """Stop the background DB loop and dispose the engine (best-effort)."""
        loop = self._loop
        if loop is None:
            return
        self._loop = None
        try:
            from deerflow.persistence.engine import close_engine

            loop.run(close_engine())
        except Exception:  # noqa: BLE001 - teardown is best-effort
            pass
        loop.close()


def open_session(persistence: bool = True) -> Session:
    """Build an embedded session backed by the configured checkpointer.

    ``persistence`` controls the shared ``threads_meta`` writer (and its background
    DB loop/engine). Headless one-shots never use the writer, so they pass
    ``persistence=False`` to avoid standing up an event loop + connection pool only
    to discard it.
    """
    from langgraph.checkpoint.memory import InMemorySaver

    from deerflow.client import DeerFlowClient
    from deerflow.config.app_config import get_app_config
    from deerflow.runtime.checkpointer.provider import get_checkpointer

    require_local_context()
    config = get_app_config()
    legacy = config.checkpointer
    if legacy is not None and (legacy.type != "memory" or config.database.backend != "memory"):
        # The Gateway can own a legacy checkpoint in a separate database.
        # Never read or publish across the split, even for a follow-up.
        return Session(client=DeerFlowClient(checkpointer=InMemorySaver()), isolated=True)

    client = DeerFlowClient(checkpointer=get_checkpointer())
    if not persistence or legacy is not None:
        return Session(client=client)

    from .persistence import build_persistence

    loop, writer = build_persistence()
    return Session(client=client, writer=writer, _loop=loop)
