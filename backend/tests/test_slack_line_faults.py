"""The line of the provider's Slack app when a database, a stop or the SDK gets in its way.

Beside ``test_slack_line.py``, with its company. ``Claims`` is the table that
several processes share, with every fault that a database has.
"""

import asyncio
import base64
import json
import logging
import ssl
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from slack_sdk.socket_mode.builtin.client import SocketModeClient
from support import loopback_only
from support.local_sockets import wait_until
from support.slack_line_stub import HOST, PUBLIC_IP, LineStub, Slack, message
from test_slack_line import ID, SECRET, WAIT, _code, _line_threads, company, fast  # noqa: F401 - fixtures

from app.channels import slack_intake, slack_line
from app.channels.slack_line import SlackLine

pytestmark = pytest.mark.asyncio


NONE = float("inf")  # For ``Claims.keeps``: no claim can be given back until the test says so.


class Claims:
    """The claims that all processes see. ``record`` commits first and answers when ``answers`` is set."""

    def __init__(self):
        self.rows = set()
        self.asked = 0
        self.fails = 0  # So many claims fail, before they are stored.
        self.keeps = 0  # So many claims cannot be given back.
        self.answers = asyncio.Event()
        self.answers.set()

    async def record(self, key):
        self.asked += 1
        if self.fails:
            self.fails -= 1
            raise RuntimeError("the database is away")
        had = key in self.rows
        self.rows.add(key)
        await self.answers.wait()
        return had

    async def forget(self, key):
        if self.keeps:
            self.keeps -= 1
            raise RuntimeError("the database is away")
        self.rows.discard(key)

    # For the companies' own apps an error counts as a new message.
    async def try_record(self, key):
        try:
            return await self.record(key)
        except RuntimeError:
            return False

    async def release(self, key):
        try:
            await self.forget(key)
        except RuntimeError:
            pass


QUESTION = message("Which jobs?", ts="1.1")


async def _start(company, claims):  # noqa: F811
    service = await company.start()
    service.manager._inbound_dedupe_store = claims
    company.line.waits = 0.5
    return service


async def _confirmed(company):  # noqa: F811
    """Whether the question is, however long a busy machine needs. ``line.waits`` is for what stays without an answer."""
    return await company.line.deliver(QUESTION, waits=WAIT)


async def _up(company):  # noqa: F811
    await wait_until(lambda: company.line.line and company.channel is not None and company.channel.line_down_since is None, timeout=WAIT)


async def _once(company):  # noqa: F811
    await company.answered("Which jobs?")
    await company.settled()
    assert company.taken == ["Which jobs?"]


# Taken in and never twice


@pytest.mark.parametrize("trouble", ["slow", "error"])
async def test_what_was_taken_in_stays_so_whatever_becomes_of_its_repeats(company, monkeypatch, trouble):  # noqa: F811
    claims = Claims()
    await _start(company, claims)
    company.line.cut = "after"
    assert not await company.line.deliver(QUESTION)
    await _once(company)
    await _up(company)
    monkeypatch.setattr(slack_line, "LOOK_UP_SECONDS", 0.2)
    find = company.repo.find_connection_by_external_identity
    if trouble == "slow":
        claims.answers.clear()
    else:
        claims.fails = 1

        async def away(**_):
            raise RuntimeError

        monkeypatch.setattr(company.repo, "find_connection_by_external_identity", away)
    await company.line.deliver(QUESTION)
    claims.answers.set()
    monkeypatch.setattr(company.repo, "find_connection_by_external_identity", find)
    assert await _confirmed(company)
    await _once(company)
    assert len(claims.rows) == 1


async def test_later_tries_wait_for_the_claim_of_the_first(company, monkeypatch):  # noqa: F811
    monkeypatch.setattr(slack_line, "LOOK_UP_SECONDS", 0.2)
    claims = Claims()
    await _start(company, claims)
    claims.answers.clear()
    assert not await company.line.deliver(QUESTION)
    second = asyncio.create_task(_confirmed(company))
    await asyncio.sleep(0.2)
    # The first had less time than the claim takes. From here on it may have as much as it needs.
    monkeypatch.setattr(slack_line, "LOOK_UP_SECONDS", WAIT)
    claims.answers.set()
    assert await second
    await _once(company)
    assert claims.asked == 1


@pytest.mark.parametrize("taken", [True, False], ids=["taken in", "not taken in"])
@pytest.mark.parametrize("change", ["replaced", "broken"])
async def test_a_message_that_is_being_taken_in_while_the_line_changes_is_not_lost(company, monkeypatch, change, taken):  # noqa: F811
    """The old line never confirms it. The new one does once it has its place, and not before."""
    claims = Claims()
    await _start(company, claims)
    company.line.waits = 6 * WAIT  # Longer than all of this test.
    claims.answers.clear()
    first = asyncio.create_task(company.line.deliver(QUESTION))
    await wait_until(lambda: claims.asked, timeout=WAIT)
    old = company.channel._lines[-1]
    if change == "replaced":
        await company.line.ask_to_dial_again()
    else:
        company.line.drop()
    await wait_until(lambda: company.channel._lines and company.channel._lines[-1] is not old and old._client is None, timeout=WAIT)
    await _up(company)
    second = asyncio.create_task(company.line.deliver(QUESTION))
    await asyncio.sleep(0.2)
    assert not first.done() and not second.done() and company.taken == []
    if taken:
        claims.answers.set()
        assert await second and claims.asked == 1
    else:
        with monkeypatch.context() as away:
            away.setattr(company.repo, "find_connection_by_external_identity", AsyncMock(side_effect=RuntimeError))
            claims.answers.set()
            await wait_until(lambda: not company.service._slack_intake._works, timeout=WAIT)
            await asyncio.sleep(0.1)
        assert not second.done() and company.taken == []
        assert await _confirmed(company)
    assert not first.done()
    await _once(company)
    for trying in (first, second):
        trying.cancel()


async def test_a_message_that_another_process_took_in_is_confirmed(company):  # noqa: F811
    claims = Claims()
    claims.rows.add(("slack", "T1", "D1", "1.1"))
    await _start(company, claims)
    assert await _confirmed(company)
    await company.settled()
    assert company.taken == []


# Not taken in and never confirmed


async def test_an_error_of_the_store_is_no_claim(company):  # noqa: F811
    claims = Claims()
    await _start(company, claims)
    claims.fails = 1
    assert not await company.line.deliver(QUESTION)
    await wait_until(lambda: not claims.fails and not company.service._slack_intake._works, timeout=WAIT)
    assert company.slack.posts == []
    assert await _confirmed(company)
    await _once(company)


async def _breaks_at_the_look_up(company, monkeypatch):  # noqa: F811
    find, broke = company.repo.find_connection_by_external_identity, asyncio.Event()

    async def away(**_):
        broke.set()
        monkeypatch.setattr(company.repo, "find_connection_by_external_identity", find)
        raise RuntimeError

    monkeypatch.setattr(company.repo, "find_connection_by_external_identity", away)
    assert not await company.line.deliver(QUESTION)
    await asyncio.wait_for(broke.wait(), WAIT)


async def test_a_claim_that_could_not_be_given_back_is_known_after_a_restart_of_the_channel(company, monkeypatch):  # noqa: F811
    claims = Claims()
    service = await _start(company, claims)
    claims.keeps = NONE
    await _breaks_at_the_look_up(company, monkeypatch)
    assert claims.rows
    before = company.channel
    assert await service.restart_channel("slack")
    assert company.channel is not before
    await _up(company)
    assert await _confirmed(company)
    await _once(company)


async def test_a_claim_that_could_not_be_given_back_is_given_back_later(company, monkeypatch):  # noqa: F811
    """Also when the channel is gone: another process may have the line by then."""
    monkeypatch.setattr(slack_intake, "AGAIN_SECONDS", 0.1)
    claims = Claims()
    service = await _start(company, claims)
    claims.keeps = NONE
    await _breaks_at_the_look_up(company, monkeypatch)
    await service._stop_transport("slack", release=False)
    assert claims.rows
    claims.keeps = 0
    await wait_until(lambda: not claims.rows, timeout=WAIT)


async def test_a_stop_between_a_claim_and_its_answer_gives_the_claim_back(company):  # noqa: F811
    claims = Claims()
    service = await _start(company, claims)
    claims.answers.clear()
    trying = asyncio.create_task(company.line.deliver(QUESTION))
    await wait_until(lambda: claims.rows, timeout=WAIT)
    close = service._slack_intake.close

    async def closes():
        # The channel has waited in vain, and the service waits now.
        assert claims.rows and not claims.answers.is_set()
        service._slack_intake.close = close
        asyncio.get_running_loop().call_soon(claims.answers.set)
        await close()

    service._slack_intake.close = closes
    await service.stop()
    assert not await trying
    assert not claims.rows
    await _start(company, claims)
    assert await _confirmed(company)
    await _once(company)


async def test_no_claim_is_left_when_a_stop_of_the_channel_has_ended(company, monkeypatch):  # noqa: F811
    """Then its lease goes to another process, and Slack's repeats with it."""
    claims, inside = Claims(), asyncio.Event()
    service = await _start(company, claims)

    async def hangs(**_):
        inside.set()
        await asyncio.sleep(60)

    monkeypatch.setattr(company.repo, "find_connection_by_external_identity", hangs)
    trying = asyncio.create_task(company.line.deliver(QUESTION))
    await asyncio.wait_for(inside.wait(), WAIT)
    assert claims.rows
    await service._stop_transport("slack", release=False)
    assert not claims.rows and not await trying


async def test_a_claim_without_an_answer_does_not_hold_a_stop(company):  # noqa: F811
    claims = Claims()
    service = await _start(company, claims)
    claims.answers.clear()
    trying = asyncio.create_task(company.line.deliver(QUESTION))
    await wait_until(lambda: claims.rows, timeout=WAIT)
    began = time.monotonic()
    await service.stop()
    assert time.monotonic() - began < 6
    assert not await trying


async def test_a_stop_while_a_claim_is_given_back_does_not_leave_it(company, monkeypatch):  # noqa: F811
    """The database hangs, and the line goes to another process."""
    monkeypatch.setattr(slack_line, "STOP_SECONDS", 0.1)
    monkeypatch.setattr(slack_intake, "AGAIN_SECONDS", 0.1)
    monkeypatch.setattr(slack_intake, "GIVE_BACK_SECONDS", 0.5)
    claims, inside = Claims(), asyncio.Event()
    service, forget = await _start(company, claims), claims.forget

    async def hangs(key):
        claims.forget, claims.keeps = forget, NONE
        inside.set()
        await asyncio.sleep(60)

    claims.forget = hangs
    trying = asyncio.create_task(_breaks_at_the_look_up(company, monkeypatch))
    await asyncio.wait_for(inside.wait(), WAIT)
    await service._stop_transport("slack", release=False)
    await trying
    assert claims.rows
    claims.keeps = 0
    await wait_until(lambda: not claims.rows, timeout=WAIT)


async def test_a_service_that_starts_again_takes_in_what_its_stop_discarded(company):  # noqa: F811
    claims = Claims()
    service = await _start(company, claims)
    assert await _confirmed(company)
    await company.answered("Which jobs?")
    await service.stop()
    claims.rows.clear()  # As the manager does with what it never began to work on.
    await service.start()
    await _up(company)
    assert await _confirmed(company)
    await wait_until(lambda: company.taken == ["Which jobs?"] * 2, timeout=WAIT)


async def test_a_stuck_claim_holds_only_the_lease_of_slack(company):  # noqa: F811
    claims, released = Claims(), {}
    service = await _start(company, claims)
    claims.answers.clear()
    trying = asyncio.create_task(company.line.deliver(QUESTION))
    await wait_until(lambda: claims.rows, timeout=WAIT)
    close = service._slack_intake.close

    async def closes():
        await close()
        released["ended"] = time.monotonic()

    async def release(name):
        released[name] = time.monotonic()

    service._slack_intake.close = closes
    service._leadership = SimpleNamespace(held_providers=lambda: ["discord", "slack"], release=release)
    began = time.monotonic()
    try:
        await service.stop()
    finally:
        service._leadership = None
    assert time.monotonic() - began < 4.5  # The Gateway waits for five seconds.
    assert released["discord"] < released["ended"] <= released["slack"]
    assert not await trying


async def test_a_stop_waits_for_the_reply_to_a_code(company, monkeypatch):  # noqa: F811
    service = await _start(company, Claims())
    assert slack_line.STOP_SECONDS == 1  # What a stop gives in life; here it ends with the reply.
    monkeypatch.setattr(slack_line, "STOP_SECONDS", WAIT)
    monkeypatch.setattr(Slack, "users_info", lambda self, **_: time.sleep(0.4) or {})
    assert await company.line.deliver(message(f"/connect {await _code(company)}", ts="1.1", user="U3"), waits=WAIT)
    await service.stop()
    assert len(company.slack.posts) == 1


async def test_working_on_it_does_not_come_after_the_answer(company, monkeypatch):  # noqa: F811
    monkeypatch.setattr(slack_line, "TAKE_IN_SECONDS", 0.2)
    await _start(company, Claims())
    company.slack.slow = 0.35
    assert await _confirmed(company)
    await company.answered("Which jobs?")
    await asyncio.sleep(0.8)
    assert company.slack.texts() == ["Answer to Which jobs?"]


# Why there is no line


async def test_the_operator_reads_once_why_no_line_comes_up(company, caplog):  # noqa: F811
    trusts, company.slack.ssl = company.slack.ssl, ssl.create_default_context()

    def told():
        return [record.getMessage() for record in caplog.records if "has no line" in record.getMessage()]

    await company.start(wait=False)
    await wait_until(lambda: len(company.pauses) >= 4, timeout=WAIT)
    assert told() == ["slack: the provider's app has no line of the sign-in service, so no message arrives: SSLCertVerificationError"]
    company.slack.ssl, company.line.hands_out = trusts, f"wss://{HOST}/line?ticket=ticket-used"
    await wait_until(lambda: len(told()) == 2, timeout=WAIT)
    assert told()[1].endswith(": the service refused it")
    company.line.away = True
    await wait_until(lambda: len(told()) == 3, timeout=WAIT)
    assert told()[2].endswith(": no address (503)")
    company.line.away, company.line.hands_out = False, None
    await _up(company)
    assert len(told()) == 3 and "ticket" not in caplog.text and HOST not in "".join(told())


# Whose token is bad


async def test_a_token_that_slack_does_not_know_is_kept_while_the_service_has_the_workspace(company, caplog):  # noqa: F811
    company.slack.refuses = "invalid_auth"
    await company.start(wait=False)
    await wait_until(lambda: company.line.given, timeout=WAIT)
    await asyncio.sleep(0.1)
    assert company.removed == [] and company.line.dials == []
    assert sum("Slack does not know the token" in record.getMessage() for record in caplog.records) == 1
    company.slack.refuses = None
    await _up(company)
    assert company.removed == []


async def test_a_token_that_slack_does_not_know_goes_if_the_service_has_no_workspace(company):  # noqa: F811
    company.slack.refuses, company.line.no_workspace = "invalid_auth", True
    await company.start(wait=False)
    await wait_until(lambda: "slack" in company.service._refused_apps, timeout=WAIT)
    assert company.removed == ["adding-1"]


async def test_an_unknown_token_and_a_removed_app_are_one(company):  # noqa: F811
    await company.start()
    company.slack.refuses = "invalid_auth"
    assert await company.line.slack_sends({"team_id": "T1", "event": {"type": "app_uninstalled"}}) == 1
    assert company.removed == ["adding-1"]


# The end of a line


async def _dialled(stub):
    stub.connections("Basic " + base64.b64encode(f"{ID}:{SECRET}".encode()).decode())
    line = SlackLine(stub.given[-1], SimpleNamespace(ssl=stub.trust), hear=lambda *_: None)
    assert await asyncio.to_thread(line.open)
    return line


def _route(monkeypatch, stub):
    guard = loopback_only.install(monkeypatch)
    guard.names[HOST], guard.routes[(PUBLIC_IP, 443)] = [PUBLIC_IP], ("127.0.0.1", stub.port)


async def test_no_thread_is_left_of_many_lines_that_the_service_closed(tmp_path, monkeypatch):
    async with LineStub({ID: SECRET}, tmp_path) as stub:
        _route(monkeypatch, stub)
        done = threading.Event()

        def busy():
            while not done.is_set():
                sum(range(2000))

        worker, interval = threading.Thread(target=busy), sys.getswitchinterval()
        # The SDK reads the answer to its dial byte by byte, and would wait 5 ms for each.
        sys.setswitchinterval(0.0002)
        worker.start()
        try:

            async def one():
                line = await _dialled(stub)
                assert await line.greeted()
                closing = asyncio.create_task(stub.lines[-1].close())
                await line.over()
                await asyncio.to_thread(line.close)
                await closing

            for _ in range(200):
                await one()
        finally:
            done.set()
            worker.join()
            sys.setswitchinterval(interval)
        await wait_until(lambda: not _line_threads(), timeout=WAIT)


async def test_a_line_that_closes_before_its_reader_begins_ends(tmp_path, monkeypatch):
    begins, go_on = threading.Event(), threading.Event()
    session_id = SocketModeClient.session_id

    def held(client):
        if threading.current_thread() is client.current_session_runner.thread and not go_on.is_set():
            begins.set()
            go_on.wait(WAIT)
        return session_id(client)

    monkeypatch.setattr(SocketModeClient, "session_id", held)
    async with LineStub({ID: SECRET}, tmp_path) as stub:
        _route(monkeypatch, stub)
        line = await _dialled(stub)
        await asyncio.to_thread(begins.wait, WAIT)
        # As the SDK's monitor does with a quiet line: then no error ends the reader.
        await asyncio.to_thread(line._client.current_session.disconnect)
        closing = asyncio.create_task(asyncio.to_thread(line.close))
        await asyncio.sleep(0.3)
        go_on.set()
        await asyncio.wait_for(closing, WAIT)
        await wait_until(lambda: not _line_threads(), timeout=WAIT)


async def test_a_line_does_not_end_because_something_is_sent_while_it_is_read(tmp_path, monkeypatch):
    """Python's TLS sockets are not made for two threads: now and then a read that a write falls into sees an end."""
    recv, send, reads = ssl.SSLSocket.recv, ssl.SSLSocket.send, {}

    def reading(sock, *arguments):
        reads[sock] = False
        try:
            data = recv(sock, *arguments)
            return b"" if reads[sock] else data
        finally:
            del reads[sock]

    def sending(sock, *arguments):
        if sock in reads:
            reads[sock] = True
        return send(sock, *arguments)

    monkeypatch.setattr(ssl.SSLSocket, "recv", reading)
    monkeypatch.setattr(ssl.SSLSocket, "send", sending)
    async with LineStub({ID: SECRET}, tmp_path) as stub:
        _route(monkeypatch, stub)
        line = await _dialled(stub)
        heard = []
        line._hear = lambda _, envelope: heard.append(envelope["type"])
        assert await line.greeted()
        for number in range(3):
            await asyncio.sleep(0.2)  # The reader waits for the next event.
            began = time.monotonic()
            await asyncio.to_thread(line.confirm, f"envelope-{number}")
            assert time.monotonic() - began < 1, "A read waits for three seconds, and nothing that is sent waits for it."
            await stub.line.send(json.dumps({"type": f"event-{number}"}))
            await wait_until(lambda: f"event-{number}" in heard or line.down_since, timeout=WAIT)
            assert line.down_since is None
        long = "x" * 3_000_000  # More than the socket takes at once.
        await asyncio.to_thread(line.confirm, long)
        await stub.line.send(json.dumps({"type": "after it"}))
        await wait_until(lambda: "after it" in heard, timeout=WAIT)
        closing = asyncio.create_task(stub.line.close())
        await asyncio.wait_for(line.over(), WAIT)
        await asyncio.to_thread(line.close)
        await closing
        await wait_until(lambda: not _line_threads(), timeout=WAIT)


@pytest.mark.parametrize("first", ["recv", "send"])
async def test_a_step_on_the_socket_waits_for_the_one_under_way(tmp_path, monkeypatch, first):
    """The first step is held in the middle, until the other has had time to fall into it."""
    under_way, go_on, steps = threading.Event(), threading.Event(), []

    def watched(name, step):
        def one(sock, *arguments):
            held = armed and name == first and not under_way.is_set()
            if held:
                under_way.set()
                go_on.wait(WAIT)
            if under_way.is_set():
                steps.append(name)
            return step(sock, *arguments)

        return one

    armed = False
    for name in ("recv", "send"):
        monkeypatch.setattr(ssl.SSLSocket, name, watched(name, getattr(ssl.SSLSocket, name)))
    async with LineStub({ID: SECRET}, tmp_path) as stub:
        _route(monkeypatch, stub)
        line = await _dialled(stub)
        heard = []
        line._hear = lambda _, envelope: heard.append(envelope["type"])
        assert await line.greeted()
        await asyncio.sleep(0.2)
        armed = True
        event, confirming = stub.line.send(json.dumps({"type": "event"})), lambda: asyncio.create_task(asyncio.to_thread(line.confirm, "envelope"))
        if first == "recv":
            await event
            await asyncio.to_thread(under_way.wait, WAIT)
            sent = confirming()
        else:
            sent = confirming()
            await asyncio.to_thread(under_way.wait, WAIT)
            await event
        await asyncio.sleep(0.3)
        between = list(steps)
        go_on.set()
        await sent
        await wait_until(lambda: "event" in heard, timeout=WAIT)
        await asyncio.to_thread(line.close)
        assert between == [] and steps[0] == first


async def test_every_step_of_closing_is_tried(tmp_path, monkeypatch):
    async with LineStub({ID: SECRET}, tmp_path) as stub:
        _route(monkeypatch, stub)
        line = await _dialled(stub)

        def fails(*_, **__):
            raise AttributeError

        monkeypatch.setattr(line._client, "enqueue_message", fails)
        monkeypatch.setattr(line._client.message_workers, "shutdown", fails)
        monkeypatch.setattr(line._client.current_session, "disconnect", fails)
        await asyncio.to_thread(line.close)
        await wait_until(lambda: not _line_threads(), timeout=WAIT)


async def test_nothing_of_a_failing_store_is_logged_but_its_kind(company, monkeypatch, caplog):  # noqa: F811
    caplog.set_level(logging.INFO)
    claims = Claims()
    await _start(company, claims)
    claims.fails, claims.keeps = 1, 1
    assert not await company.line.deliver(QUESTION)
    await wait_until(lambda: not claims.fails and not company.service._slack_intake._works, timeout=WAIT)
    await _breaks_at_the_look_up(company, monkeypatch)
    assert "Which jobs?" not in caplog.text and "D1" not in "".join(record.getMessage() for record in caplog.records if record.name.startswith("app.channels.slack") and "Working on it" not in record.getMessage())
