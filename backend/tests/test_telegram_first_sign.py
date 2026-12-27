"""The typing sign comes before the slow part, and only for a message that the agent gets."""

import asyncio
import functools
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from _telegram_bot_test_support import make_update
from _telegram_message_path import counted, synth_path
from _telegram_repository_test_support import db as db
from sqlalchemy import update
from test_telegram_open_questions import between, chat, opened, saved
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots.strangers import StrangerLedger
from app.telegram_bots.supervisor import TelegramSupervisor
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.user.access import LOCAL_ACCOUNT_ISSUER, DisabledIdentityRow

assert synth_path and chat  # The fixture of the open questions.

pytestmark = pytest.mark.asyncio


def signs(chat):
    return [call.parameters for call in chat.request.calls if call.endpoint == "sendChatAction"]


async def suspend(chat):
    async with chat.e.db.sessions.begin() as writer:
        await writer.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == chat.e.link.agent_ref).values(status="suspended"))


async def withdraw(chat):
    async with chat.e.db.sessions.begin() as writer:
        await writer.execute(chat.e.db.access_lost())


async def turn_off(chat):
    async with chat.e.db.sessions.begin() as writer:
        writer.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=chat.e.link.owner_user_id, disabled_at=datetime.now(UTC)))


async def attempt(chat, message):
    """One update that may be refused, with everything it started."""
    chat.request.enqueue("sendChatAction", result=True)
    chat.request.enqueue("sendMessage", result={"message_id": 9000, "date": 1_893_456_000, "chat": {"id": message.effective_chat.id, "type": "private"}, "text": "Refused"})
    try:
        await chat.e.channel.handle_update(message)
    except Exception:  # The poller tries again; no refusal may show a sign first.
        pass
    await asyncio.gather(*tuple(chat.e.channel._ingress_tasks), return_exceptions=True)


async def test_the_sign_is_shown_before_the_message_is_prepared(chat, monkeypatch):
    accept, seen = chat.turns.accept, []

    async def after_the_sign(*args, **kwargs):
        async with asyncio.timeout(10):
            while not signs(chat):
                await asyncio.sleep(0.01)
        seen.append(chat.gateway.posts())
        return await accept(*args, **kwargs)

    monkeypatch.setattr(chat.turns, "accept", after_the_sign)
    await chat.say(8000, "Good morning")
    assert seen == [0] and [sign["action"] for sign in signs(chat)] == ["typing"]


async def test_nothing_is_read_between_the_look_and_the_sign(chat, monkeypatch):
    real, steps = chat.e.channel.live_request, []
    async with counted(chat.e.db.engine) as statements:

        async def looked():
            steps.append(len(statements))

        def sign(*args, **kwargs):
            steps.append(len(statements))
            return real(*args, **kwargs)

        between(monkeypatch, looked)
        monkeypatch.setattr(chat.e.channel, "live_request", sign)
        await chat.say(8000, "Good morning")
    # The first sign waits for the reads of one look, not for a handler each.
    assert len(steps) == 2 and steps[0] == steps[1]


async def test_a_reply_gets_one_sign_too(chat):
    await chat.say(8000, "And this?", reply=600)
    assert len(signs(chat)) == 1


@pytest.mark.parametrize("who", ["stranger", "paused", "access off", "account off"])
async def test_no_sign_for_a_message_that_is_refused(chat, monkeypatch, who):
    chat.host.strangers = StrangerLedger()
    monkeypatch.setattr(chat.host, "notice_instance_unavailable", AsyncMock(), raising=False)
    account = chat.e.link.chat_id
    if who == "stranger":
        account += 1
    elif who == "paused":
        await suspend(chat)
    elif who == "access off":
        await withdraw(chat)
    else:
        await turn_off(chat)
    await attempt(chat, make_update(8000, account=account, text="Good morning"))
    assert signs(chat) == [] and chat.gateway.posts() == 0 and await saved(chat, 8000) is None


@pytest.mark.parametrize("purpose", ["quiet_times", "assign_words", "answer", "clarify_other"])
async def test_no_sign_for_an_answer_to_an_open_question(chat, monkeypatch, purpose):
    from app.telegram_bots.open_questions import TAKERS

    await opened(chat, purpose)
    owner = next(getattr(chat.host, name) for name in TAKERS if purpose in getattr(chat.host, name).purposes)

    async def take(channel, message, **kwargs):
        channel._classified(message)
        return True

    monkeypatch.setattr(owner, "handle_text", take)
    await chat.say(8000, "The answer", admitted=False)
    assert signs(chat) == []


@pytest.mark.parametrize("end", [suspend, withdraw, turn_off])
async def test_no_sign_when_access_ends_between_the_look_and_the_sign(chat, monkeypatch, end):
    real = chat.e.channel.live_request

    ended = []

    async def late(*args, **kwargs):
        await end(chat)
        ended.append(True)
        return await real(*args, **kwargs)

    monkeypatch.setattr(chat.e.channel, "live_request", late)
    monkeypatch.setattr(chat.turns, "accept", AsyncMock(return_value=True))
    await attempt(chat, make_update(8000, account=chat.e.link.chat_id, text="Good morning"))
    assert ended and signs(chat) == []


async def test_a_message_refused_after_the_sign_still_gets_its_answer(chat, monkeypatch):
    refused = asyncio.Queue()

    async def notice(_channel, key, **_kwargs):
        refused.put_nowait((key, len(signs(chat))))

    chat.host._notice = notice
    chat.host.notice_instance_unavailable = functools.partial(TelegramSupervisor.notice_instance_unavailable, chat.host)
    accept = chat.turns.accept

    async def after_the_sign(*args, **kwargs):
        async with asyncio.timeout(10):
            while not signs(chat):
                await asyncio.sleep(0.01)
        await suspend(chat)
        return await accept(*args, **kwargs)

    monkeypatch.setattr(chat.turns, "accept", after_the_sign)
    await chat.say(8000, "Good morning", admitted=False)
    assert await asyncio.wait_for(refused.get(), 10) == ("agent.paused", 1)
    assert (await saved(chat, 8000)).route_complete
    # Telegram ends a sign with the next message or after five seconds. Nothing renews this one.
    assert len(signs(chat)) == 1 and chat.gateway.posts() == 0


async def test_the_look_shows_no_sign_twice(chat, monkeypatch):
    seen = []

    async def note():
        seen.append(len(signs(chat)))

    between(monkeypatch, note)
    await chat.say(8000, "Good morning")
    await chat.say(8001, "And another thing", admitted=False)
    assert seen[0] == 0 and len(signs(chat)) == 2
