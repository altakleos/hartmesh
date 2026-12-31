"""Who may use a conversation, asked before every read and every write that names one.

An ordinary conversation is answered by its row alone. A conversation can also be
without an owner: its row names nobody, as before there were accounts, or it lost its
row while its contents stayed. Such a one is refused like somebody else's, except to
the person proved to have written it (``account_data.chats.whose``). That person is
entered as its owner with the first request, so the proof is needed once. Where nobody
is proved, an operator decides (``app.gateway.ownerless_chats``).

An id that names nothing at all may begin a new conversation.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

from fastapi import HTTPException

from app.gateway.account_data.chats import Proof, _folders, whose
from app.gateway.auth_disabled import is_auth_disabled
from deerflow.access import conversations as conversations_access
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.thread_meta.beginning import EARLIER
from deerflow.runtime.checkpointer.thread_spans import root_checkpoint_exists
from deerflow.utils.file_io import run_file_io

logger = logging.getLogger(__name__)


async def may_use(request: Any, store: Any, thread_id: str, persons: Iterable[str], *, require_existing: bool) -> bool:
    """Whether one of *persons*, for whom the request speaks, may use the conversation.

    ``require_existing`` also refuses an id that names nothing. Raises a 503 where it
    cannot be told whether the conversation has an owner or an author.
    """
    persons = list(dict.fromkeys(persons))
    for person in persons:
        if await store.check_access(thread_id, person, require_existing=True):
            return True
    try:
        return await _without_a_row_of_theirs(request.app, store, thread_id, persons, require_existing)
    except Exception as error:
        logger.warning("Whose a conversation is could not be found out", exc_info=True)
        raise HTTPException(503, "This conversation can't be opened right now. Please try again.") from error


async def owned_by(store: Any, thread_id: str, person: str) -> bool:
    """The same from the row alone, for what only an existing conversation can be used for."""
    if await store.check_access(thread_id, person, require_existing=True):
        return True
    if not is_auth_disabled():
        return False
    record = await store.get(thread_id, user_id=None)
    return record is not None and record.get("user_id") is None and not await _is_a_synths(store, thread_id)


async def _without_a_row_of_theirs(app, store, thread_id, persons, require_existing) -> bool:
    record = await store.get(thread_id, user_id=None)
    if (record is not None and record.get("user_id") is not None) or await _is_a_synths(store, thread_id):
        return False
    if is_auth_disabled():
        return record is not None or not require_existing
    if record is None and not await anything_saved(app, thread_id):
        return not require_existing
    for person in persons:
        if await _wrote_it(app, person, thread_id):
            return await _enter(app, store, record, person, thread_id) or (record is None and not require_existing)
    # A request beside this one may have entered them since the first look.
    for person in persons:
        if await store.check_access(thread_id, person, require_existing=True):
            return True
    return False


async def _is_a_synths(store, thread_id: str) -> bool:
    """A synth's conversation has its own rule, which was asked already; also a deleted one, whose id stays taken."""
    from deerflow.agent_instances.conversations import AgentConversations

    authority = getattr(store, "instance_authority", None)
    return isinstance(authority, AgentConversations) and await authority.binding(thread_id) is not None


async def anything_saved(app, thread_id: str) -> bool:
    """Whether a conversation without a row left a reply, a word or a file. The cheapest question first."""
    from app.gateway.routers.threads import _event_delete_owner_kwargs

    state = app.state
    if (runs := getattr(state, "run_store", None)) is not None and await runs.list_by_thread(thread_id, user_id=None, limit=1):
        return True
    if await _has_words(app, thread_id):
        return True
    if (events := getattr(state, "run_event_store", None)) is not None and await events.count_messages(thread_id, **_event_delete_owner_kwargs(events.count_messages, None)):
        return True
    return bool(await run_file_io(_folders, thread_id))


async def _has_words(app, thread_id: str) -> bool:
    if (saver := getattr(app.state, "checkpointer", None)) is None:
        return False
    there = await root_checkpoint_exists(saver, thread_id)
    if there is None:
        there = await saver.aget_tuple({"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}) is not None
    return there


async def _wrote_it(app, person: str, thread_id: str) -> bool:
    if (sf := get_session_factory()) is not None:
        return await whose(app, sf, person, thread_id) is Proof.THEIRS
    # Without a database only this process knows of replies, and nobody came past this rule into one of them.
    runs = await app.state.run_store.list_by_thread(thread_id, user_id=None, limit=1000)
    return conversations_access.wrote_all(runs, person)


async def _enter(app, store, record, person: str, thread_id: str) -> bool:
    """Make *person* the owner, unless somebody became it meanwhile. Whether they are it now.

    No row is made for a conversation without words, nor beside a run that makes its own.
    """
    if record is not None:
        await store.claim_unowned(thread_id, person)
    elif await _has_words(app, thread_id) and not await app.state.run_manager.has_inflight(thread_id):
        try:
            await store.create(thread_id, user_id=person, beginning=EARLIER)
        except Exception:
            if await store.get(thread_id, user_id=None) is None:
                raise
    return await store.check_access(thread_id, person, require_existing=True)


def persons_of(request: Any, user: Any) -> list[str]:
    """The person of a request, and for the Gateway's own callers also the one they act for."""
    from app.gateway.internal_auth import INTERNAL_OWNER_USER_ID_HEADER_NAME, INTERNAL_SYSTEM_ROLE

    persons = [str(user.id)]
    if getattr(user, "system_role", None) == INTERNAL_SYSTEM_ROLE and (named := (request.headers.get(INTERNAL_OWNER_USER_ID_HEADER_NAME) or "").strip()):
        persons.append(named)
    return persons
