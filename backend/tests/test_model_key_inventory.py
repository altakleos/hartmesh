"""Public gateway responses when a provider's selection or availability changes."""

import asyncio
from datetime import UTC

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from fastapi.testclient import TestClient
from test_ai_models_routes import ROOT as AI
from test_ai_models_routes import admin as admin
from test_ai_models_routes import app as app
from test_ai_models_routes import events, overview
from test_company_keys import ANSWER, agent, ask
from test_company_model_keys import ADD, CANDIDATE, IDS, KEY, ROOT, last
from test_company_model_keys import remote as remote
from test_move_saved_keys import provider as provider
from test_provider_key_routes_after_the_move import OTHER, SAVED, keys
from test_provider_keys_routes import _person, _put
from test_provider_keys_routes import gateway as gateway

from app.gateway.provider_keys import company
from app.gateway.provider_keys.discovery import Destination, ProbeError
from deerflow.config.app_config import get_app_config
from deerflow.config.model_provider_catalog import load_providers
from deerflow.persistence.company_models import CompanyModelKey
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository

NEW = "synthetic-alternative-12345"


def add(admin, models=IDS):
    return ROOT + "/" + last(admin.post(ROOT, json=dict(ADD, models=models)))["id"]


def test_provider_label_from_installation(admin, remote):
    add(admin)
    catalog = load_providers(None)
    name = "Z\u0301eta"
    catalog.providers["openai"] = catalog.providers["openai"].model_copy(update={"name": name})
    admin.app.state.connection_service = type("Service", (), {"model_providers": catalog})()
    assert overview(admin)["model_providers"]["openai"] == {"name": name, "letter": "Z\u0301", "picture": None}
    del catalog.providers["openai"]
    assert overview(admin)["model_providers"]["openai"] == {"name": "openai", "letter": "O", "picture": None}


def test_payment_follows_priority_on_commit(admin, remote):
    path = add(admin)
    target = next(row for row in overview(admin)["rows"] if len(row["asked"]) == 2)
    if target["default"]:
        other = next(row for row in overview(admin)["rows"] if row["name"] != target["name"])
        assert admin.put(AI + "/default", json={"name": other["name"], "company_pays": True}).status_code == 200
    assert admin.put(path + "/first", json={"first": True}).status_code == 200
    before = events()
    choice = {"name": target["name"]}
    blocked = admin.put(AI + "/default", json=choice)
    assert blocked.status_code == 409
    detail = blocked.json()["detail"]
    assert detail["code"] == "company_pays"
    assert detail["asked"] == next(r for r in overview(admin)["rows"] if r["name"] == target["name"])["asked"][0]
    assert admin.put(AI + "/default", json=dict(choice, company_pays="yes")).status_code == 422
    assert events() == before
    assert admin.put(path + "/first", json={"first": False}).status_code == 200
    assert admin.put(AI + "/default", json=dict(choice, company_pays=True)).status_code == 200


def test_visibility_controls_only_fresh_enrollment(admin, remote):
    pack = get_app_config().product_pack
    pack.model_verification = False
    for path, body in [(ROOT + "/check", CANDIDATE), (ROOT, ADD)]:
        response = admin.post(path, json=body)
        assert response.status_code == 422 and response.json()["detail"]["code"] == "invalid"
    assert not remote
    pack.model_verification = True
    path = add(admin)
    pack.model_verification = False
    assert admin.post(ROOT, json=dict(ADD, key=NEW)).status_code == 422
    assert overview(admin)["model_providers"]["openai"]["name"] == "OpenAI"
    assert admin.post(path + "/discover").status_code == 200
    assert last(admin.put(path, json={"key": NEW}))["replaced"]
    assert admin.put(path + "/first", json={"first": True}).is_success
    assert admin.put(path + "/models", json={"models": IDS[:1]}).is_success
    assert admin.delete(path).is_success


def test_legacy_enrollment_restriction(admin, provider):
    pack = get_app_config().product_pack
    pack.model_verification = False
    assert _put(admin, "deepseek", {"key": SAVED}).status_code == 409
    assert not keys()
    pack.model_verification = True
    assert _put(admin, "deepseek", {"key": SAVED}).is_success
    get_app_config().product_pack.model_verification = False
    assert ask(agent("deepseek-v4")) == ANSWER
    assert [request.key for request in provider.seen] == [SAVED]
    assert _put(admin, "deepseek", {"key": OTHER}).is_success


def test_legacy_update_cannot_split_off_a_second_untested_key(admin):
    assert _put(admin, "deepseek", {"key": SAVED}).is_success
    (row,) = keys()
    asyncio.run(company.change(get_session_factory(), row, company.Actor("one", "One"), "selection", models=[*row.models, {"id": "deepseek-v4-flash"}]))
    get_app_config().product_pack.model_verification = False
    refusal = _put(admin, "deepseek", {"key": OTHER})
    assert refusal.status_code == 409 and refusal.json()["detail"]["code"] == "unknown_provider"
    assert len(keys()) == 1


def test_inventory_diff_records_the_full_listing(admin, remote, monkeypatch):
    path = add(admin)
    (before,) = keys()
    assert before.reached == IDS + ["skip", "narrow", "$SAMPLE_MODEL"]
    assert KEY not in str(before.reached)
    timeline = admin.get(ROOT + "/events").json()

    async def listing(self, key):
        if key == KEY:
            return ["narrow", "third"]
        return IDS + ["replacement"]

    monkeypatch.setattr(Destination, "discover", listing)
    response = admin.post(path + "/discover").json()
    assert response["new"] == ["third"] and response["reached"] == 2
    assert response["since"] and response["since"] == before.reached_at.replace(tzinfo=UTC).isoformat()
    (after,) = keys()
    assert after.reached == ["narrow", "third"] and after.version == before.version
    assert admin.get(ROOT + "/events").json() == timeline
    assert last(admin.put(path, json={"key": NEW}))["replaced"]
    assert keys()[0].reached == IDS + ["replacement"]


def test_inventory_read_does_not_probe_or_decrypt(admin, remote, monkeypatch):
    path = add(admin)
    remote.clear()

    def forbidden(*args):
        pytest.fail("unexpected key operation")

    monkeypatch.setattr(company, "read_key", forbidden)
    monkeypatch.setattr(company, "reserve_check", forbidden)
    response = admin.get(path + "/choices")
    assert response.is_success and "no-store" in response.headers["cache-control"]
    assert [m["id"] for m in response.json()["models"]] == IDS + ["skip", "narrow", "$SAMPLE_MODEL"]
    assert not remote


def test_inventory_requires_interactive_administrator(admin, remote):
    app = admin.app
    path = add(admin) + "/choices"
    app.state.pat_repo = PersonalAccessTokenRepository(get_session_factory())
    minted = admin.post("/api/v1/auth/pats", json={"name": "agent", "scopes": ["threads:read"]})
    token = TestClient(app, headers={"Authorization": f"Bearer {minted.json()['token']}"})
    for client in (TestClient(app), _person(app), token):
        response = client.get(path)
        assert response.status_code in (401, 403) and "no-store" in response.headers["cache-control"]


def test_refresh_charges_one_check_and_cached_reads_are_free(admin, remote):
    path = add(admin)
    for _ in range(4):
        assert admin.get(path + "/choices").is_success
        assert admin.post(path + "/discover").is_success
    assert admin.get(path + "/choices").is_success
    assert admin.post(path + "/discover").status_code == 429


def test_initial_scan_for_imported_keys(admin, remote, monkeypatch):
    path = add(admin)

    async def reset():
        async with get_session_factory().begin() as db:
            row = await db.get(CompanyModelKey, keys_sequence)
            row.reached = row.reached_at = None

    keys_sequence = keys()[0].sequence
    asyncio.run(reset())
    assert [m["id"] for m in admin.get(path + "/choices").json()["models"]] == IDS
    first = admin.post(path + "/discover").json()
    assert first["new"] == [] and first["since"] is None and first["reached"] == 5
    (row,) = keys()

    async def offline(*args):
        raise ProbeError("timeout")

    monkeypatch.setattr(Destination, "discover", offline)
    assert admin.post(path + "/discover").status_code == 422
    assert keys()[0].reached_at == row.reached_at and keys()[0].reached == row.reached


@pytest.mark.parametrize("error", ["missing", "model", "refused", "timeout", "limit", "not_now", "no_answer"])
def test_replacement_decisions(admin, remote, monkeypatch, error):
    path = add(admin)
    remote.clear()

    async def listing(self, key):
        assert key == NEW
        return IDS[:1] if error == "missing" else IDS

    async def probe(self, key, name):
        assert key == NEW
        if name == IDS[1]:
            raise ProbeError(error)

    monkeypatch.setattr(Destination, "discover", listing)
    monkeypatch.setattr(Destination, "test", probe)
    result = last(admin.put(path, json={"key": NEW}))
    if error in {"missing", "model", "refused"}:
        assert not result["replaced"] and result["lost"] == IDS[1:]
        assert keys()[0].version == 1
        assert admin.put(path, json={"key": NEW, "models": IDS}).status_code == 422
        assert last(admin.put(path, json={"key": NEW, "models": IDS[:1]}))["replaced"]
        assert keys()[0].models == [{"id": IDS[0]}]
    else:
        assert result["replaced"] and keys()[0].models == [{"id": m} for m in IDS]


def test_retest_keeps_timeouts_without_using_check_slots(admin, remote, monkeypatch):
    path = add(admin)

    async def blocked(*args):
        raise ProbeError("timeout")

    monkeypatch.setattr(Destination, "test", blocked)
    assert last(admin.put(path, json={"key": NEW}))["reason"] == "none"

    def forbidden(*args):
        pytest.fail("unexpected check")

    monkeypatch.setattr(company, "reserve_check", forbidden)
    assert last(admin.put(path, json={"key": NEW, "models": IDS[:1]}))["replaced"]


def test_replacement_must_serve_an_exclusive_default(admin, remote, monkeypatch):
    path = add(admin)
    assert admin.put(AI + "/default", json={"name": "openai:gpt-4.1", "company_pays": True}).is_success

    async def test(self, key, name):
        if name == IDS[1]:
            raise ProbeError("timeout")

    monkeypatch.setattr(Destination, "test", test)
    assert last(admin.put(path, json={"key": NEW}))["reason"] == "default"
    assert keys()[0].version == 1


def test_mutations_return_current_revision(admin, remote):
    path = add(admin)
    (row,) = admin.get(ROOT).json()["keys"]
    remote.clear()
    for bad in (True, "1", None, 1.0):
        assert admin.put(path + "/first", json={"first": True, "version": bad}).status_code == 422
    assert admin.delete(path + "?version=1.0").status_code == 422
    for request in (
        admin.put(path, json={"version": 0, "key": NEW}),
        admin.put(path + "/first", json={"version": 0, "first": True}),
        admin.put(path + "/models", json={"version": 2, "models": IDS[:1]}),
        admin.delete(path + "?version=0"),
    ):
        assert request.status_code == 409
        detail = request.json()["detail"]
        assert detail["code"] == "changed" and all(detail[k] == v for k, v in row.items())
    assert not remote and keys()[0].version == 1
    assert admin.put(path + "/first", json={"first": True, "version": 1}).status_code == 200
    assert admin.delete(path + "?version=2").status_code == 200


@pytest.mark.parametrize("remove", [True, False])
def test_concurrent_change_during_a_probe_prevents_the_save(admin, remote, monkeypatch, remove):
    path = add(admin)
    original = keys()[0]

    async def listing(self, key):
        await company.change(get_session_factory(), original, company.Actor("other", "Other"), "removed" if remove else "first", first=True)
        return IDS

    monkeypatch.setattr(Destination, "discover", listing)
    result = last(admin.put(path, json={"key": NEW, "version": 1}))
    assert not result["replaced"] and result["code"] == "changed"
    if remove:
        assert not keys()
    else:
        assert result["first"] and result["version"] == 2
        assert company.read_key(keys()[0], company.cipher()).key == KEY


def test_confirmation_refused_and_late_inventory(admin, remote, monkeypatch):
    path = add(admin)

    async def late(*args):
        raise ProbeError("timeout")

    async def refused(*args):
        raise ProbeError("refused")

    monkeypatch.setattr(Destination, "discover", late)
    monkeypatch.setattr(Destination, "test", refused)
    answer = {"key": NEW, "models": IDS[:1]}
    rejected = last(admin.put(path, json=answer))
    assert not rejected["replaced"] and rejected["lost"] == IDS[:1] and keys()[0].version == 1
    monkeypatch.setattr(Destination, "test", late)
    assert last(admin.put(path, json=answer))["replaced"]
    assert keys()[0].reached is None and keys()[0].reached_at is None
