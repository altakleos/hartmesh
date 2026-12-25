"""Stage the first unread scheduled-task failure for the owner's ordinary bot."""

import re
from datetime import datetime
from functools import partial
from hashlib import sha256

from sqlalchemy import select

from app.telegram_bots.links import _snapshot
from app.telegram_bots.pages import page_address
from app.telegram_bots.producer import Outbox
from app.telegram_bots.settings import format_time
from app.telegram_bots.token_pattern import TOKEN_IN_TEXT
from deerflow.persistence.channel_connections.model import ChannelConnectionRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow, TelegramPersonSettingsRow
from deerflow.utils.time import coerce_iso

SCHEDULED_NOTICE_KEYS = frozenset({"scheduled.failed", "scheduled.paused"})
TEXT_PART_FIELDS = frozenset(
    {
        "kind",
        "source_ref",
        "part_id",
        "presentation_version",
        "ordinal",
        "state",
        "message_ids",
        "callback_group_id",
        "url_button",
        "url_button_fallback",
        "plain_fallback",
        "dispatched_at",
        "protect_content",
    }
)


def _due_time(value):
    if type(value) is not str or len(value) > 40:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def scheduled_notice_values(values, settings, *, now):
    """Format a captured due time with the recipient's current preferences."""
    due = _due_time(values.get("due_at"))
    return {**values, "time": format_time(due, settings, now=now)} if due is not None else values


def _valid_values(key, values):
    if type(values) is not dict or type(values.get("task")) is not str:
        return False
    return set(values) == {"task"} or (key == "scheduled.failed" and set(values) == {"task", "due_at"} and _due_time(values["due_at"]) is not None)


def valid_scheduled_notice(item, part, link, *, config):
    task_id = item.payload.get("scheduled_task")
    source = part.get("source_ref")
    if (
        type(task_id) is not str
        or not 1 <= len(task_id) <= 64
        or link.agent_kind != "lead_agent"
        or link.agent_ref != "lead_agent"
        or item.class_ != "info"
        or len(item.parts) != 1
        or item.message_thread_id is not None
        or set(item.payload) - {"scheduled_task", "presentation_version", "notification_reserved_at"}
        or set(part) - TEXT_PART_FIELDS
        or part.get("kind") != "text"
        or part.get("callback_group_id") is not None
        or type(part.get("protect_content", False)) is not bool
        or type(source) is not dict
        or set(source) != {"key", "values"}
        or type(source["key"]) is not str
        or source["key"] not in SCHEDULED_NOTICE_KEYS
        or not _valid_values(source["key"], source["values"])
    ):
        return False
    button = part.get("url_button")
    if button is None:
        return True
    # Messages already queued may link to the list without a task selection.
    for selection in (task_id, None):
        expected = page_address("web.scheduled", link, task_id=selection, public_base_url=config.public_base_url)
        if expected is not None and button == {"page": "web.scheduled", "url": expected}:
            return True
    return False


def task_title(title):
    """A task's name for a message: on one line, and without anything that looks like a bot's token."""
    return re.sub(TOKEN_IN_TEXT, "…", " ".join(title.split()))


def scheduled_notice_observer(session_factory, config):
    if not config.enabled:
        return None
    return partial(_enqueue_scheduled_notice, config=config, outbox=Outbox(session_factory, config=config))


async def connected_link(session, owner, agent_kind, agent_ref):
    """The person's connected bot for this agent, locked, when they want to hear more than questions."""
    bot, settings, bound = TelegramBotLinkRow, TelegramPersonSettingsRow, ChannelConnectionRow
    row = await session.scalar(
        select(bot)
        .join(settings, settings.owner_user_id == bot.owner_user_id)
        .join(bound, bound.id == bot.connection_id)
        .where(
            bot.owner_user_id == owner,
            bot.agent_kind == agent_kind,
            bot.agent_ref == agent_ref,
            bot.state == "connected",
            bot.chat_id.is_not(None),
            bound.owner_user_id == owner,
            bound.provider == "telegram",
            bound.status == "connected",
            settings.notify == "all",
        )
        .with_for_update(of=bot)
    )
    return _snapshot(row) if row is not None else None


async def _enqueue_scheduled_notice(session, task, occurrence, previous, *, config, outbox):
    """Borrow the task writer so acknowledgement, outcomes and queueing serialize."""
    from app.telegram_bots.links import TelegramPaused, require_telegram

    try:
        await require_telegram(session)
    except TelegramPaused:
        return
    previous = previous or {}
    notice = task.web_notice
    pause = notice.get("pause")
    is_pause = pause is not None and pause != previous.get("pause")
    stamp = pause["at"] if is_pause else notice["last_failure_at"]
    when = datetime.fromisoformat(stamp)
    last_event = max(filter(None, (previous.get("last_failure_at"), (previous.get("pause") or {}).get("at"))), default=None)
    if last_event is not None:
        run = ScheduledTaskRunRow
        recovered = await session.scalar(
            select(run.id)
            .where(
                run.task_id == task.id,
                run.trigger == "scheduled",
                run.status == "success",
                run.finished_at > datetime.fromisoformat(last_event),
                run.finished_at <= when,
            )
            .limit(1)
        )
        if recovered is None:
            return

    link = await connected_link(session, task.user_id, "lead_agent", "lead_agent")
    if link is None:
        return

    key = "scheduled.paused" if is_pause else "scheduled.failed"
    identity = occurrence.id if occurrence is not None else stamp
    digest = sha256(f"{task.id}\0{identity}\0{key}\0{link.binding_generation}".encode()).hexdigest()
    values = {"task": task_title(task.title)}
    if not is_pause:
        values["due_at"] = coerce_iso(occurrence.scheduled_for) if occurrence is not None else (task.unrecorded_scheduled_failure or {}).get("scheduled_for", coerce_iso(when))
    part = {"kind": "text", "source_ref": {"key": key, "values": values}}
    url = page_address("web.scheduled", link, task_id=task.id, public_base_url=config.public_base_url)
    if url and "\\" not in url and not re.search(TOKEN_IN_TEXT, url):
        part["url_button"] = {"page": "web.scheduled", "url": url}
    await outbox.add(
        link,
        dedupe_key=f"scheduled:{digest}",
        class_="info",
        payload={"scheduled_task": task.id, "parts": [part]},
        session=session,
    )
