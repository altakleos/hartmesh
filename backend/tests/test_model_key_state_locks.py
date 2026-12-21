"""The key-state store's locks and transactions, on SQLite and on Postgres.

Each case opens the Gateway's own engine (``init_engine``, the tables its
start makes) and drives the store's write paths with a second session that
holds a lock, as a concurrent writer would. The Postgres cases need
``TEST_POSTGRES_URI`` and are skipped without it.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.schema import DropSchema
from support.postgres import asyncpg_test_url

from app.gateway.provider_keys import company, model_checks
from app.gateway.provider_keys import key_states as state_store
from deerflow.config import key_states
from deerflow.config.company_keys import KeyRef
from deerflow.config.key_states import CheckOutcome, CheckTarget
from deerflow.config.model_config import ModelConfig
from deerflow.persistence.model_key_states import ModelKeyNote, ModelKeyState

SETTING = KeyRef("provider", "LOCK_TEST_KEY")
COMPANY_KEY = KeyRef("company", "company-key-1")
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
# Long enough for the store's call to reach the lock it waits on.
REACHED = 0.5


def configured(value: str, subject: KeyRef = SETTING):
    """A configuration whose one row calls *subject* with *value*."""
    entry = ModelConfig(name="r1", use="langchain_openai:ChatOpenAI", model="model-one", api_key=value)
    return SimpleNamespace(models=[entry], key_ref_of=lambda name: subject, model_policy=None)


@pytest.fixture(params=["sqlite", "postgres"])
async def sessions(request, tmp_path, monkeypatch):
    from deerflow.persistence.engine import close_engine, get_engine, get_session_factory, init_engine

    schema = None
    if request.param == "postgres":
        uri = os.environ.get("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("requires TEST_POSTGRES_URI")
        schema = f"test_key_state_locks_{uuid4().hex}"
        await init_engine("postgres", url=asyncpg_test_url(uri), postgres_schema=schema)
    else:
        await init_engine("sqlite", url=f"sqlite+aiosqlite:///{tmp_path / 'gateway.db'}", sqlite_dir=str(tmp_path))
    key_states.forget_states()
    monkeypatch.setattr(key_states, "clock", lambda: NOW)
    monkeypatch.setattr(state_store, "_warm", _no_warm)
    try:
        yield get_session_factory()
    finally:
        key_states.forget_states()
        if schema:
            async with get_engine().begin() as conn:
                await conn.execute(DropSchema(schema, cascade=True))
        await close_engine()


async def _no_warm() -> None:
    """The merge a write warms reads the Gateway's configuration, which these cases have none of."""


def live(monkeypatch, value: str) -> None:
    """The configuration the next message would be built with."""
    monkeypatch.setattr(state_store, "_live_config", lambda: configured(value))


async def rows(sessions, table) -> list:
    async with sessions() as db:
        return list(await db.scalars(select(table)))


async def while_states_locked(sessions, then, call):
    """Run *call* while another transaction holds the states' lock; do *then* before letting it go."""
    async with sessions.begin() as other:
        await state_store._lock(other)
        task = asyncio.create_task(call)
        await asyncio.sleep(REACHED)
        assert not task.done(), "the call did not wait for the states' lock"
        then()
    return await asyncio.wait_for(task, 30)


@pytest.mark.anyio
async def test_a_settings_value_is_compared_under_the_states_lock_before_a_state_begins(sessions, monkeypatch):
    """A setting given a new value while the state waits for the lock: the state would fall on a key nobody found failing."""
    live(monkeypatch, "value-one")

    began = await while_states_locked(sessions, lambda: live(monkeypatch, "value-two"), state_store.begin(sessions, configured("value-one"), SETTING, "at_limit", provider="openai"))

    assert began is None
    assert await rows(sessions, ModelKeyState) == []


@pytest.mark.anyio
async def test_a_settings_value_is_compared_under_the_states_lock_before_a_note_is_written(sessions, monkeypatch):
    live(monkeypatch, "value-one")

    noted = await while_states_locked(
        sessions, lambda: live(monkeypatch, "value-two"), state_store.note(sessions, configured("value-one"), SETTING, model="model-one", provider="openai", status=403, code="forbidden")
    )

    assert noted is False
    assert await rows(sessions, ModelKeyNote) == []


def _due(state, *, model: str) -> CheckTarget:
    return CheckTarget(key=state.key, model=model, entry="r1", row="r1", purpose="due", kind=state.kind, config=configured("value-one"), seen=state.due_at)


@pytest.mark.anyio
async def test_a_change_of_kind_ends_and_begins_in_one_transaction(sessions, monkeypatch):
    """A key's state whose recheck finds the model withdrawn: the key's ends and the model's begins, or neither."""
    live(monkeypatch, "value-one")
    held = await state_store.begin(sessions, configured("value-one"), SETTING, "at_limit", provider="openai")
    withdrawn = CheckOutcome(works=False, kind="gone", at=NOW + timedelta(minutes=10), status=404, code="model_not_found")

    def no_wait(*_args):
        raise RuntimeError("the process stopped here")

    # The model's state cannot be written: nothing may be left half done.
    monkeypatch.setattr(state_store, "first_wait", no_wait)
    with pytest.raises(RuntimeError):
        await model_checks._record(state_store, sessions, _due(held, model="model-one"), withdrawn, "openai")

    (still,) = await rows(sessions, ModelKeyState)
    assert (still.model, still.kind) == ("", "at_limit")
    assert key_states.held_states().by_subject.get((SETTING, None)) == held

    monkeypatch.undo()
    monkeypatch.setattr(key_states, "clock", lambda: NOW)
    monkeypatch.setattr(state_store, "_warm", _no_warm)
    live(monkeypatch, "value-one")
    await model_checks._record(state_store, sessions, _due(held, model="model-one"), withdrawn, "openai")
    (now_held,) = await rows(sessions, ModelKeyState)
    assert (now_held.model, now_held.kind) == ("model-one", "gone")
    assert set(key_states.held_states().by_subject) == {(SETTING, "model-one")}


@pytest.mark.anyio
async def test_a_change_of_kind_takes_the_company_keys_lock_before_the_states(sessions, monkeypatch):
    """A company key's change holds the company keys' lock, then waits for the states': the recheck must not hold them the other way round."""
    async with sessions.begin() as db:
        db.add(
            ModelKeyState(
                id="state-1",
                key_kind="company",
                key_ref=COMPANY_KEY.ref,
                key_digest=None,
                model="",
                provider="openai",
                kind="at_limit",
                began_at=NOW,
                due_at=NOW,
                wait_minutes=10,
                checked_at=NOW,
            )
        )
    held = state_store.state_of((await rows(sessions, ModelKeyState))[0])
    withdrawn = CheckOutcome(works=False, kind="gone", at=NOW + timedelta(minutes=10), status=404, code="model_not_found")
    target = CheckTarget(key=COMPANY_KEY, model="model-one", entry="r1", row="r1", purpose="due", kind="at_limit", config=configured("value-one", COMPANY_KEY), seen=held.due_at)

    async def company_change() -> None:
        async with sessions.begin() as db:
            await company._lock(db)
            await asyncio.sleep(REACHED)
            await state_store._lock(db)

    changing = asyncio.create_task(company_change())
    await asyncio.sleep(REACHED / 5)
    await asyncio.wait_for(asyncio.gather(changing, model_checks._record(state_store, sessions, target, withdrawn, "openai")), 30)

    # The key is gone from the store, so the model's state does not begin; the key's ended.
    assert await rows(sessions, ModelKeyState) == []


@pytest.mark.anyio
async def test_five_checks_a_minute_however_many_ask_at_once(sessions):
    async def reserve():
        try:
            await company.reserve_check(sessions, 1_000)
            return True
        except company.Conflict:
            return False

    results = await asyncio.wait_for(asyncio.gather(*(reserve() for _ in range(8))), 60)

    assert sorted(results) == [False] * 3 + [True] * 5
