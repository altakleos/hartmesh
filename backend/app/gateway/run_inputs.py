"""HTTP admission and ordinary AgentRuns dispatch for in-flight user inputs."""

import asyncio
import copy
import json
import logging
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException, Request
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, model_validator
from python_multipart.exceptions import MultipartParseError
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from app.gateway.authz import require_permission
from app.gateway.deps import get_agent_runs, get_config, get_current_user, get_run_manager
from app.gateway.storable_text import holds_unstorable
from deerflow.access import conversations as conversations_access
from deerflow.config.app_config import AppConfig
from deerflow.runtime.runs.inputs import MAX_VISIBLE_INPUTS, InputCancelled, InputConflict, RunInputs, input_sender
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.runs.schemas import RunStatus
from deerflow.utils.file_io import await_drained, run_file_io
from deerflow.utils.storable_text import without_nul

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class QueuedAttachments:
    source: RunInputs
    input_id: str
    attempt: int
    stage: dict

    async def publish(self, thread_id, record, worker_id, graph_input, original_input, agent_runs, config):
        from app.gateway.extension_agent_runs import queued_file_request
        from app.gateway.run_input_files import publish_input_files
        from app.gateway.services import _canonical_run_record_input, _current_human_message
        from deerflow.runtime.runs.inputs import QueuedDelivery

        message = _current_human_message(graph_input)
        assert message is not None

        async def record_publication(files):
            # Refresh account, role ceiling and conversation admission once
            # more after all files have been copied and verified.
            async with queued_file_request(agent_runs, thread_id, synth=bool((record.metadata or {}).get("agent_instance_id"))):
                await commit_message(files)

        async def commit_message(files):
            message.additional_kwargs["files"] = files
            resolved = _canonical_run_record_input(original_input, graph_input)
            delivery = QueuedDelivery(record.run_id, worker_id, resolved)
            try:
                await self.source.publication_succeeded(self.input_id, record.run_id, attempt=self.attempt, delivery=delivery)
            except Exception:
                # A database acknowledgement may be lost after the atomic child
                # and parent write. Continue only with proof of this delivery.
                item = next(item for item in (await self.source.read())["items"] if item["id"] == self.input_id)
                child = await self.source.store.get(record.run_id, user_id=self.source.user_id)
                if (
                    record.ownership_lost
                    or item.get("run_id") != record.run_id
                    or item["status"] != "applied"
                    or item.get("attachment_attempt", 0) != self.attempt
                    or item["attachment_stage"].get("published") is not True
                    or not child
                    or child["status"] != "running"
                    or child.get("cancel_action")
                    or child.get("owner_worker_id") != worker_id
                    or child["kwargs"].get("input") != resolved
                ):
                    raise
            record.kwargs["input"] = resolved

        await self.source.begin_attachment_publication(self.input_id, record.run_id, attempt=self.attempt)
        try:
            async with queued_file_request(agent_runs, thread_id) as current:
                await publish_input_files(thread_id, record.user_id, self.stage["id"], self.stage["files"], request=current, config=config, on_published=record_publication)
        except Exception:
            # A confirmed publication wins this compare-and-set, including if
            # cleanup fails while the child is already committed.
            await self.source.publication_failed(self.input_id, record.run_id, attempt=self.attempt)
            raise


FreeText = Annotated[str, BeforeValidator(lambda sent: without_nul(sent) if isinstance(sent, str) else sent)]


class RunInputRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=1, max_length=96)
    text: FreeText = Field(min_length=1, max_length=16 * 1024)
    mode: Literal["queue", "steer"]
    context: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def bounded_context(self):
        if holds_unstorable(self.context):
            raise ValueError("Input context holds a character that cannot be stored")
        if len(json.dumps(self.context, ensure_ascii=True, allow_nan=False).encode()) > 32 * 1024:
            raise ValueError("Input context exceeds 32 KiB")
        return self


class QueuedFileInputRequest(RunInputRequest):
    text: FreeText = Field(max_length=16 * 1024)
    mode: Literal["queue"]


def _parse_input(model: type[RunInputRequest], data: str | bytearray) -> RunInputRequest:
    try:
        return model.model_validate_json(data)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_input=False, include_context=False)) from exc


async def submit_http_run_input(thread_id: str, run_id: str, request: Request):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() == "multipart/form-data":
        return await _submit_file_run_input(thread_id, run_id, request)
    # Multipart needs a larger ingress limit. Keep the former 1 MiB limit for
    # plain JSON even when both payload types share the same proxy location.
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 1024 * 1024:
            raise HTTPException(413, "Run input JSON exceeds 1 MiB")
        data.extend(chunk)
    return await submit_run_input(thread_id, run_id, _parse_input(RunInputRequest, data), request)


class _QueueMultipart(MultiPartParser):
    """Enforce file limits before spooling; close every spool off the event loop."""

    def __init__(self, headers, stream, limits):
        super().__init__(headers, stream, max_files=limits.max_files, max_fields=1, max_part_size=256 * 1024)
        self.limits = limits
        self.spools = []
        self.total_bytes = 0
        self.complete = False

    def on_headers_finished(self):
        super().on_headers_finished()
        self.part_bytes = 0
        if self._current_part.file is not None:
            # Starlette otherwise closes these synchronously on malformed data.
            self.spools.append(self._files_to_close_on_error.pop())

    def on_part_data(self, data, start, end):
        if self._current_part.file is not None:
            self.part_bytes += end - start
            self.total_bytes += end - start
            if self.part_bytes > self.limits.max_file_size or self.total_bytes > self.limits.max_total_size:
                raise HTTPException(413, "Queued files exceed the upload limit")
        super().on_part_data(data, start, end)

    def on_end(self):
        self.complete = True

    def close(self):
        for spool in self.spools:
            spool.close()


@asynccontextmanager
async def _queue_form(request, limits):
    # Starlette bounds text fields; bound the complete stream as well before
    # its multipart spools can occupy unbounded temporary disk space.
    async def bounded_stream():
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > limits.max_total_size + 1024 * 1024:
                raise HTTPException(413, "Queued files exceed the upload limit")
            yield chunk

    parser = _QueueMultipart(request.headers, bounded_stream(), limits)
    try:
        try:
            form = await parser.parse()
            if not parser.complete:
                raise HTTPException(422, "Incomplete queued input")
        except MultipartParseError as exc:
            raise HTTPException(422, "Invalid queued input multipart data") from exc
        except MultiPartException as exc:
            if parser._current_files > limits.max_files:
                raise HTTPException(413, "Too many queued files") from exc
            raise HTTPException(422, exc.message) from exc
        yield form
    finally:
        # Also close partial files if the sender disconnects during parsing.
        await await_drained(run_file_io(parser.close))


@require_permission("threads", "write")
async def _submit_file_run_input(thread_id: str, run_id: str, request: Request):
    from app.gateway.routers.uploads import _get_upload_limits

    config = await asyncio.to_thread(get_config)
    limits = _get_upload_limits(config)
    async with _queue_form(request, limits) as form:
        data = form.get("input")
        files = form.getlist("files")
        if not isinstance(data, str) or not files or len(form.multi_items()) != 1 + len(files) or not all(isinstance(file, UploadFile) for file in files):
            raise HTTPException(422, "Expected a queue input and one or more files")
        body = _parse_input(QueuedFileInputRequest, data)
        return await await_drained(submit_run_input(thread_id, run_id, body, request, files=files, upload_config=config))


def _store(request):
    store = get_run_manager(request).input_store
    if store is None:
        raise HTTPException(503, "Run inputs are unavailable")
    return store


async def _own_run(request, thread_id, run_id, user_id):
    """A run of the caller's; everyone in a synth's conversation knows of the others', which only their requester adds to."""
    from app.gateway.agent_conversations import require_conversation

    run = await get_run_manager(request).get(run_id, user_id=user_id)
    if await require_conversation(request, thread_id):
        from app.gateway.conversation_people import not_your_message

        run = run or await get_run_manager(request).get(run_id)
        if run is not None and run.thread_id == thread_id and not conversations_access.requested_by(run, user_id):
            raise not_your_message()
    if run is None or run.thread_id != thread_id:
        raise HTTPException(404, "Run not found")
    return run


async def _stage_or_reconcile(request, thread_id, run_id, user_id, body, files, upload_config, store, row):
    from app.gateway.run_input_files import describe_input_files, stage_input_files
    from deerflow.spaces.chat_paths import ChatFilesFull

    if body.mode != "queue" or upload_config is None:
        raise HTTPException(422, "Attachments require queue mode")
    if row["run_inputs"].get("queue_attachments") is not True:
        raise HTTPException(409, "This Run cannot dispatch queued attachments")

    def stored_entry(row):
        return next((entry for entry in row["run_inputs"]["items"] if entry["id"] == body.request_id), None)

    previous = stored_entry(row)
    if previous is None:
        try:
            stage_id, metadata = await stage_input_files(thread_id, user_id, files, upload_config, request=request, run_id=run_id)
            return {"id": stage_id, "files": metadata}, True
        except (ChatFilesFull, HTTPException) as exc:
            # A peer may have accepted the same request while reserving
            # the last available quota. Reconcile its exact bytes.
            if isinstance(exc, HTTPException) and exc.status_code != 507:
                raise
            latest = await store.get(run_id, user_id=user_id)
            previous = stored_entry(latest) if latest and latest.get("run_inputs") else None
            if previous is None:
                raise
    if not previous.get("attachment_stage"):
        raise HTTPException(409, "Request ID already belongs to different input")
    return {"id": previous["attachment_stage"]["id"], "files": await describe_input_files(files, upload_config)}, False


async def _discard_stage(request, thread_id, user_id, stage):
    from app.gateway.run_input_files import discard_input_files

    try:
        await discard_input_files(thread_id, user_id, stage["id"], app=request.app)
    except Exception:
        # The durable receipt decides ownership; the startup sweep can drain
        # this private stage after a transient volume or unlink failure.
        logger.warning("Deferred cleanup of a queued input stage", exc_info=True)


async def submit_run_input(
    thread_id: str,
    run_id: str,
    body: RunInputRequest,
    request: Request,
    *,
    files: list[UploadFile] | None = None,
    upload_config: AppConfig | None = None,
):
    user_id = await get_current_user(request)
    if user_id is None:
        raise HTTPException(401, "Authentication required")
    run = await _own_run(request, thread_id, run_id, user_id)
    from app.gateway.agent_conversations import require_conversation
    from app.gateway.company_connection_runs import package_input_source

    package = await package_input_source(request, thread_id, getattr(run, "metadata", None))
    if get_agent_runs(request) is None:
        raise HTTPException(503, "Run inputs require an authenticated session")
    store = _store(request)
    row = await store.get(run_id, user_id=user_id)
    if row is None or row.get("run_inputs") is None:
        raise HTTPException(409, "This Run has not enabled interactive inputs")

    stage, staged_here = None, False
    if files:
        stage, staged_here = await _stage_or_reconcile(request, thread_id, run_id, user_id, body, files, upload_config, store, row)
    try:
        from app.gateway.chat_model_choice import TOLD
        from app.gateway.services import _CONTEXT_CONFIGURABLE_KEYS
        from deerflow.runtime.run_origin import admit_origin

        context = {key: value for key, value in body.context.items() if key in _CONTEXT_CONFIGURABLE_KEYS and key not in ("agent_name", "is_bootstrap")}
        if isinstance(body.context.get("locale"), str):
            context["locale"] = body.context["locale"]
        if isinstance(told := body.context.get(TOLD), dict):
            # It starts later. What its person chose meanwhile must not be written over.
            context[TOLD] = {**{name: told[name] for name in ("model_name", "mode") if name in told}, "chosen": False}
        source = "extension" if admit_origin(getattr(request.state, "run_origin", None)) is not None else "user"
        sender = None
        if source == "user" and await require_conversation(request, thread_id):
            from app.gateway.message_senders import sender_stamp

            sender = await sender_stamp(request, user_id)
        item = await RunInputs(store, run_id, user_id).submit(body.request_id, body.text, body.mode, context=context, source=source, source_package=package, sender=sender, attachment_stage=stage)
    except InputConflict as exc:
        if staged_here:
            await _discard_stage(request, thread_id, user_id, stage)
        raise HTTPException(409, str(exc)) from exc
    except Exception:
        if staged_here:
            # A failed response from the store can follow a successful commit.
            # Keep the files unless we can confirm that no item owns them.
            try:
                current = await RunInputs(store, run_id, user_id).read()
                if not any(item.get("attachment_stage", {}).get("id") == stage["id"] for item in current["items"]):
                    await _discard_stage(request, thread_id, user_id, stage)
            except Exception:
                logger.warning("Could not reconcile queued attachments after a RunStore failure")
        raise
    if staged_here and item.get("attachment_stage", {}).get("id") != stage["id"]:
        await _discard_stage(request, thread_id, user_id, stage)
    return _input_receipt(item, run_id)


def _input_receipt(item: dict, run_id: str) -> dict:
    receipt = {key: value for key, value in item.items() if key not in ("attachment_stage", "attachment_attempt", "start_checked")}
    stage = item.get("attachment_stage")
    if stage is not None and item["status"] != "cancelled":
        receipt["files"] = [{"filename": file["filename"], "size": file["size"]} for file in stage["files"]]
    return {**receipt, "target_run_id": run_id}


def _dispatch_key(source_id, input_id, attempt):
    return f"run-input-retry:{source_id}:{attempt}:{input_id}" if attempt else f"run-input:{source_id}:{input_id}"


async def _recover_unstarted_input(inputs: RunInputs, thread_id: str, entry: dict, *, request) -> dict:
    """Give back plain text whose reserved run closed before its worker could start.

    That run keeps the dispatch key. Retrying under the same key would find it
    and report the message as delivered.
    """
    if entry["status"] != "dispatching" or entry.get("run_id") or entry.get("start_checked") is not False:
        return entry
    from app.gateway.routers.thread_runs import _scope_http_run_idempotency_key

    attempt = entry.get("attachment_attempt", 0)
    key = _dispatch_key(inputs.run_id, entry["id"], attempt)
    child = await inputs.store.get_by_idempotency_key(_scope_http_run_idempotency_key(request, thread_id, key))
    if child is None or child["thread_id"] != thread_id or not conversations_access.stamped_for(child, inputs.user_id):
        return entry
    if child["status"] in (RunStatus.pending, RunStatus.running):
        raise InputConflict("This input is already being applied")
    return await inputs.defer_unstarted_input(entry["id"], child["run_id"], attempt=attempt)


async def _recover_unpublished_input(inputs: RunInputs, thread_id: str, entry: dict, *, request=None, definite_refusal=False) -> dict:
    stage = entry.get("attachment_stage")
    if not stage and request is not None:
        return await _recover_unstarted_input(inputs, thread_id, entry, request=request)
    child_id = entry.get("run_id")
    attempt = entry.get("attachment_attempt", 0)
    if not stage or entry["status"] != "dispatching" or stage.get("published") is True:
        return entry
    if not child_id:
        if request is None:
            return entry
        # A restart can land between child admission and the receipt write.
        from app.gateway.routers.thread_runs import _scope_http_run_idempotency_key

        key = _dispatch_key(inputs.run_id, entry["id"], attempt)
        child = await inputs.store.get_by_idempotency_key(_scope_http_run_idempotency_key(request, thread_id, key))
        if child is None:
            if definite_refusal:
                await inputs.admission_refused(entry["id"], attempt=attempt)
            return entry
        if child["thread_id"] != thread_id or not conversations_access.stamped_for(child, inputs.user_id) or (child.get("kwargs") or {}).get("queued_input_stage") != stage["id"]:
            return entry
        child_id = child["run_id"]
        await inputs.dispatched(entry["id"], child_id, attempt=attempt)
    else:
        child = await inputs.store.get(child_id, user_id=inputs.user_id)
    # This worker protocol commits the receipt before entering the graph. A
    # terminal child and an unpublished receipt prove that no turn was delivered.
    if child is None or child["thread_id"] != thread_id or child["status"] not in (RunStatus.error, RunStatus.interrupted, RunStatus.timeout) or (child.get("kwargs") or {}).get("queued_input_stage") != stage["id"]:
        return entry
    return await inputs.publication_failed(entry["id"], child_id, attempt=attempt)


async def list_thread_inputs(thread_id: str, request: Request):
    user_id = await get_current_user(request)
    if user_id is None:
        raise HTTPException(401, "Authentication required")
    store = _store(request)
    rows = await store.list_input_runs(thread_id, user_id=user_id)
    items = []
    for row in reversed(rows):
        inputs = RunInputs(store, row["run_id"], user_id)
        for entry in (row.get("run_inputs") or {}).get("items", []):
            entry = await _recover_unpublished_input(inputs, thread_id, entry)
            status = entry["status"]
            if status in ("pending", "applying") and (row["status"] not in ("pending", "running", "success") or row.get("stop_reason")):
                status = "not_applied"
            receipt = _input_receipt({**entry, "status": status}, row["run_id"])
            receipt.pop("context", None)
            items.append(receipt)
    # Rank unresolved inputs (pending / not_applied / ...) ahead of terminal
    # applied/cancelled receipts, prefer the newest entry within each group,
    # cap at 32 records, then restore chronological order. A plain items[-32:]
    # slice lets two full batches of receipts hide an older retryable input
    # (issue #7972). If more than 32 inputs are unresolved, this deliberately
    # returns 32 unresolved rows and no receipts for submission reconciliation;
    # that trade-off follows the priority the issue asks for.
    keep = sorted(range(len(items)), key=lambda i: (items[i]["status"] in ("applied", "cancelled"), -i))[:MAX_VISIBLE_INPUTS]
    active = await store.active_input_run(thread_id, user_id=user_id)
    result = {"items": [items[i] for i in sorted(keep)], "active_run_id": active}
    if active:
        active_row = next((row for row in rows if row["run_id"] == active), None)
        if active_row is None:
            active_row = await store.get(active, user_id=user_id)
        if ((active_row or {}).get("run_inputs") or {}).get("queue_only"):
            result["active_run_modes"] = ["queue"]
    return result


async def _queued_child_succeeded(run_manager: RunManager, thread_id: str, run_id: str, user_id: str | None) -> bool:
    """Require the admitted child's final outcome before claiming a sibling."""
    child = await run_manager.get(run_id, user_id=user_id)
    if child is None or child.run_id != run_id or child.thread_id != thread_id or not conversations_access.requested_by(child, user_id):
        return False

    # AgentRuns can report success before the worker attaches its finalizer,
    # or after the terminal write while cleanup still holds the thread.
    task = child.finalization_task
    if task is None and (child.finalizing or not child.terminal_status_persisted):
        task = child.task
    if task is not None:
        if task is asyncio.current_task():
            return False
        if not task.done():
            # Cancelling the dispatcher must never cancel the child's cleanup.
            await asyncio.wait({task})
        if task.cancelled() or task.exception() is not None:
            return False

    # The live record can change during finalization, including loss of ownership.
    if child.finalizing or child.ownership_lost or child.evicted or not child.terminal_status_persisted:
        return False
    return child.status == RunStatus.success and not child.stop_reason


class QueuedInputPaused(InputConflict):
    """A reserved run was closed before its worker, because its input would have answered a question."""


async def thread_awaiting_reply(request: Request, thread_id: str) -> bool:
    """Whether the conversation's saved state ends on a question nobody has answered."""
    from app.gateway.services import build_thread_checkpoint_state_accessor
    from deerflow.agents.human_input import extract_unanswered_human_input_request

    accessor, config = await build_thread_checkpoint_state_accessor(request, thread_id=thread_id, fail_closed=True)
    snapshot = await accessor.aget(config)
    return extract_unanswered_human_input_request((snapshot.values or {}).get("messages")) is not None


async def _pause_before_dispatch(run_id: str, awaiting_reply: Callable[[], Awaitable[bool]]) -> bool:
    try:
        if not await awaiting_reply():
            return False
    except Exception as exc:
        # An unreadable conversation may be waiting for an answer. Leave the choice to the sender.
        logger.warning("Could not check for an unanswered question before queue dispatch for Run %s (%s)", run_id, type(exc).__name__)
    else:
        logger.info("Pausing queued inputs for Run %s; thread has an unanswered question", run_id)
    return True


async def dispatch_queued_inputs(inputs: RunInputs, *, agent_runs, run_manager: RunManager, thread_id: str, awaiting_reply: Callable[[], Awaitable[bool]]):
    """Use normal admission/authorization and its stable idempotency key.

    This runs after the previous worker has fully finalized. No second main
    Agent, task queue service or recovery scheduler is introduced.
    """
    row = await inputs.store.get(inputs.run_id, user_id=inputs.user_id)
    if row is None or row["status"] != "success" or row.get("stop_reason"):
        return
    state = await inputs.read()
    for entry in state["items"]:
        if entry["mode"] != "queue" or entry["status"] != "pending":
            continue
        try:
            # A successful turn can end by asking something. What was queued
            # before that question must not become its plain-text answer.
            if await _pause_before_dispatch(inputs.run_id, awaiting_reply):
                await inputs.pause()
                return
            try:
                run = await agent_runs.dispatch_input(thread_id=thread_id, run_id=inputs.run_id, input_id=entry["id"])
            except QueuedInputPaused:
                await inputs.pause()
                return
            except InputCancelled:
                # Cancellation can win after the snapshot, even during
                # admission. The atomic claim proves no Run was started.
                logger.info("Skipping cancelled queued input %s for Run %s", entry["id"], inputs.run_id)
                continue
            child_id = run.run_id
            while run.status in ("pending", "running"):
                # AgentRuns.wait retains its capped backoff and revocation
                # checks; a long task exceeding a wait window is still live.
                try:
                    run = await agent_runs.wait(thread_id=thread_id, run_id=child_id, timeout=60)
                except TimeoutError:
                    continue
            if run.run_id != child_id or run.status != "success" or run.stop_reason or not await _queued_child_succeeded(run_manager, thread_id, child_id, inputs.user_id):
                await inputs.pause()
                return
        except Exception as exc:
            from deerflow_extension_api.agent_runs import AgentRunError

            if entry.get("attachment_stage") and isinstance(exc, AgentRunError) and exc.status_code in (401, 403, 404):
                # Only waiting items become actionable. A previously admitted
                # child retains its durable identity on an uncertain response.
                await inputs.pause()
            # Unknown admission outcomes retain the original key and input;
            # retrying can reconcile the same Run instead of running it twice.
            logger.warning("Queued input remains undelivered for Run %s", inputs.run_id, exc_info=True)
            return


async def dispatch_one_input(thread_id, run_id, input_id, request, *, retry=False, host_delivery=False):
    from deerflow_extension_api.agent_runs import AgentRun

    from app.gateway.routers.thread_runs import create_run, get_run
    from app.gateway.run_models import RunCreateRequest
    from app.gateway.services import resolve_thread_assistant_id

    user_id = await get_current_user(request)
    if user_id is None:
        raise HTTPException(401, "Authentication required")
    store = _store(request)
    source = await store.get(run_id, user_id=user_id)
    if source is None or source["thread_id"] != thread_id:
        raise HTTPException(404, "Run not found")
    from app.gateway.company_connection_runs import package_input_source

    if not host_delivery:
        await package_input_source(request, thread_id, source.get("metadata"))
    inputs = RunInputs(store, run_id, user_id)
    if retry:
        original = next((entry for entry in (source.get("run_inputs") or {}).get("items", []) if entry["id"] == input_id), None)
        if original is not None:
            await _recover_unpublished_input(inputs, thread_id, original, request=request)
    entry = await inputs.claim(input_id, retry=retry)
    if entry.get("run_id"):
        run = await get_run(thread_id, entry["run_id"], request)
        return AgentRun(thread_id, run.run_id, run.status, run.assistant_id, run.stop_reason)
    message_id = str(uuid5(NAMESPACE_URL, f"deerflow-dispatch:{inputs.run_id}:{input_id}"))
    context = entry.get("context", {})
    source_config = (source.get("kwargs") or {}).get("config") or {}
    limit = source_config.get("recursion_limit")
    config = {"recursion_limit": limit} if type(limit) is int else None
    # Carry only the parent's admitted retrieval scope, never its files,
    # credentials or framework markers. Normal admission rechecks access.
    from deerflow.knowledge_scope import KNOWLEDGE_SCOPE_KEY

    scope = None
    for message in ((source.get("kwargs") or {}).get("input") or {}).get("messages", []):
        if message.get("type", message.get("role")) in ("human", "user"):
            scope = message.get("additional_kwargs", {}).get(KNOWLEDGE_SCOPE_KEY)
    message = {"role": "user", "content": entry["text"], "id": message_id}
    if scope is not None:
        message["additional_kwargs"] = {KNOWLEDGE_SCOPE_KEY: copy.deepcopy(scope)}
    attempt = entry.get("attachment_attempt", 0)
    if not retry:

        async def check_reserved_run(child_run_id: str):
            # Another turn can ask something between the first check and this
            # reservation. No other turn can start now, on any Gateway.
            try:
                if not await _pause_before_dispatch(run_id, lambda: thread_awaiting_reply(request, thread_id)):
                    await inputs.confirm_start(input_id, attempt=attempt)
                    return
            except asyncio.CancelledError:
                await await_drained(inputs.defer_unstarted_input(input_id, child_run_id, attempt=attempt))
                raise
            except Exception:
                logger.warning("Queued input %s could not be released for Run %s", input_id, run_id, exc_info=True)
            # The reserved run has no worker. Retire its key with it, so that
            # an explicit retry starts a new run instead of finding this one.
            await await_drained(inputs.defer_unstarted_input(input_id, child_run_id, attempt=attempt))
            raise QueuedInputPaused("Queued input requires an explicit retry")

        request.state.check_queued_run = check_reserved_run
    if stage := entry.get("attachment_stage"):
        request.state.queued_input_attachments = QueuedAttachments(inputs, input_id, attempt, stage)
    # The run takes the message up now. It was accepted when it was queued.
    request.state.queued_accepted_at = entry.get("created_at")
    if entry.get("source", "user") == "user":
        # This fact comes from the stored, authenticated input, not from text
        # or an arbitrary extension-supplied metadata flag.
        request.state.run_origin = None
        request.state.admitted_queued_human = True
        request.state.queued_sender = input_sender(entry)
    elif package := entry.get("source_package"):
        from deerflow.runtime.run_origin import make_origin

        request.state.run_origin = make_origin("extension", namespace=package)
    elif (source.get("metadata") or {}).get("agent_instance_id"):
        # Older package inputs carried no attested namespace. A retry must
        # never borrow the dispatcher's package authority for their text.
        request.state.run_origin = {"kind": "extension"}
    from deerflow.agent_instances.contract import Refusal

    try:
        body = RunCreateRequest(assistant_id=await resolve_thread_assistant_id(request, thread_id, fail_closed=True), input={"messages": [message]}, context=context, config=config, on_disconnect="continue")
        # A new key is safe only when the earlier run failed before entering the graph.
        key = _dispatch_key(run_id, input_id, attempt)
        run = await create_run(thread_id, body, request, idempotency_key=key)
    except (Refusal, HTTPException) as exc:
        if stage and (isinstance(exc, Refusal) or exc.status_code in (400, 401, 403, 404, 409, 413, 422, 429, 507)):
            await _recover_unpublished_input(inputs, thread_id, entry, request=request, definite_refusal=True)
        raise
    await inputs.dispatched(input_id, run.run_id, attempt=attempt)
    return AgentRun(thread_id, run.run_id, run.status, run.assistant_id, run.stop_reason)


async def change_run_input(thread_id: str, run_id: str, input_id: str, request: Request, *, retry=False):
    user_id = await get_current_user(request)
    if user_id is None:
        raise HTTPException(401, "Authentication required")
    await _own_run(request, thread_id, run_id, user_id)
    inputs = RunInputs(_store(request), run_id, user_id)
    try:
        if retry:
            handle = get_agent_runs(request)
            if handle is None:
                raise HTTPException(503, "Run inputs require an authenticated session")
            from deerflow.runtime.run_origin import admit_origin

            if admit_origin(getattr(request.state, "run_origin", None)) is not None:
                raise HTTPException(403, "An unapplied input requires an explicit user retry")
            dispatched = await dispatch_one_input(thread_id, run_id, input_id, request, retry=True)
            return {"run_id": dispatched.run_id}
        original = next((entry for entry in (await inputs.read())["items"] if entry["id"] == input_id), None)
        if original is not None:
            await _recover_unpublished_input(inputs, thread_id, original, request=request)
        await await_drained(_cancel_input(inputs, thread_id, user_id, input_id, request))
        return {"removed": True}
    except InputConflict as exc:
        raise HTTPException(409, str(exc)) from exc


async def _cancel_input(inputs: RunInputs, thread_id: str, user_id: str, input_id: str, request):
    item = await inputs.cancel(input_id)
    if stage := item.get("attachment_stage"):
        await _discard_stage(request, thread_id, user_id, stage)
