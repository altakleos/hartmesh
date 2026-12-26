"""An administrator says while connecting what everybody may do with the company's account, by sign-in and by key."""

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from support.provider_app import ADMINISTRATOR
from support.provider_app_company import BOTH_DATABASES
from support.provider_app_company import company as company
from support.provider_app_company import database as database
from test_company_choice_saved import ACTIONS, CRITICAL, ORDINARY, offer, sort_tools
from test_company_choice_saved import closed as closed
from test_company_choice_saved import opened as opened
from test_company_choice_saved import requests as requests

from app.connections import probes, sign_in_routes
from app.gateway.refusals import refusal_handler
from deerflow.agent_instances.contract import Refusal
from deerflow.config import synth_start
from deerflow.persistence.service_connections.model import ServiceConnectionRow, ServiceSignInRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.persistence.service_questions.model import ServiceQuestionRow

pytestmark = pytest.mark.asyncio


async def _connect(here, *, choice=None, person=ADMINISTRATOR, scope="company"):
    await here.come_back(person, await here.browse(await here.begin(person, scope=scope, choice=choice)))
    return (await here.outcome(person))["outcome"]


@BOTH_DATABASES
@pytest.mark.parametrize("actions", [ACTIONS, None], ids=["sorted", "unsorted"])
@pytest.mark.parametrize("choice", ["with", "without"])
async def test_the_choice_named_before_the_sign_in_is_saved_with_the_connection(company, database, opened, actions, choice):
    here = company()
    sort_tools(here, actions)
    assert await _connect(here, choice=choice) == "connected"
    assert here.row().choice == choice


@BOTH_DATABASES
async def test_signing_in_again_keeps_the_choice_unless_one_is_named(company, database, opened):
    here = company()
    sort_tools(here)
    await _connect(here, choice="with")
    here.vendor.account_email = "another@example.test"
    assert await _connect(here) == "reconnected" and here.row().choice == "with"
    assert await _connect(here, choice="without") == "reconnected" and here.row().choice == "without"
    assert await _connect(here) == "reconnected" and here.row().choice == "without"


async def test_a_sign_in_that_ends_early_changes_no_choice(company, opened):
    here = company()
    sort_tools(here)
    await _connect(here, choice="with")
    state = dict(sa.engine.url.make_url(await here.begin(ADMINISTRATOR, scope="company", choice="without")).query)["state"]
    assert here.row().choice == "with"
    await here.come_back(ADMINISTRATOR, {"state": state, "error": "access_denied"})
    assert (await here.outcome(ADMINISTRATOR))["outcome"] == "declined" and here.row().choice == "with"


async def test_a_choice_saved_while_somebody_signs_in_stays_unless_the_sign_in_names_one(company, opened):
    here = company()
    sort_tools(here)
    await _connect(here, choice="with")
    for named, stays in ((None, "without"), ("with", "with")):
        parameters = await here.browse(await here.begin(ADMINISTRATOR, scope="company", choice=named))
        here.change(choice="without")
        await here.come_back(ADMINISTRATOR, parameters)
        assert here.row().choice == stays


# --- By request ----------------------------------------------------------------------


@pytest.fixture
def post(monkeypatch):
    def make(here, person=ADMINISTRATOR):
        app = FastAPI()
        app.include_router(sign_in_routes.router, prefix="/api/connections")
        app.add_exception_handler(Refusal, refusal_handler)
        app.state.connection_service = here.service
        monkeypatch.setattr(sign_in_routes, "_caller", AsyncMock(return_value=(person, person == ADMINISTRATOR)))
        monkeypatch.setattr(sign_in_routes, "get_config", lambda: None)
        monkeypatch.setattr(sign_in_routes, "get_product", lambda _: SimpleNamespace(name="Test"))
        client = TestClient(app)
        return lambda body: asyncio.to_thread(client.post, f"/api/connections/{here.slug}/sign-in", json=body)

    return make


def _pending(here):
    with here.sessions() as session:
        return [row.choice for row in session.scalars(sa.select(ServiceSignInRow).order_by(ServiceSignInRow.created_at))]


async def test_the_request_names_it_for_the_company_only(company, post, opened):
    here = company()
    sort_tools(here)
    ask = post(here)
    answer = await ask({"scope": "company", "choice": "with"})
    assert answer.status_code == 200 and answer.headers["cache-control"] == "private, no-store"
    assert (await ask({"scope": "company"})).status_code == 200
    assert _pending(here) == ["with", None]
    for body in ({"scope": "company", "choice": "Without"}, {"scope": "company", "choice": None}, {"scope": "personal", "choice": "with"}, {"scope": "company", "more": 1}):
        assert (await ask(body)).status_code == 422
    refused = await post(here, "ana")({"scope": "company", "choice": "with"})
    assert (refused.status_code, refused.json()["reason"]) == (403, "not-administrator")
    assert len(_pending(here)) == 2


async def test_closed_a_named_choice_is_an_unknown_field(company, post, closed, monkeypatch):
    here = company()
    ask = post(here)
    choice, unknown = [await ask({"scope": "company", field: "with"}) for field in ("choice", "choicf")]
    assert choice.status_code == 422 and choice.text == unknown.text.replace("choicf", "choice")
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", True)
    listed = [route.path for route in sign_in_routes.router.routes if getattr(route, "include_in_schema", False) and route.path.endswith("/sign-in")]
    assert len(listed) == 1


# --- By key --------------------------------------------------------------------------


@pytest.fixture
def key(company, requests, monkeypatch):
    """A service the company connects with a key. What the service says to the key is not the matter here."""
    here = company()
    entry = here.service.catalog.entry(here.slug)
    here.service.catalog._valid[here.slug] = here.service.catalog._offered[here.slug] = entry.model_copy(update={"kinds": entry.kinds.model_copy(update={"company": "key"})})
    monkeypatch.setattr(probes, "probe_service_key", AsyncMock())
    send = requests(here)

    async def save(query=""):
        return await send("PUT", f"/api/connections/{here.slug}/key{query}", json={"token": "k"})

    return SimpleNamespace(here=here, save=save)


async def test_a_key_is_saved_with_the_choice_that_is_named_and_a_new_key_keeps_it(key, opened):
    offer(key.here.service.catalog, key.here.slug)
    answer = await key.save("?choice=with")
    assert answer.status_code == 200, answer.text
    assert answer.json()["choice"] == "with" and key.here.row().choice == "with"
    assert (await key.save()).json()["choice"] == "with"
    assert (await key.save("?choice=without")).json()["choice"] == "without"
    assert (await key.save()).json()["choice"] == "without"
    version = key.here.row().version
    for query in ("?choice=Without", "?choice=", "?choice=with&choice=without"):
        assert (await key.save(query)).status_code == 422
    assert key.here.row().version == version


async def test_a_first_key_without_a_named_choice_begins_with_less(key, opened):
    offer(key.here.service.catalog, key.here.slug)
    assert (await key.save()).json()["choice"] == "without"


def _ask(here, *names):
    """Questions of the service about the company's account that wait in some conversation. The pack offers these tools there."""
    catalog = here.service.catalog
    entry = catalog.entry(here.slug)
    catalog._valid[here.slug] = catalog._offered[here.slug] = entry.model_copy(update={"tools": entry.tools.model_copy(update={"company": None})})
    with here.sessions.begin() as session:
        for name in names:
            session.add(
                ServiceQuestionRow(
                    id=name,
                    thread_id="chat",
                    run_id="run-1",
                    requester_id="ana",
                    origin="web",
                    server=here.slug,
                    service_id=here.slug,
                    scope="company",
                    connection_binding="binding",
                    vendor="Fern Mail",
                    tool=f"{here.slug}_{name}",
                    remote_tool=name,
                    tool_call_id="call-1",
                    arguments={},
                    request_state="opaque",
                    form={},
                    round=1,
                    state="open",
                    created_at=datetime.now(UTC),
                )
            )


def _states(here):
    with here.sessions() as session:
        return dict(session.execute(sa.select(ServiceQuestionRow.id, ServiceQuestionRow.state)).tuples().all())


@BOTH_DATABASES
@pytest.mark.parametrize("named", [None, "with", "without"])
async def test_a_new_connection_ends_what_waits_by_the_choice_it_is_saved_with(company, database, opened, named):
    here = company()
    sort_tools(here)
    await _connect(here, choice="with")
    _ask(here, CRITICAL, ORDINARY)
    await _connect(here)
    assert _states(here) == {CRITICAL: "open", ORDINARY: "open"}
    await here.disconnect(ADMINISTRATOR, scope="company")
    await _connect(here, person="ana", scope="personal")
    assert _states(here)[CRITICAL] == "open"
    await _connect(here, choice=named)
    assert _states(here) == {CRITICAL: "open" if named == "with" else "held_back", ORDINARY: "open"}


async def test_a_first_key_ends_what_waits_by_the_choice_it_is_saved_with(key, opened):
    offer(key.here.service.catalog, key.here.slug)
    _ask(key.here, CRITICAL, ORDINARY)
    await key.save()
    assert _states(key.here) == {CRITICAL: "held_back", ORDINARY: "open"}


async def test_closed_a_choice_beside_a_key_is_not_read(key, closed):
    answer = await key.save("?choice=without")
    assert answer.status_code == 200 and "choice" not in answer.json()
    assert key.here.row().choice == "with"


async def test_only_the_companys_connection_takes_a_choice(company):
    here = company()
    with here.sessions.begin() as session, pytest.raises(ValueError):
        ServiceConnectionRepository(session).save_connection(
            service_id=here.slug,
            scope="personal",
            owner_user_id="ana",
            method="key",
            client_id=None,
            connected_by="ana",
            connected_at=None,
            account_label=None,
            scopes_granted=[],
            access_expires_at=None,
            choice="with",
            wrap_for_id=lambda _: (json.dumps({}), None),
        )
    with here.sessions() as session:
        assert session.scalar(sa.select(ServiceConnectionRow)) is None
