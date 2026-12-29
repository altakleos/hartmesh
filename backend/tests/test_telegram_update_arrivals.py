"""A message in a bot's chat counts from when it was fetched, however long it waits to be stored."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from _telegram_bot_test_support import ManualClock, update_payload
from _telegram_repository_test_support import db as db
from _telegram_turn_stack import mark, stack
from sqlalchemy.exc import OperationalError
from telegram import Update
from test_telegram_publication_authority import attempt_environment as attempt_environment
from test_telegram_publication_coordinator import coordinator_environment as coordinator_environment
from test_telegram_submission_publication import submission_environment as submission_environment
from test_telegram_supervisor import _supervisor_logging as _supervisor_logging
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots.polling import PollRecord, PollTask

pytestmark = pytest.mark.asyncio


@asynccontextmanager
async def polling(db, monkeypatch, tmp_path):
    """The real poll loop in front of the real path to a run, on a clock of its own."""
    s = await stack(db, monkeypatch, tmp_path)
    s.clock = ManualClock(datetime.now(UTC) - timedelta(hours=1))
    s.health, s.hold, s.fetched, s.said = [], False, None, {}

    def seen(request):
        if request.url.path.endswith("/runs/stream"):
            s.said[len(s.said)] = datetime.fromisoformat(request.headers["x-deerflow-accepted-at"])

    s.gateway.fault = seen

    async def on_health(cause, holds):
        s.health.append((cause, holds))

    def on_result():
        if s.fetched is not None:
            s.fetched()
        return s.hold

    s.poll = PollTask(s.e.channel, on_health=on_health, record=PollRecord(), on_result=on_result, clock=s.clock.now, sleep=s.clock.sleep)
    s.running = None
    try:
        yield s
    finally:
        if s.running is not None:
            s.running.cancel()
            await asyncio.gather(s.running, return_exceptions=True)
        await s.close()


def texts(s, *identities, text="Summarize this"):
    return [update_payload(identity, account=s.e.link.telegram_user_id, text=text) for identity in identities]


def fetch(s, *payloads):
    """One answer of Telegram, which the test lets through; afterwards there is nothing new."""
    release = asyncio.Event()
    reply = s.e.updates.enqueue("getUpdates", result=list(payloads), release=release)
    return SimpleNamespace(started=reply.started, release=release)


async def quiet(s):
    s.e.updates.enqueue("getUpdates", result=[], release=asyncio.Event())


async def run(s, *replies):
    s.running = asyncio.create_task(s.poll.run())
    await asyncio.wait_for(replies[0].started.wait(), 10)


async def pass_time(s, until, *, step=5, limit=400):
    """Move the clock on until something is so, and say how long that took."""
    began = s.clock.now()
    for _ in range(limit):
        for _ in range(20):
            if until():
                return s.clock.now() - began
            await asyncio.sleep(0.005)
        s.clock.advance(step)
        s.e.clock.advance(step)
    raise AssertionError("It never came")


@pytest.mark.parametrize("fails", ["before the batch is kept", "after it"])
async def test_a_store_that_is_down_for_ten_minutes_does_not_make_a_message_newer(db, monkeypatch, tmp_path, fails):
    async with polling(db, monkeypatch, tmp_path) as s:
        down, refresh = [], s.e.channel.refresh_link

        async def refresh_link():
            if down and s.clock.now() < down[0]:
                raise OperationalError("fixture", {}, RuntimeError("store down"))
            return await refresh()

        monkeypatch.setattr(s.e.channel, "refresh_link", refresh_link)
        reply = fetch(s, *texts(s, 1701))
        if fails == "before the batch is kept":
            fetch(s, *texts(s, 1701)).release.set()  # What was not kept is fetched again.
        await quiet(s)
        await run(s, reply)
        arrived = s.clock.now()
        if fails == "after it":
            s.fetched = lambda: down or down.append(arrived + timedelta(seconds=600))
        else:
            down.append(arrived + timedelta(seconds=600))
        reply.release.set()
        waited = await pass_time(s, lambda: s.said)
        assert waited >= timedelta(seconds=600)
        assert s.said[0] == arrived
        # What replay, order and expiry go by is still the time of storing.
        assert (await mark(s, 1701)).accepted_at.replace(tzinfo=UTC) > arrived + timedelta(minutes=30)


async def test_waiting_behind_messages_that_never_pass_does_not_make_a_message_newer(db, monkeypatch, tmp_path):
    async with polling(db, monkeypatch, tmp_path) as s:
        accept = s.turns.accept

        async def fails_for_two(channel, update, **kwargs):
            if update.update_id in (1701, 1702):
                raise RuntimeError("fixture")
            return await accept(channel, update, **kwargs)

        async def refused(*_args, **_kwargs):
            return True

        monkeypatch.setattr(s.turns, "accept", fails_for_two)
        monkeypatch.setattr(s.e.channel, "_ingress_notice", refused)
        reply = fetch(s, *texts(s, 1701, 1702, 1703))
        await quiet(s)
        await run(s, reply)
        arrived = s.clock.now()
        reply.release.set()
        waited = await pass_time(s, lambda: s.said)
        assert waited >= timedelta(seconds=120)
        assert s.said == {0: arrived}


async def test_the_hold_of_a_start_does_not_make_a_message_newer(db, monkeypatch, tmp_path):
    async with polling(db, monkeypatch, tmp_path) as s:
        s.hold = True
        reply = fetch(s, *texts(s, 1701))
        await quiet(s)
        await run(s, reply)
        arrived = s.clock.now()
        reply.release.set()
        await pass_time(s, s.poll.held_count, step=0)
        s.clock.advance(45)
        await s.poll.release_held()
        await pass_time(s, lambda: s.said)
        assert s.said[0] == arrived
        # Stored by this process, so an interrupted admission still goes on.
        row = await mark(s, 1701)
        assert row.accepted_at.replace(tzinfo=UTC) >= s.turns._started_at


async def test_messages_that_become_one_count_from_the_first_arrival(db, monkeypatch, tmp_path):
    async with polling(db, monkeypatch, tmp_path) as s:
        first, second = fetch(s, *texts(s, 1701, text="long " * 900)), fetch(s, *texts(s, 1702))
        await quiet(s)
        await run(s, first)
        arrived = s.clock.now()
        first.release.set()
        await asyncio.wait_for(second.started.wait(), 10)
        s.clock.advance(3)
        second.release.set()
        await pass_time(s, lambda: s.said, step=1)
        assert s.said == {0: arrived}
        rows = [await mark(s, identity) for identity in (1701, 1702)]
        assert rows[0].turn_id == rows[1].turn_id is not None


async def test_an_update_that_was_stored_once_keeps_its_arrival(db, monkeypatch, tmp_path):
    from app.telegram_bots.arrivals import arrived_at, handling

    async with polling(db, monkeypatch, tmp_path) as s:
        early = s.clock.now()
        for arrived in (early, early + timedelta(minutes=5)):
            with handling(s.e.link.id, 1701, arrived):
                assert await s.e.channel.handle_update(Update.de_json(texts(s, 1701)[0], s.e.channel.bot))
        assert arrived_at(await mark(s, 1701)) == early


async def test_another_update_does_not_take_the_arrival_of_the_one_being_handled(db, monkeypatch, tmp_path):
    from app.telegram_bots.arrivals import arrival_of, handling

    async with polling(db, monkeypatch, tmp_path) as s:
        with handling(s.e.link.id, 1700, s.clock.now()):
            assert arrival_of(s.e.link.id, 1700)
            assert not arrival_of("another-bot", 1700)
            assert await s.e.channel.handle_update(Update.de_json(texts(s, 1701)[0], s.e.channel.bot))
        assert not arrival_of(s.e.link.id, 1700)
        assert "arrived_at" not in (await mark(s, 1701)).route_basis


async def test_a_poller_started_again_knows_when_an_update_first_came(db, monkeypatch):
    """A poller that dies has confirmed nothing, so Telegram sends the same updates again."""
    from test_telegram_supervisor import running_one

    e, link, _held = await running_one(db, monkeypatch, connected=True)
    try:
        supervisor, channel = e.supervisor, e.supervisor.channel(link.id)
        old = supervisor.poll_task(link.id)
        old._arrivals[1701] = datetime(2026, 3, 4, tzinfo=UTC)
        assert supervisor._make_poll(channel)._arrivals == {1701: datetime(2026, 3, 4, tzinfo=UTC)}
        channel.link = SimpleNamespace(**{**{name: getattr(channel.link, name) for name in channel.link.__dataclass_fields__}, "bot_id": link.bot_id + 1})
        assert supervisor._make_poll(channel)._arrivals == {}, "Another bot counts its updates differently"
    finally:
        await e.supervisor.stop()


async def test_a_transcript_counts_from_its_recording(db, monkeypatch):
    from test_telegram_voice_notes import environment, note, script_file, settle

    from app.telegram_bots.arrivals import arrived_at, handling

    e = await environment(db, monkeypatch, agreed=True)
    arrived = datetime(2026, 3, 4, tzinfo=UTC)
    try:
        script_file(e, 901)
        with handling(e.link.id, 901, arrived):
            assert await e.channel.handle_update(note(e, 901))
        await settle(e)
        assert [arrived_at(row) for row in e.routed] == [arrived]
    finally:
        await e.channel.stop()


@pytest.mark.parametrize("submission_environment", [None, "network", "form"], indirect=True, ids=["option", "network", "form"])
async def test_a_press_that_was_held_counts_from_its_arrival(submission_environment):
    from test_telegram_press_times import pressed, send

    from app.telegram_bots.arrivals import handling

    e = submission_environment
    arrived = datetime(2026, 3, 4, tzinfo=UTC)
    with handling(e.link.id, 3901, arrived):  # The update that the fixture's press comes with.
        await e.stage()
    message, _record = await send(e, e.callback_id, e.guard)
    assert message.created_at == arrived.timestamp()
    # Whether an answer still belongs after a switch goes by the time of storing.
    assert await pressed(e, e.callback_id) > arrived.timestamp()


async def test_a_typed_answer_that_was_held_counts_from_its_arrival(submission_environment):
    from app.telegram_bots.arrivals import handling

    e = submission_environment
    arrived = datetime(2026, 3, 4, tzinfo=UTC)
    with handling(e.link.id, 1805, arrived):
        origin = await e.add_origin(message_id=805, text="My actual typed answer")
    prompt = await e.prompts.open(e.link, "clarify_other", {"thread_id": e.thread_id, "request_id": e.response["request_id"]}, chat_id=e.link.chat_id, message_thread_id=None, message_id=None)
    async with e.callbacks.writer(e.link, e.guard) as writer:
        await e.prompts.attach(e.link, prompt, outbox_id=e.card, guard=e.guard, session=writer)
    response = {**{key: value for key, value in e.response.items() if key != "option_id"}, "response_kind": "text", "value": "My actual typed answer"}
    stage = await e.inbox.stage_submission(e.link, source_outbox_id=e.card, response=response, origin=origin, prompt_id=prompt, guard=e.guard)
    record = await e.inbox.reserve_publication(e.link, await e.inbox.group_prepublication(stage.origins, guard=e.guard), thread_id=stage.thread_id, endpoint_id=e.http.endpoint_id, guard=e.guard)
    await e.coordinator.dispatch_record(record, e.link)
    message = e.bus.get_inbound_nowait()
    e.bus.inbound_task_done()
    assert message.text == "My actual typed answer" and message.created_at == arrived.timestamp()


@pytest.fixture
def all_arrivals_known(monkeypatch):
    """As in service, where every update comes from the poll loop."""
    for module in ("inbox", "assignment_answers"):
        monkeypatch.setattr(f"app.telegram_bots.{module}.arrival_of", lambda *_: {"arrived_at": "2026-03-04T00:00:00+00:00"})


async def test_hours_typed_in_the_settings_are_saved(db, monkeypatch, all_arrivals_known):
    from test_telegram_settings_prompts import test_custom_quiet_hours_apply_once_after_prompt_ack as saves_hours

    await saves_hours(db, monkeypatch)


@pytest.mark.parametrize("purpose", ["information", "decision", "review"])
async def test_a_reply_to_a_card_is_saved(work_delivery, all_arrivals_known, purpose):
    from test_telegram_work_card_inputs import test_card_reply_captures_before_admission_and_saves_one_response as saves_reply

    await saves_reply(work_delivery, purpose)


async def test_a_message_tried_again_counts_from_its_arrival():
    from app.telegram_bots.inbox import InboxRepository

    press = SimpleNamespace(id="again", kind="retry_message", payload={"publication_owner": {"source_outbox_id": "notice", "pressed_at": "2026-03-05T00:00:00+00:00"}})
    held = SimpleNamespace(accepted_at=datetime(2026, 3, 4, 1, tzinfo=UTC), route_basis={"arrived_at": "2026-03-04T00:00:00+00:00"})
    earlier_version = SimpleNamespace(accepted_at=datetime(2026, 3, 4, 2), route_basis={})  # noqa: DTZ001 - SQLite gives it back so

    async def get(*_):
        return SimpleNamespace(payload={})

    reader = SimpleNamespace(get=get)
    assert await InboxRepository._said_at(None, press, (held, earlier_version), reader) == datetime(2026, 3, 4, tzinfo=UTC)
    assert await InboxRepository._said_at(None, press, (earlier_version,), reader) == datetime(2026, 3, 4, 2, tzinfo=UTC)


@pytest.mark.parametrize("damage", [5, "2026-03-04T00:00:00"])
async def test_a_press_with_a_damaged_arrival_is_refused(submission_environment, damage):
    from copy import deepcopy

    from deerflow.persistence.telegram_bots.model import TelegramCallbackRow

    e = submission_environment
    await e.stage()
    async with e.db.sessions.begin() as writer:
        row = await writer.get(TelegramCallbackRow, e.callback_id)
        payload = deepcopy(row.payload)
        payload["publication_owner"]["arrived_at"] = damage
        row.payload = payload
    with pytest.raises(ValueError):
        await e.inbox.read_callback_input(e.link, e.callback_id, guard=e.guard)
