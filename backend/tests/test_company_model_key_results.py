"""Concurrent model probes, streaming results and atomic key updates.

Every model provider here is a stand-in behind the patched HTTP transport.
"""

import asyncio
import ipaddress
import json
import sqlite3
import time
from pathlib import Path

import httpx
import pytest
import test_company_model_keys as company_routes
import test_provider_keys_routes as provider_routes
from sqlalchemy import select
from test_company_model_keys import ADD, IDS, KEY, NOTE, ROOT

from app.gateway.provider_keys import company, discovery
from app.gateway.provider_keys.discovery import MESSAGES, Destination, ProbeError, address
from app.gateway.routers import company_model_keys as api
from deerflow.config.model_provider_catalog import Provider, load_providers
from deerflow.persistence.company_models import CompanyModelKey
from deerflow.persistence.engine import get_session_factory
from deerflow.utils.task_end import end_tasks

# The fixtures of the company keys' route tests.
gateway = provider_routes.gateway
admin = company_routes.admin
remote = company_routes.remote

REPO = Path(__file__).resolve().parents[2]
HARBOR = REPO / "deploy/compose/examples/product/models/providers/harbor.json"
# The change brought no company and took none away.
NOBODY_NEW = {"added": [], "gone": []}


def lines(response):
    """Each line of a streamed answer, read as JSON."""
    assert response.headers["content-type"].startswith("application/x-ndjson"), response.text
    return [json.loads(line) for line in response.text.splitlines() if line]


def _signed():
    """A model provider with every kind of sign, among them a limit told by HTTP 403."""
    data = json.loads(HARBOR.read_text())
    data["signs"]["limit_reached"].append({"status": 403, "message_has": ["out of credit"]})
    return Provider.model_validate(data)


def _answering(monkeypatch, reply):
    monkeypatch.setattr("deerflow.mcp.personal_network.resolve_host_addresses", lambda host: [ipaddress.ip_address("93.184.216.34")])

    async def handle(self, request):
        await request.aread()
        return await reply(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)


def _fails(status, body=None, **kwargs):
    async def reply(request):
        if body is None:
            return httpx.Response(status, text=NOTE + " " + KEY, **kwargs)
        return httpx.Response(status, json=body, **kwargs)

    return reply


def _error(message, **fields):
    return {"error": {"message": message + " " + NOTE + " " + KEY, **fields}}


SIGNED_TEST = [
    (403, _error("out of credit"), "limit"),
    (403, _error("access suspended"), "refused"),
    (429, {"detail": {"kind": "spent"}}, "limit"),
    (402, None, "limit"),
    (404, None, "model"),
    (401, None, "refused"),
    (403, None, "model"),
    (429, None, "not_now"),
    (500, None, "no_answer"),
]
GENERAL_TEST = [
    (401, _error("bad key"), "refused"),
    (403, _error("unsupported model for current account"), "model"),
    (404, _error("no such model"), "model"),
    (400, _error("not a chat model"), "model"),
    (422, None, "model"),
    (429, _error("You exceeded your current quota", type="insufficient_quota", code="insufficient_quota"), "limit"),
    (429, _error("slow down", code="rate_limit_exceeded"), "not_now"),
    (429, None, "not_now"),
    (503, None, "no_answer"),
    (200, None, "no_answer"),
]


def _destinations():
    general = load_providers(None).providers["openai"]
    return {"signed": Destination(_signed(), "https://harbor.example.com/v1"), "general": Destination(general, general.address), "typed": Destination(None, "https://typed.example/v1")}


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "body", "code"), SIGNED_TEST)
async def test_a_model_test_reads_the_signs_first(monkeypatch, caplog, status, body, code):
    _answering(monkeypatch, _fails(status, body))
    with pytest.raises(ProbeError) as error:
        await _destinations()["signed"].test(KEY, "wave")
    assert error.value.code == code and str(error.value) == MESSAGES[code]
    assert NOTE not in caplog.text and KEY not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["general", "typed"])
@pytest.mark.parametrize(("status", "body", "code"), GENERAL_TEST)
async def test_a_model_test_without_signs_reads_the_status(monkeypatch, caplog, where, status, body, code):
    _answering(monkeypatch, _fails(status, body))
    with pytest.raises(ProbeError) as error:
        await _destinations()[where].test(KEY, "gpt-6.1-terra")
    assert error.value.code == code and str(error.value) == MESSAGES[code]
    assert NOTE not in caplog.text and KEY not in caplog.text


def test_the_new_sentences():
    assert MESSAGES["limit"] == "This key is at its limit."
    assert MESSAGES["model"] == "This model can't be used with this key."
    assert MESSAGES["not_now"] == "The model provider isn't taking requests with this key now. The key may be out of credit, or too many were sent."
    assert MESSAGES["refused"] == "The model provider did not accept this key."
    assert MESSAGES["no_answer"] == "The model provider did not answer."
    assert MESSAGES["timeout"] == "The model provider took too long to answer."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "content", "headers", "code"),
    [
        (401, b" " * (2**21), {}, "refused"),
        (403, b"\x1f\x8b", {"content-encoding": "gzip"}, "model"),
        (429, b"\x1f\x8b", {"content-encoding": "gzip"}, "not_now"),
        (200, b"not json", {}, "no_answer"),
    ],
)
async def test_an_answer_that_cannot_be_read_is_read_by_its_status(monkeypatch, status, content, headers, code):
    async def reply(request):
        return httpx.Response(status, content=content, headers=headers)

    _answering(monkeypatch, reply)
    with pytest.raises(ProbeError) as error:
        await _destinations()["general"].test(KEY, "gpt-6.1-terra")
    assert error.value.code == code


@pytest.mark.asyncio
async def test_a_model_test_has_its_own_limit_and_no_answer_is_no_answer(monkeypatch):
    async def silent(request):
        await asyncio.sleep(30)

    _answering(monkeypatch, silent)
    with monkeypatch.context() as scaled, pytest.raises(ProbeError) as error:
        scaled.setattr(discovery, "CALL_SECONDS", 0.05)
        await _destinations()["general"].test(KEY, "gpt-6.1-terra")
    assert error.value.code == "timeout"

    async def offline(request):
        raise httpx.ConnectError(NOTE)

    _answering(monkeypatch, offline)
    with pytest.raises(ProbeError) as error:
        await _destinations()["general"].test(KEY, "gpt-6.1-terra")
    assert error.value.code == "no_answer"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("where", "status", "body", "code"),
    [
        ("signed", 403, _error("out of credit"), "limit"),
        ("signed", 403, _error("access suspended"), "refused"),
        ("signed", 403, None, "refused"),
        ("signed", 429, {"detail": {"kind": "spent"}}, "limit"),
        # A sign of a gone model is never read in a listing.
        ("signed", 404, None, "no_answer"),
        ("general", 401, None, "refused"),
        ("general", 403, None, "refused"),
        ("general", 429, _error("quota", code="insufficient_quota"), "limit"),
        ("general", 429, None, "not_now"),
        ("general", 404, None, "no_answer"),
        ("general", 400, {"error": {"message": "API_KEY_INVALID"}}, "refused"),
        ("general", 500, None, "no_answer"),
        ("typed", 403, None, "refused"),
        ("typed", 429, None, "not_now"),
    ],
)
async def test_a_listing_keeps_its_sentences_with_the_signs_first(monkeypatch, caplog, where, status, body, code):
    _answering(monkeypatch, _fails(status, body))
    with pytest.raises(ProbeError) as error:
        await _destinations()[where].discover(KEY)
    assert error.value.code == code
    assert NOTE not in caplog.text and KEY not in caplog.text


def test_a_model_this_key_cannot_use_is_left_out_and_the_others_saved(admin, remote, caplog, tmp_path):
    reply = admin.post(ROOT, json=dict(ADD, models=["skip", *IDS]))
    assert reply.status_code == 200
    *each, last = lines(reply)
    assert {line["id"]: line.get("code") for line in each} == {"skip": "model", IDS[0]: None, IDS[1]: None}
    assert [r["id"] for r in last["results"]] == ["skip", *IDS] and last["id"]
    assert last["results"][0]["message"] == "This model can't be used with this key."
    (key,) = admin.get(ROOT).json()["keys"]
    assert key["models"] == IDS
    # Check every output for the synthetic markers.
    text = reply.text + admin.get(ROOT).text + admin.get(ROOT + "/events").text + caplog.text
    assert KEY not in text and NOTE not in text
    stored = (tmp_path / "gateway.db").read_bytes()
    assert KEY.encode() not in stored and NOTE.encode() not in stored


def _timed(monkeypatch, seconds, names, *, fails=()):
    """Each model's test takes *seconds*; how many run at once is counted."""
    seen = {"now": 0, "most": 0, "started": []}

    async def discover(self, key):
        return list(names)

    async def test_model(self, key, name):
        seen["started"].append(name)
        seen["now"] += 1
        seen["most"] = max(seen["most"], seen["now"])
        try:
            await asyncio.sleep(seconds(name) if callable(seconds) else seconds)
        finally:
            seen["now"] -= 1
        if name in fails:
            raise ProbeError("model")

    monkeypatch.setattr(Destination, "discover", discover)
    monkeypatch.setattr(Destination, "test", test_model)
    return seen


def test_forty_models_are_tested_five_at_a_time_and_all_added(admin, monkeypatch):
    names = [f"model-{n:02}" for n in range(40)]
    # Each test takes a tenth of the three seconds; sequential probes would take 12 s.
    seen = _timed(monkeypatch, 0.3, names)
    started = time.monotonic()
    reply = admin.post(ROOT, json=dict(ADD, models=names))
    took = time.monotonic() - started
    assert took < 4, took
    assert seen["most"] == 5
    *each, last = lines(reply)
    assert len(each) == 40 and all(line["ok"] for line in each)
    assert admin.get(ROOT).json()["keys"][0]["models"] == names
    assert [r["id"] for r in last["results"]] == names


def test_unresponsive_batch_reports_a_timeout_per_model(admin, remote, monkeypatch):
    async def never(self, request):
        await asyncio.sleep(3600)

    names = [f"model-{n:03}" for n in range(100)]

    async def discover(self, key):
        return names

    monkeypatch.setattr(Destination, "discover", discover)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", never)
    # Scaled: each test's own limit, and the window that ends them all.
    monkeypatch.setattr(discovery, "CALL_SECONDS", 0.05)
    monkeypatch.setattr(api, "TEST_WINDOW", 0.4)
    started = time.monotonic()
    reply = admin.post(ROOT, json=dict(ADD, models=names))
    assert time.monotonic() - started < 3
    *each, last = lines(reply)
    assert sorted(line["id"] for line in each) == names
    assert all(r["code"] == "timeout" and r["message"] == MESSAGES["timeout"] for r in last["results"])
    assert last["id"] is None and admin.get(ROOT).json()["keys"] == []


def test_only_a_test_that_took_too_long_says_so(admin, monkeypatch):
    names = ["quick", "slow", "late"]
    _timed(monkeypatch, lambda name: {"quick": 0, "slow": 5, "late": 0}[name], names, fails=("quick",))
    monkeypatch.setattr(api, "AT_ONCE", 1, raising=False)
    monkeypatch.setattr(api, "TEST_WINDOW", 0.2)
    *each, last = lines(admin.post(ROOT, json=dict(ADD, models=names)))
    assert {r["id"]: r.get("code") for r in last["results"]} == {"quick": "model", "slow": "timeout", "late": "timeout"}


def test_lines_come_in_the_order_the_tests_end_and_the_last_in_the_order_chosen(admin, monkeypatch):
    names = ["a", "b", "c"]
    _timed(monkeypatch, lambda name: {"a": 0.3, "b": 0, "c": 0.15}[name], names)
    *each, last = lines(admin.post(ROOT, json=dict(ADD, models=names)))
    assert [line["id"] for line in each] == ["b", "c", "a"]
    assert [r["id"] for r in last["results"]] == names
    assert set(last) == {"id", "results", "added", "gone"}


def test_replacing_and_choosing_models_send_lines_too(admin, monkeypatch):
    names = ["a", "b", "c"]
    _timed(monkeypatch, 0, names, fails=("c",))
    added = lines(admin.post(ROOT, json=dict(ADD, models=["a"])))[-1]["id"]
    chosen = admin.put(f"{ROOT}/{added}/models", json={"models": names})
    *each, last = lines(chosen)
    assert sorted(line["id"] for line in each) == ["b", "c"]
    assert last == {"id": added, "results": [{"id": "b", "ok": True}, {"id": "c", "ok": False, "code": "model", "message": MESSAGES["model"]}], **NOBODY_NEW}
    assert admin.get(ROOT).json()["keys"][0]["models"] == ["a", "b"]
    replaced = admin.put(f"{ROOT}/{added}", json={"key": "another-key-for-testing-5678"})
    *each, last = lines(replaced)
    assert sorted(line["id"] for line in each) == ["a", "b"]
    assert last["replaced"] is True and last["id"] == added
    assert admin.get(ROOT).json()["keys"][0]["last_four"] == "5678"


@pytest.mark.parametrize("second", ["not_now", "timeout"])
def test_replacement_reports_each_saved_row_with_the_same_model_id(admin, remote, monkeypatch, second):
    actor = company.Actor("admin-1", "admin")
    where = address(load_providers(None).providers["openai"].address)
    entry = {"model": "gpt-4.1", "use": "langchain_openai:ChatOpenAI"}
    rows = [{"id": "gpt-4.1", "name": name, "entry": entry, "place": place} for place, name in enumerate(("fast", "long"))]
    key_id = asyncio.run(company.change(get_session_factory(), company.new_key("openai", where, actor, False), actor, "added", key=KEY, models=rows))
    calls = []

    async def probe(self, key, name):
        calls.append(name)
        if len(calls) == 2:
            if second == "timeout":
                await asyncio.Event().wait()
            raise ProbeError("not_now")

    monkeypatch.setattr(Destination, "test", probe)
    monkeypatch.setattr(api, "TEST_WINDOW", 0.2)
    *each, last = lines(admin.put(f"{ROOT}/{key_id}", json={"key": "another-key-for-testing-5678"}))
    assert calls == ["gpt-4.1", "gpt-4.1"]
    assert each == [{"id": "gpt-4.1", "ok": True}, {"id": "gpt-4.1", "ok": False, "code": second, "message": MESSAGES[second]}]
    assert last == {"id": key_id, "replaced": True, "results": each, **NOBODY_NEW}
    assert admin.get(ROOT).json()["keys"][0]["last_four"] == "5678"


@pytest.mark.asyncio
async def test_cancelling_a_batch_waits_for_probe_cleanup(monkeypatch):
    started = asyncio.Event()
    closed = asyncio.Event()

    async def probe(self, key, name):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            closed.set()

    monkeypatch.setattr(Destination, "test", probe)
    sent = []
    batch = asyncio.create_task(api._test(_destinations()["general"], KEY, IDS[:1], sent.append))
    await asyncio.wait_for(started.wait(), 2)
    batch.cancel()
    with pytest.raises(asyncio.CancelledError):
        await batch
    assert closed.is_set()
    assert sent == []


def test_a_save_that_fails_at_the_end_is_said_in_the_last_line(admin, remote, tmp_path):
    with sqlite3.connect(tmp_path / "gateway.db") as db:
        db.execute("CREATE TRIGGER fail_event BEFORE INSERT ON company_model_events BEGIN SELECT RAISE(ABORT, 'no event'); END")
        db.commit()
        reply = admin.post(ROOT, json=ADD)
        db.execute("DROP TRIGGER fail_event")
        db.commit()
    assert reply.status_code == 200
    last = lines(reply)[-1]
    assert last["id"] is None and last["code"] == "unavailable" and last["message"] == "The key store is unavailable."
    assert [r["ok"] for r in last["results"]] == [True, True]
    assert admin.get(ROOT).json()["keys"] == []


def test_a_key_of_a_hundred_models_counts_as_one_check_each_time(admin, monkeypatch):
    names = [f"model-{n:03}" for n in range(100)]
    _timed(monkeypatch, 0, names)
    monkeypatch.setattr(api, "_clock", lambda: 5000)
    added = lines(admin.post(ROOT, json=dict(ADD, models=names)))[-1]["id"]
    url = f"{ROOT}/{added}/models"
    # The add was the first check. Narrowing to one model tests nothing; choosing the hundred
    # again tests ninety-nine, and is one check each time.
    for _ in range(4):
        assert admin.put(url, json={"models": names[:1]}).status_code == 200
        chosen = admin.put(url, json={"models": names})
        assert chosen.status_code == 200, chosen.text
        assert len(lines(chosen)[-1]["results"]) == 99
    assert admin.put(url, json={"models": names[:1]}).status_code == 200
    refused = admin.put(url, json={"models": names})
    assert refused.status_code == 429 and refused.json()["detail"]["code"] == "busy"
    assert admin.get(ROOT).json()["keys"][0]["models"] == names[:1]


# Driving the Gateway's ASGI app in this event loop: a client that leaves sends
# ``http.disconnect``, and the work the request started is still here to be awaited.


async def _call(gateway, client, path, body, *, until, method="POST"):
    """Send *body* as *client* and disconnect once *until*(lines so far) is true."""
    # The cookies the client would send this request, as its own requests are sent.
    sent = client.build_request(method, path)
    headers = [(b"host", b"testserver"), (b"content-type", b"application/json"), (b"cookie", sent.headers["cookie"].encode())]
    headers += [(name.lower().encode(), value.encode()) for name, value in client.headers.items() if name.lower().startswith("x-")]
    raw = json.dumps(body).encode()
    got = []
    left = asyncio.Event()
    asked = False

    async def receive():
        nonlocal asked
        if not asked:
            asked = True
            return {"type": "http.request", "body": raw, "more_body": False}
        await left.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            assert message["status"] == 200
        if message["type"] == "http.response.body" and message.get("body"):
            got.extend(json.loads(line) for line in message["body"].decode().splitlines() if line)
            if until(got):
                left.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }
    await asyncio.wait_for(gateway(scope, receive, send), 10)
    return got


async def _settle():
    await asyncio.wait_for(asyncio.gather(*list(api._RUNNING), return_exceptions=True), 10)


async def _stored():
    sessions = get_session_factory()
    return await company.keys(sessions), await company.events(sessions)


@pytest.mark.asyncio
async def test_the_first_result_is_sent_before_the_last_test_begins(gateway, admin, monkeypatch):
    names = [f"model-{n}" for n in range(10)]
    # The first model answers in a twentieth of a second, the others in a third.
    seen = _timed(monkeypatch, lambda name: 0.05 if name == names[0] else 0.3, names)
    begun = []

    def first(got):
        if not begun:
            begun.append(list(seen["started"]))
        return False

    got = await _call(gateway, admin, ROOT, dict(ADD, models=names), until=first)
    await _settle()
    assert len(got) == 11
    assert names[-1] not in begun[0] and len(begun[0]) <= 10 - 1


@pytest.mark.asyncio
async def test_leaving_after_two_results_still_tests_the_rest_and_saves_once(gateway, admin, monkeypatch):
    names = [f"model-{n}" for n in range(10)]
    seen = _timed(monkeypatch, 0.1, names, fails=("model-9",))
    monkeypatch.setattr(api, "AT_ONCE", 1, raising=False)
    got = await _call(gateway, admin, ROOT, dict(ADD, models=names), until=lambda got: len(got) >= 2)
    assert len(got) < 11
    await _settle()
    assert seen["started"] == names
    keys, events = await _stored()
    (key,) = keys
    assert [m["id"] for m in key.models] == names[:-1]
    assert [e["action"] for e in events] == ["added"]


@pytest.mark.asyncio
async def test_confirmation_survives_departure_after_first_result(gateway, admin, monkeypatch):
    names = ["a", "b", "c"]
    _timed(monkeypatch, 0, names)
    initial = await _call(gateway, admin, ROOT, dict(ADD, models=names), until=lambda got: False)
    path = f"{ROOT}/{initial[-1]['id']}"
    new = "other-stand-in-key-4567"
    departed = asyncio.Event()
    seen = []

    async def probe(self, key, name):
        assert key == new
        seen.append(name)
        if name == "b":
            await departed.wait()

    monkeypatch.setattr(Destination, "test", probe)
    try:
        got = await _call(gateway, admin, path, {"key": new, "models": names[:2]}, method="PUT", until=lambda got: True)
    finally:
        departed.set()
        await _settle()
    assert got == [{"id": "a", "ok": True}]
    assert sorted(seen) == names[:2]
    (row,), events = await _stored()
    assert company.read_key(row, company.cipher()).key == new
    assert [m["id"] for m in row.models] == names[:2]
    assert [e["action"] for e in events] == ["replaced", "added"]


@pytest.mark.asyncio
async def test_shutdown_discards_unfinished_batch(gateway, admin, monkeypatch):
    names = [f"model-{n}" for n in range(10)]
    _timed(monkeypatch, 0.1, names)
    monkeypatch.setattr(api, "AT_ONCE", 1, raising=False)
    stopped = []

    def stop_after_two(got):
        if len(got) >= 2 and not stopped:
            stopped.append(asyncio.ensure_future(end_tasks(api.running())))
        return False

    await _call(gateway, admin, ROOT, dict(ADD, models=names), until=stop_after_two)
    await asyncio.gather(*stopped)
    assert not api._RUNNING
    assert await _stored() == ([], [])


def test_the_bundles_proxy_neither_compresses_nor_holds_the_lines():
    config = (REPO / "deploy/compose/nginx/nginx.conf").read_text(encoding="utf-8")
    types = config.split("gzip_types", 1)[1].split(";", 1)[0].split()
    assert "application/json" in types and "application/x-ndjson" not in types
    server = config.split("server {", 1)[1]
    # Set for the whole server, ahead of its first location.
    assert "\n        proxy_buffering off;" in server.split("\n        location ", 1)[0]
    catch_all = server.split("location /api/ {", 1)[1].split("\n        }\n", 1)[0]
    assert "proxy_buffering on" not in catch_all and "gzip on" not in catch_all


# Provider address differs from the stored endpoint.


@pytest.fixture
def moved(admin, remote, monkeypatch):
    providers = load_providers(None).providers
    monkeypatch.setattr(company, "catalogue", lambda config=None: providers)
    key_id = lines(admin.post(ROOT, json=ADD))[-1]["id"]
    providers["openai"].address = "https://moved.example/v1"
    return key_id


def test_reading_the_keys_marks_a_changed_address(admin, moved):
    (key,) = admin.get(ROOT).json()["keys"]
    assert key["address_changed"] is True and key["id"] == moved


@pytest.mark.parametrize("confirm", [False, True])
def test_omission_is_known_even_when_all_probe_slots_stay_busy(admin, monkeypatch, confirm):
    names = ["ok", *(f"slow{i}" for i in range(api.AT_ONCE)), "missing"]
    original = [*names, "extra"] if confirm else names
    _timed(monkeypatch, 0, original)
    key_id = lines(admin.post(ROOT, json=dict(ADD, models=original)))[-1]["id"]
    seen = _timed(monkeypatch, lambda name: 0 if name == "ok" else 3, names[:-1])
    monkeypatch.setattr(api, "TEST_WINDOW", 0.05)
    data = {"key": "fresh-stand-in-key-4321"}
    if confirm:
        data["models"] = names
    *sent, answer = lines(admin.put(f"{ROOT}/{key_id}", json=data))
    assert answer["replaced"] is False and answer["lost"] == ["missing"]
    assert answer["results"][-1]["code"] == "model"
    assert answer["results"][-1] in sent and len(sent) == len(names)
    assert answer["results"][0]["ok"]
    assert all(r["code"] == "timeout" for r in answer["results"][1:-1])
    assert "missing" not in seen["started"]
    (row,), events = asyncio.run(_stored())
    assert company.read_key(row, company.cipher()).key == KEY
    assert [m["id"] for m in row.models] == original and row.reached == original
    assert row.version == 1 and len(events) == 1


@pytest.mark.parametrize("missing", [False, True])
@pytest.mark.parametrize("legacy", [False, True])
def test_cached_choices_do_not_depend_on_a_live_destination(admin, remote, moved, monkeypatch, missing, legacy):
    if missing:
        company.catalogue().pop("openai")
    if legacy:

        async def clear_inventory():
            async with get_session_factory().begin() as db:
                row = await db.scalar(select(CompanyModelKey).where(CompanyModelKey.id == moved))
                row.reached = row.reached_at = None

        asyncio.run(clear_inventory())
    remote.clear()

    def forbidden(*args):
        pytest.fail("local read attempted a credential operation")

    monkeypatch.setattr(company, "read_key", forbidden)
    monkeypatch.setattr(company, "reserve_check", forbidden)
    response = admin.get(f"{ROOT}/{moved}/choices")
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    choices = response.json()["models"]
    assert [m["id"] for m in choices] == (IDS if legacy else IDS + ["skip", "narrow", "$SAMPLE_MODEL"])
    assert all(m["name"] is None and m["capabilities"] == {} for m in choices)
    assert not remote


def test_changed_endpoint_blocks_discovery_and_selection(admin, remote, moved):
    count = len(remote)
    for response in (admin.post(f"{ROOT}/{moved}/discover"), admin.put(f"{ROOT}/{moved}/models", json={"models": IDS[:1]})):
        assert response.status_code == 409
        assert response.json()["detail"] == {"code": "address_changed", "message": "The address of this model provider has changed. Enter the key again."}
    # The stand-in, wherever it answers, never sees the key saved for the old address.
    assert len(remote) == count
    (key,) = admin.get(ROOT).json()["keys"]
    assert key["models"] == IDS
    # Removing it and asking it first send nothing, and stay allowed.
    assert admin.put(f"{ROOT}/{moved}/first", json={"first": True}).status_code == 200
    assert admin.delete(f"{ROOT}/{moved}").status_code == 200


def test_key_storage_and_api_share_the_catalogue(admin, remote, moved):
    from deerflow.config import company_keys
    from deerflow.config.app_config import get_app_config

    # As at the start that follows a release with the new address.
    asyncio.run(company.load(get_session_factory(), get_app_config()))
    (held,) = company_keys.held().keys
    (key,) = admin.get(ROOT).json()["keys"]
    # What the chats are given and what the routes say agree.
    assert held.own_address is False and key["address_changed"] is True
    assert company.address_changed(next(r for r in asyncio.run(company.keys(get_session_factory()))), company.catalogue()) is True


def test_custom_endpoint_has_no_change_marker(admin, remote):
    data = {"key": KEY, "address": "https://sample.example/v1"}
    shown = [one["id"] for one in admin.post(f"{ROOT}/check", json=data).json()["companies"]]
    assert lines(admin.post(ROOT, json={**data, "models": IDS, "companies": shown}))[-1]["id"]
    (key,) = admin.get(ROOT).json()["keys"]
    assert key["address_changed"] is False
    assert admin.post(f"{ROOT}/{key['id']}/discover").status_code == 200
