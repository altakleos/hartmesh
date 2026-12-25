"""The provider's Slack app leaves a workspace: at once with "Disconnect", else beside everything.

The sign-in service takes it out, and says so with a 204 however often it is
asked. Only then is the token forgotten, so that an answer or a process that is
lost costs nothing. No transaction is open while the service is asked.

A request to leave and an exchange that adds the app never overlap: the app
could be taken out right after it was added. Each looks for the other under the
app's lock (``slack_app_changes.leaves_now``, ``under_way``) and waits outside.
"""

import asyncio
import logging
import re
import time
from contextlib import suppress
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import quote

from app.channels import slack_app_changes as changes
from app.channels.runtime_config_store import SqlChannelRuntimeConfigStore
from app.connections import chat_sign_in
from app.connections.store import ConnectionRefusal
from deerflow.agent_instances.contract import Refusal
from deerflow.mcp.service_connections import whom_to_ask
from deerflow.mcp.service_credentials import installation_refused, tell_operator
from deerflow.mcp.service_http import SIGN_IN_ANSWER_BYTES, ServiceNotReached, ServiceTransportError, delete_service_json
from deerflow.utils.file_io import await_drained

logger = logging.getLogger("app.connections")
APP = changes.PROVIDER
ASK_SECONDS = 20
LOOK_SECONDS = 15
# While nobody has added the app: for what another process added, should that process have ended since.
LOOK_UNUSED_SECONDS = 300
# How long Disconnect waits for somebody who is adding the app at this moment.
WAIT_SECONDS = 20
_CODE = re.compile(r"[a-z_]{1,40}")
# By workspace, the last answer that was not the promised one. Each new one is told once.
_answers: dict[str, str] = {}


def _can_ask(service):
    settings = service.store.sign_in_settings
    return bool(service.store.catalog.sign_in_address and settings.client_id and settings.client_secret)


async def _ask(service, leaving) -> Literal["out", "refused", "lost"]:
    """Whether the app is out of the workspace. Only a 204 says so, also where it was done before.

    ``refused``: the request is over. ``lost``: the service may still do it.
    """
    left = (leaving.until - datetime.now(UTC)).total_seconds()
    if not leaving.token or not _can_ask(service) or left <= 0:
        return "refused"
    settings, url = service.store.sign_in_settings, f"{service.store.catalog.sign_in_address}/{APP}/workspaces/{quote(leaving.team_id, safe='')}"
    came, said = "refused", "could not be reached"
    try:
        status, body = await delete_service_json(url, document={"token": leaving.token}, auth=(settings.client_id, settings.client_secret), timeout=min(ASK_SECONDS, left), limit=SIGN_IN_ANSWER_BYTES)
    except ServiceNotReached:
        pass
    except ServiceTransportError:
        came, said = "lost", "gave no answer that can be read"
    else:
        installation_refused("workspaces", status, body, accepted=status == 204)
        if status == 204:
            _answers.pop(leaving.team_id, None)
            return "out"
        code = body.get("error")
        said = f"answered {status}" + (f" {code}" if isinstance(code, str) and _CODE.fullmatch(code) else "")
    if _answers.get(leaving.team_id) != said:
        _answers[leaving.team_id] = said
        logger.warning("connections: chat app %s: the provider's app was not taken out of workspace %s: the sign-in service %s", APP, leaving.team_id, said)
    return came


async def _claim(store, leaving) -> changes.Leaving | None:
    """Claim the request once nobody is adding the app. None where that takes too long. Nothing is held meanwhile."""
    until = time.monotonic() + WAIT_SECONDS
    while (claim := await asyncio.to_thread(changes.claim_disconnect, store, leaving)) is None and time.monotonic() < until:
        await asyncio.sleep(changes.LOOK_AGAIN_SECONDS)
    return claim


async def _end(service, store, leaving, user):
    claim = None
    # Without a token Slack has removed the app already.
    if leaving.token:
        claim = await _claim(store, leaving) if _can_ask(service) else None
        came = await _ask(service, claim) if claim else "refused"
        if came != "out":
            if claim and came == "refused":
                await asyncio.to_thread(changes.has_left, store, claim.id)
            detail = f"Slack could not be disconnected right now, so nothing was changed. Try again in a few minutes. If it goes on, tell {whom_to_ask(service.store, True)}."
            raise ConnectionRefusal("sign-in-unreachable", detail, status=502)
    try:
        await asyncio.to_thread(changes.disconnect, store, leaving.id, user)
    finally:
        # Also where somebody else was first: the request is over, so whoever adds the app need not wait for it.
        if claim:
            await asyncio.to_thread(changes.has_left, store, claim.id)


async def disconnect(service, slack, *, user):
    """Take the app out of the workspace, then forget it. Whoever repeats it finds it done."""
    chat_sign_in._require_store(slack)

    async def run():
        leaving = await asyncio.to_thread(changes.to_disconnect, slack.store, slack.configured)
        if leaving is None:
            return
        try:
            await _end(service, slack.store, leaving, user)
        except Refusal as refusal:
            # Somebody else may have disconnected it meanwhile, which is what was asked for.
            if refusal.reason != "app-changed" or await asyncio.to_thread(changes.to_disconnect, slack.store, slack.configured):
                raise
        await slack.follow()

    await await_drained(run())


def _gave_up(team):
    logger.error("connections: chat app %s: the provider's app could not be taken out of workspace %s within 30 days, so it is not tried any more; ask who runs the sign-in service", APP, team)


async def leave_once(service, store):
    """Ask for each workspace that is due. A row is taken for one process at a time."""
    if not _can_ask(service):
        return  # Nothing counts as tried, so nothing is given up.
    while (leaving := await await_drained(asyncio.to_thread(changes.next_to_leave, store, gave_up=_gave_up))) is not None:
        if await _ask(service, leaving) == "out":
            await await_drained(asyncio.to_thread(changes.has_left, store, leaving.id))


async def keep_leaving(service, open_store):
    """Look every few seconds, so that an app that is not used any more leaves soon, whichever process changed it.

    Once is enough where the app is not offered and never was used. Where it is
    offered and nobody has added it, adding it here wakes the loop.
    """
    while True:
        pause = LOOK_SECONDS
        service.chat_app_added.clear()  # Before the look: what is added during it is looked at next.
        try:
            store = await open_store()
            if isinstance(store, SqlChannelRuntimeConfigStore):
                if await asyncio.to_thread(changes.untouched, store):
                    if not service.channels.shared_offered(APP):
                        return
                    pause = LOOK_UNUSED_SECONDS
                elif await asyncio.to_thread(changes.waits, store):
                    await leave_once(service, store)
        except Exception:
            failed = True
        else:
            failed = False
        tell_operator(
            "leaving",
            failed,
            f"connections: chat app {APP}: the workspaces the provider's app has to leave could not be read or kept; trying again",
            f"connections: chat app {APP}: the workspaces the provider's app has to leave are read again",
            level=logging.WARNING,
        )
        with suppress(TimeoutError):
            async with asyncio.timeout(pause):
                await service.chat_app_added.wait()


def watch_leaving(service, open_store):
    """Begin once the tables are there; the service's lifetime ends it. Without a service to ask, nothing can leave."""
    if service.store.sessions is not None and _can_ask(service):
        service.tasks.append(asyncio.create_task(keep_leaving(service, open_store), name="slack-app-leaving"))
