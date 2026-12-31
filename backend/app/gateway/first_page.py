"""What a person's new chat holds, and what counts one of its rows as used.

``FIRST_PAGE_READY`` is the gate: closed, the routes are not there,
``/api/features`` says nothing and no message is noted.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql, sqlite

from app.gateway.conversation_people import person_name
from deerflow.access import conversations as conversations_access
from deerflow.agent_instances.agent_access import shared_with
from deerflow.config.app_config import AppConfig
from deerflow.config.starter_catalog import StarterList, StarterRow, load_starters
from deerflow.config.ui_config import product_name
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentInstanceRow
from deerflow.persistence.channel_connections.model import ChannelConnectionRow
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.first_page import BEFORE, COMPANY_AWAY, FirstPageRepository, FirstPageRow, KeptRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow

FIRST_PAGE_READY = True
#: The row an administrator has for setting the company up.
COMPANY = "company"
#: The rows for the company and for shared synths expire once shown on this many days.
OWN_ROW_DAYS = 3
#: How many shared synths have a row at once.
SYNTH_ROWS = 2
#: How many are asked one by one whether they can run, at most.
SYNTHS_ASKED = 8
_TEXTS = ("title", "text", "question", "help", "message")

logger = logging.getLogger(__name__)
#: The faults of the list already written to the log, so that each shows once.
_reported: tuple[str, ...] = ()

_sessions = get_session_factory


def repository() -> FirstPageRepository:
    sessions = _sessions()
    if sessions is None:
        raise HTTPException(503, "The new chat page is unavailable")
    return FirstPageRepository(sessions)


def near_today(day: date) -> bool:
    """A browser's own date is at most one day from the server's."""
    return abs(day - datetime.now(UTC).date()) <= timedelta(days=1)


def _load(app_config: AppConfig) -> StarterList:
    global _reported
    found = load_starters(app_config.product_pack.path, app_config.tenant_bundle.path, product=product_name(app_config))
    if found.problems != _reported:
        _reported = found.problems
        for problem in found.problems:
            logger.warning("New chat rows: %s", problem)
    return found


async def catalog(app_config: AppConfig) -> StarterList:
    return await asyncio.to_thread(_load, app_config)


def key_of(row: StarterRow) -> str:
    return f"pack:{row.id}"


def _open(days: int, kept: KeptRow | None, day: date) -> bool:
    """Not used, and fewer than *days* days counted, or *day* already one of them."""
    return kept is None or kept.used_at is None and (len(kept.days) < days or day.isoformat() in kept.days)


async def _has_chat_app(user_id: str) -> bool:
    """A working account of their own in a chat app, or a bot for the main assistant."""
    account = select(ChannelConnectionRow.id).where(
        ChannelConnectionRow.owner_user_id == user_id,
        ChannelConnectionRow.status == "connected",
        # A Telegram row with a bot's id belongs to that bot, which is judged below.
        (ChannelConnectionRow.provider != "telegram") | ChannelConnectionRow.bot_user_id.is_(None),
    )
    bot = select(TelegramBotLinkRow.id).where(TelegramBotLinkRow.owner_user_id == user_id, TelegramBotLinkRow.agent_kind == "lead_agent", TelegramBotLinkRow.state == "connected")
    async with _sessions()() as session:
        return await session.scalar(account.limit(1)) is not None or await session.scalar(bot.limit(1)) is not None


def _shown(row: StarterRow) -> dict:
    values = {"key": key_of(row), "id": row.id, "does": row.does, "icon": row.icon, **{field: getattr(row, field) for field in _TEXTS}}
    return {name: value for name, value in values.items() if value is not None}


async def page(app_config: AppConfig, user_id: str, day: date) -> list[dict]:
    """Every row still open on *day*, in the list's order."""
    store = repository()
    listed = await catalog(app_config)
    kept = await store.rows(user_id)
    mark = kept.get(BEFORE)
    if mark is not None and mark.settled_at is None:
        # From before the upgrade: today's list counts as used, but not a stand-in for
        # a broken file. So do the entries left out for a fault, so that one repaired
        # later does not turn up as new, and one never repaired holds nothing back.
        if listed.unreadable:
            return []
        await store.settle(user_id, [*(key_of(row) for row in listed.rows), *(f"pack:{left}" for left in listed.left_out)])
        kept = await store.rows(user_id)
    rows = [row for row in listed.rows if _open(row.days, kept.get(key_of(row)), day)]
    connected = [key_of(row) for row in rows if row.does == "chat_app"]
    if connected and await _has_chat_app(user_id):
        await store.use(user_id, connected)
        rows = [row for row in rows if row.does != "chat_app"]
    return [_shown(row) for row in rows]


def _synth_key(instance_id: str) -> str:
    return f"synth:{instance_id}"


async def synth_rows(agents, user_id: str, day: date) -> list[dict]:
    """Rows for the shared synths this person has yet to try, the newest share first.

    Only those they could write to now. What was shared before the upgrade has
    no row for somebody who was here then.
    """
    probe = None if agents is None else agents.execution_probe
    if agents is None or probe is not None and (await probe(None)).execution == "unavailable":
        return []
    store = repository()
    kept = await store.rows(user_id)
    given = shared_with(user_id)
    shared = (
        select(AgentInstanceRow.id, AgentInstanceRow.name, AgentInstanceRow.owner_id, given.c.shared_at)
        .join(given, given.c.instance_id == AgentInstanceRow.id)
        .where(AgentInstanceRow.sharing == "shared", AgentInstanceRow.status == "active", AgentInstanceRow.owner_id.is_not(None))
        .order_by(given.c.shared_at.desc(), AgentInstanceRow.id)
    )
    mark = kept.get(BEFORE)
    if mark is not None and mark.used_at is not None:
        shared = shared.where(given.c.shared_at > mark.used_at)
    async with _sessions()() as session:
        found = [row for row in await session.execute(shared) if _open(OWN_ROW_DAYS, kept.get(_synth_key(row.id)), day)]
        if not found:
            return []
        # Admission notes this (``note_admitted``). Their messages from before the
        # page opened are read; opening a conversation is not writing to it.
        written = set(
            await session.scalars(
                select(AgentConversationRow.instance_id)
                .join(RunRow, RunRow.thread_id == AgentConversationRow.thread_id)
                .where(conversations_access.requested_by(RunRow, user_id), RunRow.operation_kind == "run", AgentConversationRow.instance_id.in_([row.id for row in found]))
                .distinct()
            )
        )
    if written:
        # Kept, so that the row stays away when the conversation is deleted.
        await store.use(user_id, [_synth_key(instance_id) for instance_id in written])
    rows = []
    for synth in [synth for synth in found if synth.id not in written][:SYNTHS_ASKED]:
        if await agents.directory.owner_gone(synth):
            continue
        if probe is not None and (await probe(synth.id)).execution == "unavailable":
            continue
        owner = await person_name(synth.owner_id, fallback=await agents.directory.person_name(synth.owner_id))
        rows.append({"key": _synth_key(synth.id), "id": synth.id, "name": synth.name, "owner": owner})
        if len(rows) == SYNTH_ROWS:
            break
    return rows


async def note_admitted(session, *, thread_id: str, user_id: str | None) -> None:
    """Mark a shared synth's row used, in the transaction that admits the message."""
    if not FIRST_PAGE_READY or user_id is None:
        return
    given = shared_with(user_id)
    instance_id = await session.scalar(select(AgentConversationRow.instance_id).join(given, given.c.instance_id == AgentConversationRow.instance_id).where(AgentConversationRow.thread_id == thread_id))
    if instance_id is None:
        return
    insert = (postgresql if session.get_bind().dialect.name == "postgresql" else sqlite).insert(FirstPageRow)
    row = insert.values(user_id=user_id, key=_synth_key(instance_id), days=[], used_at=datetime.now(UTC))
    # One statement, so that a day counted at the same moment cannot fail the message. The first time stands.
    await session.execute(row.on_conflict_do_update(index_elements=["user_id", "key"], set_={"used_at": func.coalesce(FirstPageRow.used_at, row.excluded.used_at)}))


async def seen_synths(user_id: str, keys: list[str]) -> set[str]:
    """Those of *keys* that name a synth shared with this person."""
    named = [key.removeprefix("synth:") for key in keys if key.startswith("synth:")]
    if not named:
        return set()
    given = shared_with(user_id)
    held = select(given.c.instance_id).where(given.c.instance_id.in_(named))
    async with _sessions()() as session:
        return {_synth_key(instance_id) for instance_id in await session.scalars(held)}


async def _fact(read):
    """A part of the company's row; left out where it cannot be read now."""
    try:
        return await read()
    except Exception:
        logger.warning("The company's row of the new chat is incomplete", exc_info=True)
        return None


async def company_row(user_id: str, day: date, *, connected, people, apps) -> dict | None:
    """An administrator's row for setting the company up, with what is done.

    ``connected`` names the services the company has connected, ``people``
    counts the accounts and ``apps`` names the chat apps switched on. The caller
    decides who is an administrator.
    """
    kept = await repository().rows(user_id)
    if COMPANY_AWAY in kept or not _open(OWN_ROW_DAYS, kept.get(COMPANY), day):
        return None
    # None where unknown, so that the row does not say that nothing is done.
    return {"key": COMPANY, "services": await _fact(connected), "people": await _fact(people), "apps": await _fact(apps)}


async def company_page(user_id: str, people) -> dict:
    """Whether this administrator has put the page away, and how many people have an account."""
    return {"away": COMPANY_AWAY in await repository().rows(user_id), "people": await _fact(people)}


async def seen(app_config: AppConfig, user_id: str, day: date, keys: list[str]) -> bool:
    """Count *day* for the reported rows; keys that are not this person's are dropped."""
    known = {key_of(row) for row in (await catalog(app_config)).rows} | {COMPANY} | await seen_synths(user_id, keys)
    return await repository().seen(user_id, day, known.intersection(keys))


def _used_by(listed: StarterList, sent: Mapping) -> list[str]:
    starter, files, dictated = sent.get("starter"), sent.get("files"), sent.get("dictated")
    return [key_of(row) for row in listed.rows if (row.does in ("ask", "write") and row.id == starter) or (row.does == "attach" and isinstance(files, list) and files) or (row.does == "speak" and dictated is True)]


async def note_sent(app_config: AppConfig, user_id: str, sent: Mapping) -> None:
    """A person's message to the main assistant was admitted. Never fails it."""
    if not FIRST_PAGE_READY or not any(sent.get(field) for field in ("starter", "files", "dictated")):
        return
    try:
        if keys := _used_by(await catalog(app_config), sent):
            await repository().use(user_id, keys)
    except Exception:
        logger.warning("A used row of the new chat could not be noted", exc_info=True)
