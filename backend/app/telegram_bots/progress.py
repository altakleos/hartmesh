"""Exact-publication advisory observation and owner-authorized Stop."""

from __future__ import annotations

import asyncio
import json
import time
import weakref
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from app.channels.execution import ChannelExecutionScope
from app.channels.execution_client import ChannelExecutionFacade
from app.telegram_bots.inbox import publication_identity
from app.telegram_bots.stopped_preview import StoppedSegment, _issue_shown_preview, _issue_stopped_preview
from deerflow.runtime.runs.output_inventory import delivery_items
from deerflow.runtime.runs.output_source import inspect_output_message
from deerflow.runtime.runs.preview import PREVIEW_SPAN_KEY, PreviewProtocolError, PreviewSpan, text_digest
from deerflow.utils.file_io import await_drained


def _refuse():
    raise PreviewProtocolError() from None


def _identity(record):
    return json.dumps(publication_identity(record), sort_keys=True, separators=(",", ":"))


@dataclass
class _State:
    record: object
    link: object
    key: str
    active: bool = True
    task: asyncio.Task | None = None
    attempt: object = None
    facade: object = None
    stream: object = None
    stop_id: str | None = None
    stop_attempted: bool = False
    stop_accepted: bool = False
    stop_decisions: dict[str, str] = field(default_factory=dict)
    stop_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    stop_authorizations: dict = field(default_factory=dict)
    sequence: int = 0
    prefixes: dict = field(default_factory=dict)
    issued: object = field(default_factory=weakref.WeakValueDictionary)
    seen: dict = field(default_factory=dict)
    shown: dict = field(default_factory=dict)
    cancel_guard: object = None
    watching: bool = False
    tool_chunks: dict = field(default_factory=dict)
    activities: dict = field(default_factory=dict)
    cursor: str | None = None
    final_read: dict = field(default_factory=dict)
    progress_stage: int = 0
    start_sequence: int = 0
    workspace_since: float | None = None
    workspace_long: bool = False
    workspace_timer: asyncio.Task | None = None


def _final_read(output):
    """Closed words from a finished run's proof, for the line that says why it cannot be delivered."""
    if output is None:
        return {"output": "absent"}
    document = output.inventory.document
    reason = document.reason if document is not None else None
    return {
        "output": f"{output.output.state}:{output.output.reason}",
        "inventory": f"{output.inventory.state}:{document.coverage if document is not None else None}:{reason or output.inventory.reason}",
    }


@dataclass(frozen=True)
class _Admission:
    observer: object
    state: _State
    original: object

    def current(self, operation):
        return self.observer._current(self.state) and self.original.current(operation) is True

    async def authorize(self, operation):
        self.observer._check(self.state)
        authorization = self.state.stop_authorizations.get(self.state.stop_id)
        if operation == "run_cancel" and authorization is not None:
            await authorization()
        await self.original.authorize(operation)
        self.observer._check(self.state)
        if operation == "run_cancel" and authorization is not None:
            await authorization()

    async def begin_cancel(self, run_id):
        self.observer._check(self.state)
        authorization = self.state.stop_authorizations.get(self.state.stop_id)
        if authorization is not None:
            await authorization.enter(run_id)
        self.observer._check(self.state)


@dataclass(frozen=True)
class _Guard:
    observer: object
    state: _State
    original: object

    @property
    def captured_link(self):
        return self.original.captured_link

    def current(self):
        return self.observer._current(self.state) and self.state.attempt.admission.current("source_read") is True

    async def prepare(self):
        from app.telegram_bots.links import prepare_publication_guard

        self.observer._check(self.state)
        await prepare_publication_guard(self.original)
        self.observer._check(self.state)

    async def check(self, session):
        self.observer._check(self.state)
        result = await self.original.check(session)
        self.observer._check(self.state)
        return result


@dataclass(frozen=True)
class WithdrawnPreview:
    withdrawn: frozenset[str]
    state: _State


_PREVIEW_ISSUER = object()


@dataclass(frozen=True, init=False)
class ObservedPreview:
    span: PreviewSpan
    text: str
    _state: _State

    def __init__(self, issuer, state, span, text):
        if issuer is not _PREVIEW_ISSUER:
            _refuse()
        object.__setattr__(self, "span", span)
        object.__setattr__(self, "text", text)
        object.__setattr__(self, "_state", state)

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self


class RunObserver:
    def __init__(self, *, coordinator, http_owner, capture_attempt, is_current, clock=time.monotonic, sleep=asyncio.sleep):
        self.coordinator, self.http_owner, self.capture_attempt, self.is_current = coordinator, http_owner, capture_attempt, is_current
        self._clock, self._sleep = clock, sleep
        self._states, self._operations = {}, set()
        self._closed = False

    def _current(self, state):
        return not self._closed and state.active and self.is_current(state.record) is True

    def _check(self, state):
        if not self._current(state):
            _refuse()

    def _update_record(self, state, fresh):
        if _identity(fresh) != state.key or state.record.run_id is not None and fresh.run_id not in {None, state.record.run_id}:
            _refuse()
        # A concurrent pre-bind writer may return an older observation. It
        # cannot erase a positive exact association already received here.
        if fresh.run_id is not None or state.record.run_id is None:
            state.record = fresh

    def _state(self, record, link):
        key = _identity(record)
        state = self._states.get(key)
        if state is None:
            scope = record.scope
            if (scope.link_id, scope.owner_user_id, scope.binding_generation, scope.chat_id, scope.endpoint_id) != (link.id, link.owner_user_id, link.binding_generation, link.chat_id, self.http_owner.endpoint_id):
                _refuse()
            state = self._states[key] = _State(record, link, key)
        elif state.link != link:
            _refuse()
        self._check(state)
        return state

    async def _facade(self, state):
        self._check(state)
        # A failed authority read retires its attempt for good. Reading on needs a fresh one, or
        # one blip ends this turn's reads and its Stop. Creating stays single use in the manager.
        if state.facade is None or state.attempt.admission.retired:
            scope = state.record.scope
            attempt = await await_drained(self.capture_attempt(state.link, thread_id=scope.thread_id, endpoint_id=scope.endpoint_id))
            self._check(state)
            if (attempt.thread_id, attempt.endpoint_id) != (scope.thread_id, scope.endpoint_id):
                _refuse()
            state.attempt = attempt
            if attempt.cancel_guard is not None:
                state.cancel_guard = _Guard(self, state, attempt.cancel_guard)
            execution = ChannelExecutionScope(
                state.record.publication_id,
                scope.owner_user_id,
                scope.connection_id,
                str(scope.chat_id),
                scope.thread_id,
                scope.endpoint_id,
                scope.assistant_id,
                scope.agent_name,
                instance_id=scope.agent_ref if scope.agent_kind == "instance" else None,
            )
            state.facade = ChannelExecutionFacade(self.http_owner, scope=execution, admission=_Admission(self, state, attempt.admission), capture_output=True, capture_inventory=True, inventory_document_version=2)
        return state.facade

    async def watch(self, record, current_link, *, on_preview, on_line, turn_done):
        state = self._state(record, current_link)
        if state.watching:
            _refuse()
        state.watching = True
        state.task = asyncio.current_task()
        try:
            while state.record.run_id is None:
                self._check(state)
                if turn_done.is_set():
                    state.stop_decisions.pop(state.stop_id, None)
                    state.stop_id = None
                    return None
                located = await self.coordinator.locate_run(state.record, state.link, max_pages=8)
                self._check(state)
                if located.state == "matched":
                    self._update_record(state, located.record)
                    break
                try:
                    await asyncio.wait_for(turn_done.wait(), 1)
                except TimeoutError:
                    pass
            facade = await self._facade(state)
            if state.stop_id is not None and not state.stop_attempted:
                async with state.stop_lock:
                    if state.stop_id is not None and not state.stop_attempted:
                        await self._apply_stop(state)
            self._check(state)
            state.stream = facade.join_run(state.record.run_id, after_event_id=state.cursor)
            self._start_workspace_timer(state, on_line)
            async for part in state.stream:
                self._check(state)
                if state.stop_accepted:
                    continue
                if part.event == "custom":
                    from app.channels.model_sentences import withdrawals

                    if ids := withdrawals(part.data):
                        await on_preview(WithdrawnPreview(ids, state))
                        self._check(state)
                        state.shown = {key: value for key, value in state.shown.items() if value.message_id not in ids}
                    await self._progress(state, part.data, on_line)
                if part.event in {"messages", "messages-tuple"}:
                    preview = self._preview(state, part.data)
                    if preview is not None:
                        await on_preview(preview)
                    for key, values in self._activity(state, part.data):
                        self._check(state)
                        if state.start_sequence and state.workspace_since is not None:
                            continue
                        await on_line(key, values)
                cursor = part.id
                if cursor is not None:
                    if type(cursor) is not str or not cursor or len(cursor) > 256 or not cursor.isprintable():
                        _refuse()
                    state.cursor = cursor
                # Activity is independent advisory data, never output proof.
            self._check(state)
            await on_line(None, {})
            self._check(state)
            return state.record.run_id
        except asyncio.CancelledError:
            state.active = False
            raise
        finally:

            async def cleanup():
                state.watching = False
                await self._stop_workspace_timer(state)
                if state.stream is not None:
                    await state.stream.aclose()
                    state.stream = None
                if not state.active and self._states.get(state.key) is state:
                    self._states.pop(state.key)

            await await_drained(cleanup())

    async def _progress(self, state, data, on_line):
        if state.link.agent_kind == "instance" and type(data) is dict and data.get("type") == "synth_start":
            if set(data) != {"type", "run_id", "sequence", "active"} or data["run_id"] != state.record.run_id or type(data["active"]) is not bool or type(data["sequence"]) is not int or not 0 < data["sequence"] <= 2**53 - 1:
                return
            number = data["sequence"]
            if number < state.start_sequence or number == state.start_sequence and (data["active"] or state.workspace_since is None):
                return
            await self._stop_workspace_timer(state)
            self._check(state)
            state.start_sequence = number
            state.workspace_long = False
            state.workspace_since = self._clock() if data["active"] else None
            if data["active"]:
                await on_line("start.ws_1", {})
                self._check(state)
                self._start_workspace_timer(state, on_line)
            else:
                await on_line(*next(reversed(state.activities.values()), (None, {})))
            return
        # Host progress is advisory; only this exact instance run and the closed
        # runtime vocabulary select text. Model/tool payloads are never copied.
        if (
            state.link.agent_kind != "instance"
            or state.start_sequence
            or type(data) is not dict
            or set(data) != {"type", "run_id", "stage", "at_ms"}
            or data["type"] != "turn_progress"
            or data["run_id"] != state.record.run_id
            or type(data["stage"]) is not str
            or data["stage"] not in {"preparing", "workspace_starting", "thinking"}
            or type(data["at_ms"]) is not int
            or data["at_ms"] < 0
        ):
            return
        stage = {"preparing": 0, "workspace_starting": 1, "thinking": 2}[data["stage"]]
        if stage <= state.progress_stage:
            return
        state.progress_stage = stage
        if stage == 1:
            state.workspace_since = self._clock()
            await on_line("start.ws_1", {})
            self._check(state)
            self._start_workspace_timer(state, on_line)
        else:
            state.workspace_since = None
            await self._stop_workspace_timer(state)
            self._check(state)
            await on_line(None, {})

    def _start_workspace_timer(self, state, on_line):
        if state.workspace_since is None or state.workspace_long or state.workspace_timer is not None and not state.workspace_timer.done():
            return
        sequence = state.start_sequence

        async def later():
            await self._sleep(max(0, 30 - (self._clock() - state.workspace_since)))
            self._check(state)
            if state.start_sequence != sequence or not sequence and state.progress_stage != 1 or state.stop_accepted:
                return
            await on_line("start.ws_30", {})
            self._check(state)
            state.workspace_long = True

        state.workspace_timer = asyncio.create_task(later(), name="telegram-workspace-progress")

    async def _stop_workspace_timer(self, state):
        task, state.workspace_timer = state.workspace_timer, None
        if task is not None:
            task.cancel()
            await await_drained(asyncio.gather(task, return_exceptions=True))

    @staticmethod
    def _activity_line(name, args):
        # Tool activity is a fixed catalog mapping. Command lines, search
        # queries, full paths and returned tool contents never enter this UI.
        if name in {"ask_clarification", "report_work", "propose_assignment", "show_web_page", "memory_search", "memory_get"}:
            return None
        simple = {
            "ls": "list",
            "glob": "list",
            "grep": "list",
            "bash": "command",
            "web_search": "search",
            "image_search": "search",
            "task": "subtask",
            "batch_task": "subtask",
            "present_files": "present",
            "read_work_context": "work",
        }
        if name in simple:
            return "activity." + simple[name], {}
        if name.startswith("browser_"):
            return "activity.browser", {}
        if name in {"read_file", "write_file", "str_replace", "view_image"}:
            value = args.get("path", args.get("file_path", args.get("filename")))
            if type(value) is str:
                basename = value.replace("\\", "/").rsplit("/", 1)[-1]
                if basename and basename.isprintable() and len(basename) <= 80:
                    return "activity." + {"read_file": "read", "write_file": "write", "str_replace": "edit", "view_image": "image"}[name], {"file": basename}
        if name in {"web_fetch", "web_capture"}:
            try:
                value = args.get("url")
                url = urlsplit(value) if type(value) is str and value.isprintable() else None
                if url is not None and url.scheme in {"http", "https"} and url.hostname and len(url.hostname) <= 253:
                    return "activity.fetch", {"host": url.hostname}
            except ValueError:
                pass
        return "activity.other", {}

    def _activity(self, state, data):
        if not isinstance(data, (tuple, list)) or len(data) != 2 or type(data[0]) is not dict or type(data[1]) is not dict:
            return ()
        message, metadata = data
        tags = metadata.get("tags", ())
        if not isinstance(tags, (tuple, list)) or any(type(tag) is str and tag.startswith(("subagent:", "middleware:")) for tag in tags):
            return ()
        if message.get("type") in {"tool", "ToolMessage"}:
            identity = message.get("tool_call_id")
            if type(identity) is str and identity in state.activities:
                state.activities.pop(identity)
                return (next(reversed(state.activities.values())) if state.activities else (None, {}),)
            return ()
        if message.get("type") not in {"ai", "AIMessageChunk"}:
            return ()
        updates = []
        chunks = message.get("tool_call_chunks")
        calls = chunks if type(chunks) is list and chunks else message.get("tool_calls", [])
        if type(calls) is not list:
            return ()
        for call in calls:
            if type(call) is not dict:
                continue
            identity, name, args = call.get("id"), call.get("name"), call.get("args", {})
            if calls is chunks:
                index = call.get("index")
                message_id = message.get("id")
                if type(index) is not int or type(message_id) is not str:
                    continue
                key = message_id, index
                saved = state.tool_chunks.get(key, (None, "", ""))
                identity = identity or saved[0]
                name = saved[1] + (name or "") if type(name) in {str, type(None)} else ""
                raw = saved[2] + args if type(args) is str else ""
                if len(raw) > 4096 or len(state.tool_chunks) >= 128 and key not in state.tool_chunks:
                    continue
                state.tool_chunks[key] = identity, name, raw
                try:
                    args = json.loads(raw)
                except (ValueError, TypeError):
                    continue
            if type(identity) is not str or not identity or type(name) is not str or not name or type(args) is not dict:
                continue
            line = self._activity_line(name, args)
            if line is not None and state.activities.get(identity) != line:
                state.activities[identity] = line
                updates.append(line)
        return tuple(updates)

    def _preview(self, state, data):
        if not isinstance(data, (tuple, list)) or len(data) != 2 or type(data[0]) is not dict or type(data[1]) is not dict or PREVIEW_SPAN_KEY not in data[1]:
            return None
        try:
            span = PreviewSpan.from_dict(data[1][PREVIEW_SPAN_KEY])
            record = state.record
            if (span.owner_user_id, span.thread_id, span.run_id, span.publication_id) != (record.scope.owner_user_id, record.scope.thread_id, record.run_id, record.publication_id):
                _refuse()
            message = data[0]
            text = inspect_output_message(message).text
            if message.get("type") not in {"ai", "AIMessageChunk"} or message.get("id") != span.message_id or type(text) is not str or text_digest(text) != span.text_sha256:
                _refuse()
            if span.sequence <= state.sequence:
                if state.seen.get(span.sequence) != span:
                    _refuse()
                return None
            if span.sequence != state.sequence + 1:
                _refuse()
            key = (span.invocation_id, span.model_call_id, span.message_id)
            previous = state.prefixes.get(key, "")
            prefix = previous + text
            if span.offset != len(previous) or span.prefix_sha256 != text_digest(prefix):
                _refuse()
            state.prefixes[key], state.sequence = prefix, span.sequence
            state.seen[span.sequence] = span
            if len(state.seen) > 256:
                state.seen.pop(next(iter(state.seen)))
            preview = ObservedPreview(_PREVIEW_ISSUER, state, span, prefix)
            state.issued[id(preview)] = preview
            return preview
        except Exception:
            _refuse()

    def record_shown(self, preview, *, mode, part_id, anchor_message_id=None, message_id=None, draft_id=None, part_index=0, source_start=0, source_end=None, text_prefix=None):
        if type(preview) is not ObservedPreview:
            _refuse()
        state = preview._state
        self._check(state)
        if state.issued.get(id(preview)) is not preview or state.stop_accepted:
            _refuse()
        text = preview.text if text_prefix is None else text_prefix
        if type(text) is not str or not preview.text.startswith(text):
            _refuse()
        end = len(text) if source_end is None else source_end
        if type(source_start) is not int or type(end) is not int or source_start < 0 or end < source_start or end > len(text):
            _refuse()
        text = text[source_start:end]
        segment = StoppedSegment(
            preview.span.model_call_id, preview.span.message_id, preview.span.sequence, text, text_digest(text), mode, anchor_message_id if anchor_message_id is not None else message_id, draft_id, part_index, part_id, source_start, end
        )
        previous = state.shown.get(part_id)
        if previous is not None and previous.sequence > segment.sequence:
            _refuse()
        state.shown[part_id] = segment

    def run_id(self, thread_id, publication_id):
        matches = [state.record.run_id for state in self._states.values() if state.active and state.record.scope.thread_id == thread_id and state.record.publication_id == publication_id]
        return matches[0] if len(matches) == 1 else None

    async def read_run(self, record, current_link):
        """Fresh exact-run evidence, without inferring completion from SSE EOF."""
        state = self._state(record, current_link)
        if state.record.run_id is None:
            return None
        facade = await self._facade(state)
        run = await facade.lookup_run()
        if run is not None and run.row["run_id"] != state.record.run_id:
            _refuse()
        from app.telegram_bots.errors import read_error_evidence

        run = await read_error_evidence(run, facade.scope, facade)
        self._check(state)
        return run

    def stop_outcome(self, record, current_link, *, stop_id):
        """Read an original Stop's local decision; grant no new admission."""
        if type(stop_id) is not str or not stop_id or not stop_id.isprintable():
            _refuse()
        state = self._states.get(_identity(record))
        if state is None or not self._current(state):
            return None
        if state.link != current_link:
            _refuse()
        return state.stop_decisions.get(stop_id)

    async def request_stop(self, record, current_link, *, stop_id, admission=None):
        state = self._state(record, current_link)
        if type(stop_id) is not str or not stop_id or not stop_id.isprintable():
            _refuse()

        async def perform():
            async with state.stop_lock:
                self._check(state)
                if state.stop_id not in (None, stop_id) and state.stop_decisions.get(state.stop_id) not in {"refused", "terminal"}:
                    _refuse()
                if admission is not None:
                    try:
                        await admission()
                    except Exception:
                        if getattr(admission, "expired_unentered", False):
                            return await self._expire_unentered(state, stop_id, admission)
                        raise
                    self._check(state)
                    previous = state.stop_authorizations.get(stop_id)
                    if previous is not None and previous is not admission and (getattr(previous, "identity", None) is None or previous.identity != getattr(admission, "identity", None)):
                        _refuse()
                    state.stop_authorizations[stop_id] = admission
                decision = state.stop_decisions.get(stop_id)
                if decision == "unknown":
                    # The cancel may never have arrived. Asking again is safe, since `cancel_run` reads the run first.
                    decision, state.stop_attempted = "pending", False
                    state.stop_decisions[stop_id] = decision
                if decision is not None:
                    if decision != "pending" or state.record.run_id is None or state.stop_attempted:
                        return decision
                    return await self._apply_stop(state)
                facade = await self._facade(state)
                if state.cancel_guard is None:
                    _refuse()
                self._check(state)
                fresh = await self.coordinator.inbox.request_publication_stop(state.record, stop_id=stop_id, guard=state.cancel_guard)
                self._check(state)
                self._update_record(state, fresh)
                state.stop_id = stop_id
                state.stop_decisions[stop_id] = "pending"
                state.stop_attempted, state.stop_accepted = False, False
                if state.record.run_id is None:
                    return "pending"
                return await self._apply_stop(state, facade=facade)

        task = asyncio.create_task(perform(), name="telegram-exact-stop")
        self._operations.add(task)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            task.cancel()
            await await_drained(asyncio.gather(task, return_exceptions=True))
            raise
        finally:
            self._operations.discard(task)

    async def _expire_unentered(self, state, stop_id, authorization):
        from app.telegram_bots.turns import _StopAdmissionGuard

        if state.cancel_guard is None:
            await self._facade(state)
        guard = _StopAdmissionGuard(state.cancel_guard, authorization.no_call)
        fresh = await self.coordinator.inbox.clear_publication_stop(state.record, stop_id=stop_id, guard=guard)
        self._check(state)
        self._update_record(state, fresh)
        state.stop_id, state.stop_attempted = None, False
        state.stop_authorizations.pop(stop_id, None)
        state.stop_decisions[stop_id] = "expired"
        return "expired"

    async def _apply_stop(self, state, *, facade=None):
        self._check(state)
        stop_id = state.stop_id
        if stop_id is None:
            _refuse()
        decision = state.stop_decisions.get(stop_id)
        if decision not in {None, "pending"}:
            return decision
        if state.stop_attempted:
            return "pending"
        facade = facade or await self._facade(state)
        state.stop_attempted = True
        try:
            outcome = await facade.cancel_run(state.record.run_id)
            self._check(state)
            # Legacy terminal decisions keep their original barrier. Only the
            # mixed owner retires its conclusive per-gesture authorization here.
            if outcome == "refused" or outcome == "terminal" and stop_id in state.stop_authorizations:
                fresh = await self.coordinator.inbox.clear_publication_stop(state.record, stop_id=state.stop_id, guard=state.cancel_guard)
                self._check(state)
                self._update_record(state, fresh)
                state.stop_id, state.stop_attempted = None, False
                state.stop_authorizations.pop(stop_id, None)
            elif outcome == "requested":
                state.stop_accepted = True
            state.stop_decisions[stop_id] = outcome
            return outcome
        except asyncio.CancelledError:
            state.stop_decisions[stop_id] = "unknown"
            raise
        except Exception:
            authorization = state.stop_authorizations.get(stop_id)
            if authorization is not None and getattr(authorization, "expired_unentered", False):
                try:
                    return await self._expire_unentered(state, stop_id, authorization)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass
            state.stop_decisions[stop_id] = "unknown"
            return "unknown"

    def freeze_shown(self, record, current_link):
        state = self._state(record, current_link)
        if state.record.run_id is None:
            _refuse()
        return _issue_shown_preview(publication_identity=publication_identity(state.record), run_id=state.record.run_id, segments=tuple(state.shown.values()), check_current=lambda: self._current(state))

    async def plan_final(self, record, current_link, *, stopped=False, waiting=False):
        state = self._state(record, current_link)
        if type(stopped) is not bool or type(waiting) is not bool or state.record.run_id is None:
            _refuse()
        facade = await self._facade(state)
        output = await facade.get_run_output(state.record.run_id)
        self._check(state)
        state.final_read = _final_read(output)
        if output is None or output.output.state == "pending":
            return None
        guard = _Guard(self, state, state.attempt.read_guard)
        existing = await self.coordinator.outbox.read_display_primary(state.record, output=output, guard=guard)
        self._check(state)
        if existing is not None:
            return existing
        proposal = getattr(self.coordinator, "assignment_proposal_planner", None)
        if proposal is not None and not stopped and output.output.state == "unavailable" and output.output.reason == "unsupported_output" and output.inventory.state == "matched" and output.inventory.document.coverage == "complete":
            identity = await proposal(state.record, current_link, guard=guard)
            self._check(state)
            if identity is not None:
                from app.telegram_bots.model_source import validate_model_reply_basis

                item = await self.coordinator.outbox.get(current_link, identity)
                proof = await await_drained(asyncio.to_thread(validate_model_reply_basis, item))
                self._check(state)
                if proof.kind != "assignment_proposal" or proof.output != output or publication_identity(proof.record) != publication_identity(state.record):
                    _refuse()
                return identity
        if self.coordinator.file_output_planner is not None and output.inventory.state == "matched" and output.inventory.document.coverage == "complete" and delivery_items(output.inventory.document):
            identity = await self.coordinator.file_output_planner(state.record, current_link, output, guard=guard, shown=self.freeze_shown(record, current_link))
            self._check(state)
            if identity is not None:
                return identity
        if output.output.state == "complete":
            # A 202 Stop response is only a request. The normal terminal pair
            # may have won the backend race and remains the sole final source.
            return await self.coordinator.outbox.plan_streamed_publication_reply(state.record, output=output, shown=self.freeze_shown(record, current_link), guard=guard)
        if stopped:
            if not state.stop_accepted or output.output.state != "unavailable" or output.output.reason != "cancelled":
                return None
            preview = _issue_stopped_preview(
                publication_identity=publication_identity(state.record), run_id=state.record.run_id, stop_id=state.stop_id, segments=tuple(state.shown.values()), check_current=lambda: self._current(state) and state.stop_accepted
            )
            return await self.coordinator.outbox.plan_stopped_publication_reply(state.record, output=output, preview=preview, guard=guard, waiting=waiting)
        return None

    def final_read(self, record):
        state = self._states.get(_identity(record))
        return state.final_read if state is not None else {}

    def retire(self, record):
        state = self._states.get(_identity(record))
        if state is not None:
            state.active = False
            if state.stream is None and (state.task is None or state.task.done() or state.task is asyncio.current_task()):
                self._states.pop(state.key)
            if state.task is not None and not state.task.done() and state.task is not asyncio.current_task():
                state.task.cancel()

    async def drain(self):
        self._closed = True
        for state in self._states.values():
            state.active = False
            if state.task is not None and not state.task.done() and state.task is not asyncio.current_task():
                state.task.cancel()
        for task in self._operations:
            task.cancel()
        tasks = [state.task for state in self._states.values() if state.task is not None and state.task is not asyncio.current_task()] + list(self._operations)
        if tasks:
            await await_drained(asyncio.gather(*tasks, return_exceptions=True))
        for state in self._states.values():
            if state.stream is not None:
                await await_drained(state.stream.aclose())
        self._states.clear()
