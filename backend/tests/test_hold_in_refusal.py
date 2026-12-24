"""The refusal and the list of what it stopped are written together or not at all, on both databases and under contention."""

import asyncio
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from _telegram_repository_test_support import add_link, bind_link, code_of, welcome
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from support.account_installation import ISSUER, unasked
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.accounts import EXIT_UNCONFIRMED_RUNS, AccountsCommand
from app.gateway.auth.models import User
from app.telegram_bots.config import TelegramBotsConfig
from app.telegram_bots.links import BotLinkRepository
from app.telegram_bots.settings import SettingsRepository
from deerflow.persistence.channel_connections import ChannelConnectionRepository, ChannelCredentialCipher
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository

pytestmark = pytest.mark.asyncio
BACKEND = Path(__file__).parents[1]
SUBJECT = "sub-pat"


class _Refused(Exception):
    """What a bot is told about somebody whose account is off."""


@pytest_asyncio.fixture
async def pat(installation):
    """One person with schedules, chat apps and bots."""
    users, sf = installation.users, installation.sf
    account = await users.create_user(User(email="pat@example.com", oauth_provider="sso", oauth_id=SUBJECT, oauth_issuer=ISSUER))
    owner = str(account.id)
    schedules = ScheduledTaskRepository(sf)
    connections = ChannelConnectionRepository(sf, cipher=ChannelCredentialCipher.from_key("test"))
    config = TelegramBotsConfig()
    bots = SimpleNamespace(settings=SettingsRepository(sf, config), links=BotLinkRepository(sf, connections, config))

    async def schedule(*, paused=False):
        task_id = str(uuid4())
        await schedules.create(
            task_id=task_id,
            user_id=owner,
            thread_id=f"thread-{task_id}",
            context_mode="reuse_thread",
            assistant_id="lead_agent",
            title="Weekly numbers",
            prompt="Send me the weekly numbers",
            schedule_type="cron",
            schedule_spec={"cron": "0 9 * * 1"},
            timezone="UTC",
            next_run_at=datetime.now(UTC) + timedelta(days=1),
        )
        if paused:
            await schedules.update(task_id, user_id=owner, updates={"status": "paused"})
        return task_id

    async def chat(name="U-pat"):
        return (await connections.upsert_connection(owner_user_id=owner, provider="slack", external_account_id=name, workspace_id="T1"))["id"]

    async def bot(number=1, *, bound=True):
        link = await add_link(bots, owner=owner, bot=9_000_000_000 + number)
        return await bind_link(bots, link, message=100 + number, update=200 + number) if bound else link

    async def status(table, target):
        return next(row for row in await installation.rows(table) if row["id"] == target)["status"]

    async def recorded():
        return {(kind, target) for kind, target, user_id in await users.list_holds(ISSUER, SUBJECT) if user_id == owner}

    async def check_live_owner(user_id, session):
        if (await users.get_user_by_id(user_id, session=session)).disabled_at is not None:
            raise _Refused

    return SimpleNamespace(
        id=owner,
        users=users,
        schedules=schedules,
        connections=connections,
        links=bots.links,
        schedule=schedule,
        chat=chat,
        bot=bot,
        recorded=recorded,
        check_live_owner=check_live_owner,
        schedule_status=lambda target: status("scheduled_tasks", target),
        chat_status=lambda target: status("channel_connections", target),
        off=lambda: users.disable_identity(ISSUER, SUBJECT, actor=OPERATOR),
        on=lambda **options: users.enable_identity(ISSUER, SUBJECT, actor=OPERATOR, **options),
        command=AccountsCommand(users, tokens=None, schedules=schedules, channel_connections=connections, wait_seconds=0),
    )


def _supervisor_holds(pat, link):
    return pat.links.hold_if_current(link.id, token_revision=link.token_revision, binding_generation=link.binding_generation)


async def test_a_command_that_dies_right_after_the_refusal_has_held_and_recorded_everything(pat):
    weekly, own_pause, chat, bot = await pat.schedule(), await pat.schedule(paused=True), await pat.chat(), await pat.bot()
    await pat.connections.create_oauth_state(owner_user_id=pat.id, provider="slack", state="unused", expires_at=datetime.now(UTC) + timedelta(minutes=10))

    change = await pat.off()  # and nothing of the command after it

    assert await pat.recorded() == {("schedule", weekly), ("channel_binding", chat), ("channel_binding", bot.connection_id)}
    assert [await pat.schedule_status(task) for task in (weekly, own_pause)] == ["paused", "paused"]
    assert [await pat.chat_status(binding) for binding in (chat, bot.connection_id)] == ["held", "held"]
    assert (change.held.schedules, change.held.connect_codes) == (((weekly, pat.id),), 1)

    document = await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
    assert document["restored"] == {"schedules": [weekly], "channel_bindings": sorted([chat, bot.connection_id]), "telegram_bots": 1}
    assert [await pat.schedule_status(task) for task in (weekly, own_pause)] == ["enabled", "paused"]
    assert await pat.recorded() == set()


@pytest.mark.parametrize("words", [("identity_holds", "INSERT"), ("UPDATE scheduled_tasks",), ("UPDATE channel_connections",)], ids=["the record", "the schedule", "the chat app"])
async def test_a_hold_that_can_t_be_written_takes_the_whole_refusal_back(installation, pat, words):
    weekly, chat = await pat.schedule(), await pat.chat()
    with installation.failing(*words) as met, pytest.raises(OperationalError):
        await pat.off()
    assert met
    assert not await pat.users.is_identity_disabled(ISSUER, SUBJECT)
    assert await pat.recorded() == set()
    assert (await pat.schedule_status(weekly), await pat.chat_status(chat)) == ("enabled", "connected")


async def test_a_second_refusal_keeps_the_first_record_and_adds_what_is_new(pat):
    first = await pat.schedule()
    await pat.off()
    with unasked():
        second = await pat.schedule()
    change = await pat.off()
    assert change.held.schedules == ((second, pat.id),)
    assert await pat.recorded() == {("schedule", first), ("schedule", second)}


async def test_the_second_look_holds_what_a_gateway_of_a_release_before_still_made(pat, monkeypatch):
    late = []

    async def meanwhile(*_args, **_kwargs):
        with unasked():
            late.append(await pat.schedule())

    monkeypatch.setattr(pat.command, "_disable_reach", _after(pat.command._disable_reach, meanwhile))
    document = await pat.command.run("disable", issuer=ISSUER, subject=SUBJECT)
    assert document["held"]["schedules"] == late and document["returncode"] == 0
    assert await pat.schedule_status(late[0]) == "paused"


def _after(step, then):
    async def both(*args, **kwargs):
        result = await step(*args, **kwargs)
        await then()
        return result

    return both


async def test_a_late_second_look_leaves_somebody_alone_who_is_on_again(pat):
    weekly = await pat.schedule()
    await pat.off()
    await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
    assert await pat.users.hold_again(ISSUER, SUBJECT) is None
    assert await pat.schedule_status(weekly) == "enabled" and await pat.recorded() == set()


async def test_a_second_look_that_fails_is_unconfirmed_and_what_the_refusal_held_stays_held(pat, monkeypatch):
    weekly = await pat.schedule()

    async def unavailable(*_args):
        raise ConnectionError("the database went away")

    monkeypatch.setattr(pat.users, "hold_again", unavailable)
    document = await pat.command.run("disable", issuer=ISSUER, subject=SUBJECT)
    assert document["returncode"] == EXIT_UNCONFIRMED_RUNS and {"schedules", "channel_bindings"} <= set(document["surfaces_unconfirmed"])
    assert document["held"]["schedules"] == [weekly] and await pat.schedule_status(weekly) == "paused"


async def test_a_restore_that_meets_a_new_refusal_brings_nothing_back_and_loses_nothing(pat, monkeypatch):
    weekly, chat = await pat.schedule(), await pat.chat()
    await pat.off()
    monkeypatch.setattr(pat.users, "enable_identity", _after(pat.users.enable_identity, pat.off))
    document = await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
    assert {entry["reason"] for entry in document["stayed_off"]} == {"turned_off_again"}
    assert (await pat.schedule_status(weekly), await pat.chat_status(chat)) == ("paused", "held")
    assert await pat.recorded() == {("schedule", weekly), ("channel_binding", chat)}


async def test_what_came_back_is_kept_for_the_act_that_brought_it_until_the_next_refusal(installation, pat):
    schedules, chat = sorted([await pat.schedule(), await pat.schedule()]), await pat.chat()
    gone = await pat.schedule()
    await pat.off()
    await installation.write("DELETE FROM scheduled_tasks WHERE id = :id", id=gone)
    await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
    (work,) = await installation.rows("account_returned_work")
    act = next(row for row in await installation.rows("account_acts") if row["act"] == "turned_on")
    assert (work["account_id"], work["act_id"], work["told_at"]) == (pat.id, act["id"], None)
    assert work["items"] == {"schedules": schedules, "chat_apps": [chat]}

    await pat.off()
    await pat.on(discard_holds=True)
    assert await installation.rows("account_returned_work") == [], "it stopped again, and nothing came back after that"


# -- A restore that ended early, and what the person did since ----------------


async def _change(pat, task, *what):
    for one in what:
        if one == "pause":
            assert await pat.schedules.pause_with_queue_cancellation(task, user_id=pat.id, error="paused", now=datetime.now(UTC)) == "paused"
        else:
            assert await pat.schedules.update(task, user_id=pat.id, updates={"resume": {"status": "enabled"}, "off": {"status": "paused"}, "edit": {"title": "Mine"}}[one])


@pytest.mark.parametrize("did", [("resume", "pause"), ("resume", "off"), ("pause",), ("off",), ("edit", "pause")], ids="-".join)
async def test_whether_a_schedule_runs_is_the_persons_to_say_and_wins_over_a_later_restore(installation, pat, did):
    theirs, untouched = await pat.schedule(), await pat.schedule()
    await pat.off()
    await pat.on(restore_held=True)  # and the command ends before it restores anything
    await _change(pat, theirs, *did)
    assert await pat.recorded() == {("schedule", untouched)}

    document = await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
    assert document["restored"]["schedules"] == [untouched]
    assert [await pat.schedule_status(task) for task in (theirs, untouched)] == ["paused", "enabled"]


async def test_a_new_title_says_nothing_of_whether_the_schedule_comes_back(pat):
    weekly = await pat.schedule()
    await pat.off()
    await pat.on(restore_held=True)
    await _change(pat, weekly, "edit")
    assert await pat.recorded() == {("schedule", weekly)}
    document = await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
    assert document["restored"]["schedules"] == [weekly]


async def test_a_pause_between_the_list_and_the_restore_wins(pat, monkeypatch):
    weekly = await pat.schedule()
    await pat.off()
    listed = pat.users.list_holds

    async def and_then_the_person(*args):
        record = await listed(*args)
        if record and await pat.schedule_status(weekly) == "paused":
            await _change(pat, weekly, "resume", "pause")
        return record

    await pat.on(restore_held=True)
    monkeypatch.setattr(pat.users, "list_holds", and_then_the_person)
    document = await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
    assert [(entry["id"], entry["reason"]) for entry in document["stayed_off"]] == [(weekly, "changed_since")]
    assert await pat.schedule_status(weekly) == "paused"


async def test_a_schedule_the_person_resumed_is_held_and_comes_back_after_the_next_refusal(pat):
    weekly = await pat.schedule()
    await pat.off()
    await pat.on(restore_held=True)
    await _change(pat, weekly, "resume")
    await pat.off()
    assert await pat.recorded() == {("schedule", weekly)}
    document = await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
    assert document["restored"]["schedules"] == [weekly]


@pytest.mark.parametrize("again", [False, True], ids=["disconnected", "connected-and-disconnected"])
async def test_a_chat_app_and_a_bot_the_person_disconnected_since_stay_disconnected(pat, again):
    chat, bot = await pat.chat(), await pat.bot()
    await pat.off()
    await _supervisor_holds(pat, bot)
    await pat.on(restore_held=True)
    if again:
        assert await pat.chat() == chat
    assert await pat.connections.disconnect_connection(connection_id=chat, owner_user_id=pat.id)
    await pat.links.disconnect_all(pat.id, actor_id=pat.id)

    document = await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
    assert document["restored"] == {"schedules": [], "channel_bindings": [], "telegram_bots": 0}
    assert [await pat.chat_status(binding) for binding in (chat, bot.connection_id)] == ["revoked", "revoked"]


# -- The bots' supervisor, and a bot being connected ------------------------


async def _as_an_earlier_release_wrote_it(installation):
    """Its supervisor did not say what the connection had been."""
    await installation.write("UPDATE telegram_bot_link_events SET detail = '{}' WHERE action = 'hold'")


async def test_a_bot_an_earlier_release_stopped_without_a_record_is_found_while_the_account_is_off(installation, pat):
    bot = await pat.bot()
    await pat.off()
    await _supervisor_holds(pat, bot)
    await _as_an_earlier_release_wrote_it(installation)
    await installation.write("DELETE FROM identity_holds")

    await pat.users.hold_again(ISSUER, SUBJECT)
    assert await pat.recorded() == {("channel_binding", bot.connection_id)}


async def test_a_bot_an_earlier_refusal_left_off_is_not_taken_for_one_that_was_lost(installation, pat):
    bot = await pat.bot()
    await pat.off()
    await _supervisor_holds(pat, bot)
    await pat.on(discard_holds=True)
    await _as_an_earlier_release_wrote_it(installation)
    await installation.write("DELETE FROM account_acts")  # which it did not have either

    await pat.off()
    await pat.users.hold_again(ISSUER, SUBJECT)
    assert await pat.recorded() == set()


async def test_a_bot_its_supervisor_stopped_first_is_recorded_too(pat):
    bot = await pat.bot()
    assert await _supervisor_holds(pat, bot) is not None
    await pat.off()
    assert await pat.recorded() == {("channel_binding", bot.connection_id)}
    document = await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
    assert document["restored"]["telegram_bots"] == 1


async def test_a_bot_that_stayed_off_after_turning_on_does_not_come_back_with_a_later_restore(pat):
    """Turned on without what was held: the next refusal did not turn the bot off, whoever stopped it first."""
    for first in ("supervisor", "refusal"):
        bot = await pat.bot(1 if first == "supervisor" else 2)
        if first == "supervisor":
            await _supervisor_holds(pat, bot)
        await pat.off()
        await pat.on(discard_holds=True)
        # The supervisor sees the held connection only now.
        await _supervisor_holds(pat, await pat.links.get(bot.id))
        await pat.off()
        assert await pat.recorded() == set(), first
        await pat.on(discard_holds=True)


async def test_the_refusal_and_the_supervisor_at_the_same_moment(pat):
    bot = await pat.bot()
    for round_ in range(25):
        link = await pat.links.get(bot.id)
        acts = [pat.off(), _supervisor_holds(pat, link)]
        await asyncio.wait_for(asyncio.gather(*(acts if round_ % 2 else reversed(acts))), 30)
        assert await pat.recorded() == {("channel_binding", bot.connection_id)}, round_
        document = await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
        assert document["restored"]["channel_bindings"] == [bot.connection_id], round_
        link = await pat.links.get(bot.id)
        assert await pat.links.release_if_current(link.id, token_revision=link.token_revision, binding_generation=link.binding_generation) is not None


async def test_a_bot_being_connected_at_that_moment_is_held_or_refused(pat):
    ends = set()
    for number in range(1, 13):
        link = await pat.bot(number, bound=False)
        code = code_of(await pat.links.mint_code(link))
        link = await pat.links.get(link.id)

        async def bind(link=link, code=code, number=number):
            if number % 3 == 0:
                await asyncio.sleep(0.02)
            identity = {"update_id": 200 + number, "message_id": 100 + number, "chat_id": 7_000_000_001}
            return await pat.links.bind(link, telegram_user_id=7_000_000_001, chat_id=7_000_000_001, first_name="Pat", username=None, code=code, start_identity=identity, hello_parts=welcome(), check_live_owner=pat.check_live_owner)

        async def off(number=number):
            if number % 3 == 1:
                await asyncio.sleep(0.02)
            return await pat.off()

        bound, change = await asyncio.wait_for(asyncio.gather(bind(), off(), return_exceptions=True), 30)
        assert not isinstance(change, Exception), repr(change)
        assert isinstance(bound, _Refused) or not isinstance(bound, Exception), repr(bound)
        ends.add("refused" if isinstance(bound, _Refused) else "held")
        if not isinstance(bound, Exception):
            assert await pat.chat_status(bound.connection_id) == "held"
            assert ("channel_binding", bound.connection_id) in await pat.recorded()
        await pat.on(discard_holds=True)
        await pat.links.remove(link.id, actor_id=pat.id)
    assert ends == {"refused", "held"}


async def test_disconnecting_all_bots_takes_the_connections_by_their_id_first(installation, pat):
    """Bots are gone through by their own id, the refusal takes their connections by the connections' ids."""
    for number in range(1, 4):
        await pat.bot(number)
    said = []

    def listen(_connection, _cursor, statement, *_rest):
        said.append(" ".join(statement.split()))

    event.listen(installation.engine.sync_engine, "before_cursor_execute", listen)
    try:
        assert await pat.links.disconnect_all(pat.id, actor_id=pat.id) == 3
    finally:
        event.remove(installation.engine.sync_engine, "before_cursor_execute", listen)
    first = next(statement for statement in said if re.search(r"^UPDATE channel_connections|FROM channel_connections", statement))
    assert "ORDER BY channel_connections.id" in first
    assert installation.engine.dialect.name != "postgresql" or first.endswith("FOR UPDATE")


async def test_disconnecting_all_bots_and_the_refusal_at_the_same_moment(pat):
    bots = [await pat.bot(number) for number in range(1, 7)]
    for round_ in range(12):
        acts = [pat.off(), pat.links.disconnect_all(pat.id, actor_id=pat.id)]
        await asyncio.wait_for(asyncio.gather(*(acts if round_ % 2 else reversed(acts))), 30)
        assert {await pat.chat_status(bot.connection_id) for bot in bots} == {"revoked"}
        await pat.on(discard_holds=True)
        for number, bot in enumerate(bots):
            link, message = await pat.links.get(bot.id), 1000 + 10 * round_ + number
            code = code_of(await pat.links.mint_code(link))
            identity = {"update_id": message, "message_id": message, "chat_id": 7_000_000_001}
            bots[number] = await pat.links.bind(await pat.links.get(link.id), telegram_user_id=7_000_000_001, chat_id=7_000_000_001, first_name="Pat", username=None, code=code, start_identity=identity, hello_parts=welcome())


WORKER = """
import asyncio, json, sys
from app.telegram_bots.config import TelegramBotsConfig
from app.telegram_bots.links import BotLinkRepository
from deerflow.persistence.channel_connections import ChannelConnectionRepository
from deerflow.persistence.engine import close_engine, get_session_factory, init_engine

async def main():
    options = json.loads(sys.argv[1])
    await init_engine(options.pop("backend"), **options)
    sf = get_session_factory()
    links = BotLinkRepository(sf, ChannelConnectionRepository(sf), TelegramBotsConfig())
    loop = asyncio.get_running_loop()
    print("ready", flush=True)
    while line := (await loop.run_in_executor(None, sys.stdin.readline)).strip():
        link = await links.get(line)
        held = await links.hold_if_current(link.id, token_revision=link.token_revision, binding_generation=link.binding_generation)
        print("held" if held else "nothing", flush=True)
    await close_engine()

asyncio.run(main())
"""


async def test_the_supervisor_of_another_process_fifty_times(pat, database_options):
    bot = await pat.bot()
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(str(BACKEND / part) for part in (".", "packages/harness", "packages/extension-api"))}
    process = subprocess.Popen([sys.executable, "-c", WORKER, json.dumps(database_options)], cwd=BACKEND, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert await asyncio.to_thread(process.stdout.readline) == "ready\n"
        for round_ in range(50):
            process.stdin.write(bot.id + "\n")
            process.stdin.flush()
            await asyncio.sleep((round_ % 10) / 1000)
            await pat.off()
            assert (await asyncio.to_thread(process.stdout.readline)).strip() == "held"
            assert await pat.recorded() == {("channel_binding", bot.connection_id)}, round_
            await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
            link = await pat.links.get(bot.id)
            assert await pat.links.release_if_current(link.id, token_revision=link.token_revision, binding_generation=link.binding_generation) is not None
    finally:
        process.kill()
        process.communicate()
