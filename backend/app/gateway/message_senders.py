"""Who sent each message of a synth's conversation, and that nobody else changes or repeats it.

The Gateway stamps a message when it admits its run, and a caller cannot set the
stamp. A message from before messages were stamped was sent by the requester of
the run that added it. A message copied from another conversation names no run
here, so its stamp alone decides, and without one nobody sent it.
"""

from typing import Any

from fastapi import HTTPException, Request
from langchain_core.messages import BaseMessage, HumanMessage, RemoveMessage

from app.gateway.conversation_people import not_your_message, person_name
from deerflow.access import conversations as conversations_access
from deerflow.runtime.events.message_identity import message_identity
from deerflow.utils.messages import SENDER_ID_KEY, SENDER_NAME_KEY

# What a run's input may write beside its messages: a replay carries the title,
# and a goal has a route of its own as well.
_INPUT_CHANNELS = frozenset({"messages", "title", "goal", "goal_outcome"})
_REPLAY_KEYS = ("regenerate_from_message_id", "regenerate_from_run_id", "edit_from_message_id", "replay_kind")


async def sender_stamp(request: Request, user_id: str) -> dict[str, str]:
    """The sender's id and the name the screens show for them now, stored with the message for good."""
    user = getattr(request.state, "user", None)
    own = getattr(user, "email", None) if conversations_access.owns(str(getattr(user, "id", "")), user_id) else None
    return {SENDER_ID_KEY: user_id, SENDER_NAME_KEY: await person_name(user_id, fallback=own or user_id)}


async def stamp_senders(request: Request, graph_input: Any, requester_id: str) -> Any:
    """Stamp every message a person sends in this run's input.

    A hidden one too: a client hides context it sends, and the people in the
    conversation can read it in the state, so it says who sent it as well.
    """
    if not isinstance(graph_input, dict) or not isinstance(graph_input.get("messages"), list):
        return graph_input
    # A queued input was stamped when it was accepted.
    stamp = getattr(request.state, "queued_sender", None)
    if not isinstance(stamp, dict) or stamp.get(SENDER_ID_KEY) != requester_id:
        stamp = None
    messages = []
    for message in graph_input["messages"]:
        if isinstance(message, BaseMessage):
            kwargs = {key: value for key, value in message.additional_kwargs.items() if key not in (SENDER_ID_KEY, SENDER_NAME_KEY)}
            if isinstance(message, HumanMessage):
                stamp = stamp or await sender_stamp(request, requester_id)
                kwargs |= stamp
            if kwargs != message.additional_kwargs:
                message = message.model_copy(update={"additional_kwargs": kwargs})
        messages.append(message)
    return {**graph_input, "messages": messages}


def _document(message: Any) -> dict:
    return message if isinstance(message, dict) else {"id": getattr(message, "id", None), "type": getattr(message, "type", None), "additional_kwargs": getattr(message, "additional_kwargs", None)}


async def message_sender(request: Request, thread_id: str, message: Any) -> str | None:
    from app.gateway.deps import get_run_event_store, get_run_store

    document = _document(message)
    stamped = (document.get("additional_kwargs") or {}).get(SENDER_ID_KEY)
    if stamped is not None:
        return stamped if isinstance(stamped, str) else None
    identity = message_identity(document)
    if identity is None:
        return None
    events = get_run_event_store(request)
    seq = (await events.get_message_seqs(thread_id, [identity], user_id=None)).get(identity)
    if seq is None:
        return None
    rows = await events.list_messages(thread_id, after_seq=seq - 1, limit=1, user_id=None)
    if not rows or rows[0].get("seq") != seq:
        return None
    run = await get_run_store(request).get(rows[0].get("run_id"), user_id=None)
    return run.get("user_id") if run is not None and run.get("thread_id") == thread_id else None


async def require_sent_by(request: Request, thread_id: str, message: Any, user_id: str) -> None:
    if not conversations_access.owns(await message_sender(request, thread_id, message), user_id):
        raise not_your_message()


async def require_own_turn(request: Request, thread_id: str, message: Any) -> None:
    """For a route that prepares a replay: on a synth's thread, only of a message the caller sent."""
    from app.gateway.agent_conversations import require_conversation
    from app.gateway.routers.spaces import _actor

    if await require_conversation(request, thread_id):
        await require_sent_by(request, thread_id, message, (await _actor(request)).subject_id)


async def require_own_changes(request: Request, thread_id: str, user_id: str, *, body: Any, config: dict, metadata: dict, graph_input: Any, given_ids: set[str]) -> bool:
    """Refuse a run that would change or repeat what another person sent; say whether its answer depends on the history.

    The routes that prepare a replay refuse it too, but a run carries its
    checkpoint and its message ids itself, so what they prepared is worked out
    again here.
    """
    from app.gateway.checkpoint_lineage import checkpoint_configurable, checkpoint_messages
    from app.gateway.routers.thread_runs import _is_regenerate_human_message, _message_id, replayed_turn
    from app.gateway.services import build_thread_checkpoint_state_accessor
    from deerflow.agent_instances.conversation_people import in_it_alone

    if isinstance(graph_input, dict) and not graph_input.keys() <= _INPUT_CHANNELS:
        raise HTTPException(501, "A run of a synth's conversation takes messages, and no other state")
    new = graph_input["messages"] if isinstance(graph_input, dict) and isinstance(graph_input.get("messages"), list) else []
    if any(isinstance(message, RemoveMessage) for message in new):
        raise not_your_message()
    if any(not isinstance(message, HumanMessage) for message in new):
        raise HTTPException(400, "A synth's conversation takes only a person's messages")
    if body.multitask_strategy == "rollback" and not await in_it_alone(request.app.state.agent_conversations, thread_id, user_id):
        raise not_your_message()

    replays = {key: metadata.get(key) for key in _REPLAY_KEYS}
    configurable = config.get("configurable") or {}
    checkpoint_id, replaying = configurable.get("checkpoint_id"), any(replays.values())
    if checkpoint_id is None and not replaying and isinstance(graph_input, dict) and not given_ids:
        return False  # It adds messages of its own and nothing else.
    accessor, latest = await build_thread_checkpoint_state_accessor(request, thread_id=thread_id)
    head = await accessor.aget(latest)
    messages = checkpoint_messages(head)
    if configurable.get("checkpoint_ns"):
        raise not_your_message()
    if replaying or (checkpoint_id is not None and checkpoint_id != checkpoint_configurable(head).get("checkpoint_id")):
        turn = await replayed_turn(thread_id, request, replays)
        if checkpoint_id != turn.checkpoint_id or replays["regenerate_from_run_id"] not in (None, turn.run_id):
            raise not_your_message()
        start = next((index for index, message in enumerate(messages) if _message_id(message) == turn.human_id), None)
        if start is None:
            raise not_your_message()
        for message in messages[start:]:
            if _is_regenerate_human_message(message):
                await require_sent_by(request, thread_id, message, user_id)
        messages = turn.before
    elif not isinstance(graph_input, dict):
        # Nothing new is said: the run goes on answering the last message.
        last = next((message for message in reversed(messages) if _is_regenerate_human_message(message)), None)
        if last is not None:
            await require_sent_by(request, thread_id, last, user_id)
    # A message with the id of one that is there would replace it.
    by_identity = {message_identity(_document(message)): message for message in messages}
    by_id = {_message_id(message): message for message in messages}
    for message in new:
        for existing in (by_identity.get(message_identity(_document(message))), by_id.get(message.id)):
            if existing is None:
                continue
            if not _is_regenerate_human_message(existing):
                raise not_your_message()
            await require_sent_by(request, thread_id, existing, user_id)
    return True
