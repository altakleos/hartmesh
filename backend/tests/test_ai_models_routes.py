"""``/api/ai-models``, and what the company keys and "Provider keys" routes answer when a change would take the default model away.

The Gateway is the one ``test_provider_keys_routes`` builds on the compose
profile's rendered config, started as a Gateway start starts it
(``test_provider_key_routes_after_the_move.started``).
"""

from __future__ import annotations

import asyncio

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from fastapi.testclient import TestClient
from test_company_model_keys import remote  # noqa: F401 - fixture
from test_move_saved_keys import provider  # noqa: F401 - fixture
from test_provider_key_routes_after_the_move import SAVED, keys, started
from test_provider_keys_routes import _admin, _csrf, _person, _put, gateway  # noqa: F401 - fixture

from app.gateway.provider_keys import company
from deerflow.config.app_config import get_app_config
from deerflow.config.model_provider_catalog import load_providers
from deerflow.persistence.engine import get_session_factory

ROOT = "/api/ai-models"
KEYS = "/api/company-model-keys"
COLLEAGUE = company.Actor("colleague-id", "colleague")


@pytest.fixture
def app(gateway, monkeypatch):  # noqa: F811
    return started(gateway, monkeypatch)


@pytest.fixture
def admin(app):
    client = _admin(app)
    client.headers.update(_csrf(client))
    return client


def rows(client) -> list[str]:
    return [model["name"] for model in client.get("/api/models").json()["models"]]


def events() -> list[tuple]:
    from sqlalchemy import select

    from deerflow.persistence.model_choices import ModelChoiceEvent

    async def read():
        async with get_session_factory()() as db:
            return [(row.action, row.name, row.actor_id) for row in await db.scalars(select(ModelChoiceEvent).order_by(ModelChoiceEvent.sequence))]

    return asyncio.run(read())


def test_switch_route_takes_a_row_out_and_answers_its_facts(admin):
    before = rows(admin)
    assert len(before) >= 2
    last = before[-1]

    switched = admin.put(ROOT + "/switch", json={"name": last, "on": False})
    assert switched.status_code == 200, switched.text
    body = switched.json()
    assert (body["name"], body["on"], body["by"]) == (last, False, "owner@example.com") and body["at"]
    assert "no-store" in switched.headers["cache-control"]
    assert rows(admin) == before[:-1]
    # The page's own act again: the same facts, nothing more written.
    recorded = events()
    assert admin.put(ROOT + "/switch", json={"name": last, "on": False}).json() == body
    assert events() == recorded
    assert admin.put(ROOT + "/switch", json={"name": last, "on": True}).json()["on"] is True
    assert rows(admin) == before


def test_switch_route_refuses_a_colleagues_change_with_what_is_so_now(admin):
    from app.gateway.provider_keys import model_choices

    last = rows(admin)[-1]
    asyncio.run(model_choices.switch(get_session_factory(), last, False, COLLEAGUE))
    recorded = events()

    refused = admin.put(ROOT + "/switch", json={"name": last, "on": False})
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert (detail["code"], detail["name"], detail["on"], detail["by"]) == ("changed", last, False, "colleague") and detail["at"] and detail["message"]
    assert "no-store" in refused.headers["cache-control"]
    assert events() == recorded


def test_switch_route_refusals_each_have_a_code(admin):
    first, *others = rows(admin)
    assert admin.put(ROOT + "/switch", json={"name": first, "on": False}).json()["detail"]["code"] == "default"
    for other in others:
        assert admin.put(ROOT + "/switch", json={"name": other, "on": False}).status_code == 200
    only = admin.put(ROOT + "/switch", json={"name": first, "on": False})
    assert (only.status_code, only.json()["detail"]["code"]) == (409, "only_model")
    absent = admin.put(ROOT + "/switch", json={"name": "a/b:c@d", "on": False})
    assert (absent.status_code, absent.json()["detail"]["code"]) == (409, "absent")
    for body in ({"name": first}, {"name": first, "on": "no"}, {"name": first, "on": False, "extra": 1}, [first], {"name": "", "on": True}):
        refused = admin.put(ROOT + "/switch", json=body)
        assert (refused.status_code, refused.json()["detail"]["code"]) == (422, "invalid")


def test_default_route_checks_what_the_page_saw_only_when_told(admin):
    first, second, *_ = rows(admin)
    chosen = admin.put(ROOT + "/default", json={"name": second, "from": first})
    assert chosen.status_code == 200, chosen.text
    assert (chosen.json()["name"], chosen.json()["source"], chosen.json()["by"]) == (second, "administrator", "owner@example.com")
    assert rows(admin)[0] == second
    recorded = events()
    # Already chosen by this administrator: the same facts again.
    assert admin.put(ROOT + "/default", json={"name": second}).json() == chosen.json()
    # ``from`` is stale now: refused with the default in force, nothing written.
    stale = admin.put(ROOT + "/default", json={"name": first, "from": first})
    assert stale.status_code == 409
    assert (stale.json()["detail"]["code"], stale.json()["detail"]["name"], stale.json()["detail"]["source"]) == ("changed", second, "administrator")
    assert events() == recorded
    # Without ``from`` nothing is checked.
    assert admin.put(ROOT + "/default", json={"name": first}).status_code == 200
    assert rows(admin)[0] == first
    switched = admin.put(ROOT + "/switch", json={"name": second, "on": False})
    assert switched.status_code == 200
    off = admin.put(ROOT + "/default", json={"name": second})
    assert (off.status_code, off.json()["detail"]["code"]) == (409, "off")


def test_choices_routes_are_for_administrators_in_their_own_session(app):
    from app.gateway.routers import ai_models
    from app.gateway.routers.auth import require_session_source
    from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository

    for route in ai_models.router.routes:
        assert any(dependency.call is require_session_source for dependency in route.dependant.dependencies), route.path
    app.state.pat_repo = PersonalAccessTokenRepository(get_session_factory())
    admin = _admin(app)
    name = rows(admin)[-1]
    person = _person(app)
    for client in (person, TestClient(app)):
        for path, body in (("/switch", {"name": name, "on": False}), ("/default", {"name": name})):
            refused = client.put(ROOT + path, json=body, headers=_csrf(client))
            assert refused.status_code in {401, 403}
            assert "no-store" in refused.headers["cache-control"]
    minted = admin.post("/api/v1/auth/pats", json={"name": "automation", "scopes": ["threads:read", "threads:write"]}, headers=_csrf(admin))
    bearer = TestClient(app, headers={"Authorization": f"Bearer {minted.json()['token']}"})
    assert bearer.put(ROOT + "/switch", json={"name": name, "on": False}).status_code in {401, 403}
    assert name in rows(admin)


# ── the company keys routes ───────────────────────────────────────────────────


def _only_key(admin, monkeypatch) -> str:
    """An OpenAI key for gpt-4.1, a row the lists lack, made the default; returns the key id."""
    from app.gateway.provider_keys.discovery import address

    actor = company.Actor("owner-id", "owner")
    openai = load_providers(None).providers["openai"]
    key_id = asyncio.run(company.change(get_session_factory(), company.new_key("openai", address(openai.address), actor, False), actor, "added", key="stand-in-for-testing-only-1234", models=[{"id": "gpt-4.1"}]))
    assert admin.put(ROOT + "/default", json={"name": "openai:gpt-4.1"}).status_code == 200
    return key_id


def test_company_key_routes_refuse_taking_the_default_and_take_the_last_model_when_told(admin, monkeypatch):
    key_id = _only_key(admin, monkeypatch)
    removal = admin.delete(f"{KEYS}/{key_id}")
    assert (removal.status_code, removal.json()["detail"]["code"]) == (409, "default")
    for name in rows(admin)[1:]:
        assert admin.put(ROOT + "/switch", json={"name": name, "on": False}).status_code == 200
    removal = admin.delete(f"{KEYS}/{key_id}")
    assert (removal.status_code, removal.json()["detail"]["code"]) == (409, "last_model")
    assert admin.delete(f"{KEYS}/{key_id}?last_model=0").json()["detail"]["code"] == "last_model"
    assert admin.delete(f"{KEYS}/{key_id}?last_model=maybe").status_code == 422
    assert admin.delete(f"{KEYS}/{key_id}?last_model=1").status_code == 200
    assert rows(admin) == [] and get_app_config().default_row() is None


def test_company_key_selection_takes_the_last_model_only_when_told(admin, monkeypatch, remote):  # noqa: F811
    key_id = _only_key(admin, monkeypatch)
    for name in rows(admin)[1:]:
        assert admin.put(ROOT + "/switch", json={"name": name, "on": False}).status_code == 200
    unticked = admin.put(f"{KEYS}/{key_id}/models", json={"models": []})
    assert (unticked.status_code, unticked.json()["detail"]["code"]) == (409, "last_model")
    assert admin.put(f"{KEYS}/{key_id}/models", json={"models": [], "last_model": "yes"}).status_code == 422
    assert admin.put(f"{KEYS}/{key_id}/models", json={"models": [], "last_model": True}).status_code == 200
    assert rows(admin) == []


def test_company_key_check_says_which_models_are_switched_off(admin, remote):  # noqa: F811
    from test_company_model_keys import CANDIDATE, IDS

    admin.app.state.connection_service = type("Service", (), {"model_providers": load_providers(None)})()
    config = get_app_config()
    (row,) = [info.name for info in config.row_infos() if info.model_id == IDS[0]]
    other = next(name for name in rows(admin) if name != row)
    assert admin.put(ROOT + "/default", json={"name": other}).status_code == 200
    assert admin.put(ROOT + "/switch", json={"name": row, "on": False}).status_code == 200
    checked = admin.post(KEYS + "/check", json=CANDIDATE)
    assert checked.status_code == 200, checked.text
    by_id = {model["id"]: model for model in checked.json()["models"]}
    assert by_id[IDS[0]]["off"] is True and by_id[IDS[0]]["offered"] is True
    assert by_id[IDS[1]]["off"] is False


# ── "Provider keys" ───────────────────────────────────────────────────────────


def test_provider_keys_route_refuses_the_defaults_only_key_as_409(admin, provider):  # noqa: F811
    assert _put(admin, "deepseek", {"key": SAVED}).status_code == 200
    # ``_put`` sets a fresh CSRF cookie.
    admin.headers.update(_csrf(admin))
    assert admin.put(ROOT + "/default", json={"name": "deepseek-v4"}).status_code == 200
    removal = admin.delete("/api/provider-keys/deepseek")
    assert (removal.status_code, removal.json()["detail"]["code"]) == (409, "default")
    for name in rows(admin)[1:]:
        assert admin.put(ROOT + "/switch", json={"name": name, "on": False}).status_code == 200
    removal = admin.delete("/api/provider-keys/deepseek")
    assert (removal.status_code, removal.json()["detail"]["code"]) == (409, "last_model")
    assert SAVED not in removal.text and len(keys()) == 1
