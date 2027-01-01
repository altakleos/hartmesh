"""What a person may do in a synth's conversation, beyond reading it, and the sentences that refuse it.

The read rule comes first in every one of these: a person who does not meet it is
answered ``unavailable`` before anything here is asked.
"""

import logging
from types import SimpleNamespace

from fastapi import HTTPException, Request

from deerflow.access import conversations as conversations_access
from deerflow.agent_instances import conversation_people
from deerflow.agent_instances.contract import AgentDenied, Refusal
from deerflow.agent_instances.conversation_people import DELETED, PeopleRefusal, ReservedElsewhere
from deerflow.runtime import ThreadOperationKind
from deerflow.runtime.goal import goal_thread_lock
from deerflow.runtime.runs.manager import ConflictError
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)

WORK_IN_FLIGHT = "Thread has work in flight. Delete it after the work finishes."


async def person_name(user_id: str | None, *, fallback: str) -> str:
    """A person as the screens name them: their name, or else their e-mail address."""
    from app.gateway.auth.people import lookup_people

    if user_id is None:
        return fallback
    try:
        people = await lookup_people(query=None, ids=[user_id], limit=1)
    except Exception:
        logger.warning("The people directory cannot name a person", exc_info=True)
        people = []
    for person in people:
        if name := (person["name"] or "").strip() or person["email"]:
            return name
    return fallback


async def paused(conversation) -> Refusal:
    if conversation.owner_id is None:
        ending = "has no owner, so nobody can send messages, start work or change its files until an administrator assigns an owner who resumes it."
        return Refusal(f"{conversation.name} is paused and {ending}", reason="synth-paused")
    # Named as the synth's own file routes name the owner: by their id when the directory has nobody.
    owner = await person_name(conversation.owner_id, fallback=conversation.owner_id)
    return Refusal(f"{conversation.name} is paused, so nobody can send messages, start work or change its files until {owner} resumes it.", reason="synth-paused")


async def not_owner(conversation) -> Refusal:
    if conversation.owner_id is None:
        return Refusal(f"{conversation.name} has no owner right now, so this cannot be changed. An administrator can assign an owner.", reason="ownerless")
    owner = await person_name(conversation.owner_id, fallback=conversation.owner_id)
    return Refusal(f"Only {owner}, who owns {conversation.name}, can do this.", status=403, reason="not-owner", owner_id=conversation.owner_id)


def not_your_message() -> Refusal:
    return Refusal("Only the person who sent that message can change or repeat it.", status=403, reason="not-your-message")


def assignment_conversation(work_id: str) -> Refusal:
    return Refusal("This conversation belongs to a task. Use the task's actions on the Tasks tab instead.", reason="assignment-conversation", work_id=work_id)


_SENTENCES = {
    "synth-private": "A private synth cannot be shared or handed to another person.",
    "person-unavailable": "{person} cannot be chosen, because their account is turned off or no longer exists.",
    "already-participant": "{person} is already in this conversation.",
    "telegram-conversation": "This conversation is held through Telegram, so nobody can be added to it.",
    "not-alone": "Other people are in this conversation, so it cannot be deleted. Remove it from your list instead.",
}
_NO_ACCESS = {
    "owner": "{name} is not shared with {person}. Share {name} with {person} first.",
    "other": "{name} is not shared with {person}. Ask {owner} to share it with them first.",
    "ownerless": "{name} is not shared with {person}, and nobody can share {name} until an administrator assigns an owner.",
}


async def people_refusal(error: PeopleRefusal, conversation, reader_id: str) -> Refusal:
    """The refusal as its reader is told it."""
    if error.reason == "assignment-conversation":
        return assignment_conversation(**error.extra)
    if error.reason == "no-access":
        template = _NO_ACCESS["ownerless" if conversation.owner_id is None else "owner" if conversation.owner_id == reader_id else "other"]
    else:
        template = _SENTENCES[error.reason]
    names = {"name": conversation.name}
    if "{person}" in template:
        names["person"] = await person_name(error.extra.get("user_id"), fallback="that person")
    if "{owner}" in template:
        names["owner"] = await person_name(conversation.owner_id, fallback="its owner")
    return Refusal(template.format(**names), reason=error.reason, **error.extra)


async def admit_write(request: Request, authority, thread_id: str, suffix: list[str]) -> None:
    """Refuse what a person who reads a conversation may not do in it now.

    Nobody types into an assignment's conversation, and while the synth is
    paused its people read and nobody writes. Cancelling, renaming, removing the
    conversation and a reader's own marks need no active synth; their routes ask
    what else they need.
    """
    if request.method in {"GET", "HEAD", "OPTIONS"} or suffix in (["history"], ["read"], ["messages", "acknowledge"]) or "feedback" in suffix:
        return
    if suffix[-1:] == ["cancel"] or (len(suffix) == 3 and suffix[0] == "runs" and suffix[2] == "stream") or (request.method == "DELETE" and not suffix):
        return
    conversation = await authority.described(thread_id)
    if conversation is None:
        return
    if conversation.kind == "assignment":
        raise assignment_conversation(conversation.work_id)
    if request.method == "PATCH" and not suffix:
        return
    if conversation.status != "active":
        raise await paused(conversation)


async def admit_cancel(request: Request, authority, thread_id: str, record, actor, *, rollback: bool) -> None:
    """Anyone in a conversation stops a reply in it; an assignment's is stopped by whoever started it, or the owner.

    A rollback also takes back the message the reply answers, which only its
    sender changes.
    """
    conversation = await authority.described(thread_id)
    if conversation is None:
        return
    if not conversations_access.may_stop(conversation, record, actor.subject_id):
        raise await not_owner(conversation)
    if rollback and not conversations_access.requested_by(record, actor.subject_id):
        raise not_your_message()


async def add(request: Request, authority, *, actor, instance_id: str, thread_id: str, person_id: str):
    try:
        from deerflow.runtime.events.store.db import DbRunEventStore

        sql_history = isinstance(getattr(request.app.state, "run_event_store", None), DbRunEventStore)
        return await conversation_people.add(authority, actor=actor, instance_id=instance_id, thread_id=thread_id, person_id=person_id, sql_history=sql_history)
    except PeopleRefusal as error:
        raise await people_refusal(error, await authority.described(thread_id), actor.subject_id) from None


async def require_alone(authority, thread_id: str, user_id: str) -> None:
    """A conversation is deleted only by its one current participant. Asked again under the locks of the deletion."""
    try:
        async with authority._sf() as session:
            await conversation_people.require_alone(authority, session, thread_id, user_id)
    except PeopleRefusal as error:
        raise await people_refusal(error, await authority.described(thread_id), user_id) from None


async def leave(request: Request, authority, *, actor, instance_id: str, thread_id: str) -> None:
    """Take the conversation off the person's lists, or delete it when they are its last."""
    from app.gateway.deps import get_run_manager
    from app.gateway.routers.threads import delete_thread_remains

    conversation = await authority.described(thread_id)
    if conversation is None or conversation.instance_id != instance_id or not await authority.allowed(actor=actor, thread_id=thread_id):
        raise AgentDenied("Agent conversation is unavailable")

    async def perform(reserved):
        try:
            return await conversation_people.leave(authority, actor=actor, instance_id=instance_id, thread_id=thread_id, reserved=reserved)
        except PeopleRefusal as error:
            raise await people_refusal(error, conversation, actor.subject_id) from None
        except ReservedElsewhere:
            raise HTTPException(409, WORK_IN_FLIGHT) from None

    async def perform_reserved():
        if await perform(True) == DELETED:
            await delete_thread_remains(request, thread_id)

    async with goal_thread_lock(thread_id):
        reserved = False
        try:
            async with get_run_manager(request).reserve_thread_operation(thread_id, kind=ThreadOperationKind.delete, user_id=None):
                reserved = True
                await await_drained(perform_reserved())
        except ConflictError:
            if reserved:
                raise
            # Others remain: the person does not wait for the work that is in flight.
            await perform(False)


async def delete_abandoned_conversations(app) -> int:
    """Delete every conversation that people were in and nobody remains in."""
    from app.gateway.deps import get_run_manager
    from app.gateway.routers.threads import delete_thread_remains
    from deerflow.agent_instances.conversations import AgentConversations

    authority = getattr(app.state, "agent_conversations", None)
    if not isinstance(authority, AgentConversations) or authority.instances is None or getattr(app.state, "run_manager", None) is None:
        return 0
    scope, deleted = SimpleNamespace(app=app), 0
    for thread_id in await conversation_people.nobody_remains(authority):
        try:
            async with goal_thread_lock(thread_id), get_run_manager(scope).reserve_thread_operation(thread_id, kind=ThreadOperationKind.delete, user_id=None):
                if await conversation_people.delete_if_nobody_remains(authority, thread_id):
                    deleted += 1
                    await delete_thread_remains(scope, thread_id)
        except ConflictError:
            continue  # Its work is in flight; a later pass takes it.
        except Exception:
            logger.exception("A conversation nobody remains in could not be deleted completely")
    return deleted
