"""Instance conversation authority is mandatory alongside route ceilings."""

import json
from collections.abc import Mapping
from contextlib import asynccontextmanager

from fastapi import HTTPException

from app.gateway.refusals import SynthUnavailable
from app.gateway.request_path import get_request_route_path
from deerflow.agent_instances.contract import AgentDenied, AssignmentConversation
from deerflow.agent_instances.conversations import AgentConversations
from deerflow.agent_instances.hidden_context import is_hidden_context, without_hidden_context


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


async def require_conversation(request, thread_id):
    """The read rule for a synth's thread; False for a thread no synth has."""
    authority = _authority(request)
    if not isinstance(authority, AgentConversations) or await authority.binding(thread_id) is None:
        return False
    actor = await _actor(request)
    if not await authority.allowed(actor=actor, thread_id=thread_id):
        raise SynthUnavailable()
    request.state.agent_conversation_thread_id = thread_id
    return True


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
        return
    # These legacy paths resolve requester-owned directories, browser sessions,
    # external publications or scheduler identities. They are not instance views.
    if suffix and suffix[0] in {"files", "uploads", "workspace", "browser", "share", "publish", "publications", "scheduled-tasks"}:
        raise HTTPException(501, "Use the agent's Home Space for instance resources")
    if (suffix[:1] == ["artifacts"] and request.method not in {"GET", "HEAD"}) or suffix[-2:] == ["artifacts", "archive"]:
        raise HTTPException(501, "Use the agent's Home Space for editing and downloads")
    cancels = suffix[:1] == ["runs"] and suffix[2:] in (["cancel"], ["stream"])
    if request.method not in {"GET", "HEAD", "OPTIONS"} and suffix != ["history"] and not cancels:
        await refuse_typing(request, thread_id)


async def refuse_typing(request, thread_id):
    """Nobody types into an assignment's conversation: an attempt starts through the assignment's actions."""
    authority = _authority(request)
    bound = await authority.described(thread_id) if isinstance(authority, AgentConversations) else None
    if bound is not None and bound.kind == "assignment":
        raise AssignmentConversation(bound.work_id)


async def require_run_cancellation(request, record):
    if not await require_conversation(request, record.thread_id):
        return
    actor = await _actor(request)
    authority = _authority(request)
    bound = await authority.described(record.thread_id)
    if bound.kind == "assignment" and record.user_id != actor.subject_id:
        # An attempt is stopped by the person who started it, or by the owner.
        view = await authority.instances.get(actor=actor, instance_id=bound.instance_id)
        await authority.instances.require_owner(view, view.access)
    return actor.subject_id


def _frame_without_context(frame: str) -> str | None:
    """One server-sent frame, its data without any hidden message, or None for a frame that is such a message.

    A frame that holds none is returned as it came. A message frame is a pair, the message and where it came from,
    so a hidden message takes its frame with it instead of leaving half a pair.
    """
    lines = frame.split("\n")
    for index, line in enumerate(lines):
        if not line.startswith("data:"):
            continue
        try:
            data = json.loads(line[5:])
        except ValueError:
            continue
        if isinstance(data, list) and data and is_hidden_context(data[0]):
            return None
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


def guard_response(request, response):
    thread_id = getattr(request.state, "agent_conversation_thread_id", None)
    iterator = getattr(response, "body_iterator", None)
    if thread_id is None or iterator is None or not response.headers.get("content-type", "").startswith("text/event-stream"):
        return response

    async def admitted_body():
        try:
            async for chunk in iterator:
                try:
                    await require_conversation(request, thread_id)
                except HTTPException:
                    return
                if (cleaned := _chunk_without_context(chunk)) is not None:
                    yield cleaned
        finally:
            close = getattr(iterator, "aclose", None)
            if close is not None:
                await close()

    response.body_iterator = admitted_body()
    return response


async def execution_for_run(request, thread_id, *, require_ready=False):
    authority = _authority(request)
    if not isinstance(authority, AgentConversations) or await authority.binding(thread_id) is None:
        return None
    try:
        return await authority.execution(actor=await _actor(request), thread_id=thread_id, require_ready=require_ready)
    except AgentDenied:
        raise SynthUnavailable() from None


@asynccontextmanager
async def resident_run_admission(execution, run_manager, *, idempotency_key):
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
        if record is None:
            if execution.work is None:
                probe = execution.authority.instances.execution_probe
                state = await probe(execution.instance.id) if probe is not None else None
                if state is not None and state.execution != "ready":
                    raise ExecutionUnavailable(state.reason)
                await residents.admit(execution.instance, work=False)
                await require_free_room(execution.authority.instances.files, execution.instance)
                await residents.take_slot(execution.instance, wait=True)
            elif residents.reservation_for(execution.instance, execution.work.attempt_id) is None:
                raise ResidentStartingElsewhere(execution.instance.name)
        try:
            yield record
        finally:
            residents._drop_slot(execution.instance.home_id)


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


async def reject_legacy_binding(request, thread_id):
    if await require_conversation(request, thread_id):
        raise HTTPException(501, "This legacy feature has no instance adapter; use Home Space resources")
