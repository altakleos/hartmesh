"""Probes exercised end to end through real runs, with a model provider listening on a socket.

Runs are ``test_model_stand_ins``'s: the real worker, the lead agent's own
assembly and its model handler, and ``support.model_provider_stand_in``.
First, what the handler asks for after a person's call failed, with a
receiver that only records; then the Gateway's own receiver, registered as a
Gateway start does, sending each check on the runs' loop.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from concurrent.futures import Future
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from support.model_provider_stand_in import ANSWER, SENT_KEY, provider_message
from test_model_key_state_runs import store  # noqa: F401 -- fixture
from test_model_stand_ins import THREAD, content, invoke, key_of, lead_graph, listed_to, places, run, stored, streamed  # noqa: F401 -- fixtures
from test_model_switch_middleware import LIMIT_SIGN, MARKER, REFUSAL_SIGN
from test_worker_stream_subgraph_namespace import _RecordingStreamBridge

from app.gateway.provider_keys import key_states as state_store
from deerflow.config import key_states
from deerflow.config.app_config import get_app_config
from deerflow.config.company_keys import CompanyKey, KeyRef
from deerflow.models.call_failures import UNANSWERED
from deerflow.runtime import RunManager
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.runtime.runs import worker

GONE_SIGN = {"status": 404, "body": provider_message(MARKER, code="model_retired")}
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
SHARED = "shared-provider-key"
ROWS = [f"r{n}" for n in range(1, 8)]


@pytest.fixture(autouse=True)
def _clean():
    key_states.forget_states()
    key_states.reset_check_receiver()
    yield
    key_states.reset_check_receiver()
    key_states.forget_states()


@pytest.fixture
def asked():
    """A receiver that records what it is asked and sends nothing."""
    targets = []

    def receive(target):
        targets.append(target)
        return Future()

    key_states.set_check_receiver(receive)
    return targets


# ── what a person's failed call asks for ──────────────────────────────────────


@pytest.mark.parametrize(("sign", "kind", "model"), [(LIMIT_SIGN, "at_limit", None), (REFUSAL_SIGN, "refused", None), (GONE_SIGN, "gone", "model-signed")])
def test_a_sign_switches_the_run_and_asks_for_a_check_of_the_same(places, asked, sign, kind, model):  # noqa: F811
    places.configure(places.row("signed", provider="signed"), places.row("plain"), settings={"signed": "SIGNED_KEY", "plain": "PLAIN_KEY"})
    places.stand_in.fail(key_of("signed"), **sign)

    ran = run(places, "signed")

    assert content(ran.last) == ANSWER
    (target,) = asked
    assert (target.key, target.model, target.entry, target.row, target.purpose, target.kind) == (KeyRef("provider", "SIGNED_KEY"), "model-signed", "signed", "signed", "confirm", kind)
    # The configuration the failed call was built from goes with it: the key's value is read there.
    assert target.config.get_model_config("signed").model_extra["api_key"] == key_of("signed")


def test_an_unsigned_403_does_not_switch_and_asks_for_a_check_that_can_only_note_the_key(places, asked):  # noqa: F811
    places.configure(places.row("plain"), places.row("other"), settings={"plain": "PLAIN_KEY", "other": "OTHER_KEY"})
    places.stand_in.fail(key_of("plain"), status=403, body=provider_message(MARKER))

    ran = run(places, "plain")

    assert content(ran.last) == UNANSWERED
    assert places.stand_in.keys_asked() == [key_of("plain")]
    (target,) = asked
    assert (target.key, target.model, target.purpose, target.kind) == (KeyRef("provider", "PLAIN_KEY"), "model-plain", "unsigned", None)


def test_a_rejected_message_asks_for_no_check(places, asked):  # noqa: F811
    places.configure(places.row("plain"), places.row("other"), settings={"plain": "PLAIN_KEY", "other": "OTHER_KEY"})
    places.stand_in.fail(key_of("plain"), status=400, body=provider_message(MARKER))

    run(places, "plain")

    assert asked == []


def test_a_model_given_up_after_its_retries_asks_for_a_check_of_not_answering(places, asked):  # noqa: F811
    places.configure(places.row("plain"), places.row("other"), retries=3, settings={"plain": "PLAIN_KEY", "other": "OTHER_KEY"})
    places.stand_in.fail(key_of("plain"), status=503, body=provider_message(MARKER))

    ran = run(places, "plain")

    assert content(ran.last) == ANSWER
    assert places.stand_in.keys_asked().count(key_of("plain")) == 3
    # One request, once DeerFlow gave the model up; none for each attempt.
    (target,) = asked
    assert (target.key, target.model, target.kind, target.purpose) == (KeyRef("provider", "PLAIN_KEY"), "model-plain", "not_answering", "confirm")


def test_the_last_place_given_up_asks_too(places, asked):  # noqa: F811
    places.configure(places.row("plain"), retries=2, settings={"plain": "PLAIN_KEY"})
    places.stand_in.fail(key_of("plain"), status=503, body=provider_message(MARKER))

    ran = run(places, "plain")

    assert content(ran.last) == UNANSWERED
    assert [(t.key, t.kind) for t in asked] == [(KeyRef("provider", "PLAIN_KEY"), "not_answering")]


def test_a_synchronous_invoke_requests_the_probe_from_its_thread(places, asked):  # noqa: F811
    places.configure(places.row("signed", provider="signed"), places.row("plain"), settings={"signed": "SIGNED_KEY", "plain": "PLAIN_KEY"})
    places.stand_in.fail(key_of("signed"), **LIMIT_SIGN)

    state = invoke(places, "signed", run_id="run-sync-check")

    assert state["messages"][-1].content == ANSWER
    assert [(t.key, t.kind) for t in asked] == [(KeyRef("provider", "SIGNED_KEY"), "at_limit")]


def test_a_sign_on_a_key_already_held_in_that_state_asks_for_no_check(places, asked, monkeypatch):  # noqa: F811
    """The run was built before another run's check set the key aside; its own failure then asks for nothing more."""
    from deerflow.config.key_states import KeyState

    places.configure(places.row("signed", provider="signed"), places.row("plain"), settings={"signed": "SIGNED_KEY", "plain": "PLAIN_KEY"})
    places.stand_in.fail(key_of("signed"), **LIMIT_SIGN)
    rule = places.stand_in._rule
    now = datetime.now(UTC)
    began = KeyState(key=KeyRef("provider", "SIGNED_KEY"), model=None, kind="at_limit", provider="signed", began_at=now, wait=10, due_at=now + timedelta(minutes=10))

    def held_meanwhile(key, model):
        if key == key_of("signed"):
            key_states.hold_states([began], version=1)
        return rule(key, model)

    monkeypatch.setattr(places.stand_in, "_rule", held_meanwhile)

    ran = run(places, "signed")

    assert content(ran.last) == ANSWER
    assert asked == []


def test_a_row_in_a_state_asks_for_nothing_when_it_is_passed_over(places, asked):  # noqa: F811
    from datetime import UTC, datetime, timedelta

    from deerflow.config.key_states import KeyState

    places.configure(places.row("plain"), places.row("other"), settings={"plain": "PLAIN_KEY", "other": "OTHER_KEY"})
    now = datetime.now(UTC)
    key_states.hold_states([KeyState(key=KeyRef("provider", "PLAIN_KEY"), model=None, kind="at_limit", provider="plain", began_at=now, wait=10, due_at=now + timedelta(minutes=10))], version=1)

    ran = run(places, "plain")

    assert content(ran.last) == ANSWER and places.stand_in.keys_asked() == [key_of("other")]
    assert asked == []


# ── the Gateway's receiver ────────────────────────────────────────────────────


@pytest.fixture
def at(monkeypatch):
    """The wall clock states and checks are timed by."""
    moment = [NOW]
    monkeypatch.setattr(key_states, "clock", lambda: moment[0])

    def set_to(value: datetime) -> None:
        moment[0] = value

    return set_to


@pytest.fixture
def checks(places, store):  # noqa: F811
    """The Gateway's receiver as its start registers it: each check goes to the loop runs are served on."""
    from app.gateway.provider_keys import model_checks

    model_checks.register(places.loop)

    def settle() -> None:
        async def drain() -> None:
            while pending := key_states.checks_in_flight():
                await asyncio.wait([asyncio.wrap_future(future) for future in pending], timeout=60)

        places.loop.run_until_complete(drain())

    try:
        yield SimpleNamespace(settle=settle, module=model_checks)
    finally:
        model_checks.unregister()


def is_check(call) -> bool:
    from app.gateway.provider_keys.model_checks import MESSAGE

    return any(isinstance(message, dict) and message.get("content") == MESSAGE for message in call.body.get("messages", []))


def checked(places) -> list[str]:  # noqa: F811
    """Keys used by probe calls, in arrival order."""
    return [call.key for call in places.stand_in.calls if is_check(call)]


def sent(places) -> list[str]:  # noqa: F811
    """The keys people's messages called with, in order."""
    return [call.key for call in places.stand_in.calls if not is_check(call)]


def held(subject: KeyRef, model: str | None = None):
    return key_states.held_states().by_subject.get((subject, model))


def logged(caplog) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.name in (state_store.__name__, "app.gateway.provider_keys.model_checks")]


def run_many(places, name: str, count: int, *, within: float = 120):  # noqa: F811
    """*count* runs of *name* through the worker at once; the last message of each."""

    async def one(index: int):
        bridge = _RecordingStreamBridge()
        manager = RunManager()
        record = await manager.create(f"{THREAD}-{index}")
        await worker.run_agent(
            bridge,
            manager,
            record,
            ctx=worker.RunContext(checkpointer=InMemorySaver(), event_store=MemoryRunEventStore()),
            agent_factory=factory,
            graph_input={"messages": [HumanMessage(content="hello")]},
            config={"configurable": {"thread_id": f"{THREAD}-{index}", "model_name": name}},
            stream_modes=["values"],
            stream_subgraphs=False,
        )
        values = [payload for event, payload in bridge.published if event == "values"]
        return values[-1]["messages"][-1] if values else None

    factory = lead_graph(places.monkeypatch)

    async def all_of_them():
        return await asyncio.gather(*(one(index) for index in range(count)))

    return places.loop.run_until_complete(asyncio.wait_for(all_of_them(), within))


def with_company_key(places, **row):  # noqa: F811
    """One row at the signed provider on its setting's key, plus a company key serving that row's model."""
    places.configure(places.row("signed", provider="signed", **row), places.row("plain"), settings={"signed": "SIGNED_KEY", "plain": "PLAIN_KEY"})
    places.hold(CompanyKey(id="co", sequence=1, provider="signed", address=places.stand_in.base_url(), key="co-company-key", models=("model-signed",)))


SIGNED = KeyRef("provider", "SIGNED_KEY")


def test_a_company_key_answers_for_that_model_too_while_the_probe_opens_the_entry(places, checks, at, caplog):  # noqa: F811
    """The row allows its client two retries, and the stand-in's 429 carries no retry header."""
    with_company_key(places, max_retries=2)
    places.stand_in.fail(key_of("signed"), **LIMIT_SIGN)

    with caplog.at_level(logging.INFO):
        ran = run(places, "signed")
        checks.settle()

    assert content(ran.last) == ANSWER
    assert sent(places) == [key_of("signed"), "co-company-key"]
    assert checked(places) == [key_of("signed")]
    # Nothing in what the person is streamed or can list.
    assert streamed(ran, "llm.stand_in") == [] and stored(ran, "llm.stand_in") == []
    told = json.dumps(listed_to(ran, "user"))
    assert MARKER not in told and key_of("signed") not in told
    state = held(SIGNED)
    assert (state.kind, state.began_at, state.checked_at) == ("at_limit", NOW, NOW)
    assert any("began" in line and "SIGNED_KEY" in line and "at_limit" in line for line in logged(caplog))


def test_a_rejected_key_moves_the_run_on_and_its_probe_opens_the_entry(places, checks, at):  # noqa: F811
    with_company_key(places)
    places.stand_in.fail(key_of("signed"), **REFUSAL_SIGN)

    ran = run(places, "signed")
    checks.settle()

    assert content(ran.last) == ANSWER
    assert sent(places) == [key_of("signed"), "co-company-key"]
    assert held(SIGNED).kind == "refused"


def test_an_unsigned_403_sets_no_state_and_its_check_notes_the_key(places, checks, at, caplog):  # noqa: F811
    with_company_key(places)
    places.stand_in.fail(key_of("signed"), status=403, body=provider_message(MARKER, code="forbidden_here"))

    with caplog.at_level(logging.INFO):
        ran = run(places, "signed")
        checks.settle()

    assert content(ran.last) == UNANSWERED
    # The person's call, then one check of that model with that key.
    assert sent(places) == [key_of("signed")] and checked(places) == [key_of("signed")]
    # A note is no state: nothing is set aside, and the next message asks the key as before.
    assert key_states.held_states().by_subject == {}
    assert key_states.noted() == {SIGNED}
    (note,) = asyncio.run(_notes())
    assert (note.key_ref, note.status, note.code, note.model) == ("SIGNED_KEY", 403, "forbidden_here", "model-signed")
    assert note.began_at.replace(tzinfo=UTC) == NOW
    told = "\n".join(logged(caplog))
    assert "refuses, reason unknown" in told and MARKER not in told and key_of("signed") not in told
    places.stand_in.calls.clear()
    assert content(run(places, "signed").last) == UNANSWERED
    checks.settle()
    # Within ten minutes, no second check for the key.
    assert sent(places) == [key_of("signed")] and checked(places) == []


async def _notes():
    from sqlalchemy import select

    from deerflow.persistence.engine import get_session_factory
    from deerflow.persistence.model_key_states import ModelKeyNote

    async with get_session_factory()() as db:
        return list(await db.scalars(select(ModelKeyNote)))


def test_an_unsigned_refusal_its_check_gets_an_answer_to_notes_nothing(places, checks, at):  # noqa: F811
    with_company_key(places)
    places.stand_in.fail(key_of("signed"), times=1, status=403, body=provider_message(MARKER))

    run(places, "signed")
    checks.settle()

    assert checked(places) == [key_of("signed")]
    assert asyncio.run(_notes()) == [] and key_states.noted() == frozenset()


def test_a_reply_through_a_noted_key_clears_its_note(places, checks, at, caplog):  # noqa: F811
    with_company_key(places)
    places.stand_in.fail(key_of("signed"), status=403, body=provider_message(MARKER))
    run(places, "signed")
    checks.settle()
    assert key_states.noted() == {SIGNED}

    places.stand_in.answer(key_of("signed"))
    with caplog.at_level(logging.INFO):
        assert content(run(places, "signed").last) == ANSWER
        checks.settle()

    assert asyncio.run(_notes()) == [] and key_states.noted() == frozenset()
    assert any("note ended" in line and "SIGNED_KEY" in line for line in logged(caplog))


def test_a_sign_the_check_does_not_meet_begins_nothing(places, checks, at):  # noqa: F811
    with_company_key(places)
    places.stand_in.fail(key_of("signed"), times=1, **LIMIT_SIGN)

    ran = run(places, "signed")
    checks.settle()

    assert content(ran.last) == ANSWER
    assert checked(places) == [key_of("signed")]
    assert key_states.held_states().by_subject == {}
    assert asyncio.run(_events(state_store)) == []


async def _events(_module):
    from sqlalchemy import select

    from deerflow.persistence.engine import get_session_factory
    from deerflow.persistence.model_key_states import ModelKeyStateEvent

    async with get_session_factory()() as db:
        return [(event.action, event.kind) for event in await db.scalars(select(ModelKeyStateEvent).order_by(ModelKeyStateEvent.id))]


def test_a_check_that_meets_another_kind_begins_nothing(places, checks, at):  # noqa: F811
    with_company_key(places)
    places.stand_in.fail(key_of("signed"), times=1, **LIMIT_SIGN)
    places.stand_in.fail(key_of("signed"), **REFUSAL_SIGN)

    run(places, "signed")
    checks.settle()

    assert key_states.held_states().by_subject == {}


def test_while_a_state_lasts_no_message_calls_its_key_and_after_its_time_one_check_ends_it(places, checks, at, caplog):  # noqa: F811
    with_company_key(places)
    places.stand_in.fail(key_of("signed"), **LIMIT_SIGN)
    run(places, "signed")
    checks.settle()
    assert held(SIGNED) is not None
    places.stand_in.calls.clear()

    # While it lasts: the company key answers, the provider's key is never called, nothing is checked.
    for _ in range(3):
        assert content(run(places, "signed").last) == ANSWER
    checks.settle()
    assert places.stand_in.keys_asked() == ["co-company-key"] * 3

    # Quota raised, ten minutes later: thirty concurrent messages produce a single probe.
    places.stand_in.answer(key_of("signed"))
    at(NOW + timedelta(minutes=10))
    places.stand_in.calls.clear()
    with caplog.at_level(logging.INFO):
        answers = run_many(places, "signed", 30)
        checks.settle()
    assert all(content(message) == ANSWER for message in answers)
    assert checked(places) == [key_of("signed")]
    assert held(SIGNED) is None
    assert any("ended" in line and "SIGNED_KEY" in line for line in logged(caplog))
    # The next message goes to the provider's key first again.
    places.stand_in.calls.clear()
    run(places, "signed")
    assert sent(places) == [key_of("signed")]


def test_an_idle_installation_sends_no_probe_even_days_later(places, checks, at):  # noqa: F811
    with_company_key(places)
    places.stand_in.fail(key_of("signed"), **LIMIT_SIGN)
    run(places, "signed")
    checks.settle()
    places.stand_in.calls.clear()

    at(NOW + timedelta(days=3))
    places.loop.run_until_complete(asyncio.sleep(0.3))

    assert places.stand_in.calls == [] and held(SIGNED) is not None


def test_repeated_failed_probes_grow_the_pause_to_its_cap(places, checks, at):  # noqa: F811
    places.configure(places.row("plain"), places.row("other"), settings={"plain": "PLAIN_KEY", "other": "OTHER_KEY"})
    places.stand_in.fail(key_of("plain"), status=503, body=provider_message(MARKER))
    run(places, "plain")
    checks.settle()
    state = held(KeyRef("provider", "PLAIN_KEY"), "model-plain")
    assert state.kind == "not_answering"

    waits = [state.wait]
    moment = NOW
    for _ in range(4):
        moment = state.due_at
        at(moment)
        run(places, "plain")
        checks.settle()
        state = held(KeyRef("provider", "PLAIN_KEY"), "model-plain")
        waits.append(int((state.due_at - moment).total_seconds() // 60))
    assert waits == [2, 4, 8, 15, 15]
    assert checked(places).count(key_of("plain")) == 5


def test_a_silent_check_ends_at_its_own_limit_whatever_the_row_allows(places, checks, at, monkeypatch):  # noqa: F811
    monkeypatch.setattr(checks.module, "CHECK_SECONDS", 0.5)
    with_company_key(places, timeout=600)
    places.stand_in.fail(key_of("signed"), times=1, **LIMIT_SIGN)
    places.stand_in.silent(key_of("signed"))

    run(places, "signed")
    begun = time.monotonic()
    checks.settle()

    # One call, given up at the check's own limit, not at the row's ten minutes.
    assert checked(places) == [key_of("signed")]
    assert time.monotonic() - begun < 5
    # Silence is not a reached limit: no state begins.
    assert held(SIGNED) is None


# ── one key behind every listed row ───────────────────────────────────────────


@pytest.fixture
def seven_rows(places):  # noqa: F811
    places.configure(*(places.row(name, provider="signed", api_key=SHARED) for name in ROWS), settings={name: "SHARED_KEY" for name in ROWS}, title={"enabled": True, "model_name": "r1"})
    return places


def test_every_row_behind_one_used_up_key(seven_rows, checks, at, monkeypatch):
    from test_company_keys import models_route

    places = seven_rows  # noqa: F811
    with models_route(monkeypatch) as gateway:
        listed_before = gateway.get("/api/models").json()["models"]
    assert [model["answering"] for model in listed_before] == [True] * len(ROWS)
    places.stand_in.fail(SHARED, **LIMIT_SIGN)

    # The message calls once and one probe follows, not seven of each.
    ran = run(places, "r1")
    checks.settle()
    assert content(ran.last) == UNANSWERED
    assert sent(places) == [SHARED] and checked(places) == [SHARED]
    assert held(KeyRef("provider", "SHARED_KEY")).kind == "at_limit"

    # The next message is told at once, and nothing is sent; nor for a title.
    places.stand_in.calls.clear()
    assert content(run(places, "r4").last) == UNANSWERED
    checks.settle()
    from deerflow.agents.middlewares.title_middleware import TitleMiddleware

    title = places.loop.run_until_complete(TitleMiddleware(app_config=get_app_config())._agenerate_title_result({"messages": [HumanMessage(content="Plan it")]}))
    assert title is not None
    assert places.stand_in.calls == []
    with models_route(monkeypatch) as gateway:
        assert gateway.get("/api/models").json()["models"] == [{**model, "answering": False} for model in listed_before]

    # Quota back, pause over: the next message holds for a single probe, then gets its reply.
    # The probe's answer starts a second late: a message that did not wait would be told it cannot be answered.
    places.stand_in.answer(SHARED, first_after=1.0)
    at(NOW + timedelta(minutes=10))
    ran = run(places, "r2")
    assert content(ran.last) == ANSWER
    assert checked(places) == [SHARED] and sent(places) == [SHARED]
    assert held(KeyRef("provider", "SHARED_KEY")) is None
    with models_route(monkeypatch) as gateway:
        assert gateway.get("/api/models").json()["models"] == listed_before


def _at_limit_again(places, checks, at, moment):  # noqa: F811
    places.stand_in.fail(SHARED, **LIMIT_SIGN)
    at(moment)
    run(places, "r1")
    checks.settle()
    assert held(KeyRef("provider", "SHARED_KEY")) is not None
    places.stand_in.calls.clear()


def test_thirty_messages_at_once_wait_for_one_check_and_are_answered(seven_rows, checks, at):
    places = seven_rows  # noqa: F811
    _at_limit_again(places, checks, at, NOW)
    # A second before the probe's answer starts: messages that did not wait for it would be told they cannot be answered.
    places.stand_in.answer(SHARED, first_after=1.0)
    at(NOW + timedelta(minutes=10))

    answers = run_many(places, "r3", 30)
    checks.settle()

    assert [content(message) for message in answers] == [ANSWER] * 30
    assert checked(places) == [SHARED]


def test_a_key_still_used_up_gives_every_waiting_message_the_fixed_reply(seven_rows, slow_checks, at, monkeypatch):
    import time

    places, checks = seven_rows, slow_checks  # noqa: F811
    _at_limit_again(places, checks, at, NOW)
    at(NOW + timedelta(minutes=10))
    landed: list[float] = []
    held_until: list[float] = []
    send, wait_for_checks = checks.module.send, worker._checked_before_run

    async def timed_send(target, **kwargs):
        outcome = await send(target, **kwargs)
        landed.append(time.monotonic())
        return outcome

    async def timed_wait(ctx, config):
        done = await wait_for_checks(ctx, config)
        held_until.append(time.monotonic())
        return done

    monkeypatch.setattr(checks.module, "send", timed_send)
    monkeypatch.setattr(worker, "_checked_before_run", timed_wait)

    answers = run_many(places, "r3", 30)
    # Each message held until the slow check had landed, and the pause it doubled is held by then.
    assert len(landed) == 1 and len(held_until) == 30 and min(held_until) >= landed[0]
    state = held(KeyRef("provider", "SHARED_KEY"))
    assert (state.wait, state.due_at) == (20, NOW + timedelta(minutes=30))
    checks.settle()

    assert [content(message) for message in answers] == [UNANSWERED] * 30
    assert checked(places) == [SHARED] and sent(places) == []


def test_a_silent_recheck_of_a_used_up_key_counts_as_the_same_and_sets_no_model_aside(seven_rows, checks, at, monkeypatch):
    places = seven_rows  # noqa: F811
    monkeypatch.setattr(checks.module, "CHECK_SECONDS", 0.5)
    shared = KeyRef("provider", "SHARED_KEY")
    _at_limit_again(places, checks, at, NOW)
    at(NOW + timedelta(minutes=10))
    run(places, "r1")
    checks.settle()
    assert held(shared).wait == 20
    places.stand_in.calls.clear()

    # The next recheck meets silence; the key still answers 429 with its sign after that.
    places.stand_in.silent(SHARED, times=1)
    at(held(shared).due_at)
    assert content(run(places, "r2").last) == UNANSWERED
    checks.settle()

    state = held(shared)
    assert (state.kind, state.wait) == ("at_limit", 40)
    assert [subject for subject in key_states.held_states().by_subject if subject[1] is not None] == []
    for name in ("r3", "r4"):
        assert content(run(places, name).last) == UNANSWERED
    checks.settle()
    assert checked(places) == [SHARED] and sent(places) == []


def test_a_used_up_key_whose_checked_model_was_withdrawn_comes_back_for_the_others(seven_rows, checks, at):
    """Quota back, but the model the recheck goes to is withdrawn: a signed answer about that model, not about the key."""
    places = seven_rows  # noqa: F811
    shared = KeyRef("provider", "SHARED_KEY")
    _at_limit_again(places, checks, at, NOW)
    places.stand_in.answer(SHARED)
    places.stand_in.fail(SHARED, "model-r1", **GONE_SIGN)
    at(held(shared).due_at)

    ran = run(places, "r1")
    checks.settle()

    # The key's state ends; only the withdrawn model is set aside, and a stand-in replies.
    assert held(shared) is None
    assert held(shared, "model-r1").kind == "gone"
    assert content(ran.last) == ANSWER
    assert checked(places) == [SHARED] and len(sent(places)) == 1
    places.stand_in.calls.clear()
    for name in ("r1", "r2"):
        assert content(run(places, name).last) == ANSWER
    checks.settle()
    assert checked(places) == [] and len(sent(places)) == 2


def test_a_stopped_message_leaves_the_check_the_others_wait_for(seven_rows, checks, at, gateway_runs):
    from test_run_origin import _body, _internal_request

    from app.gateway.services import start_run
    from deerflow.runtime import RunStatus

    places, app = seven_rows, gateway_runs  # noqa: F811
    _at_limit_again(places, checks, at, NOW)
    # The check's answer starts after a second: both messages are waiting for it when one is stopped.
    places.stand_in.answer(SHARED, first_after=1.0)
    at(NOW + timedelta(minutes=10))

    async def both():
        stopped = await start_run(_body(), "stopped-thread", _internal_request(app))
        kept = await start_run(_body(), "kept-thread", _internal_request(app))
        # However loaded the machine, stop only once the check is out.
        deadline = time.monotonic() + 10
        while not key_states.checks_in_flight():
            assert time.monotonic() < deadline, "no check started within 10 s"
            await asyncio.sleep(0.02)
        assert len(key_states.checks_in_flight()) == 1
        await app.state.run_manager.cancel(stopped.run_id)
        await asyncio.gather(stopped.task, kept.task, return_exceptions=True)
        return stopped, kept, await last_answer(app, "kept-thread")

    stopped, kept, answer = places.loop.run_until_complete(asyncio.wait_for(both(), 60))
    checks.settle()

    assert stopped.status == RunStatus.interrupted
    assert kept.status == RunStatus.success and answer == ANSWER
    # One check, run to its end although a message waiting for it was stopped; it ended the state.
    assert checked(places) == [SHARED]
    assert held(KeyRef("provider", "SHARED_KEY")) is None


# ── what the stand-in's words become ──────────────────────────────────────────


def test_the_checks_log_holds_the_status_and_code_and_neither_the_providers_words_nor_the_key(places, checks, at, caplog):  # noqa: F811
    with_company_key(places)
    places.stand_in.fail(key_of("signed"), **LIMIT_SIGN)

    with caplog.at_level(logging.DEBUG):
        run(places, "signed")
        checks.settle()

    (line,) = [record.getMessage() for record in caplog.records if record.name == "app.gateway.provider_keys.model_checks"]
    assert "429" in line and "spend_limit_reached" in line and "SIGNED_KEY" in line
    checks_text = "\n".join(logged(caplog))
    assert MARKER not in checks_text and key_of("signed") not in checks_text and SENT_KEY not in checks_text


def test_the_checks_client_makes_one_attempt_within_the_checks_own_timeout(places, monkeypatch):  # noqa: F811
    from app.gateway.provider_keys import model_checks

    with_company_key(places, max_retries=2, timeout=600)
    config = get_app_config()
    target = key_states.CheckTarget(key=SIGNED, model="model-signed", entry="signed", row="signed", purpose="due", kind="at_limit", config=config.without_states())

    client, _ = model_checks._client(target)

    assert client.max_retries == 0
    assert client.request_timeout == model_checks.CHECK_SECONDS


# ── through the Gateway's own run context ─────────────────────────────────────


def gateway_factory(places):  # noqa: F811
    """The lead agent's assembly built from the configuration the worker passes, as the Gateway's factory is."""
    from langchain.agents import create_agent

    import deerflow.tools as tools_module
    from deerflow.agents.lead_agent import agent as lead_agent_module
    from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware

    built: dict = {}
    places.monkeypatch.setattr(tools_module, "get_available_tools", lambda **kwargs: [])

    def factory(config, app_config=None):
        assert app_config is not None
        # Set at each build: ``run`` sets its own for the runs between.
        places.monkeypatch.setattr(lead_agent_module, "create_agent", lambda **kwargs: built.update(kwargs) or kwargs)
        lead_agent_module._make_lead_agent(config, app_config=app_config)
        (handler,) = [middleware for middleware in built["middleware"] if isinstance(middleware, LLMErrorHandlingMiddleware)]
        return create_agent(model=built["model"], tools=[], middleware=[handler], context_schema=dict)

    return factory


def test_a_state_another_process_ended_is_left_from_the_next_run_built_with_the_gateways_configuration(places, checks, at, store, tmp_path):  # noqa: F811
    """``cn models check`` writes the store alone; the run's admission reads it, and the run is built without the state."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.gateway.deps import _run_admission_hook

    with_company_key(places)
    places.loop.run_until_complete(state_store.begin(store, get_app_config(), SIGNED, "at_limit", provider="signed"))
    engine = create_engine(f"sqlite:///{tmp_path}/gateway.db")
    try:
        with sessionmaker(engine).begin() as session:
            assert state_store.end_now(session, SIGNED, by="operator") is not None
    finally:
        engine.dispose()
    assert held(SIGNED) is not None
    saver = InMemorySaver()
    bridge = _RecordingStreamBridge()

    async def go():
        manager = RunManager()
        record = await manager.create(THREAD)
        await worker.run_agent(
            bridge,
            manager,
            record,
            # The configuration a run context takes before admission: the state is still in it.
            ctx=worker.RunContext(checkpointer=saver, event_store=MemoryRunEventStore(), app_config=get_app_config(), on_run_admitted=_run_admission_hook(checkpointer=saver)),
            agent_factory=gateway_factory(places),
            graph_input={"messages": [HumanMessage(content="hello")]},
            config={"configurable": {"thread_id": THREAD, "model_name": "signed"}},
            stream_modes=["values"],
            stream_subgraphs=False,
        )

    places.loop.run_until_complete(asyncio.wait_for(go(), 60))

    assert held(SIGNED) is None
    assert sent(places) == [key_of("signed")]


@pytest.fixture
def gateway_runs(places, store):  # noqa: F811
    """Runs started as the Gateway starts them (``start_run``, ``get_run_context``), on the runs' loop."""
    from unittest.mock import AsyncMock

    from fastapi import FastAPI
    from langgraph.store.memory import InMemoryStore
    from test_run_origin import _USER

    from app.gateway.extension_agent_runs import GatewayAgentRunsHost
    from deerflow.persistence.run import RunRepository
    from deerflow.persistence.thread_meta.memory import MemoryThreadMetaStore
    from deerflow.runtime.stream_bridge.memory import MemoryStreamBridge

    app = FastAPI()
    state = app.state
    state.checkpointer = InMemorySaver()
    state.store = InMemoryStore()
    state.thread_store = MemoryThreadMetaStore(state.store)
    state.run_store = RunRepository(store)
    state.run_manager = RunManager(store=state.run_store)
    state.run_event_store = MemoryRunEventStore()
    state.stream_bridge = MemoryStreamBridge()
    factory = gateway_factory(places)
    places.monkeypatch.setattr("app.gateway.services.resolve_agent_factory", lambda _: factory)
    places.monkeypatch.setattr("app.gateway.services.get_local_provider", lambda: SimpleNamespace(get_user=AsyncMock(return_value=_USER)))
    host = GatewayAgentRunsHost(app, load_user=AsyncMock(return_value=_USER))
    state.agent_runs_host = host
    try:
        yield app
    finally:
        host.close()
        places.loop.run_until_complete(state.run_manager.shutdown())


def last_answer(app, thread_id: str) -> str:
    async def read():
        saved = await app.state.checkpointer.aget_tuple({"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})
        return content(saved.checkpoint["channel_values"]["messages"][-1])

    return read()


@pytest.fixture
def slow_checks(checks, monkeypatch):
    """Each check takes half a second before it is sent: a message that did not wait for one ends before it lands."""
    send = checks.module.send

    async def slow(target, **kwargs):
        await asyncio.sleep(0.5)
        return await send(target, **kwargs)

    monkeypatch.setattr(checks.module, "send", slow)
    return checks


def scheduled_answer(app, thread_id: str):
    from test_run_origin import OWNER

    from app.gateway.services import launch_scheduled_thread_run

    async def scheduled():
        result = await launch_scheduled_thread_run(
            app=app, thread_id=thread_id, assistant_id="lead_agent", prompt="the weekly report", owner_user_id=OWNER, metadata={"scheduled_task_id": "task-1", "scheduled_task_run_id": "occurrence-1", "scheduled_trigger": "manual"}
        )
        await (await app.state.run_manager.get(result["run_id"])).task
        return await last_answer(app, thread_id)

    return scheduled()


def chat_app_answer(app, thread_id: str):
    from test_run_origin import _body, _internal_request, _start

    from deerflow.runtime.run_origin import DEERFLOW_ORIGIN_KEY

    async def chat_app():
        body = _body(metadata={DEERFLOW_ORIGIN_KEY: {"kind": "im_channel", "provider": "slack"}})
        await _start(app, _internal_request(app), body, thread_id)
        return await last_answer(app, thread_id)

    return chat_app()


def test_a_scheduled_run_waits_for_the_due_check_and_gets_the_sentence_when_it_fails(seven_rows, slow_checks, at, gateway_runs):
    places, app, checks = seven_rows, gateway_runs, slow_checks  # noqa: F811
    _at_limit_again(places, checks, at, NOW)
    first = held(KeyRef("provider", "SHARED_KEY")).wait
    at(NOW + timedelta(minutes=10))

    # Still at its limit: the scheduled run is told so, after one check.
    assert places.loop.run_until_complete(asyncio.wait_for(scheduled_answer(app, "scheduled-thread"), 60)) == UNANSWERED
    # The run ended after the check had landed: the pause has already doubled.
    assert checked(places) == [SHARED] and sent(places) == []
    assert held(KeyRef("provider", "SHARED_KEY")).wait == first * 2


def test_a_scheduled_run_waits_for_the_due_check_and_is_answered_when_it_works(seven_rows, checks, at, gateway_runs):
    places, app = seven_rows, gateway_runs  # noqa: F811
    _at_limit_again(places, checks, at, NOW)
    # The probe's answer starts a second late: a run that did not wait would be told it cannot be answered.
    places.stand_in.answer(SHARED, first_after=1.0)
    at(NOW + timedelta(minutes=10))

    assert places.loop.run_until_complete(asyncio.wait_for(scheduled_answer(app, "scheduled-works-thread"), 60)) == ANSWER
    assert checked(places) == [SHARED] and sent(places) == [SHARED]
    assert held(KeyRef("provider", "SHARED_KEY")) is None


def test_a_chat_apps_message_waits_for_the_due_check_and_is_answered_when_it_works(seven_rows, checks, at, gateway_runs):
    places, app = seven_rows, gateway_runs  # noqa: F811
    _at_limit_again(places, checks, at, NOW)
    # Quota back and the pause over: a chat-app message holds for one probe, then is answered.
    places.stand_in.answer(SHARED, first_after=1.0)
    at(NOW + timedelta(minutes=10))

    assert places.loop.run_until_complete(asyncio.wait_for(chat_app_answer(app, "chat-app-thread"), 60)) == ANSWER
    assert checked(places) == [SHARED] and sent(places) == [SHARED]
    assert held(KeyRef("provider", "SHARED_KEY")) is None


def test_a_chat_apps_message_waits_for_the_due_check_and_gets_the_sentence_when_it_fails(seven_rows, slow_checks, at, gateway_runs):
    places, app, checks = seven_rows, gateway_runs, slow_checks  # noqa: F811
    _at_limit_again(places, checks, at, NOW)
    first = held(KeyRef("provider", "SHARED_KEY")).wait
    at(NOW + timedelta(minutes=10))

    assert places.loop.run_until_complete(asyncio.wait_for(chat_app_answer(app, "chat-app-fails-thread"), 60)) == UNANSWERED
    assert checked(places) == [SHARED] and sent(places) == []
    assert held(KeyRef("provider", "SHARED_KEY")).wait == first * 2


# ── the Gateway's start ───────────────────────────────────────────────────────


def test_the_gateway_sends_checks_from_its_start_until_it_stops(monkeypatch):
    """``deps.langgraph_runtime`` installs the receiver once the states are loaded, and takes it away on the way out."""
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from fastapi import FastAPI

    from app.gateway.deps import langgraph_runtime
    from app.gateway.provider_keys import move
    from deerflow.extensions.registry import ExtensionRegistry

    @asynccontextmanager
    async def stand_in(_config):
        yield object()

    async def started(_sessions, _config):
        assert not key_states.checking()
        return None, False

    monkeypatch.setattr("deerflow.runtime.checkpointer.async_provider.make_checkpointer", stand_in)
    monkeypatch.setattr("deerflow.runtime.make_stream_bridge", stand_in)
    monkeypatch.setattr("deerflow.runtime.make_store", stand_in)
    monkeypatch.setattr("deerflow.persistence.engine.init_engine_from_config", AsyncMock())
    monkeypatch.setattr("deerflow.persistence.engine.close_engine", AsyncMock())
    # The key stores' read is the first to ask for sessions; nothing after it has a database here.
    factories = iter([object()])
    monkeypatch.setattr("deerflow.persistence.engine.get_session_factory", lambda: next(factories, None))
    monkeypatch.setattr("deerflow.runtime.events.store.make_run_event_store", lambda _cfg: object())
    monkeypatch.setattr("deerflow.persistence.thread_meta.make_thread_store", lambda *_: object())
    monkeypatch.setattr("app.gateway.chat_storage.close_chat_storage_host", AsyncMock())
    monkeypatch.setattr(move, "start_key_stores", started)
    key_states.reset_check_receiver()
    app = FastAPI()
    app.state.extensions = ExtensionRegistry().build()
    config = SimpleNamespace(database=SimpleNamespace(backend="memory", checkpoint_channel_mode="full", checkpoint_delta=SimpleNamespace(snapshot_frequency=10)), run_events=None)
    seen = []

    async def scenario():
        async with langgraph_runtime(app, config):
            seen.append(key_states.checking())
        seen.append(key_states.checking())

    asyncio.run(scenario())
    assert seen == [True, False]


_PERSONS: ContextVar[str] = ContextVar("test_person_running", default="nobody")


def test_a_check_carries_nothing_of_the_context_that_asked_for_it(monkeypatch):
    """What a person's run set in its context (trace, user, run) stays with that run; the probe starts from an empty one."""
    import threading

    from app.gateway.provider_keys import model_checks

    seen = []

    async def check(target, sessions=None):
        seen.append(_PERSONS.get())
        return key_states.CheckOutcome(works=True, kind=None, at=NOW)

    monkeypatch.setattr(model_checks, "check", check)
    loop = asyncio.new_event_loop()
    serving = threading.Thread(target=loop.run_forever, daemon=True)
    serving.start()
    model_checks.register(loop)
    try:
        token = _PERSONS.set("a person's run")
        try:
            future = key_states.request_check(key_states.CheckTarget(key=SIGNED, model="model-signed", entry="signed", row="signed", purpose="confirm", kind="at_limit"))
        finally:
            _PERSONS.reset(token)
        assert future.result(10).works is True
    finally:
        model_checks.unregister()
        loop.call_soon_threadsafe(loop.stop)
        serving.join(5)
        loop.close()

    assert seen == ["nobody"]
