"""On-demand probes: the administrators' route and the operator command run beside the Gateway.

Both go through ``provider_keys.model_checks`` and the provider's own client,
answered here at the HTTP transport, and share one per-minute budget.
Success clears the entry; failure records nothing. The command writes from a
separate process, and the Gateway reloads at its next run's admission
(``key_states.refresh``).
"""

from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from test_model_key_state_store import NOW, at, begin, held, install, seeded  # noqa: F401 -- fixtures
from test_move_saved_keys import SAVED, SEED
from test_provider_keys_routes import _admin, _csrf, _person
from test_provider_keys_routes import gateway as gateway  # noqa: F401 -- fixture

from app.gateway.provider_keys import company, model_checks
from app.gateway.provider_keys import key_states as state_store
from deerflow.config import key_states
from deerflow.config.app_config import get_app_config
from deerflow.config.company_keys import KeyRef
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.model_key_states import ModelKeyState, ModelKeyStateEvent

DEEPSEEK = KeyRef("provider", "DEEPSEEK_API_KEY")
OPENAI = KeyRef("provider", "OPENAI_API_KEY")
WORDS = "provider-words-that-stay-out-7731"


@pytest.fixture(autouse=True)
def _no_receiver():
    key_states.reset_check_receiver()
    yield
    key_states.reset_check_receiver()


@pytest.fixture
def provider(monkeypatch):
    """A model provider at the transport: streams an answer, or fails with *status*; records each key and body."""
    seen = SimpleNamespace(calls=[], status=None, code="too_many")

    def chunk(content: str) -> bytes:
        return ("data: " + json.dumps({"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": "m", "choices": [{"index": 0, "delta": {"role": "assistant", "content": content}, "finish_reason": None}]}) + "\n\n").encode()

    async def reply(self, request):
        await request.aread()
        key = request.headers.get("authorization", "").removeprefix("Bearer ") or request.headers.get("x-api-key")
        seen.calls.append(SimpleNamespace(key=key, body=json.loads(request.content or b"{}"), host=request.url.host))
        if seen.status is not None:
            return httpx.Response(seen.status, json={"error": {"message": f"{WORDS} {key}", "code": seen.code}}, headers={"x-should-retry": "false"}, request=request)
        if request.url.path.endswith("/responses"):
            # OpenAI's newer models answer through the Responses API: its first piece of text.
            delta = {"type": "response.output_text.delta", "item_id": "m1", "output_index": 0, "content_index": 0, "delta": "ready", "sequence_number": 1}
            body = f"event: response.output_text.delta\ndata: {json.dumps(delta)}\n\n".encode()
            return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"}, request=request)
        return httpx.Response(200, content=chunk("ready") + b"data: [DONE]\n\n", headers={"content-type": "text/event-stream"}, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reply)
    return seen


def is_check(call) -> bool:
    sent = call.body.get("messages") or call.body.get("input") or []
    return any(isinstance(message, dict) and model_checks.MESSAGE in json.dumps(message.get("content")) for message in sent)


# ── cn models check ───────────────────────────────────────────────────────────


@pytest.fixture
def cn(install, monkeypatch, capsys):  # noqa: F811
    """``cn models check`` beside the Gateway, on the same database: its exit status and what it printed."""
    from app.connections import cli
    from app.connections.store import ConnectionStore

    engine = create_engine(f"sqlite:///{install.root / 'gateway.db'}")
    monkeypatch.setattr(cli, "_load_service", lambda: SimpleNamespace(store=ConnectionStore(sessionmaker(engine), None, None), close=lambda: None))

    def check(setting: str = "DEEPSEEK_API_KEY"):
        code = cli.main(["models", "check", setting])
        out = capsys.readouterr().out
        return code, json.loads(out), out

    yield check
    engine.dispose()


def events(install) -> list[tuple[str, str, str]]:  # noqa: F811
    engine = create_engine(f"sqlite:///{install.root / 'gateway.db'}")
    try:
        with sessionmaker(engine)() as session:
            return [(event.action, event.kind, event.by) for event in session.scalars(select(ModelKeyStateEvent).order_by(ModelKeyStateEvent.id))]
    finally:
        engine.dispose()


def test_cn_models_check_ends_the_state_of_a_key_that_works_and_the_gateway_holds_it_next(install, at, cn, provider, caplog):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    begin(DEEPSEEK)
    assert held(DEEPSEEK) is not None

    code, report, out = cn()

    assert code == 0 and report["returncode"] == 0
    (result,) = report["check"].values()
    assert result["works"] is True and result["ended"] == ["at its limit"] and "DEEPSEEK_API_KEY works" in result["said"]
    # One check, with the key models reach lists with, and nothing of it printed.
    (call,) = provider.calls
    assert is_check(call) and call.key == SEED
    assert SEED not in out
    assert events(install)[-1] == ("ended", "at_limit", "operator")
    # Written by another process: the Gateway still holds the state until its next run's admission reads it.
    assert held(DEEPSEEK) is not None
    with caplog.at_level(logging.INFO, logger=state_store.__name__):
        assert asyncio.run(state_store.refresh(get_session_factory())) is True
    assert held(DEEPSEEK) is None
    assert any("ended" in record.getMessage() and "DEEPSEEK_API_KEY" in record.getMessage() for record in caplog.records)
    # Nothing new: only the version is read.
    assert asyncio.run(state_store.refresh(get_session_factory())) is False


def test_cn_models_check_that_fails_changes_nothing_and_says_so(install, at, cn, provider):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    before = begin(DEEPSEEK)
    provider.status = 429

    code, report, out = cn()

    assert code == 1 and report["failing"]
    (result,) = report["check"].values()
    assert result["works"] is False and result["status"] == 429 and NOW.isoformat() in result["said"]
    assert SEED not in out and WORDS not in out
    (row,) = [state for state in asyncio.run(_rows())]
    assert (row.due_at, row.wait) == (before.due_at, before.wait)
    assert events(install) == [("began", "at_limit", "check")]


async def _rows():
    async with get_session_factory()() as db:
        return [state_store.state_of(row) for row in await db.scalars(select(ModelKeyState))]


def test_cn_models_check_uses_the_companys_key_where_models_reach_does_and_ends_its_state(install, at, cn, provider):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.save_key("deepseek", SAVED)
    install.start()
    (saved,) = install.company()
    subject = KeyRef("company", saved.id)
    begin(subject)

    code, report, out = cn()

    assert code == 0
    assert [call.key for call in provider.calls] == [SAVED]
    assert SAVED not in out and SEED not in out
    asyncio.run(state_store.refresh(get_session_factory()))
    assert held(subject) is None


def test_cn_models_check_shares_the_per_minute_budget(install, at, cn, provider):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    for _ in range(5):
        asyncio.run(company.reserve_check(get_session_factory(), 1000.0))
    import time

    install.monkeypatch.setattr(time, "time", lambda: 1001.0)

    code, report, _ = cn()

    assert code != 0 and "too many checks" in json.dumps(report)
    assert provider.calls == []


# ── "Check again" ─────────────────────────────────────────────────────────────


@pytest.fixture
def admin(gateway):  # noqa: F811
    client = _admin(gateway)
    client.headers.update(_csrf(client))
    return client


def begin_openai(**kwargs):
    return asyncio.run(state_store.begin(get_session_factory(), get_app_config(), OPENAI, "at_limit", provider="openai", **kwargs))


def state_id(subject: KeyRef) -> str:
    async def read():
        async with get_session_factory()() as db:
            return (await db.scalar(select(ModelKeyState).where(ModelKeyState.key_ref == subject.ref))).id

    return asyncio.run(read())


def test_a_successful_check_again_clears_the_entry(admin, provider, at):  # noqa: F811
    begin_openai()

    answered = admin.post(f"/api/model-states/{state_id(OPENAI)}/check")

    assert answered.status_code == 200, answered.text
    assert answered.json()["works"] is True and answered.json()["at"] == NOW.isoformat()
    assert answered.headers["cache-control"] == "no-store"
    assert held(OPENAI) is None
    (call,) = provider.calls
    assert is_check(call) and call.key not in answered.text


def test_check_again_on_one_models_entry_probes_that_model_and_clears_only_it(admin, provider, at):  # noqa: F811
    config = get_app_config()
    entry = next(row.name for row in config.rows() if config.key_ref_of(row.name) == OPENAI)
    model = config.model_id_of(entry)
    asyncio.run(state_store.begin(get_session_factory(), config, OPENAI, "not_answering", model=model, provider="openai"))
    assert held(OPENAI, model) is not None

    answered = admin.post(f"/api/model-states/{state_id(OPENAI)}/check")

    assert answered.status_code == 200, answered.text
    assert (answered.json()["works"], answered.json()["model"]) == (True, model)
    # With no company key on this row, nothing else is tried.
    assert answered.json()["others"] == []
    assert held(OPENAI, model) is None
    (call,) = provider.calls
    assert is_check(call) and call.body.get("model") == model


@pytest.fixture
def openai_signs(monkeypatch):
    """OpenAI's entry with a sign of a reached limit, as a pack may give it."""
    from deerflow.config.model_provider_catalog import Provider, load_providers
    from deerflow.models import call_failures

    entry = load_providers(None).providers["openai"]
    signed = Provider.model_validate({**entry.model_dump(by_alias=True), "signs": {"limit_reached": [{"status": 429, "is": ["spend_limit_reached"], "where": "error.code"}]}})
    monkeypatch.setattr(call_failures, "provider_named", lambda provider_id: signed if provider_id == "openai" else None)


def test_a_failed_check_again_reports_the_quota_kind_and_leaves_the_schedule(admin, provider, at, openai_signs):  # noqa: F811
    began = begin_openai()
    provider.status, provider.code = 429, "spend_limit_reached"

    answered = admin.post(f"/api/model-states/{state_id(OPENAI)}/check")

    assert answered.status_code == 200, answered.text
    assert (answered.json()["works"], answered.json()["kind"], answered.json()["at"]) == (False, "at_limit", NOW.isoformat())
    # The model provider's answer quoted its words and the key: the answer holds neither.
    (call,) = provider.calls
    assert WORDS not in answered.text and call.key not in answered.text
    assert held(OPENAI).due_at == began.due_at and held(OPENAI).wait == began.wait


def test_check_again_refuses_members_and_runs_out_of_budget(gateway, admin, provider, at, monkeypatch):  # noqa: F811
    from app.gateway.routers import model_states

    begin_openai()
    target = f"/api/model-states/{state_id(OPENAI)}/check"
    person = _person(gateway)
    person.headers.update(_csrf(person))
    assert person.post(target).status_code == 403
    assert provider.calls == []

    monkeypatch.setattr(model_states, "_clock", lambda: 5000.0)
    provider.status = 429
    assert [admin.post(target).status_code for _ in range(6)] == [200] * 5 + [429]
    assert len(provider.calls) == 5
    assert admin.post("/api/model-states/no-such-state/check").status_code == 404


def test_check_again_never_begins_a_state(admin, provider, at):  # noqa: F811
    began = begin_openai()
    provider.status = 429
    admin.post(f"/api/model-states/{state_id(OPENAI)}/check")

    assert asyncio.run(_rows()) == [began]


def test_check_again_that_meets_no_kind_says_none_and_gives_the_status_and_code(admin, provider, at):  # noqa: F811
    begin_openai()
    provider.status, provider.code = 403, "forbidden_here"

    answered = admin.post(f"/api/model-states/{state_id(OPENAI)}/check")

    assert answered.status_code == 200, answered.text
    body = answered.json()
    assert (body["works"], body["kind"], body["status"], body["code"]) == (False, None, 403, "forbidden_here")
    assert WORDS not in answered.text


def test_a_recheck_that_could_not_be_built_leaves_the_wait(admin, provider, at):  # noqa: F811
    began = begin_openai()
    target = key_states.CheckTarget(key=OPENAI, model="no-such-model", entry="no-such-entry", row="no-such-entry", purpose="due", kind="at_limit", config=get_app_config().without_states())

    outcome = asyncio.run(model_checks.check(target, get_session_factory()))

    assert outcome.code == "not_built_entry" and provider.calls == []
    (row,) = asyncio.run(_rows())
    assert (row.wait, row.due_at) == (began.wait, began.due_at)


async def _actions():
    async with get_session_factory()() as db:
        return [event.action for event in await db.scalars(select(ModelKeyStateEvent).order_by(ModelKeyStateEvent.id))]


def test_two_rechecks_of_one_pause_double_the_wait_once(admin, provider, at, openai_signs):  # noqa: F811
    began = begin_openai()
    at(began.due_at)
    # Both requested from what was held before either landed.
    stale = key_states.target_of(get_app_config().without_states(), held(OPENAI), "due")
    provider.status, provider.code = 429, "spend_limit_reached"

    for _ in range(2):
        asyncio.run(model_checks.check(stale, get_session_factory()))

    (row,) = asyncio.run(_rows())
    assert row.wait == began.wait * 2
    assert asyncio.run(_actions()) == ["began", "changed"]


def test_check_again_on_a_noted_key_ends_its_note_when_it_answers(admin, provider, at):  # noqa: F811
    from deerflow.persistence.model_key_states import ModelKeyNote

    assert asyncio.run(state_store.note(get_session_factory(), get_app_config(), OPENAI, model="gpt-stand-in", provider="openai", status=403, code="forbidden_here"))
    assert key_states.noted() == {OPENAI}

    async def note_id():
        async with get_session_factory()() as db:
            return (await db.scalar(select(ModelKeyNote))).id

    answered = admin.post(f"/api/model-states/{asyncio.run(note_id())}/check")

    assert answered.status_code == 200, answered.text
    assert (answered.json()["works"], answered.json()["kind"], answered.json()["model"]) == (True, None, None)
    (call,) = provider.calls
    assert is_check(call)
    assert key_states.noted() == frozenset()

    async def notes():
        async with get_session_factory()() as db:
            return list(await db.scalars(select(ModelKeyNote)))

    assert asyncio.run(notes()) == []


@pytest.fixture
def deepseek_signs(monkeypatch):
    """DeepSeek's entry with a sign of a reached limit, as a pack may give it."""
    from deerflow.config.model_provider_catalog import Provider, load_providers
    from deerflow.models import call_failures

    entry = load_providers(None).providers["deepseek"]
    signed = Provider.model_validate({**entry.model_dump(by_alias=True), "signs": {"limit_reached": [{"status": 429, "is": ["spend_limit_reached"], "where": "error.code"}]}})
    monkeypatch.setattr(call_failures, "provider_named", lambda provider_id: signed if provider_id == "deepseek" else None)


def test_cn_models_check_says_still_only_for_the_kind_already_held(install, at, cn, provider, deepseek_signs):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    provider.status, provider.code = 429, "spend_limit_reached"

    # Nothing held yet, so the word "still" would be wrong.
    _, report, _ = cn()
    (result,) = report["check"].values()
    assert result["kind"] == "at_limit" and "is at its limit" in result["said"] and "still" not in result["said"]

    begin(DEEPSEEK)
    _, report, _ = cn()
    (result,) = report["check"].values()
    assert "is still at its limit" in result["said"]


def test_cn_models_check_words_an_unsigned_refusal_from_its_status_and_code(install, at, cn, provider):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    begin(DEEPSEEK)
    provider.status, provider.code = 403, "forbidden_here"

    code, report, out = cn()

    assert code == 1
    (result,) = report["check"].values()
    assert "refused" in result["said"] and "HTTP 403" in result["said"] and "forbidden_here" in result["said"]
    assert "still" not in result["said"] and "did not answer" not in result["said"]
    assert SEED not in out and WORDS not in out
