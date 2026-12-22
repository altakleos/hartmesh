"""Nobody reads anything new while the provider's app is not offered.

``fixtures/provider_app_as_before.json`` holds the answers of the release
before this work, for rows of every kind. A pack without the provider's app
must give exactly these, and so must one with it while this release keeps it
closed. Only the operator reads more, and only the lines named here.

The whole answers are compared, so one added field fails. If another change
alters an answer on purpose, record again with ``RECORD_AS_BEFORE=1`` and read
the difference: it must hold that change alone.
"""

import json
import os
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from support.provider_app import ADDRESS, SERVICE_ID, SERVICE_SECRET, SETTINGS, SHARED, build, read_answers, seed, write_pack

from deerflow.persistence.base import Base
from deerflow.persistence.postgres_schema import dsn_with_search_path
from deerflow.persistence.service_connections import model

RECORDED = Path(__file__).parent / "fixtures" / "provider_app_as_before.json"
CLIENTS = ("alder", "brook", "fennel", "moss", "reed")
# Every table of the connections, a later one included. The switches at synths need the synths' tables too.
TABLES = [mapper.local_table for mapper in Base.registry.mappers if mapper.class_.__module__ == model.__name__ and mapper.class_ is not model.SynthConnectionGrantRow]


@pytest.fixture(params=["sqlite", "postgres"])
def company(request, tmp_path, monkeypatch, capsys):
    """``company(pack options, settings)`` starts afresh with the same rows and gives the answers."""
    monkeypatch.delenv("HARTMESH_PRODUCT_NAME", raising=False)
    uri = os.getenv("TEST_POSTGRES_URI")
    if request.param == "postgres" and not uri:
        pytest.skip("requires TEST_POSTGRES_URI")
    engines, schemas = [], []

    def database():
        name = "as_before_" + uuid4().hex
        if request.param == "sqlite":
            engine = sa.create_engine(f"sqlite:///{tmp_path / name}.db")
            sa.event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA synchronous=OFF").close())
        else:
            admin = sa.create_engine(make_url(uri).set(drivername="postgresql+psycopg"))
            with admin.begin() as connection:
                connection.execute(sa.schema.CreateSchema(name))
            admin.dispose()
            schemas.append(name)
            engine = sa.create_engine(make_url(dsn_with_search_path(uri, name)).set(drivername="postgresql+psycopg"))
        engines.append(engine)
        Base.metadata.create_all(engine, tables=TABLES)
        return sessionmaker(engine, expire_on_commit=False)

    def answers(*, settings=None, verification=False, **pack_options):
        pack = write_pack(tmp_path / uuid4().hex, **pack_options)
        sessions = database()
        service = build(pack, sessions, settings=settings, verification=verification, backend=request.param)
        seed(sessions, service.catalog)
        return read_answers(service, pack, monkeypatch, capsys)

    yield answers
    for schema, engine in zip(schemas, engines, strict=False):
        with engine.begin() as connection:
            connection.execute(sa.schema.DropSchema(schema, cascade=True))
    for engine in engines:
        engine.dispose()


def _take_operator_news(answers):
    """Remove what the operator alone reads about the provider's app, and return it."""
    operator = answers["operator"]
    news = [operator["cn status"].pop("sign_in_service"), operator["cn pack"]["pack"].pop("sign_in_service")]
    assert news[0] == news[1]
    lines = news[0]["lines"]
    for place, wanted in ((answers["start lines"], [f"INFO: connections: {line}" for line in lines]), (operator["pack report"], None)):
        found = [line for line in place if "sign-in service" in line or "the provider's app" in line]
        assert wanted is None or found == wanted
        assert found
        place[:] = [line for line in place if line not in found]
    return news[0]


def test_a_pack_without_the_providers_app_answers_as_the_release_before(company):
    answers = company()
    if os.getenv("RECORD_AS_BEFORE"):
        RECORDED.write_text(json.dumps(answers, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    assert answers == json.loads(RECORDED.read_text(encoding="utf-8"))


@pytest.mark.parametrize("settings", [SETTINGS, {}], ids=["with settings", "without settings"])
@pytest.mark.parametrize("verified", ["2026-12-01", None], ids=["tested", "not tested"])
def test_a_pack_with_the_providers_app_tells_only_the_operator(company, settings, verified):
    answers = company(shared={**SHARED, "verified": verified}, address=ADDRESS, settings=settings)
    assert SERVICE_ID not in json.dumps(answers) and SERVICE_SECRET not in json.dumps(answers)
    news = _take_operator_news(answers)
    assert [app["client_key"] for app in news["apps"]] == list(CLIENTS)
    assert not any(app["offered"] for app in news["apps"])
    assert answers == json.loads(RECORDED.read_text(encoding="utf-8"))


def test_verification_mode_does_not_open_the_providers_app(company):
    before = company(verification=True)
    after = company(verification=True, shared={**SHARED, "verified": None}, address=ADDRESS, settings=SETTINGS)
    _take_operator_news(after)
    assert after == before
