"""Asking the provider's sign-in service whether each app can be used, and keeping its last word."""

import asyncio
import gzip
import logging
import time
from contextlib import asynccontextmanager, nullcontext, suppress
from types import SimpleNamespace

import httpx
import pytest
import sqlalchemy as sa
from support.provider_app import SERVICE_ID, SERVICE_SECRET, SETTINGS
from support.provider_app_company import BOTH_DATABASES
from support.provider_app_company import company as company
from support.provider_app_company import database as database
from support.service_endpoint_stub import Reply
from support.sign_in_service_stub import UNAVAILABLE, App, refusal, until

from app.connections import lifetime, service_status
from app.connections.sign_in_service import SignInServiceSettings
from app.connections.store import ConnectionRefusal
from deerflow.mcp import service_http
from deerflow.persistence.service_connections.model import ServiceSignInRow

pytestmark = pytest.mark.asyncio
WRONG = "the sign-in service does not accept this installation's ID and secret"


@asynccontextmanager
async def _running(here, monkeypatch, *, every=300):
    """The Gateway from its start to its end, as far as the connections go."""
    monkeypatch.setattr(service_status, "POLL_SECONDS", every)
    monkeypatch.setattr(lifetime, "build_service", lambda config: here.service)
    async with lifetime.connection_service_lifetime(SimpleNamespace(state=SimpleNamespace()), None) as service:
        await asyncio.to_thread(service.startup)
        lifetime.watch_sign_in_service(service)
        yield service


async def _until(condition, what):
    until = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < until, what
        await asyncio.sleep(0.01)


def _questions(here):
    return len(here.signer.requests_to("/status"))


def _lines(caplog, text, level=None):
    return [record for record in caplog.records if text in record.getMessage() and level in (None, record.levelno)]


async def test_the_start_does_not_wait_and_the_word_is_asked_for_again_and_again(company, monkeypatch):
    here = company()
    here.signer.apps["fennel"].state = "stopped"
    questions, may_ask, get = [], asyncio.Event(), service_status.get_service_json

    async def when_allowed(*args, **options):
        questions.append(args)
        await may_ask.wait()
        return await get(*args, **options)

    monkeypatch.setattr(service_status, "get_service_json", when_allowed)
    async with asyncio.timeout(60), _running(here, monkeypatch, every=0.05):
        await _until(lambda: questions, "The first question is on its way.")
        assert here.view("ana")["sign_in_state"] == "open", "The Gateway has started, and there is no answer yet."
        may_ask.set()
        # The words are kept one app after the other.
        await _until(lambda: (here.word(), here.word("moss")) == ("stopped", "open"), "The first answer is kept.")
        assert here.view("ana")["sign_in_state"] == "stopped"
        for word in ("ended", "open"):
            here.signer.apps["fennel"].state = word
            await _until(lambda word=word: here.word() == word, "It is asked again.")
    asked = len(questions)
    await asyncio.sleep(0.2)
    assert len(questions) == asked, "Nothing is asked after the end."


async def test_it_is_asked_every_five_minutes_with_id_and_secret_in_the_header_only(company, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    assert (service_status.POLL_SECONDS, service_status.ASK_SECONDS) == (300, 5)
    here = company()
    assert await service_status.ask(here.service) is True
    [request] = here.signer.requests
    assert (request.method, request.path, request.body) == ("GET", "/status", b"")
    assert request.headers["authorization"].startswith("Basic ")
    assert SERVICE_ID not in caplog.text and SERVICE_SECRET not in caplog.text


ANSWERS = {
    "too late": None,
    "the line is cut": None,
    "500": Reply(500),
    "503": UNAVAILABLE,
    "403": refusal(403, "forbidden"),
    "another address": Reply(307, headers={"Location": "https://moved.example.test/status"}),
    "nothing that can be read": "<html>Down for a moment</html>",
    "a list": Reply(200, ["open"]),
    "not one word": Reply(200, {"error": "something", "fennel": 5}),
    "wrong ID": refusal(401, "invalid_client"),
}


@BOTH_DATABASES
@pytest.mark.parametrize("what", ANSWERS)
@pytest.mark.parametrize("word", ["open", "stopped", "ended"])
async def test_a_question_that_fails_changes_no_word_also_after_a_restart(company, database, monkeypatch, what, word):
    here = company()
    here.signer.apps["fennel"].state = word
    assert await service_status.ask(here.service)
    again = company()  # The Gateway starts again on the same database.
    again.signer.apps["fennel"].state = "open" if word != "open" else "ended"
    if what == "too late":
        monkeypatch.setattr(service_status, "ASK_SECONDS", 0.3)
        again.signer.slow["status"] = 1.0
    elif what == "the line is cut":
        again.signer.lost = {"status"}
    else:
        again.signer.answer["status"] = ANSWERS[what]
    assert await service_status.ask(again.service) is False
    assert again.word() == word and again.view("ana")["sign_in_state"] == word
    # Nobody is sent away to sign in, and nothing is begun.
    with pytest.raises(ConnectionRefusal) as refused:
        await again.begin("ana")
    assert (refused.value.reason, refused.value.status) == ("sign-in-unreachable", 502)
    assert str(refused.value) == "Signing in to Fern Mail does not work right now, so nothing was changed. Try again in a few minutes."
    with again.sessions() as session:
        assert session.scalar(sa.select(sa.func.count()).select_from(ServiceSignInRow)) == 0


async def test_a_word_that_is_not_known_leaves_the_last_one_and_the_other_apps_go_on(company, caplog):
    here = company()
    await service_status.ask(here.service)
    here.signer.answer["status"] = Reply(200, {"fennel": "paused", "moss": "stopped", "reed": "open", "brook": ["open"], "willow": "ended"})
    for _ in range(2):
        assert await service_status.ask(here.service)
    assert (here.word("fennel"), here.word("moss"), here.word("willow")) == ("open", "stopped", None)
    assert len(_lines(caplog, "fennel: the sign-in service said something this release does not know", logging.ERROR)) == 1


async def test_an_app_the_service_does_not_have_counts_as_ended_and_the_operator_reads_it_once(company, caplog):
    caplog.set_level(logging.INFO)
    here = company()
    await here.connect("ana")
    del here.signer.apps["fennel"]
    for _ in range(3):
        assert await service_status.ask(here.service)
    assert here.word() == "ended" and here.view("ana")["personal"]["state"] == "app-unavailable"
    assert len(_lines(caplog, "fennel: the sign-in service does not have this app", logging.ERROR)) == 1
    here.signer.apps["fennel"] = App()
    for _ in range(2):
        await service_status.ask(here.service)
    assert here.word() == "open" and await here.call("ana") is None
    assert len(_lines(caplog, "fennel: the sign-in service has this app again")) == 1


async def test_a_wrong_id_or_secret_is_one_line_when_it_begins_and_one_when_it_is_over(company, caplog):
    caplog.set_level(logging.INFO)
    here = company()
    await here.connect("ana")
    tool = await here.tool("ana")
    here.end_access("ana")
    here.service.store.sign_in_settings = SignInServiceSettings.from_environ(SETTINGS | {"HARTMESH_SIGN_IN_SERVICE_ID": "mistyped-value"})
    for _ in range(3):
        assert await service_status.ask(here.service) is False
        assert (await here.use(tool, "ana")).reason == "sign-in-unreachable"
    # Nobody is sent to a page of the service that says no.
    pages = here.signer.requests_to("/fennel/authorize")
    with pytest.raises(ConnectionRefusal) as refused:
        await here.begin("ben")
    assert refused.value.reason == "sign-in-unreachable" and here.signer.requests_to("/fennel/authorize") == pages
    [line] = _lines(caplog, WRONG)
    assert line.levelno == logging.ERROR and here.word() == "open"
    here.service.store.sign_in_settings = SignInServiceSettings.from_environ(SETTINGS)
    for _ in range(2):
        assert await service_status.ask(here.service)
        assert await here.use(tool, "ana") is None
    assert len(_lines(caplog, "the sign-in service accepts this installation's ID and secret again")) == 1
    assert len(_lines(caplog, WRONG)) == 1 and "mistyped-value" not in caplog.text


async def test_an_id_that_only_one_address_refuses_is_one_line_until_both_accept_it(company, caplog):
    caplog.set_level(logging.INFO)
    here = company()
    await here.connect("ana")
    tool = await here.tool("ana")
    here.end_access("ana")
    here.signer.answer["refresh_token"] = refusal(401, "invalid_client")
    for _ in range(3):
        assert (await here.use(tool, "ana")).reason == "sign-in-unreachable"
        assert await service_status.ask(here.service)
    again = "the sign-in service accepts this installation's ID and secret again"
    assert (len(_lines(caplog, WRONG)), len(_lines(caplog, again))) == (1, 0)
    here.signer.answer.clear()
    assert await here.use(tool, "ana") is None
    assert (len(_lines(caplog, WRONG)), len(_lines(caplog, again))) == (1, 1)


@pytest.mark.parametrize("late", [Reply(200, {"moss": "open"}), Reply(200, {"fennel": "paused", "moss": "open"}), UNAVAILABLE, refusal(401, "invalid_client")], ids=["missing", "unknown", "silent", "refused"])
async def test_an_answer_that_was_overtaken_tells_the_operator_nothing(company, caplog, monkeypatch, late):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(service_status, "ASK_SECONDS", 60)
    here = company()
    here.signer.answer["status"] = late
    with here.signer.holding("status", once=True) as first:
        older = asyncio.create_task(service_status.ask(here.service))
        await until(first.reached.is_set)
        here.signer.answer["status"] = Reply(200, {"fennel": "open", "moss": "open", "reed": "open", "brook": "open"})
        assert await service_status.ask(here.service)
        caplog.clear()
    await older
    assert here.word() == "open" and _lines(caplog, "connections:") == []


@pytest.mark.parametrize("packed", [False, True], ids=["plain", "compressed"])
async def test_a_huge_answer_of_the_service_is_not_read_to_its_end(company, monkeypatch, packed):
    here = company()
    await here.connect("ana")
    tool = await here.tool("ana")
    here.end_access("ana")
    back = await here.browse(await here.begin("ben"))
    body = b'{"fennel":"ended","access_token":"new","token_type":"Bearer","filler":"' + b"x" * 3_000_000 + b'"}'
    body = gzip.compress(body) if packed else body
    sent = []

    async def handle(request):
        async def chunks():
            for start in range(0, len(body), 1000):
                sent.append(start)
                yield body[start : start + 1000]

        return httpx.Response(200, headers={"Content-Encoding": "gzip"} if packed else {}, content=chunks())

    monkeypatch.setattr(service_http, "personal_httpx_client_factory", lambda **options: httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    assert await service_status.ask(here.service) is False and here.word() == "open"
    assert (await here.use(tool, "ana")).reason == "sign-in-unreachable"
    await here.come_back("ben", back)
    assert (await here.outcome("ben"))["outcome"] == "sign-in-unreachable" and here.row("ben") is None
    assert len(sent) < 1000, "Three answers of three megabytes each."


async def test_the_operator_reads_once_that_the_service_is_silent_and_each_new_word(company, caplog):
    caplog.set_level(logging.INFO)
    here = company()
    here.signer.lost = {"status"}
    for _ in range(3):
        assert await service_status.ask(here.service) is False
    assert len(_lines(caplog, "the sign-in service does not say whether its apps can be used", logging.WARNING)) == 1
    here.signer.lost.clear()
    here.signer.apps["fennel"].state = "stopped"
    for _ in range(2):
        await service_status.ask(here.service)
    assert len(_lines(caplog, "the sign-in service says again whether its apps can be used")) == 1
    assert [record.getMessage() for record in _lines(caplog, "fennel: the provider's app is now")] == ["connections: fennel: the provider's app is now stopped at the sign-in service (was open)"]
    [line] = [line for line in here.service.status()["sign_in_service"]["lines"] if line.startswith("fennel:")]
    assert "the sign-in service last said stopped at 20" in line


@BOTH_DATABASES
async def test_the_answer_to_an_older_question_does_not_win(company, database, monkeypatch):
    """The first question waits for its answer while another process asks later and hears first."""
    monkeypatch.setattr(service_status, "ASK_SECONDS", 60)
    here = company()
    other = here.service
    here.signer.answer["status"] = Reply(200, {"fennel": "ended", "moss": "open"})
    with here.signer.holding("status", once=True) as first:
        older = asyncio.create_task(service_status.ask(here.service))
        await until(first.reached.is_set)
        here.signer.answer.clear()
        assert await service_status.ask(other) and here.word() == "open"
    assert await older
    assert here.word() == "open"


@BOTH_DATABASES
async def test_nothing_in_the_database_is_held_while_the_service_is_asked(company, database, monkeypatch):
    monkeypatch.setattr(service_status, "ASK_SECONDS", 60)
    here = company()
    for asking in (service_status.ask(here.service), here.begin("ana")):
        with here.signer.holding("status") as question:
            waiting = asyncio.create_task(asking)
            await until(question.reached.is_set)
            assert database.pool.checkedout() == 0 and not waiting.done()
            here.change("ana", last_ok_at=None)  # Others write meanwhile.
        await waiting


async def test_who_signs_in_asks_first_so_a_new_word_counts_at_once(company):
    here = company()
    here.says("ended")
    here.signer.apps["fennel"].state = "open"
    assert await here.connect("ana") == "connected", "It is open again since."
    here.signer.apps["fennel"].state = "stopped"
    with pytest.raises(ConnectionRefusal) as refused:
        await here.begin("ana")
    assert refused.value.reason == "sign-in-stopped" and here.word() == "stopped"
    assert here.view("ana")["personal"]["state"] == "connected" and await here.call("ana") is None
    # Only what is about to be used is asked for: not where a sign-in is refused anyway.
    asked = _questions(here)
    with pytest.raises(ConnectionRefusal) as refused:
        await here.begin("ana", scope="company")
    assert refused.value.reason == "not-administrator" and _questions(here) == asked


async def test_the_newest_word_counts_also_when_another_process_heard_it(company, monkeypatch):
    here = company()
    ask = service_status.ask

    async def overtaken(service):
        answered = await ask(service)
        here.says("stopped")
        return answered

    monkeypatch.setattr(service_status, "ask", overtaken)
    with pytest.raises(ConnectionRefusal) as refused:
        await here.begin("ana")
    assert refused.value.reason == "sign-in-stopped"


@pytest.mark.parametrize("closed", ["app", "address", "ID", "secret"])
async def test_where_the_app_is_not_offered_nothing_is_asked(company, monkeypatch, closed):
    names = {"ID": "HARTMESH_SIGN_IN_SERVICE_ID", "secret": "HARTMESH_SIGN_IN_SERVICE_SECRET"}
    pack = {"app": {"shared": None}, "address": {"address": None}}.get(closed, {})
    here = company(settings={name: value for name, value in SETTINGS.items() if name != names.get(closed)}, **pack)
    tasks = asyncio.all_tasks()
    async with _running(here, monkeypatch, every=0.01) as service:
        started = {task.get_coro().__name__ for task in asyncio.all_tasks() - tasks}
        assert started == {"_forget_accounts"}
        assert await service_status.ask(service) is False
        await asyncio.sleep(0.1)
        view = here.view("dora")
        assert "sign_in_state" not in view and here.service.feature("dora", True)["attention"] == 0
        here.service.status()
    assert here.signer.calls() == []


@pytest.mark.parametrize("moment", ["while it is asked", "between two questions"])
async def test_the_end_of_the_gateway_ends_the_question(company, monkeypatch, moment):
    monkeypatch.setattr(service_status, "ASK_SECONDS", 60)
    here = company()
    tasks = asyncio.all_tasks()
    with here.signer.holding("status") if moment == "while it is asked" else nullcontext() as question:
        async with _running(here, monkeypatch):
            await until(question.reached.is_set if question else lambda: here.word() == "open")
            began = time.monotonic()
        assert time.monotonic() - began < 20
    assert asyncio.all_tasks() == tasks


async def test_the_gateway_ends_although_the_http_client_lost_the_cancellation(company, monkeypatch):
    """It cancels its own attempts to connect, and can take a stop's cancellation for one of those."""
    here = company()
    asked, get = asyncio.Event(), service_status.get_service_json

    async def loses_one(*args, **options):
        if not asked.is_set():
            asked.set()
            with suppress(asyncio.CancelledError):
                await asyncio.sleep(60)
        return await get(*args, **options)

    monkeypatch.setattr(service_status, "get_service_json", loses_one)
    tasks = asyncio.all_tasks()
    async with asyncio.timeout(20), _running(here, monkeypatch):
        await asked.wait()
        began = time.monotonic()
    assert time.monotonic() - began < 4
    assert asyncio.all_tasks() == tasks


async def test_a_database_that_fails_once_does_not_end_the_questions(company, monkeypatch, caplog):
    here = company()
    keep, fails = service_status._keep, [True, True]

    def broken(*args):
        if fails:
            fails.pop()
            raise ConnectionRefusal("sign-in-unavailable", "The connections database is unavailable.")
        keep(*args)

    monkeypatch.setattr(service_status, "_keep", broken)
    async with _running(here, monkeypatch, every=0.01):
        await _until(lambda: here.word() == "open", "It is asked again.")
    assert len(_lines(caplog, "the word of the sign-in service could not be kept")) == 1
