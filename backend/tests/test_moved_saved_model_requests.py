"""``move_saved_keys`` then ``load``: each saved-model case sends the request ``test_saved_model_requests`` recorded.

``test_saved_model_requests`` pins, case by case, what each kind of saved
model sends to its provider, in ``fixtures/saved_model_requests.json``. Here
every one of those cases is saved the same way and then moved as a Gateway
start moves it: ``move_saved_keys`` writes it to the company's store and
removes the saved-models file, ``load`` reads the store into the holder, and
``apply_company_keys`` lays it over the configuration. The oracle's own
``record_case`` then builds and drives each call, and the result is compared
with the unchanged fixture: the calls, the client class and the runtime config.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
import test_saved_model_requests as oracle
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_saved_model_requests import CASES, wire  # noqa: F401 - fixture

from app.gateway.provider_keys.cipher import WRAPPING_KEY_ENV
from app.gateway.provider_keys.company import load
from app.gateway.provider_keys.move import move_saved_keys
from deerflow.config import company_keys
from deerflow.config.company_keys import apply_company_keys
from deerflow.config.managed_models import ManagedModelStore
from deerflow.persistence.company_models import CompanyModelEvent, CompanyModelKey, CompanyMovedModel
from deerflow.persistence.model_key_states import ModelKeyNote, ModelKeyState, ModelKeyStateEvent
from deerflow.persistence.provider_keys import ProviderKeyEventRow, ProviderKeyRow

SECRET = "m" * 44


@pytest.fixture(autouse=True)
def nothing_held():
    company_keys.forget()
    yield
    company_keys.forget()


def moved(config, home):
    """What a Gateway start does with the saved-models file, then the configuration a run reads."""

    async def start() -> None:
        engine = create_async_engine(f"sqlite+aiosqlite:///{home / 'gateway.db'}")
        try:
            async with engine.begin() as connection:
                # The tables a start finds: the move also ends states and notes of a key it reseals.
                for table in (CompanyModelKey, CompanyModelEvent, CompanyMovedModel, ProviderKeyRow, ProviderKeyEventRow, ModelKeyState, ModelKeyStateEvent, ModelKeyNote):
                    await connection.run_sync(table.__table__.create)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            assert await move_saved_keys(sessions, config, environ={})
            await load(sessions, config)
        finally:
            await engine.dispose()

    # The oracle builds its clients on the test's own loop; the store gets one of its own.
    with ThreadPoolExecutor(1) as pool:
        pool.submit(asyncio.run, start()).result()
    assert not ManagedModelStore().path.exists()
    assert len(company_keys.held().keys) == 1
    return apply_company_keys(config)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
async def test_moved_saved_model_sends_the_recorded_request(case, wire, tmp_path, monkeypatch):  # noqa: F811
    if oracle.REGENERATING:
        pytest.skip("regenerating the fixture")
    monkeypatch.setenv(WRAPPING_KEY_ENV, SECRET)
    monkeypatch.setattr(oracle, "merge_managed_models", lambda config: moved(config, tmp_path))
    actual = await oracle.record_case(case, tmp_path, monkeypatch, wire)
    expected = oracle.recorded_case(case.id)
    assert [call["name"] for call in actual["calls"]] == [call["name"] for call in expected["calls"]]
    for actual_call, expected_call in zip(actual["calls"], expected["calls"], strict=True):
        assert actual_call == expected_call, f"{case.id}/{actual_call['name']}: the request on the wire changed"
    assert actual == expected, f"{case.id}: the request is unchanged but the runtime config or the client class changed"
