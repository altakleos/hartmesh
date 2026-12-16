"""Saved conversations for the embedded, local-only terminal.

The general SDK lists an entire checkpointer. A persistent terminal may share
that checkpointer with the Gateway, so scope the root index *before* loading a
checkpoint. Never consult a second database for the owner of a checkpoint.
"""

from __future__ import annotations

from collections import defaultdict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver

from deerflow.persistence.thread_meta.terminal import TerminalRoot, terminal_roots
from deerflow.runtime.capture_resources import OwnedCheckpointSaver
from deerflow.runtime.checkpointer.cached_saver import CachedHistorySaver
from deerflow.runtime.checkpointer.thread_spans import PostgresSaver
from deerflow.runtime.context_keys import CHECKPOINT_AGENT_NAME_METADATA_KEY, DEFAULT_AGENT_NAME_METADATA_VALUE
from deerflow.runtime.runs.capture_io import current_capture_io_owner
from deerflow.runtime.user_context import DEFAULT_USER_ID, get_authenticated_user_id, get_current_user
from deerflow.utils.thread_id import validate_thread_id

UNAVAILABLE = "Could not verify this saved conversation. Check 'deerflow threads list' and try again."


def require_local_context() -> None:
    if get_current_user() is not None or get_authenticated_user_id() is not None or current_capture_io_owner() is not None:
        raise ValueError(UNAVAILABLE)


class SavedThreads:
    def __init__(self, client):
        self._saver = client._get_thread_checkpointer()
        self._source = self._saver.source_saver if type(self._saver) in (OwnedCheckpointSaver, CachedHistorySaver) else self._saver
        self._config = client._app_config
        self._listed: dict[str, TerminalRoot] = {}
        self._selected: dict[str, TerminalRoot] = {}

        # A memory saver can be shared by multiple embeddings in one process.
        # Only ids first opened here belong to this terminal.
        self._local: dict[str, dict] = {}

    def _memory(self) -> bool:
        require_local_context()
        # Split stores cannot establish ownership. In particular a memory
        # checkpointer must not let a caller claim a durable thread by name.
        backend = self._config.database.backend
        legacy = self._config.checkpointer
        if backend == "memory" and type(self._source) is InMemorySaver and (legacy is None or legacy.type == "memory"):
            return True
        if legacy is not None:
            raise ValueError(UNAVAILABLE)
        if (backend == "sqlite" and type(self._source) is SqliteSaver) or (backend == "postgres" and type(self._source) is PostgresSaver):
            return False
        raise ValueError(UNAVAILABLE)

    def _roots(self, limit: int, thread_id: str | None = None, *, include_pending: bool = False) -> list[TerminalRoot]:
        if self._memory():
            if thread_id and self._source.storage.get(thread_id) is not self._local.get(thread_id):
                raise ValueError(UNAVAILABLE)
            roots = []
            for tid, namespace in self._local.copy().items():
                if (thread_id is None or tid == thread_id) and self._source.storage.get(tid) is namespace:
                    checkpoints = namespace.get("")
                    if checkpoints:
                        if not self._local_binding_allowed(tid):
                            if thread_id:
                                raise ValueError(UNAVAILABLE)
                            continue
                        roots.append(TerminalRoot(tid, None, None, max(checkpoints)))
            return sorted(roots, key=lambda root: root.latest, reverse=True)[:limit]

        sqlite = type(self._source) is SqliteSaver
        with self._source.cursor(transaction=False) if sqlite else self._source._cursor() as cursor:
            # Before the first interactive run there may be no application
            # tables. An empty root index is conclusive even in that case.
            if not thread_id:
                cursor.execute("SELECT 1 FROM checkpoints WHERE checkpoint_ns = '' LIMIT 1")
                if cursor.fetchone() is None:
                    return []
            # Only the creator can use a verified metadata row before its
            # first checkpoint. Discovery always needs a root.
            sql = terminal_roots(sqlite=sqlite, include_pending=include_pending).replace(":owner", "?")
            if thread_id:
                sql += " AND t.thread_id = ?"
            sql += " ORDER BY latest DESC, t.thread_id LIMIT ?"
            params = (DEFAULT_USER_ID, thread_id, limit) if thread_id else (DEFAULT_USER_ID, limit)
            cursor.execute(sql if sqlite else sql.replace("?", "%s"), params)
            roots = [TerminalRoot(*row) if sqlite else TerminalRoot(**row) for row in cursor.fetchall()]
            if thread_id and not roots:
                # Never reinterpret a denied id as an accessible title or new chat.
                occupied = """SELECT 1 FROM checkpoints WHERE thread_id = ?
                              UNION ALL SELECT 1 FROM threads_meta WHERE thread_id = ?
                              UNION ALL SELECT 1 FROM agent_conversations WHERE thread_id = ? LIMIT 1"""
                cursor.execute(occupied if sqlite else occupied.replace("?", "%s"), (thread_id,) * 3)
                if cursor.fetchone() is not None:
                    raise ValueError(UNAVAILABLE)
            return roots

    def _verify(self, expected: TerminalRoot) -> TerminalRoot:
        rows = self._roots(1, expected.thread_id, include_pending=expected.latest is None)
        if not rows or not expected.same_conversation(rows[0]):
            raise ValueError(UNAVAILABLE)
        return rows[0]

    def _read(self, root: TerminalRoot) -> dict:
        config = {"configurable": {"thread_id": validate_thread_id(root.thread_id), "checkpoint_ns": "", "checkpoint_id": root.latest}}
        latest = self._saver.get_tuple(config)
        if latest is None:
            raise ValueError(UNAVAILABLE)
        checkpoint = latest.checkpoint
        return {"thread_id": root.thread_id, "updated_at": checkpoint.get("ts"), "title": checkpoint.get("channel_values", {}).get("title")}

    def recent(self, limit: int) -> list[dict]:
        roots = self._roots(limit)
        rows = [self._read(root) for root in roots]
        # Refuse a partial or stale disclosure after a concurrent change.
        if roots and self._roots(limit) != roots:
            raise ValueError(UNAVAILABLE)
        self._listed = {root.thread_id: root for root in roots}
        return rows

    def select(self, thread_id: str, *, listed: bool = False) -> bool:
        if listed:
            root = self._listed[thread_id]
        else:
            roots = self._roots(1, thread_id)
            if not roots:
                return False
            root = roots[0]
            self._read(root)
        self._selected[thread_id] = self._verify(root)
        return True

    def allow_new_literal(self, thread_id: str) -> bool:
        return self._memory() and self._config.checkpointer is None and self._reserve_memory(thread_id)

    def _reserve_memory(self, thread_id: str) -> bool:
        from deerflow.config.paths import get_paths

        path = get_paths().thread_dir(thread_id, user_id=DEFAULT_USER_ID)
        if path.exists() or path.is_symlink():
            return False
        # Reserve the same empty namespace that InMemorySaver creates on
        # lookup. A second terminal cannot claim it before the first write,
        # and delete_thread followed by reuse creates a different object.
        namespace = self._local.get(thread_id)
        if namespace is not None:
            return self._source.storage.get(thread_id) is namespace
        namespace = defaultdict(dict)
        if self._source.storage.setdefault(thread_id, namespace) is not namespace:
            return False
        self._local[thread_id] = namespace
        return True

    def remember_created(self, thread_id: str, incarnation: str) -> None:
        if self._config.checkpointer is not None or self._memory():
            return
        rows = self._roots(1, thread_id, include_pending=True)
        if not rows or rows[0].incarnation != incarnation:
            raise ValueError(UNAVAILABLE)
        self._selected[thread_id] = rows[0]

    def title_target(self, thread_id: str) -> TerminalRoot | None:
        return self._selected.get(thread_id)

    def _require_empty(self, thread_id: str) -> None:
        """An incomplete SQL bootstrap can still prove a generated id unused."""
        sqlite = type(self._source) is SqliteSaver
        with self._source.cursor(transaction=False) if sqlite else self._source._cursor() as cursor:
            if sqlite:
                cursor.execute("SELECT name FROM sqlite_master WHERE name IN ('threads_meta', 'agent_conversations')")
                tables = {row[0] for row in cursor.fetchall()}
            else:
                cursor.execute("SELECT name FROM (VALUES ('threads_meta'), ('agent_conversations')) AS t(name) WHERE to_regclass(name) IS NOT NULL")
                tables = {row["name"] for row in cursor.fetchall()}
            checks = ["SELECT 1 FROM checkpoints WHERE thread_id = ?"]
            if "threads_meta" in tables:
                checks.append("SELECT 1 FROM threads_meta WHERE thread_id = ?")
            if "agent_conversations" in tables:
                checks.append("SELECT 1 FROM agent_conversations WHERE thread_id = ?")
            sql = " UNION ALL ".join(checks) + " LIMIT 1"
            cursor.execute(sql if sqlite else sql.replace("?", "%s"), (thread_id,) * len(checks))
            if cursor.fetchone() is not None:
                raise ValueError(UNAVAILABLE)

    def _local_binding_allowed(self, thread_id: str) -> bool:
        latest = self._saver.get_tuple({"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})
        return latest is None or latest.metadata.get(CHECKPOINT_AGENT_NAME_METADATA_KEY, DEFAULT_AGENT_NAME_METADATA_VALUE) == DEFAULT_AGENT_NAME_METADATA_VALUE

    def check_selected(self, thread_id: str) -> bool:
        require_local_context()
        expected = self._selected.get(thread_id)
        if expected is not None:
            self._selected[thread_id] = self._verify(expected)
            return True
        if type(self._source) is InMemorySaver:
            if thread_id not in self._local and not self._reserve_memory(thread_id):
                raise ValueError(UNAVAILABLE)
            if self._source.storage.get(thread_id) is not self._local[thread_id]:
                raise ValueError(UNAVAILABLE)
            if not self._local_binding_allowed(thread_id):
                raise ValueError(UNAVAILABLE)
        elif not self._memory():
            # Existing state must be explicitly selected or the result of our
            # own acknowledged insert. This also covers lost acknowledgments.
            self._require_empty(thread_id)
        return False
