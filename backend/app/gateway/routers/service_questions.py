"""A remote service's question in a conversation: who may read it, and who may answer it.

The question's text, choices and outcome come only from
``GET /api/threads/{thread_id}/service-questions/{request_id}``, and only to
the requester; another reader of the conversation sees only whose reply the
card waits for, and nothing after it closes. The conversation itself
carries ids only.

A reply arrives as a normal run request; its hidden message holds a
``human_input_response`` whose source is ``service_question``.
``admit_answer`` accepts it only under the requester's own cookie session,
for a row still ``open`` in the thread's current incarnation, with one of the
listed values; a lasting ("always") pick for shared company access needs the
admin role. Regenerate, edit and rollback
requests are refused. The row
moves to ``sending`` in the run insert's transaction. The hidden message's
text is replaced by a fixed sentence and its payload by the request id.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED, AUTH_SOURCE_SESSION
from app.gateway.authz import require_permission
from deerflow.agents.middlewares.service_question_middleware import ASKER_KEY, SOURCE
from deerflow.config import synth_start
from deerflow.mcp.service_catalog import GENERAL_CHOICES
from deerflow.mcp.service_connections import get_connection_store, limiting_choice
from deerflow.mcp.service_questions import ANSWER_TEXT
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentInstanceRow
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.service_questions import ServiceQuestionClaim, ServiceQuestionRepository
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.directory import shown_name
from deerflow.persistence.user.model import UserRow
from deerflow.utils.thread_id import ThreadId

router = APIRouter(prefix="/api/threads", tags=["threads"])

_ATTENDED = {AUTH_SOURCE_SESSION, AUTH_SOURCE_AUTH_DISABLED}
_GONE = "This question is no longer open."


def _repository() -> ServiceQuestionRepository | None:
    factory = get_session_factory()
    return ServiceQuestionRepository(factory) if factory is not None else None


def _user_id(request: Request) -> str | None:
    user = getattr(request.state, "user", None)
    return str(user.id) if user is not None and getattr(user, "id", None) is not None else None


def stamp_asker(request: Request, config: dict, *, user_id: str | None, publication: Any, scheduled: bool, work: bool) -> None:
    """Record in the run's context whom a service may ask: a browser-session sender, or the owner of a published Telegram turn."""
    for section in ("context", "configurable"):
        if isinstance(config.get(section), dict):
            config[section].pop(ASKER_KEY, None)
    source = getattr(request.state, "auth_source", None)
    if publication is not None and user_id:
        asker = {"user_id": user_id, "origin": "telegram"}
    elif source in _ATTENDED and user_id and not scheduled and not work:
        asker = {"user_id": user_id, "origin": "web"}
    else:
        return
    config.setdefault("context", {})[ASKER_KEY] = asker


async def _incarnation(thread_id: str) -> str | None:
    async with get_session_factory()() as session:
        return await session.scalar(select(ThreadMetaRow.incarnation).where(ThreadMetaRow.thread_id == thread_id))


async def admit_answer(request: Request, thread_id: str, message: Any, *, metadata: dict, instance_execution: Any) -> ServiceQuestionClaim:
    """Check an answer before its run is admitted; the returned claim is applied with the run."""
    from app.gateway.deps import is_admin_user
    from deerflow.agent_instances.conversations import AgentExecution

    raw = message.additional_kwargs.get("human_input_response") or {}
    request_id, value = raw.get("request_id"), raw.get("option_id")
    if not isinstance(request_id, str) or not isinstance(value, str) or raw.get("response_kind") != "option":
        raise HTTPException(422, "Choose one of the question's choices.")
    user_id = _user_id(request)
    if getattr(request.state, "auth_source", None) not in _ATTENDED:
        raise HTTPException(403, "Only the person who was asked can answer, in the app.")
    if instance_execution is not None and not (
        isinstance(instance_execution, AgentExecution)
        and instance_execution.execution_allowed
        and instance_execution.thread_id == thread_id
        and instance_execution.requester.kind == "human"
        and instance_execution.requester.subject_id == user_id
        and instance_execution.connection_origin is not None
        and instance_execution.connection_origin.kind == "message"
        and instance_execution.work is None
    ):
        raise HTTPException(403, "Only the person who was asked can answer, in the app.")
    if metadata.get("regenerate_from_message_id") or metadata.get("replay_kind"):
        raise HTTPException(409, _GONE)
    repository = _repository()
    if repository is None:
        raise HTTPException(409, _GONE)
    await repository.reopen_if_stale(request_id)
    row = await repository.get(request_id)
    if row is None or row["thread_id"] != thread_id or row["state"] != "open" or not row["form"] or row["incarnation"] != await _incarnation(thread_id):
        raise HTTPException(409, _GONE)
    if row["requester_id"] != user_id:
        raise HTTPException(403, "Only the person who was asked can answer.")
    choice = next((choice for choice in row["form"]["choices"] if choice["value"] == value), None)
    if choice is None:
        raise HTTPException(422, "Choose one of the question's choices.")
    if choice["kind"] == "always" and row["scope"] != "personal" and not await is_admin_user(request):
        raise HTTPException(403, "This choice is limited to administrators.")
    message.content = ANSWER_TEXT
    message.additional_kwargs.pop("original_user_content", None)
    message.additional_kwargs["human_input_response"] = {"version": 1, "kind": "human_input_response", "source": SOURCE, "request_id": request_id, "response_kind": "option", "option_id": "answer", "value": "answer"}
    return ServiceQuestionClaim(request_id, thread_id, user_id, value, choice["label"], choice["kind"])


async def close_when_written_past(request: Request, thread_id: str, message: Any) -> None:
    """The asker's next visible message in the app ends their open questions there; nothing is sent."""
    kwargs = getattr(message, "additional_kwargs", None) or {}
    if message is None or kwargs.get("hide_from_ui") or "human_input_response" in kwargs:
        return
    if getattr(request.state, "auth_source", None) not in _ATTENDED:
        return  # A chat app's message (an internal caller) leaves the card open.
    repository, user_id = _repository(), _user_id(request)
    if repository is not None and user_id:
        await repository.close_unanswered(thread_id, user_id)


async def _kept(row: dict) -> dict:
    """What the asker's card says of a question that a choice ended: for which synth, and what the choice is called.

    No synth where it was the company's own, which holds for everybody.
    """
    async with get_session_factory()() as session:
        named = select(AgentInstanceRow.name).join(AgentConversationRow, AgentConversationRow.instance_id == AgentInstanceRow.id).where(AgentConversationRow.thread_id == row["thread_id"])
        synth = None if row["held_by"] == "company" else await session.scalar(named)
    store = get_connection_store()
    entry = store.catalog.entry(row["service_id"], "own") if store else None
    return {"synth": synth, "choice": (limiting_choice(store, entry) if entry else GENERAL_CHOICES.without.name).model_dump()}


def _outcome(row: dict) -> dict | None:
    if row["state"] == "answered":
        return {"kind": row["choice_kind"], "label": row["choice_label"]}
    return None


@router.get("/{thread_id}/service-questions/{request_id}")
@require_permission("threads", "read", owner_check=True)
async def read_service_question(thread_id: ThreadId, request_id: str, request: Request) -> dict:
    """Full text for the requester; for other readers, only whose reply is pending."""
    from app.gateway.deps import is_admin_user

    repository = _repository()
    if repository is None:
        raise HTTPException(404, "Not found")
    await repository.reopen_if_stale(request_id)
    row = await repository.get(request_id)
    if row is None or row["thread_id"] != thread_id:
        raise HTTPException(404, "Not found")
    if row["state"] == "stopping":
        row["state"] = "sending"  # What became of the answer shows when its run says so.
    pending = row["state"] in {"open", "sending"}
    if row["requester_id"] != _user_id(request):
        if not pending:
            return {"state": "ended"}
        async with get_session_factory()() as session:
            person = await session.get(UserRow, row["requester_id"])
        name = (shown_name(person.display_name, person.email) or person.email) if person is not None else None
        return {"state": "waiting", "vendor": row["vendor"], "waiting_for": name}
    administrator = await is_admin_user(request)
    view: dict[str, Any] = {"request_id": row["id"], "state": row["state"], "vendor": row["vendor"], "service_id": row["service_id"], "scope": row["scope"], "round": row["round"], "administrator": administrator, "outcome": _outcome(row)}
    # Nobody knows of an ``unknown`` one what ended it. Its line names the synth only for the person's own account.
    if row["state"] == "held_back" or row["state"] == "unknown" and synth_start.SYNTH_START_READY and row["scope"] == "personal" and row["service_id"]:
        view["held_back"] = await _kept(row)
    if pending and row["form"]:
        form = row["form"]
        offered = [choice for choice in form["choices"] if administrator or row["scope"] == "personal" or choice["kind"] != "always"]
        view.update(title=form["title"], message=form["message"], choices=offered, withheld=len(form["choices"]) - len(offered))
    if row["state"] == "open" and row["answered_at"]:
        view["answer_lost"] = True
    return view
