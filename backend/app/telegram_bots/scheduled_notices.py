"""Stage the first unread scheduled-task failure for the owner's ordinary bot."""

import re
from datetime import datetime
from functools import partial
from hashlib import sha256

from sqlalchemy import select

from app.telegram_bots.links import _snapshot
from app.telegram_bots.pages import page_address
from app.telegram_bots.producer import Outbox
from app.telegram_bots.token_pattern import TOKEN_IN_TEXT
from deerflow.persistence.channel_connections.model import ChannelConnectionRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow, TelegramPersonSettingsRow

SCHEDULED_NOTICE_KEYS = frozenset({"scheduled.failed", "scheduled.paused"})
_TEXT_PART_FIELDS = frozenset(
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
        or set(part) - _TEXT_PART_FIELDS
        or part.get("kind") != "text"
        or part.get("callback_group_id") is not None
        or type(part.get("protect_content", False)) is not bool
        or type(source) is not dict
        or set(source) != {"key", "values"}
        or type(source["key"]) is not str
        or source["key"] not in SCHEDULED_NOTICE_KEYS
        or type(source["values"]) is not dict
        or set(source["values"]) != {"task"}
        or type(source["values"]["task"]) is not str
    ):
        return False
    button = part.get("url_button")
    if button is None:
        return True
    expected_url = page_address("web.scheduled", link, public_base_url=config.public_base_url)
    return expected_url is not None and button == {"page": "web.scheduled", "url": expected_url}


def scheduled_notice_observer(session_factory, config):
    if not config.enabled:
        return None
    return partial(_enqueue_scheduled_notice, config=config, outbox=Outbox(session_factory, config=config))


async def _enqueue_scheduled_notice(session, task, occurrence, previous, *, config, outbox):
    """Borrow the task writer so acknowledgement, outcomes and queueing serialize."""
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

    bot, settings, bound = TelegramBotLinkRow, TelegramPersonSettingsRow, ChannelConnectionRow
    row = await session.scalar(
        select(bot)
        .join(settings, settings.owner_user_id == bot.owner_user_id)
        .join(bound, bound.id == bot.connection_id)
        .where(
            bot.owner_user_id == task.user_id,
            bot.agent_kind == "lead_agent",
            bot.agent_ref == "lead_agent",
            bot.state == "connected",
            bot.chat_id.is_not(None),
            bound.owner_user_id == task.user_id,
            bound.provider == "telegram",
            bound.status == "connected",
            settings.notify == "all",
        )
        .with_for_update(of=bot)
    )
    if row is None:
        return

    link = _snapshot(row)
    key = "scheduled.paused" if is_pause else "scheduled.failed"
    identity = occurrence.id if occurrence is not None else stamp
    digest = sha256(f"{task.id}\0{identity}\0{key}\0{link.binding_generation}".encode()).hexdigest()
    title = re.sub(TOKEN_IN_TEXT, "…", task.title)
    part = {"kind": "text", "source_ref": {"key": key, "values": {"task": title}}}
    url = page_address("web.scheduled", link, public_base_url=config.public_base_url)
    if url and "\\" not in url and not re.search(TOKEN_IN_TEXT, url):
        part["url_button"] = {"page": "web.scheduled", "url": url}
    await outbox.add(
        link,
        dedupe_key=f"scheduled:{digest}",
        class_="info",
        payload={"scheduled_task": task.id, "parts": [part]},
        session=session,
    )
