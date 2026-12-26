"""Somebody loses the administrator role while their act on the models, or on a key for them, waits for the database."""

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
import sqlalchemy as sa
import yaml
from fastapi import HTTPException
from support.real_gateway import installed, signed_in

from app.gateway.provider_keys import company, search_keys
from app.gateway.provider_keys.cipher import WRAPPING_KEY_ENV
from app.gateway.routers import company_model_keys, web_search
from deerflow.persistence import engine as persistence
from deerflow.persistence.company_models import CompanyModelEvent, CompanyModelKey, SearchChange
from deerflow.persistence.model_choices import ModelChoiceEvent
from deerflow.persistence.user.model import UserRow

SECOND = """\
  - name: second
    display_name: Second
    use: support.real_gateway:AnsweringModel
    model: second
sandbox:
"""
KEYS = "/api/company-model-keys"


class Installation:
    def __init__(self, browser, database):
        self.browser, self.database = browser, database
        with database.begin() as db:
            db.execute(sa.update(UserRow).values(system_role="admin"))
            self.person = db.execute(sa.select(UserRow.id, UserRow.email)).one()

    @property
    def sessions(self):
        return persistence.get_session_factory()

    def key(self) -> str:
        """The id of a key that was here before."""

        async def store():
            by = company.Actor("somebody", "Somebody")
            row = company.new_key(None, "https://models.test/v1", by, True)
            return await company.change(self.sessions, row, by, "added", key="stand-in-value")

        return self.browser.portal.call(store)

    def choose_search(self):
        async def choose():
            actor = company.Actor.of(self.person)
            before = await search_keys.read(self.sessions)
            await search_keys.choose(self.sessions, actor, search_keys.Choice(None, "builtin"), version=before.version)

        return self.browser.portal.call(choose)

    def records(self):
        with self.database.connect() as db:
            return [db.execute(sa.select(*table.__table__.columns)).all() for table in (ModelChoiceEvent, CompanyModelEvent, CompanyModelKey, SearchChange)]

    def waits(self) -> bool:
        with self.database.connect() as db:
            return bool(db.scalar(sa.text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")))


@pytest.fixture(params=["sqlite", "postgres"])
def here(request, tmp_path, monkeypatch):
    monkeypatch.setenv(WRAPPING_KEY_ENV, "s" * 40)
    with installed(request.param, tmp_path, monkeypatch) as config:
        config.write_text(config.read_text(encoding="utf-8").replace("sandbox:\n", SECOND, 1), encoding="utf-8")
        with signed_in() as browser:
            if request.param == "sqlite":
                url = persistence.get_engine().url.set(drivername="sqlite")
            else:
                url = sa.engine.make_url(yaml.safe_load(config.read_text(encoding="utf-8"))["database"]["postgres_url"]).set(drivername="postgresql+psycopg")
            database = sa.create_engine(url)
            try:
                yield Installation(browser, database)
            finally:
                database.dispose()


def while_the_role_goes(here, monkeypatch, act):
    """What *act* gives when it starts before the role is gone and gets its turn after."""
    reached, lock = Event(), company._lock

    async def noted(db):
        reached.set()
        await lock(db)

    monkeypatch.setattr(company, "_lock", noted)
    # SQLite has one writer and says nothing of who waits for it: there the act has come as far as the lock.
    waits = reached.is_set if here.database.dialect.name == "sqlite" else here.waits
    with ThreadPoolExecutor(1) as pool, here.database.connect() as change:
        change.execute(sa.update(UserRow).values(system_role="user"))
        acting = pool.submit(act)
        end = time.monotonic() + 20
        while not acting.done() and not waits():
            assert time.monotonic() < end, "the act neither ended nor waited"
            time.sleep(0.02)
        change.commit()
        return acting.result(30)


@pytest.mark.parametrize("act", ["switch", "default", "backup", "remove"])
def test_a_role_that_goes_while_the_act_waits_ends_it(here, monkeypatch, act):
    browser, key = here.browser, here.key()
    before = here.records()
    answer = while_the_role_goes(
        here,
        monkeypatch,
        {
            "switch": lambda: browser.put("/api/ai-models/switch", json={"name": "second", "on": False}),
            "default": lambda: browser.put("/api/ai-models/default", json={"name": "second"}),
            "backup": lambda: browser.put(f"{KEYS}/{key}/first", json={"first": False, "version": 1}),
            "remove": lambda: browser.delete(f"{KEYS}/{key}?version=1&last_model=1"),
        }[act],
    )
    assert here.records() == before
    assert (answer.status_code, answer.json()["detail"]["code"]) == (403, "not_administrator"), answer.text


def test_a_role_that_goes_while_a_search_is_chosen_ends_that(here, monkeypatch):
    before = here.records()
    with pytest.raises(company.Conflict, match="^not_administrator$"):
        while_the_role_goes(here, monkeypatch, here.choose_search)
    assert here.records() == before


def test_an_administrator_s_acts_are_kept(here):
    key = here.key()
    assert here.browser.put("/api/ai-models/switch", json={"name": "second", "on": False}).status_code == 200
    assert here.browser.put(f"{KEYS}/{key}/first", json={"first": False, "version": 1}).status_code == 200
    here.choose_search()


@pytest.mark.asyncio
async def test_an_answer_that_has_begun_ends_with_the_refusal():
    async def store():
        raise company.Conflict("not_administrator")

    assert (await company_model_keys._stored({}, store))["code"] == "not_administrator"


def test_the_search_route_says_it_too():
    from types import SimpleNamespace

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(search_service=object())))
    with pytest.raises(HTTPException) as refused, web_search.service(request):
        raise company.Conflict("not_administrator")
    assert (refused.value.status_code, refused.value.detail) == (403, {"code": "not_administrator"})
