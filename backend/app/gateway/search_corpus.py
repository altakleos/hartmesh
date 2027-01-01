"""Permission-scoped transcript projection shared by search and message navigation."""

from __future__ import annotations

import hashlib
import json
import re

from deerflow_extension_api.search import SearchMessage, SearchMessagePage, SearchThread
from fastapi import HTTPException

from app.gateway.conversation_access import _visible_text
from app.gateway.conversation_reader import default_history_hidden_run_ids, read_visible_message_page
from app.gateway.hidden_context import administrator_session
from app.gateway.model_lines import captions, row_caption
from deerflow.agent_instances.hidden_context import is_hidden_context
from deerflow.models.call_failures import person_view_of_messages
from deerflow.persistence.thread_reads.colleagues import displayed_turn
from deerflow.runtime.events.message_identity import message_identity
from deerflow.runtime.user_context import DEFAULT_USER_ID
from deerflow.utils.time import coerce_iso

_HIDDEN_BLOCK_OPENING = re.compile(r"<(current_uploads|uploaded_files|slash_skill_activation)>")


def _strip_hidden_blocks(text: str) -> str:
    r"""Remove each ``<name>...</name>`` block the chat UI does not show.

    The result is what ``re.sub(r"<(current_uploads|...)>[\s\S]*?</\1>", "", text)``
    returns, in linear time. That lazy pattern scans to the end of the text from
    every opening that is never closed. When one opening of a name has no closing
    after it, no later opening of that name has one either, so those are skipped.
    """
    parts: list[str] = []
    kept_from = search_from = 0
    unclosed: set[str] = set()
    while (opening := _HIDDEN_BLOCK_OPENING.search(text, search_from)) is not None:
        name = opening.group(1)
        closing = -1 if name in unclosed else text.find(f"</{name}>", opening.end())
        if closing < 0:
            unclosed.add(name)
            search_from = opening.end()
            continue
        parts.append(text[kept_from : opening.start()])
        kept_from = search_from = closing + len(name) + 3
    parts.append(text[kept_from:])
    return "".join(parts)


def visible_search_text(row: dict, *, thread_id: str, allow_empty_assistant: bool = False):
    """Use the transcript reader and the chat UI's display-only exclusions."""
    if is_hidden_context(row):
        return None
    content = row.get("content")
    if isinstance(content, dict) and content.get("name") in {"summary", "loop_warning", "todo_reminder", "todo_completion_reminder"}:
        return None
    visible = _visible_text(row, thread_id=thread_id, allow_empty_assistant=allow_empty_assistant)
    if visible and visible[0] == "user":
        text = _strip_hidden_blocks(visible[1]).strip()
        return ("user", text) if text else None
    return visible


def available_message_search_provider(request):
    """Return the registered provider when both caller and service are ready."""
    providers = getattr(getattr(request.app.state, "extensions", None), "workspace_search_providers", ())
    auth = getattr(request.state, "auth", None)
    if not providers or auth is None or not auth.has_permission("runs", "read"):
        return None
    provider = providers[0][1]
    if getattr(provider, "requires_relational_history", False) is True:
        from app.gateway.search_storage import shared_journal

        if not shared_journal(getattr(request.app.state, "thread_store", None), getattr(request.app.state, "run_event_store", None)):
            return None
    return provider if getattr(provider, "ready", True) is True else None


class GatewaySearchCorpus:
    # Existing provider page size. Grouped requests use their own work budget.
    page_size = 200

    def __init__(self, thread_store, event_store, run_manager, user_id: str, *, request=None):
        self.thread_store = thread_store
        self.event_store = event_store
        self.run_manager = run_manager
        self.user_id = user_id
        self.request = request

    async def threads(self) -> tuple[SearchThread, ...]:
        from app.gateway.search_storage import can_list_sql, sql_threads

        if can_list_sql(self):
            return tuple([thread async for thread in sql_threads(self, check_actor=True)])
        return tuple([thread async for thread in self.listed_threads() if await self.owns(thread)])

    async def index_heads(self, threads, *, session=None):
        from app.gateway.search_storage import index_heads

        return await index_heads(self, threads, session=session)

    async def admit_index_write(self, session, thread):
        from app.gateway.search_storage import admit_index_write

        return await admit_index_write(self, session, thread)

    async def _evidence_user(self, thread_id):
        if self.request is None:
            return self.user_id
        from app.gateway.agent_conversations import evidence_user_id

        return await evidence_user_id(self.request, thread_id, self.user_id)

    async def listed_threads(self):
        """List store-scoped candidates. The caller checks selected hits before disclosure."""
        from app.gateway.search_storage import can_list_sql, sql_threads

        if can_list_sql(self):
            async for thread in sql_threads(self, check_actor=False):
                yield thread
            return
        offset = 0
        while True:
            rows = await self.thread_store.search(user_id=self.user_id, limit=200, offset=offset)
            for row in rows:
                metadata = row.get("metadata") or {}
                if metadata.get("deerflow_sidecar") is True:
                    continue
                yield self.project_thread(row)
            offset += len(rows)
            if len(rows) < 200:
                return

    @staticmethod
    def project_thread(row) -> SearchThread:
        from app.gateway.services import custom_agent_name

        metadata = row.get("metadata") or {}
        assistant_id = row.get("assistant_id")
        # Older terminal sessions stored the built-in agent with a hyphen, also a valid custom agent name.
        if assistant_id == "lead-agent" and row.get("user_id") == DEFAULT_USER_ID and metadata.get("source") == "tui" and not metadata.get("agent_name"):
            assistant_id = None
        try:
            agent_name = custom_agent_name(assistant_id)
        except (TypeError, ValueError):
            agent_name = None
        return SearchThread(
            thread_id=row["thread_id"],
            incarnation=str(row.get("incarnation") or row.get("created_at") or ""),
            title=row.get("display_name") or "",
            updated_at=coerce_iso(row.get("updated_at", "")),
            agent_name=agent_name,
            project_id=metadata.get("deerflow_project_id"),
            archived=metadata.get("deerflow_archived") is True,
        )

    async def thread(self, thread_id: str) -> SearchThread | None:
        row = await self.thread_store.get(thread_id, user_id=self.user_id)
        if row is None or (row.get("metadata") or {}).get("deerflow_sidecar") is True:
            return None
        candidate = self.project_thread(row)
        return candidate if await self.owns(candidate) else None

    async def _inspect(self, thread_id: str) -> bool:
        if self.request is None:
            return True
        from app.gateway.agent_conversations import require_conversation

        try:
            await require_conversation(self.request, thread_id)
        except HTTPException as exc:
            if exc.status_code == 404:
                return False
            raise
        return True

    async def seed_legacy_history(self, thread: SearchThread) -> None:
        if self.request is None or await self.event_store.list_messages(thread.thread_id, limit=1, user_id=None):
            return
        row = await self.thread_store.get(thread.thread_id, user_id=self.user_id)
        if row is None or self.project_thread(row).incarnation != thread.incarnation:
            return
        from app.gateway.services import ensure_checkpoint_history_seeded

        await ensure_checkpoint_history_seeded(self.request, thread_id=thread.thread_id, assistant_id=row.get("assistant_id"))

    async def admitted_row(self, thread: SearchThread) -> dict | None:
        row = await self.thread_store.get(thread.thread_id, user_id=self.user_id)
        if row and str(row.get("incarnation") or row.get("created_at") or "") == thread.incarnation and (row.get("metadata") or {}).get("deerflow_sidecar") is not True and await self._inspect(thread.thread_id):
            return row
        return None

    async def owns(self, thread: SearchThread) -> bool:
        return await self.admitted_row(thread) is not None

    async def revision(self, thread: SearchThread) -> str | None:
        if not await self.owns(thread):
            return None
        try:
            user_id = await self._evidence_user(thread.thread_id)
        except HTTPException as exc:
            if exc.status_code == 404:
                return None
            raise
        await self.seed_legacy_history(thread)
        latest = await self.event_store.list_messages(thread.thread_id, limit=1, user_id=user_id)
        hidden = await default_history_hidden_run_ids(self.run_manager, thread.thread_id, user_id=user_id)
        if not await self.owns(thread):
            return None
        revision = [thread.incarnation, thread.updated_at, latest[-1]["seq"] if latest else 0, sorted(hidden)]
        return hashlib.sha256(json.dumps(revision).encode()).hexdigest()

    def project(self, thread: SearchThread, row: dict) -> SearchMessage | None:
        if self.request is not None and not administrator_session(self.request):
            # Snippets and the messages around a hit: a failed call as a person reads it. A hit
            # whose projected text lost the query is not shown, whatever the index holds.
            row = person_view_of_messages(row)
        visible = visible_search_text(row, thread_id=thread.thread_id)
        content = row.get("content")
        identity = message_identity(content) if isinstance(content, dict) else None
        if not visible or not identity:
            return None
        return SearchMessage(thread.thread_id, thread.incarnation, identity.removeprefix("message:"), row["run_id"], row["seq"], visible[0], visible[1], coerce_iso(row.get("created_at", "")))

    async def messages(self, thread: SearchThread, *, before_seq: int | None) -> SearchMessagePage:
        if not await self.owns(thread):
            return SearchMessagePage()
        if before_seq is None:
            await self.seed_legacy_history(thread)
        rows, more = await self._page(thread.thread_id, limit=self.page_size, before_seq=before_seq)
        if not await self.owns(thread):
            return SearchMessagePage()
        items = tuple(message for row in rows if (message := self.project(thread, row)) is not None)
        return SearchMessagePage(items, rows[0]["seq"] if more else None)

    async def _page(self, thread_id: str, *, limit: int, before_seq=None, after_seq=None, versions=False, activity=False):
        try:
            user_id = await self._evidence_user(thread_id)
        except HTTPException as exc:
            if exc.status_code == 404:
                return [], False
            raise

        def eligible(row):
            content = row.get("content")
            # Activity needs a displayed turn, even without text or a search anchor.
            if activity:
                return displayed_turn(content, row.get("metadata"))
            if not isinstance(content, dict) or not message_identity(content):
                return False
            # A displayed file-only replacement still supersedes older text.
            if versions:
                return displayed_turn(content, row.get("metadata"))
            return visible_search_text(row, thread_id=thread_id) is not None

        return await read_visible_message_page(
            event_store=self.event_store,
            run_manager=self.run_manager,
            thread_id=thread_id,
            user_id=user_id,
            limit=limit,
            before_seq=before_seq,
            after_seq=after_seq,
            message_filter=eligible,
            batch_size=self.page_size + 1,
            bounded_replays=hasattr(type(self.run_manager), "candidate_replay_lookup"),
        )

    async def around(self, thread_id: str, message_id: str, *, limit: int = 20, seq: int | None = None) -> dict | None:
        thread = await self.thread(thread_id)
        if thread is None:
            return None
        await self.seed_legacy_history(thread)
        # Walk backward from the head so later versions win even when they
        # live on another storage page. Sequence hints never select old text.
        rows = await self.latest_rows(thread_id, target=f"message:{message_id}")
        index = next((i for i, item in enumerate(rows) if message_identity(item["content"]) == f"message:{message_id}"), None)
        if index is None or (seq is not None and rows[index]["seq"] != seq):
            return None
        target = rows[index]
        seq = target["seq"]
        left, right = max(0, index - limit), min(len(rows), index + limit + 1)
        older, newer = rows[left:index], rows[index + 1 : right]
        has_before, has_after = left > 0, right < len(rows)
        # Recheck ownership/incarnation after the asynchronous history reads.
        if not await self.owns(thread):
            return None
        return {"incarnation": thread.incarnation, "data": older + [target] + newer, "target_seq": seq, "has_before": has_before, "has_after": has_after}

    async def latest_rows(self, thread_id: str, *, target=None) -> list[dict]:
        # In reverse order a tool call can label the next answer in its run,
        # including across a storage page. Only text takes a window position.
        matches = await captions(self.event_store, thread_id, ())
        next_answer = {}
        latest = {}
        before = None
        while True:
            rows, more = await self._page(thread_id, limit=200, before_seq=before, versions=True)
            for row in reversed(rows):
                identity = message_identity(row["content"])
                if identity in latest:
                    continue
                # Keep the current target position even if its replacement
                # offers no search text. Other empty rows take no window slot.
                latest[identity] = row if identity == target else None
                run = row["run_id"]
                visible = visible_search_text(row, thread_id=thread_id)
                if visible:
                    latest[identity] = row.copy()
                    if visible[0] == "assistant":
                        next_answer[run] = latest[identity]
                    else:
                        next_answer.pop(run, None)
                if run in next_answer and (line := row_caption(row, matches)):
                    next_answer.pop(run)["model_line"] = line.model_dump()
            if not more:
                break
            before = rows[0]["seq"]
        return sorted((row for row in latest.values() if row is not None), key=lambda row: row["seq"])

    async def latest_message(self, thread: SearchThread, message_id: str) -> SearchMessage | None:
        return (await self.latest_messages(thread, {message_id})).get(message_id)

    async def latest_messages(self, thread: SearchThread, message_ids: set[str]) -> dict[str, SearchMessage]:
        """Resolve current versions from the authoritative feed once per thread."""
        if not await self.owns(thread):
            return {}
        remaining = {f"message:{message_id}" for message_id in message_ids}
        found = {}
        before = None
        while remaining:
            rows, more = await self._page(thread.thread_id, limit=self.page_size, before_seq=before, versions=True)
            for row in reversed(rows):
                identity = message_identity(row["content"])
                if identity in remaining:
                    remaining.remove(identity)
                    if message := self.project(thread, row):
                        found[message.message_id] = message
            if not more:
                break
            before = rows[0]["seq"]
        return found if await self.owns(thread) else {}
