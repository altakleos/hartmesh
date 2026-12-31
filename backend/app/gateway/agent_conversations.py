"""Instance conversation authority is mandatory alongside route ceilings."""

import json
import logging
from collections.abc import Mapping
from contextlib import asynccontextmanager

from fastapi import HTTPException

from app.gateway.auth_disabled import AUTH_SOURCE_INTERNAL, AUTH_SOURCE_PAT
from app.gateway.internal_auth import get_trusted_internal_owner_user_id
from app.gateway.open_streams import OpenStream
from app.gateway.refusals import SynthUnavailable
from app.gateway.request_path import get_request_route_path
from deerflow.agent_instances.contract import AgentDenied, AssignmentConversation
from deerflow.agent_instances.conversations import AgentConversations
from deerflow.agent_instances.hidden_context import is_hidden_context, without_hidden_context
from deerflow.agent_instances.thinking_view import message_without_thinking
from deerflow.spaces.contract import PrincipalRef

logger = logging.getLogger(__name__)


async def _actor(request):
    # The routers import this module; reading the person here keeps the import one way.
    from app.gateway.routers.spaces import _actor as actor

    return await actor(request)


def _authority(request):
    # Minimal legacy Request fixtures need not have an ASGI app entry. Real
    # Gateway requests always do; a property lookup on missing scope raises.
    scope = getattr(request, "scope", None)
    app = scope.get("app") if isinstance(scope, Mapping) else getattr(request, "app", None)
    return getattr(getattr(app, "state", None), "agent_conversations", None)


def synth_reads_allowed(request) -> bool:
    """Bulk readers apply the same credential restrictions as the direct route."""
    source = getattr(getattr(request, "state", None), "auth_source", None)
    return source != AUTH_SOURCE_PAT and (source != AUTH_SOURCE_INTERNAL or get_trusted_internal_owner_user_id(request) is not None)


async def require_conversation(request, thread_id):
    """The read rule for a synth's thread; False for a thread no synth has."""
    authority = _authority(request)
    if not isinstance(authority, AgentConversations) or await authority.binding(thread_id) is None:
        return False
    try:
        actor = await _actor(request)
    except HTTPException as exc:
        # A token carries no right on a synth. Its person is told so of a
        # conversation they read, and of nothing else.
        person = getattr(getattr(request.state, "user", None), "id", None)
        if exc.status_code != 403 or person is None or not await authority.allowed(actor=PrincipalRef("human", str(person)), thread_id=thread_id):
            raise SynthUnavailable() from None
        raise
    if not await authority.allowed(actor=actor, thread_id=thread_id):
        raise SynthUnavailable()
    request.state.agent_conversation_thread_id = thread_id
    return True


def offers_synths(request) -> bool:
    authority = _authority(request)
    return isinstance(authority, AgentConversations) and authority.instances is not None


async def thread_known(request, thread_id) -> bool:
    """Whether anything of this thread was ever kept; also of one from before threads had rows."""
    from deerflow.runtime.checkpointer.thread_spans import root_checkpoint_exists

    state = request.app.state
    try:
        if (store := getattr(state, "thread_store", None)) is not None and await store.get(thread_id, user_id=None) is not None:
            return True
        # A run is admitted before its new thread's row is written.
        if (manager := getattr(state, "run_manager", None)) is not None and await manager.has_inflight(thread_id):
            return True
        if (runs := getattr(state, "run_store", None)) is not None and await runs.list_by_thread(thread_id, user_id=None, limit=1):
            return True
        checkpointer = getattr(state, "checkpointer", None)
        return checkpointer is not None and await root_checkpoint_exists(checkpointer, thread_id) is not False
    except Exception:
        logger.warning("Whether a thread is known could not be read", exc_info=True)
        return True


def _may_be_new(method, suffix):
    """What a person does in a chat whose id their page made and the host has not kept yet.

    Writes, and the one read that says nothing of the thread, the global upload
    limits; any other read of an id would tell one that was ever a synth's
    conversation from an unknown one. A run creates a missing thread
    (``if_not_exists``). A deleted synth conversation keeps its binding, so it
    is refused before this is asked.
    """
    if method == "POST":
        return suffix in (["runs"], ["runs", "stream"], ["runs", "wait"], ["uploads"], ["workspace", "prewarm"])
    return (method == "PUT" and suffix == ["goal"]) or (method == "GET" and suffix == ["uploads", "limits"])


async def admit_request(request):
    """Cover all thread/evidence routes, including routes without owner decorators."""
    path = get_request_route_path(request)
    parts = path.strip("/").split("/")
    if parts[:1] == ["threads"]:
        parts.insert(0, "api")
    if len(parts) < 3 or parts[:2] != ["api", "threads"] or parts[2] in {"search", "count"}:
        return
    thread_id = parts[2]
    suffix = parts[3:]
    if not await require_conversation(request, thread_id):
        # An id that names nothing answers as a synth's conversation the person
        # may not see, so that neither tells which of the two it is.
        if offers_synths(request) and not _may_be_new(request.method, suffix) and not await thread_known(request, thread_id):
            raise SynthUnavailable()
        return
    # These legacy paths resolve requester-owned directories, browser sessions,
    # external publications or scheduler identities. They are not instance views.
    if suffix and suffix[0] in {"files", "uploads", "workspace", "browser", "share", "publish", "publications", "scheduled-tasks"}:
        raise HTTPException(501, "Use the agent's Home Space for instance resources")
    if (suffix[:1] == ["artifacts"] and request.method not in {"GET", "HEAD"}) or suffix[-2:] == ["artifacts", "archive"]:
        raise HTTPException(501, "Use the agent's Home Space for editing and downloads")
    from app.gateway.conversation_people import admit_write

    await admit_write(request, _authority(request), thread_id, suffix)


async def refuse_typing(request, thread_id):
    """Nobody types into an assignment's conversation: an attempt starts through the assignment's actions."""
    authority = _authority(request)
    bound = await authority.described(thread_id) if isinstance(authority, AgentConversations) else None
    if bound is not None and bound.kind == "assignment":
        raise AssignmentConversation(bound.work_id)


async def admit_run(request, thread_id):
    """The gate of a run whose thread is named in its body, where the path names none."""
    if await require_conversation(request, thread_id):
        from app.gateway.conversation_people import admit_write

        await admit_write(request, _authority(request), thread_id, ["runs"])


async def require_run_cancellation(request, record, *, action="interrupt"):
    if not await require_conversation(request, record.thread_id):
        return
    from app.gateway.conversation_people import admit_cancel

    actor = await _actor(request)
    await admit_cancel(request, _authority(request), record.thread_id, record, actor, rollback=action == "rollback")
    return actor.subject_id


def _frame_without_context(frame: str) -> str | None:
    """One server-sent frame, its data without any hidden message or thinking, or None for a frame that is a hidden message.

    A frame that holds none is returned as it came. A message frame is a pair, the message and where it came from,
    so a hidden message takes its frame with it instead of leaving half a pair.
    """
    lines = frame.split("\n")
    # ``messages``, and ``messages|<namespace>`` of a subagent's graph.
    live = any(line.startswith("event:") and line[6:].strip().split("|", 1)[0] == "messages" for line in lines)
    for index, line in enumerate(lines):
        if not line.startswith("data:"):
            continue
        try:
            data = json.loads(line[5:])
        except ValueError:
            continue
        if isinstance(data, list) and data and is_hidden_context(data[0]):
            return None
        if live and isinstance(data, list) and len(data) == 2 and all(isinstance(part, dict) for part in data):
            # A live piece's text was cleaned by its run, which saw the pieces before it.
            message = message_without_thinking(data[0], inline=data[0].get("type") != "AIMessageChunk")
            cleaned = [without_hidden_context(part, thinking=True) for part in (message, data[1])]
        else:
            cleaned = without_hidden_context(data)
        if cleaned != data:
            lines[index] = "data: " + json.dumps(cleaned, default=str, ensure_ascii=False)
    return "\n".join(lines)


def _chunk_without_context(chunk):
    """A chunk of a stream about a synth's thread; None when nothing of it may be sent. Every kind of frame is covered."""
    text = chunk.decode("utf-8", errors="replace") if isinstance(chunk, bytes) else chunk
    if not isinstance(text, str) or "data:" not in text:
        return chunk
    frames = [_frame_without_context(frame) for frame in text.split("\n\n")]
    cleaned = "\n\n".join(frame for frame in frames if frame is not None)
    if cleaned == text:
        return chunk
    if not any(frame.strip() for frame in frames if frame is not None):
        return None
    return cleaned.encode("utf-8") if isinstance(chunk, bytes) else cleaned


async def _require_still(request, thread_id, stream):
    """``require_conversation`` before one frame of a stream it admitted, and that the session is not ended, with all it reads in one statement."""
    authority = _authority(request)
    instances = authority.instances if isinstance(authority, AgentConversations) else None
    if instances is not None and callable(getattr(instances.directory.human, "beside", None)):
        try:
            actor = await _actor(request)
        except HTTPException:
            pass  # What this means depends on the thread, which ``require_conversation`` asks first.
        else:
            if await authority.still_allowed(actor=actor, thread_id=thread_id, session_over=stream.session_over) is False:
                raise SynthUnavailable()
            return
    await require_conversation(request, thread_id)


def guard_response(request, response):
    thread_id = getattr(request.state, "agent_conversation_thread_id", None)
    iterator = getattr(response, "body_iterator", None)
    if thread_id is None or iterator is None or not response.headers.get("content-type", "").startswith(("text/event-stream", "application/x-ndjson")):
        return response

    async def admitted_body():
        stream = OpenStream.of_request(request)
        try:
            async for chunk in iterator:
                try:
                    await _require_still(request, thread_id, stream)
                except HTTPException:
                    return
                if (cleaned := _chunk_without_context(chunk)) is not None:
                    yield cleaned
        finally:
            stream.over()
            close = getattr(iterator, "aclose", None)
            if close is not None:
                await close()

    response.body_iterator = admitted_body()
    return response


async def execution_for_run(request, thread_id, *, require_ready=False, work=None):
    """``work`` is the reserved attempt a run is started for."""
    authority = _authority(request)
    if not isinstance(authority, AgentConversations) or await authority.binding(thread_id) is None:
        return None
    actor = await _actor(request)
    try:
        return await authority.execution(actor=actor, thread_id=thread_id, require_ready=require_ready, work=work)
    except AgentDenied:
        conversation = await authority.described(thread_id)
        if conversation is not None and conversation.status == "suspended" and await authority.allowed(actor=actor, thread_id=thread_id):
            from app.gateway.conversation_people import paused

            raise await paused(conversation) from None
        raise SynthUnavailable() from None


@asynccontextmanager
async def resident_run_admission(execution, run_manager, *, idempotency_key, run_id, verify_network_reply=None, early=True):
    """Serialize one Home's check through durable admission/task attachment."""
    residents = execution.authority.instances.residents if execution is not None else None
    if residents is None:
        yield None
        return
    from deerflow.agent_instances.contract import ExecutionUnavailable, ResidentStartingElsewhere
    from deerflow.agent_instances.resident_preparation import require_free_room

    async with residents.entry(execution.instance).lock:
        record = await run_manager.find_idempotent_run(execution.thread_id, idempotency_key, user_id=execution.requester.subject_id) if idempotency_key is not None else None
        await execution.authority.admit(execution, require_ready=record is None and execution.work is None)
        if record is None and verify_network_reply is not None:
            try:
                await verify_network_reply(None)
            except Exception:
                if idempotency_key is None:
                    raise
                record = await run_manager.find_idempotent_run(execution.thread_id, idempotency_key, user_id=execution.requester.subject_id)
                if record is None:
                    raise
        if record is None:
            if execution.work is None:
                probe = execution.authority.instances.execution_probe
                state = await probe(execution.instance.id) if probe is not None else None
                if state is not None and state.execution != "ready":
                    raise ExecutionUnavailable(state.reason)
                if early:
                    await residents.admit(execution.instance, work=False)
                else:
                    residents.require_eligible(execution.instance)
                await require_free_room(execution.authority.instances.files, execution.instance, execution.requester.subject_id)
                if early:
                    residents.claim_use(execution.instance, run_id)
            elif residents.reservation_for(execution.instance, execution.work.attempt_id) is None:
                raise ResidentStartingElsewhere(execution.instance.name)
        try:
            if early and record is None and execution.work is None:
                await residents.take_slot(execution.instance, wait=True)
            yield record
        finally:
            if early and record is None and execution.work is None and run_id not in residents.in_flight(execution.instance.id):
                residents.release_use(execution.instance.home_id, run_id)


async def evidence_user_id(request, thread_id, fallback):
    # None only removes the requester attribution filter after mandatory
    # current conversation admission. It never authenticates the reader.
    return None if await require_conversation(request, thread_id) else fallback


async def inspection_for_read(request, thread_id, *, user_id=None):
    authority = _authority(request)
    if not isinstance(authority, AgentConversations) or await authority.binding(thread_id) is None:
        return None
    from deerflow.spaces.contract import PrincipalRef

    actor = PrincipalRef("human", user_id) if user_id is not None else await _actor(request)
    try:
        return await authority.inspection(actor=actor, thread_id=thread_id)
    except AgentDenied:
        raise SynthUnavailable() from None


async def reject_legacy_binding(request, thread_id, *, answers_unknown=False):
    """``answers_unknown``: the caller refuses next a thread the person may not use, as an unknown one."""
    try:
        bound = await require_conversation(request, thread_id)
    except SynthUnavailable:
        if not answers_unknown:
            raise
        return
    if bound:
        raise HTTPException(501, "This legacy feature has no instance adapter; use Home Space resources")
