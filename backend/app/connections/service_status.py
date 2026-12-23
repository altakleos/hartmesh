"""The sign-in service's word on each of the provider's apps: open, stopped or ended.

It is asked for at the start, every five minutes and before somebody is sent
away to sign in. The last word is kept in the database, so that it holds over a
restart, for the operator's command and while the service is silent.
"""

import asyncio
import logging
from datetime import UTC, datetime

from deerflow.mcp.service_credentials import installation_refused, tell_operator
from deerflow.mcp.service_http import SIGN_IN_ANSWER_BYTES, ServiceTransportError, get_service_json
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.utils.file_io import await_drained

logger = logging.getLogger("app.connections")
POLL_SECONDS = 300
ASK_SECONDS = 5
WORDS = ("open", "stopped", "ended")


def _word(app, answer):
    """The word for one app. One the service does not have is ended; None leaves the last word."""
    missing, word = app not in answer, answer.get(app)
    tell_operator(
        f"missing {app}",
        missing,
        f"connections: {app}: the sign-in service does not have this app, so nobody can use it; ask who runs the service",
        f"connections: {app}: the sign-in service has this app again",
    )
    if missing:
        return "ended"
    known = word in WORDS
    tell_operator(f"unknown {app}", not known, f"connections: {app}: the sign-in service said something this release does not know; its last word holds", f"connections: {app}: the sign-in service says something this release knows again")
    return word if known else None


def _keep(store, app, word, asked_at):
    with store.transaction(write=True) as session:
        repo = ServiceConnectionRepository(session)
        row = repo.provider_app(app)
        before = row.state if row else "open"
        kept = repo.record_app_state(app, word, asked_at)
    if kept and word != before:
        logger.info("connections: %s: the provider's app is now %s at the sign-in service (was %s)", app, word, before)


def _overtaken(store, asked_at):
    with store.transaction() as session:
        return ServiceConnectionRepository(session).asked_since(asked_at)


async def ask(service) -> bool:
    """Ask once and keep the words. False where there is no answer, or nothing to ask about.

    Nothing in the database is held while the service is asked. The question's
    moment goes with the answer, so that a late one never replaces a newer.
    """
    store = service.store
    apps = service.provider_apps()
    if not apps:
        return False
    settings, asked_at = store.sign_in_settings, datetime.now(UTC)
    try:
        status, answer = await get_service_json(f"{store.catalog.sign_in_address}/status", auth=(settings.client_id, settings.client_secret), timeout=ASK_SECONDS, limit=SIGN_IN_ANSWER_BYTES)
    except ServiceTransportError:
        status, answer = None, None
    # An answer without a single word is some other page and says nothing about any app.
    answered = status == 200 and answer is not None and any(word in WORDS for word in answer.values())
    if await await_drained(asyncio.to_thread(_overtaken, store, asked_at)):
        return answered  # Nothing to keep, and no news for the operator.
    if not installation_refused("status", status, answer or {}, accepted=status == 200):
        tell_operator(
            "silent",
            not answered,
            "connections: the sign-in service does not say whether its apps can be used; its last word holds",
            "connections: the sign-in service says again whether its apps can be used",
            level=logging.WARNING,
        )
    if not answered:
        return False
    for app in apps:
        if (word := _word(app, answer)) is not None:
            await await_drained(asyncio.to_thread(_keep, store, app, word, asked_at))
    return True


async def poll(service):
    from app.connections import chat_sign_in  # It asks for the word too.

    while True:
        try:
            await ask(service)
            await chat_sign_in.watch(service)
        except Exception:
            failed = True
        else:
            failed = False
        tell_operator("not kept", failed, "connections: the word of the sign-in service could not be kept; trying again in five minutes", "connections: the word of the sign-in service is kept again", level=logging.WARNING)
        await asyncio.sleep(POLL_SECONDS)
