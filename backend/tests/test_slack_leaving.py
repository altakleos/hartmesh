"""The provider's Slack app leaves the workspaces it is not used in any more, whatever happens on the way."""

import asyncio
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from support.provider_app import SETTINGS
from support.sign_in_service_stub import refusal
from support.slack_adding import adding as adding
from support.slack_adding import until
from support.slack_app_company import OWN, bot
from support.slack_app_company import company as company
from test_channel_runtime_config_db_store import _cipher, _store

from app.channels import slack_app_changes as changes
from app.channels.runtime_config_store import ChannelRuntimeConfigStore
from app.connections import chat_leaving, chat_sign_in
from deerflow.persistence.channel_app_tokens import ChannelAppTokenRow
from deerflow.persistence.service_connections.model import ServiceSignInRow
from deerflow.persistence.service_connections.sql import EXCHANGE_OVER

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def nothing_told(monkeypatch):
    monkeypatch.setattr(chat_leaving, "_answers", {}, raising=False)


def _asked(here):
    return [path.removeprefix("/slack/workspaces/") for method, path in here.signer.calls() if method == "DELETE"]


async def _leave(here, store=None):
    await chat_leaving.leave_once(here.service, store or here.company.store)


async def _left_t1(here):
    """The app was in T1 and is in T2 now."""
    await here.add()
    await here.add("T2")
    assert here.company.tokens == [("leaving", "T1", here.bots[0])]


def _later(here, **values):
    """Time goes by for every token that waits."""
    here.company.change(ChannelAppTokenRow, **values)


def _claimed(here):
    with here.company.sessions() as session:
        return session.scalar(sa.select(ChannelAppTokenRow.id).where(ChannelAppTokenRow.tried_at.is_not(None)))


def _tried_long_ago(here):
    _later(here, tried_at=datetime.now(UTC) - changes.LEAVING_AGAIN)


async def test_the_app_leaves_with_its_own_token_and_the_token_goes(adding):
    await _left_t1(adding)
    assert changes.waits(adding.company.store)
    await _leave(adding)
    assert _asked(adding) == ["T1"] and adding.signer.left == ["T1"] and set(adding.signer.workspaces) == {"T2"}
    assert adding.signer.saw(adding.bots[0]) == {"/slack/workspaces/T1"} and adding.signer.saw(adding.bots[1]) == set()
    assert adding.company.tokens == [] and adding.company.block["team_id"] == "T2"
    assert not changes.waits(adding.company.store)


@pytest.mark.parametrize("fault", ["lost", "unavailable", "elsewhere"])
async def test_without_the_services_word_it_is_tried_again_but_not_at_once(adding, fault):
    await _left_t1(adding)
    if fault == "lost":
        adding.signer.lost.add("leave")
    else:
        adding.signer.answer["leave"] = refusal(503 if fault == "unavailable" else 404, "temporarily_unavailable")
    await _leave(adding)
    assert not changes.waits(adding.company.store)
    await _leave(adding)
    assert _asked(adding) == ["T1"] and adding.company.tokens == [("leaving", "T1", adding.bots[0])]
    adding.signer.lost.clear()
    adding.signer.answer.clear()
    _tried_long_ago(adding)
    assert changes.waits(adding.company.store)
    await _leave(adding)
    assert _asked(adding) == ["T1", "T1"] and adding.company.tokens == [] and set(adding.signer.workspaces) == {"T2"}


async def test_an_answer_the_service_did_not_promise_keeps_the_token_and_is_told(adding, caplog):
    """Each new answer is told once. After its word, a fault is news again."""
    await _left_t1(adding)

    def told(answer):
        return [times for line, times in adding.lines(caplog).items() if "T1" in line and answer in line]

    for status, error in ((409, "no_workspace"), (409, "no_workspace"), (409, "workspace_taken"), (418, "xoxb-made-up")):
        adding.signer.answer["leave"] = refusal(status, error)
        await _leave(adding)
        assert adding.company.tokens == [("leaving", "T1", adding.bots[0])]
        _tried_long_ago(adding)
    assert (told("409 no_workspace"), told("409 workspace_taken"), told("418"), told("xoxb-made-up")) == ([1], [1], [1], [])
    adding.signer.answer.clear()
    await _leave(adding)
    assert adding.company.tokens == [] and chat_leaving._answers == {}


async def _add_during_a_request(here):
    """Add the app to the workspace that it is asked to leave. The look that asked is over before the app is added."""
    with here.signer.holding("authorization_code"):
        with here.signer.holding("before leaving") as request:
            leaving = asyncio.create_task(_leave(here))
            await until(request.reached.is_set)
            [team] = _asked(here)
            coming = asyncio.create_task(here.add(team))
            await until(here.adding_waits.is_set)
        await leaving
    assert await coming == ("added", None)
    return team


async def test_adding_again_waits_until_a_request_under_way_is_over(adding):
    await _left_t1(adding)
    await _add_during_a_request(adding)
    assert set(adding.signer.workspaces) == {"T1", "T2"} and adding.company.block["bot_token"] == adding.bots[2]
    assert [(purpose, team) for purpose, team, _ in adding.company.tokens] == [("leaving", "T2")]


async def test_who_waits_to_add_is_not_overtaken_by_the_next_workspace(adding):
    await _left_t1(adding)
    await adding.add("T3")
    first = await _add_during_a_request(adding)
    assert _asked(adding) == [first] and first in adding.signer.workspaces


async def test_no_transaction_is_open_while_adding_waits(adding):
    await _left_t1(adding)
    await asyncio.to_thread(changes.next_to_leave, adding.company.store, gave_up=print)
    back = await adding.allow(await adding.start())
    coming = asyncio.create_task(adding.come_back(back))
    await until(adding.adding_waits.is_set)
    async with asyncio.timeout(10):
        await asyncio.to_thread(changes.add, adding.company.store, bot("T2", 9), "dan")
    assert not coming.done() and len(adding.exchanges) == 2
    _tried_long_ago(adding)
    await coming
    assert len(adding.exchanges) == 3


async def test_a_process_that_dies_while_adding_waits_has_lost_nothing(adding, monkeypatch, caplog):
    """The code was not sent, so the app is nowhere."""
    await _left_t1(adding)
    await asyncio.to_thread(changes.next_to_leave, adding.company.store, gave_up=print)
    back = await adding.allow(await adding.start())

    async def dies(_seconds):
        raise SystemError

    with monkeypatch.context() as patch:
        patch.setattr(chat_sign_in.asyncio, "sleep", dies)
        assert (await adding.ask("GET", "/api/connections/callback", params=back)).status_code == 500
    assert len(adding.exchanges) == 2
    adding.company.change(ServiceSignInRow, consumed_at=datetime.now(UTC) - timedelta(minutes=2))
    assert (await adding.returned())["returned"] == {"outcome": "sign-in-unreachable"}
    assert adding.lines(caplog) == {}


async def test_once_the_wait_is_over_a_death_is_a_possible_loss(adding, monkeypatch, caplog):
    monkeypatch.setattr(changes, "LEAVING_ASKED", timedelta(seconds=1))
    await _left_t1(adding)
    await asyncio.to_thread(changes.next_to_leave, adding.company.store, gave_up=print)
    back = await adding.allow(await adding.start())

    async def dies(_exchange):
        raise SystemError

    with monkeypatch.context() as patch:
        patch.setattr(chat_sign_in, "_ask_for_token", dies)
        assert (await adding.ask("GET", "/api/connections/callback", params=back)).status_code == 500
    adding.company.change(ServiceSignInRow, consumed_at=datetime.now(UTC) - timedelta(minutes=2))
    await adding.returned()
    assert len([line for line in adding.lines(caplog) if "without this installation having its token" in line]) == 1


async def test_a_process_that_was_stopped_after_its_claim_asks_for_nothing_any_more(adding, monkeypatch):
    """Whoever adds the app has not waited for it."""
    monkeypatch.setattr(changes, "LEAVING_ASKED", timedelta(seconds=1))
    await _left_t1(adding)
    claimed = changes.next_to_leave

    def stopped(*args, **options):
        leaving = claimed(*args, **options)
        time.sleep(1.1 if leaving else 0)
        return leaving

    monkeypatch.setattr(changes, "next_to_leave", stopped)
    leaving = asyncio.create_task(_leave(adding))
    while adding.company.tokens and not _claimed(adding):
        await asyncio.sleep(0.01)
    assert await adding.add("T1") == ("added", None)
    await leaving
    assert "T1" not in _asked(adding) and "T1" in adding.signer.workspaces


async def test_the_times_fit_into_the_minute_of_a_code():
    asked = changes.LEAVING_ASKED.total_seconds()
    assert chat_leaving.ASK_SECONDS < asked and asked + 15 < EXCHANGE_OVER.total_seconds()


async def test_a_wrong_secret_is_told_once_and_keeps_the_token(adding, caplog):
    await _left_t1(adding)
    adding.signer.answer["leave"] = refusal(401, "invalid_client")
    for _ in range(2):
        await _leave(adding)
        _tried_long_ago(adding)
    assert len(_asked(adding)) == 2 and len(adding.company.tokens) == 1
    assert sum(count for line, count in adding.lines(caplog).items() if "does not accept this installation's ID and secret" in line) == 1


async def test_a_workspace_that_is_used_again_is_never_left(adding):
    await _left_t1(adding)
    await adding.add("T1")
    assert [(purpose, team) for purpose, team, _ in adding.company.tokens] == [("leaving", "T2")]
    await _leave(adding)
    assert _asked(adding) == ["T2"] and adding.company.block["bot_token"] == adding.bots[2]


async def test_what_waits_for_the_workspace_in_use_is_dropped_and_not_sent(adding):
    """However it came to be there: looked up right before anything is sent."""
    await adding.add()
    now = datetime.now(UTC)
    adding.company.put(ChannelAppTokenRow(id="old", provider="slack", purpose="leaving", team_id="T1", token_enc=adding.company.store.seal(bot().token), created_at=now, expires_at=now + timedelta(days=1)))
    await _leave(adding)
    assert _asked(adding) == [] and adding.company.tokens == []


async def test_nothing_leaves_while_somebody_comes_back_with_a_code(adding):
    """It may be for this very workspace, and the app would be taken out again right after."""
    await _left_t1(adding)
    adding.signer.workspace = {"id": "T1", "name": "Workspace T1"}
    back = await adding.allow(await adding.start())
    with adding.signer.holding("authorization_code") as exchange:
        coming = asyncio.create_task(adding.come_back(back))
        await until(exchange.reached.is_set)
        await _leave(adding)
        during = _asked(adding)
    await coming
    assert during == [] and adding.company.block["team_id"] == "T1"
    await _leave(adding)
    assert _asked(adding) == ["T2"]


async def test_an_exchange_that_was_lost_holds_nothing_up_for_long(adding):
    await _left_t1(adding)
    adding.company.change(ServiceSignInRow, outcome=None)
    await _leave(adding)
    assert _asked(adding) == []
    adding.company.change(ServiceSignInRow, consumed_at=datetime.now(UTC) - timedelta(minutes=2))
    await _leave(adding)
    assert _asked(adding) == ["T1"]


async def test_after_a_month_a_last_try_may_still_do_it(adding):
    await _left_t1(adding)
    _later(adding, expires_at=datetime.now(UTC) - timedelta(seconds=1))
    await _leave(adding)
    assert adding.signer.left == ["T1"] and adding.company.tokens == []


async def test_without_the_settings_nothing_is_given_up_untried(adding):
    await _left_t1(adding)
    adding.install(settings={})
    _later(adding, expires_at=datetime.now(UTC) - timedelta(minutes=10))
    for _ in range(2):
        await _leave(adding)
    assert len(adding.company.tokens) == 1
    adding.install()
    await _leave(adding)
    assert adding.signer.left == ["T1"] and adding.company.tokens == []


@pytest.mark.parametrize("tried", [False, True])
async def test_after_a_month_it_is_given_up_and_the_operator_is_told(adding, caplog, tried):
    await _left_t1(adding)
    adding.signer.answer["leave"] = refusal(503, "temporarily_unavailable")
    row = sa.select(ChannelAppTokenRow.expires_at - ChannelAppTokenRow.created_at) if adding.company.postgres else None
    if row is not None:
        with adding.company.sessions() as session:
            assert session.scalar(row) == timedelta(days=30)
    # The Gateway may have been off all the while, so it is asked once more before that.
    _later(adding, expires_at=datetime.now(UTC) - timedelta(minutes=10), tried_at=datetime.now(UTC) - timedelta(days=20) if tried else None)
    assert changes.waits(adding.company.store)
    await _leave(adding)
    await _leave(adding)
    assert _asked(adding) == ["T1"] and len(adding.company.tokens) == 1
    assert not [line for line in adding.lines(caplog) if "30 days" in line]
    _tried_long_ago(adding)
    assert changes.waits(adding.company.store)
    await _leave(adding)
    assert _asked(adding) == ["T1"] and adding.company.tokens == []
    [(line, times)] = [(line, times) for line, times in adding.lines(caplog).items() if "30 days" in line]
    assert times == 1 and "T1" in line


async def test_a_token_that_cannot_be_opened_is_kept_and_not_sent(adding):
    """The key may come back; nothing here can be done without it."""
    await _left_t1(adding)
    other = _store(adding.company.sessions, cipher=_cipher())
    other.unseal = lambda sealed: None
    await _leave(adding, other)
    assert _asked(adding) == [] and len(adding.company.tokens) == 1


async def test_a_question_nobody_came_back_to_ends_after_its_hour(adding):
    await adding.add()
    adding.company.account("ana", "T1")
    outcome, _ = await adding.add("T2")
    assert outcome == "other-workspace"
    assert not changes.waits(adding.company.store)
    await _leave(adding)
    assert _asked(adding) == [] and [purpose for purpose, *_ in adding.company.tokens] == ["asked"], "It is still open."
    _later(adding, expires_at=datetime.now(UTC) - timedelta(seconds=1))
    assert changes.waits(adding.company.store)
    await _leave(adding)
    assert _asked(adding) == ["T2"] and adding.company.tokens == []
    assert adding.company.block["team_id"] == "T1" and adding.company.accounts == {"ana"}


async def test_the_company_goes_back_to_its_own_app(adding):
    adding.company.store.set_provider_config("slack", dict(OWN))
    await adding.add()
    changes.use_own(adding.company.store, "dora")
    await _leave(adding)
    assert _asked(adding) == ["T1"] and adding.company.tokens == [] and adding.company.block == OWN


async def test_two_processes_ask_once(adding):
    await _left_t1(adding)
    await adding.add("T3")
    adding.signer.slow["leave"] = 0.3
    await asyncio.gather(*(_leave(adding, _store(adding.company.sessions, cipher=adding.company.store._cipher)) for _ in range(3)))
    assert sorted(_asked(adding)) == ["T1", "T2"] and adding.company.tokens == []


async def test_a_process_that_is_killed_after_the_answer_does_no_harm(adding, monkeypatch):
    """The service has taken the app out and nobody noted it. The next one asks again and hears the same."""
    await _left_t1(adding)

    class Killed(Exception):
        pass

    with monkeypatch.context() as killed:
        killed.setattr(changes, "has_left", lambda *args: (_ for _ in ()).throw(Killed))
        with pytest.raises(Killed):
            await _leave(adding)
    assert adding.signer.left == ["T1"] and len(adding.company.tokens) == 1
    _tried_long_ago(adding)
    await _leave(adding)
    assert _asked(adding) == ["T1", "T1"] and adding.company.tokens == []


async def test_killed_after_the_answer_and_added_again_before_the_next_look(adding, monkeypatch):
    monkeypatch.setattr(changes, "LEAVING_ASKED", timedelta(seconds=1))
    await _left_t1(adding)
    await asyncio.to_thread(changes.next_to_leave, adding.company.store, gave_up=print)
    assert await adding.add("T1") == ("added", None)
    _tried_long_ago(adding)
    await _leave(adding)
    assert _asked(adding) == ["T2"], "The app that was added again stays."


async def test_nothing_is_open_in_the_database_while_the_service_is_asked(adding):
    await _left_t1(adding)
    with adding.signer.holding("leave") as answer:
        leaving = asyncio.create_task(_leave(adding))
        await until(answer.reached.is_set)
        async with asyncio.timeout(10):
            await asyncio.to_thread(changes.add, adding.company.store, bot("T2", 9), "dan")
        assert not leaving.done()
    await leaving


# --- the loop --------------------------------------------------------------------


async def test_the_loop_looks_every_few_seconds_in_a_thread_and_survives_a_fault(adding, monkeypatch, caplog):
    assert chat_leaving.LOOK_SECONDS == 15
    monkeypatch.setattr(chat_leaving, "LOOK_SECONDS", 0.01)
    threads, waits = set(), changes.waits
    broken = [ConnectionError("no database"), ConnectionError("no database")]

    def noted(store):
        threads.add(threading.current_thread())
        if broken:
            raise broken.pop()
        return waits(store)

    monkeypatch.setattr(changes, "waits", noted)

    async def open_store():
        return adding.company.store

    await _left_t1(adding)  # Before the loop begins, which would take T1 out at any moment.
    chat_leaving.watch_leaving(adding.service, open_store)
    [task] = adding.service.tasks
    try:
        await until(lambda: adding.company.tokens == [])
        assert _asked(adding) == ["T1"] and threading.main_thread() not in threads
        assert [times for line, times in adding.lines(caplog).items() if "could not be read or kept" in line] == [1]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        adding.service.tasks.clear()


@pytest.mark.parametrize("whose", ["this process", "another process"])
async def test_an_app_nobody_added_is_not_looked_for_every_few_seconds(adding, monkeypatch, whose):
    """Adding it wakes the loop here. What another process added is found by a look every few minutes."""
    assert chat_leaving.LOOK_UNUSED_SECONDS == 300
    monkeypatch.setattr(chat_leaving, "LOOK_SECONDS", 0.01)
    if whose == "another process":
        monkeypatch.setattr(chat_leaving, "LOOK_UNUSED_SECONDS", 1.5)
    looks = []
    sa.event.listen(adding.company.engine, "before_cursor_execute", lambda connection, cursor, statement, *_: looks.append(1) if "channel_app_tokens" in statement else None)

    async def open_store():
        return adding.company.store

    began = time.monotonic()
    task = asyncio.create_task(chat_leaving.keep_leaving(adding.service, open_store))
    try:
        await until(lambda: looks)
        await asyncio.sleep(0.5)
        # By the clock, as this test may be held up for longer than a pause of the loop.
        assert len(looks) <= 1 + (time.monotonic() - began) / chat_leaving.LOOK_UNUSED_SECONDS
        if whose == "this process":
            await adding.add()
            await adding.add("T2")
        else:
            for team in ("T1", "T2"):
                await asyncio.to_thread(changes.add, adding.company.store, bot(team), "dora")
        await until(lambda: _asked(adding) == ["T1"])
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_ending_the_gateway_does_not_wait_for_the_service(adding):
    await _left_t1(adding)

    async def open_store():
        return adding.company.store

    task = asyncio.create_task(chat_leaving.keep_leaving(adding.service, open_store))
    with adding.signer.holding("leave") as answer:
        await until(answer.reached.is_set)
        task.cancel()
        async with asyncio.timeout(10):
            await asyncio.gather(task, return_exceptions=True)
    assert len(adding.company.tokens) == 1, "Tried again later, by whoever is there."


@pytest.mark.parametrize("missing", [{"address": None}, {"settings": {}}, "database"], ids=["address", "settings", "database"])
async def test_where_no_service_can_be_asked_nobody_looks(adding, monkeypatch, missing):
    """Also not once more every few seconds at an installation that has never heard of the provider's app."""
    if missing == "database":
        monkeypatch.setattr(adding.service.store, "sessions", None)
    else:
        adding.install(**missing)
    chat_leaving.watch_leaving(adding.service, None)
    assert adding.service.tasks == []


async def test_a_company_without_the_app_is_looked_at_once(adding, monkeypatch):
    """The sign-in service can be there for the services alone. What was left behind is still taken out."""
    monkeypatch.setattr(chat_leaving, "LOOK_SECONDS", 0.01)

    async def open_store():
        return adding.company.store

    adding.install(shared="absent")
    async with asyncio.timeout(5):
        await chat_leaving.keep_leaving(adding.service, open_store)
    adding.install()
    await _left_t1(adding)
    adding.install(shared="absent")
    task = asyncio.create_task(chat_leaving.keep_leaving(adding.service, open_store))
    await until(lambda: _asked(adding) == ["T1"])
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_a_file_store_has_nothing_that_waits(adding, monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(chat_leaving, "LOOK_SECONDS", 0.01)
    looked = []

    async def open_store():
        looked.append(1)
        return ChannelRuntimeConfigStore(tmp_path / "runtime.json")

    task = asyncio.create_task(chat_leaving.keep_leaving(adding.service, open_store))
    await until(lambda: len(looked) > 2)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert not [line for line in adding.lines(caplog) if "could not be read or kept" in line]


async def test_without_the_settings_the_token_waits_for_them(adding):
    await _left_t1(adding)
    adding.install(settings={name: value for name, value in SETTINGS.items() if name != "HARTMESH_SIGN_IN_SERVICE_ID"})
    await _leave(adding)
    assert _asked(adding) == [] and len(adding.company.tokens) == 1
    adding.install()
    _tried_long_ago(adding)
    await _leave(adding)
    assert _asked(adding) == ["T1"] and adding.company.tokens == []
