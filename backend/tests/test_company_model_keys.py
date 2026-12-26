"""The separate administrator key store and provider calls use only local stand-ins."""

import ipaddress
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from test_provider_keys_routes import _admin, _csrf, _person
from test_provider_keys_routes import gateway as gateway

from app.gateway.provider_keys.cipher import PREVIOUS_WRAPPING_KEY_ENV, WRAPPING_KEY_ENV
from deerflow.config.app_config import get_app_config
from deerflow.config.model_provider_catalog import load_providers
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository

ROOT = "/api/company-model-keys"
KEY = "stand-in-for-testing-only-1234"
NOTE = "private-detail-from-stand-in"
IDS = ["gpt-6.1-terra", "gpt-4.1"]
CANDIDATE = {"provider": "openai", "key": KEY}
ADD = {**CANDIDATE, "models": IDS}
SCRIPT = Path(__file__).resolve().parents[2] / "deploy/compose/scripts/ensure-model-secret.py"


@pytest.fixture
def admin(gateway, monkeypatch):
    gateway.state.connection_service = SimpleNamespace(model_providers=load_providers(None))
    client = _admin(gateway)
    client.headers.update(_csrf(client))
    return client


@pytest.fixture
def catalogue(monkeypatch):
    """Allow the test to replace the shared catalogue."""
    from app.gateway.provider_keys import company

    providers = load_providers(None).providers
    monkeypatch.setattr(company, "catalogue", lambda config=None: providers)
    return providers


def last(response):
    """The last line of a streamed answer: the whole answer, the results in the order chosen."""
    assert response.status_code == 200 and response.headers["content-type"].startswith("application/x-ndjson"), response.text
    return json.loads(response.text.splitlines()[-1])


@pytest.fixture
def remote(monkeypatch):
    calls = []

    async def reply(self, request):
        await request.aread()
        calls.append(request)
        key = request.headers["authorization"].removeprefix("Bearer ")
        if key == "slow":
            raise httpx.ReadTimeout(NOTE)
        if key == "offline":
            raise httpx.ConnectError(NOTE)
        if key == "refused":
            return httpx.Response(401, text=NOTE)
        if key == "redirect":
            return httpx.Response(302, headers={"Location": "https://127.0.0.1/"})
        if key == "large":
            return httpx.Response(200, content=b" " * (2**21 + 1))
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": i} for i in IDS + ["skip", "narrow", "$SAMPLE_MODEL", key]]})
        if json.loads(request.content)["model"] == "skip":
            return httpx.Response(403, text=NOTE)
        if request.url.path.endswith("/responses"):
            return httpx.Response(200, json={"output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reply)
    monkeypatch.setattr("deerflow.mcp.personal_network.resolve_host_addresses", lambda host: [ipaddress.ip_address("93.184.216.34")])
    return calls


@pytest.mark.parametrize("first", [False, True])
def test_preview_reports_key_priority_and_artwork(admin, remote, first):
    get_app_config().model_policy["company_keys"]["first"] = first
    checked = admin.post(ROOT + "/check", json=CANDIDATE).json()
    assert checked["first"] is first
    assert checked["models"][1]["logo"]["letter"] == "O"
    custom = admin.post(ROOT + "/check", json={"key": KEY, "address": "https://sample.example/v1"}).json()
    assert custom["first"] is first
    assert custom["models"][0]["logo"] == {"picture": None, "letter": "G"}


def test_store_and_inspect(admin, remote, tmp_path, caplog):
    prior = admin.get("/api/models").json()
    get_app_config().model_policy["company_keys"]["first"] = True
    checked = admin.post(ROOT + "/check", json=CANDIDATE)
    assert checked.status_code == 200, checked.text
    assert checked.json()["models"][0]["offered"]
    assert checked.json()["models"][1]["name"] == "gpt-4.1"
    added = admin.post(ROOT, json=ADD)
    assert added.status_code == 200, added.text
    assert [r["id"] for r in last(added)["results"] if r["ok"]] == IDS
    listed = admin.get(ROOT)
    (item,) = listed.json()["keys"]
    assert item["provider"] == "openai" and item["last_four"] == "1234"
    assert item["added_by"] and item["added_at"] and item["first"] and item["readable"]
    assert item["models"] == IDS
    events = admin.get(ROOT + "/events")
    assert events.json()["events"][0]["action"] == "added"
    assert item["added_by_id"] and item["added_by_id"] == events.json()["events"][0]["actor_id"]
    assert all("no-store" in r.headers["cache-control"] and KEY not in r.text for r in [checked, added, listed, events])
    assert KEY not in caplog.text and KEY.encode() not in (tmp_path / "gateway.db").read_bytes()
    # The row of the lists the key reaches is listed once; the model no row is comes after the rows.
    after = admin.get("/api/models").json()
    assert after["models"][:-1] == prior["models"] and after["models"][-1]["name"] == "openai:gpt-4.1"
    assert KEY not in json.dumps(after)
    assert all(request.headers["authorization"] == "Bearer " + KEY for request in remote)
    assert len([r for r in remote if r.method == "POST"]) == 2
    duplicate = admin.post(ROOT, json=ADD)
    assert duplicate.status_code == 409 and duplicate.json()["detail"]["message"] == "This key is already here."


def test_mutations_and_replacement(admin, remote, monkeypatch):
    from app.gateway.routers import company_model_keys as api

    now = 2000
    monkeypatch.setattr(api, "_clock", lambda: now)
    for n in (19, 20):
        assert admin.post(ROOT, json=dict(ADD, key="x" * n)).status_code == 200
    a, b = admin.get(ROOT).json()["keys"]
    assert a["last_four"] is None and b["last_four"] == "xxxx"
    url = ROOT + "/" + a["id"]
    assert admin.put(url + "/first", json={"first": True}).status_code == 200
    assert admin.post(url + "/discover").json()["models"]
    edited = admin.put(url + "/models", json={"models": ["skip", "gpt-4.1"]})
    assert last(edited)["results"][0]["ok"] is False
    assert last(edited)["results"][0]["message"] and NOTE not in edited.text
    assert admin.put(url, json={"key": "refused"}).status_code == 422
    assert admin.get(ROOT).json()["keys"][0]["last_four"] is None
    now += 61
    changed = admin.put(url, json={"key": KEY})
    assert last(changed)["results"] == [{"id": "gpt-4.1", "ok": True}]
    first, second = admin.get(ROOT).json()["keys"]
    assert second == b and first == dict(a, first=True, last_four="1234", models=["gpt-4.1"], version=first["version"])
    assert first["version"] > a["version"]
    assert admin.delete(url).status_code == 200
    assert admin.get(ROOT).json()["keys"] == [b]


def test_an_unchanged_selection_keeps_every_named_model_of_one_model_id(admin, remote):
    import asyncio

    from app.gateway.provider_keys import company
    from app.gateway.provider_keys.discovery import address

    actor = company.Actor("admin-1", "admin")
    where = address(load_providers(None).providers["openai"].address)
    # Two models an earlier release saved, both of one model id, on one key.
    named = [{"id": "gpt-4.1", "name": name, "entry": {"max_tokens": tokens}, "place": place} for place, (name, tokens) in enumerate((("fast", 1000), ("long", 8000)))]
    key_id = asyncio.run(company.change(get_session_factory(), company.new_key("openai", where, actor, False), actor, "added", key=KEY, models=named))

    kept = admin.put(f"{ROOT}/{key_id}/models", json={"models": ["gpt-4.1"]})
    assert kept.status_code == 200
    assert last(kept) == {"id": key_id, "results": [], "added": [], "gone": []}
    (row,) = asyncio.run(company.keys(get_session_factory()))
    assert [model["name"] for model in row.models] == ["fast", "long"]


def test_partial_and_literal(admin, remote, monkeypatch, caplog):
    monkeypatch.setenv("SAMPLE_KEY", "not-the-candidate")
    monkeypatch.setenv("SAMPLE_MODEL", "not-the-model")
    result = admin.post(ROOT, json=dict(ADD, key="$SAMPLE_KEY", models=["skip", "$SAMPLE_MODEL"]))
    assert result.status_code == 200
    assert [r["ok"] for r in last(result)["results"]] == [False, True]
    assert admin.get(ROOT).json()["keys"][0]["models"] == ["$SAMPLE_MODEL"]
    assert all(c.headers["authorization"] == "Bearer $SAMPLE_KEY" for c in remote)
    # Concurrent checks may finish in either order.
    assert {json.loads(c.content)["model"] for c in remote if c.method == "POST"} == {"skip", "$SAMPLE_MODEL"}
    assert NOTE not in result.text + caplog.text


def test_checks_bounded_and_fixed(admin, remote, caplog, monkeypatch):
    from app.gateway.routers import company_model_keys as api

    now = 1000
    monkeypatch.setattr(api, "_clock", lambda: now)
    for key, code in [("refused", "refused"), ("offline", "no_answer"), ("slow", "timeout"), ("large", "no_answer"), ("redirect", "address")]:
        response = admin.post(ROOT + "/check", json=dict(CANDIDATE, key=key))
        assert response.status_code == 422 and response.json()["detail"]["code"] == code
        assert NOTE not in response.text + caplog.text and "no-store" in response.headers["cache-control"]
    assert admin.post(ROOT + "/check", json=CANDIDATE).status_code == 429
    assert len(remote) == 5
    now += 61
    assert admin.post(ROOT + "/check", json=CANDIDATE).status_code == 200


def test_only_public_and_pinned(admin, remote, monkeypatch):
    for address in ["http://sample.example", "https://127.0.0.1", "https://10.0.0.1", "https://169.254.169.254", "https://sample.example/../escape"]:
        result = admin.post(ROOT + "/check", json={"key": KEY, "address": address})
        assert result.status_code == 422 and result.json()["detail"]["code"] == "address"
    assert not remote


def test_public_address_revalidated_and_immutable(admin, remote, monkeypatch):
    data = {"key": KEY, "address": "https://sample.example/v1"}
    checked = admin.post(ROOT + "/check", json=data)
    assert checked.status_code == 200
    assert str(remote[0].url) == "https://93.184.216.34/v1/models"
    assert remote[0].headers["host"] == "sample.example"
    shown = [one["id"] for one in checked.json()["companies"]]
    assert admin.post(ROOT, json={**data, "models": IDS, "companies": shown}).status_code == 200
    url = ROOT + "/" + admin.get(ROOT).json()["keys"][0]["id"]
    assert admin.put(url, json=dict(data, address="https://elsewhere.example")).status_code == 422
    monkeypatch.setattr("deerflow.mcp.personal_network.resolve_host_addresses", lambda host: [ipaddress.ip_address("10.1.0.1")])
    count = len(remote)
    assert admin.post(url + "/discover").json()["detail"]["code"] == "address"
    assert len(remote) == count


def test_access(admin, gateway):
    gateway.state.pat_repo = PersonalAccessTokenRepository(get_session_factory())
    minted = admin.post("/api/v1/auth/pats", json={"name": "automation", "scopes": ["threads:read"]})
    token = TestClient(gateway, headers={"Authorization": f"Bearer {minted.json()['token']}"})
    for client in (_person(gateway), token, TestClient(gateway)):
        for response in (client.get(ROOT), client.post(ROOT, json=ADD, headers=_csrf(client))):
            assert response.status_code in {401, 403} and "no-store" in response.headers["cache-control"]
            assert KEY not in response.text
    admin.headers.clear()
    refused = admin.post(ROOT, json=ADD)
    assert refused.status_code == 403 and "no-store" in refused.headers["cache-control"]


def test_locked_and_secret(admin, remote, monkeypatch):
    monkeypatch.delenv(WRAPPING_KEY_ENV)
    assert admin.post(ROOT, json=ADD).status_code == 409
    assert WRAPPING_KEY_ENV in admin.get(ROOT).text
    monkeypatch.setenv(WRAPPING_KEY_ENV, "w" * 44)
    for mode in ["layered", "earlier form"]:
        policy = get_app_config().model_policy
        policy.update(mode="bundle", company_keys={"allowed": True, "first": False})
        assert admin.post(ROOT, json=ADD).status_code == 200
        policy.update(mode=mode, company_keys={"allowed": mode == "earlier form"})
        current = admin.get(ROOT).json()
        assert current["provider_managed"]
        url = ROOT + "/" + current["keys"][0]["id"]
        assert admin.post(ROOT, json=ADD).status_code == 409
        assert admin.put(url, json={"key": "new"}).status_code == 409
        assert admin.delete(url).status_code == 200


def test_rotation_binding_and_atomicity(admin, remote, monkeypatch, tmp_path):
    import asyncio

    from app.gateway.provider_keys.company import rewrap

    with sqlite3.connect(tmp_path / "gateway.db") as db:
        db.execute("CREATE TRIGGER fail_event BEFORE INSERT ON company_model_events BEGIN SELECT RAISE(ABORT, 'no event'); END")
        # The tests have answered already: the save that fails at the end is told in the last line.
        assert last(admin.post(ROOT, json=ADD))["code"] == "unavailable"
        assert admin.get(ROOT).json()["keys"] == []
        db.execute("DROP TRIGGER fail_event")
        for key in [KEY, "second-value"]:
            assert admin.post(ROOT, json=dict(ADD, key=key)).status_code == 200
        monkeypatch.setenv(PREVIOUS_WRAPPING_KEY_ENV, "w" * 44)
        monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
        assert all(k["readable"] for k in admin.get(ROOT).json()["keys"])
        asyncio.run(rewrap(get_session_factory()))
        monkeypatch.delenv(PREVIOUS_WRAPPING_KEY_ENV)
        assert all(k["readable"] for k in admin.get(ROOT).json()["keys"])
        first, second = admin.get(ROOT).json()["keys"]
        db.execute("UPDATE company_model_keys SET ciphertext=(SELECT ciphertext FROM company_model_keys WHERE id=?) WHERE id=?", (first["id"], second["id"]))
        db.commit()
        assert not admin.get(ROOT).json()["keys"][1]["readable"]
        assert admin.put(ROOT + "/" + second["id"], json={"key": "another-value"}).status_code == 200
        assert admin.get(ROOT).json()["keys"][1]["readable"]


def test_upgrade_secret(tmp_path):
    path = tmp_path / ".env"
    path.write_text("OTHER=unchanged\n")
    env = dict(os.environ)
    env.pop(WRAPPING_KEY_ENV, None)

    def run():
        return subprocess.run([sys.executable, str(SCRIPT), str(path)], env=env, capture_output=True, text=True)

    assert run().returncode == 0
    saved = path.read_text()
    assert saved.startswith("OTHER=unchanged\n") and len(saved.split(WRAPPING_KEY_ENV + "=")[1].strip()) >= 32
    assert run().returncode == 0 and path.read_text() == saved
    path.unlink()
    assert run().returncode != 0 and not path.exists()


def test_current_run_still_uses_the_installed_setting(admin, remote, monkeypatch):
    from test_provider_keys_routes import SEED

    from deerflow.models.factory import create_chat_model

    seen = []

    def reply(self, request, **kwargs):
        seen.append(request.headers["authorization"])
        # The bundle's first OpenAI row speaks the Responses API.
        output = [{"id": "msg_1", "type": "message", "status": "completed", "role": "assistant", "content": [{"type": "output_text", "text": "OK", "annotations": []}]}]
        return httpx.Response(200, json={"id": "resp_1", "object": "response", "created_at": 1, "status": "completed", "model": "gpt-6.1-terra", "output": output}, request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", reply)

    def run():
        answer = create_chat_model(name="gpt-6.1-terra", app_config=get_app_config(), attach_tracing=False).invoke("sample")
        assert "OK" in str(answer.content)

    run()
    assert last(admin.post(ROOT, json=ADD))["id"]
    run()
    assert seen == ["Bearer " + SEED] * 2


@pytest.mark.skipif(os.name != "posix" or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="a folder no one may read needs POSIX permissions and a user other than root")
def test_a_start_without_the_secret_holds_the_bundled_providers_when_the_packs_cannot_be_read(admin, tmp_path, monkeypatch):
    """Without the secret a start holds the model providers for their signs alone: a pack it cannot read stops nothing."""
    import asyncio

    from app.gateway.provider_keys.company import load
    from deerflow.config import company_keys
    from deerflow.config.model_provider_catalog import carried

    monkeypatch.delenv(WRAPPING_KEY_ENV, raising=False)
    folder = tmp_path / "pack" / "models" / "providers"
    folder.mkdir(parents=True)
    loaded = get_app_config()
    started_with = loaded.model_copy(update={"product_pack": loaded.product_pack.model_copy(update={"path": str(tmp_path / "pack")})})
    folder.chmod(0)
    try:
        asyncio.run(load(get_session_factory(), started_with))
    finally:
        folder.chmod(0o700)

    assert company_keys.held().keys == ()
    assert set(company_keys.held().providers) == set(carried())


def test_the_gateway_holds_the_store_at_start_and_after_each_change(admin, remote, monkeypatch):
    import asyncio

    from test_provider_keys_routes import SEED

    from app.gateway.provider_keys.company import load
    from deerflow.config import company_keys
    from deerflow.models.factory import create_chat_model

    seen = []

    def reply(self, request, **kwargs):
        seen.append(request.headers["authorization"].removeprefix("Bearer "))
        output = [{"id": "msg_1", "type": "message", "status": "completed", "role": "assistant", "content": [{"type": "output_text", "text": "OK", "annotations": []}]}]
        return httpx.Response(200, json={"id": "resp_1", "object": "response", "created_at": 1, "status": "completed", "model": "gpt-6.1-terra", "output": output}, request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", reply)

    def asked():
        create_chat_model(name="gpt-6.1-terra", app_config=get_app_config(), attach_tracing=False).invoke("sample")
        return seen[-1]

    added = last(admin.post(ROOT, json=ADD))["id"]
    assert asked() == SEED
    # The Gateway knows the key is at its provider's own address.
    (held,) = company_keys.held().keys
    assert held.own_address and held.key == KEY and held.models == tuple(IDS)
    assert admin.put(f"{ROOT}/{added}/first", json={"first": True}).status_code == 200
    assert asked() == KEY
    # So the row's own request goes with the key, with no public-address mark.
    assert get_app_config().get_model_config("gpt-6.1-terra").endpoint_policy is None
    # A start holds what the store has, and nothing else.
    company_keys.forget()
    assert asked() == SEED
    # The start reads the pack from the configuration it was given, whatever
    # the process-wide lookup would find (here: nothing).
    started_with = get_app_config()
    with monkeypatch.context() as start:

        def no_configuration_file():
            raise FileNotFoundError("config.yaml")

        start.setattr("app.gateway.provider_keys.company.get_app_config", no_configuration_file)
        asyncio.run(load(get_session_factory(), started_with))
    assert asked() == KEY
    # Without the secret a start still succeeds: no key can be read, none is held or used.
    monkeypatch.delenv(WRAPPING_KEY_ENV)
    asyncio.run(load(get_session_factory(), get_app_config()))
    assert company_keys.held().keys == ()
    assert asked() == SEED
    # The model providers are held alone: the model handler reads its signs from their entries.
    assert set(company_keys.held().providers) == set(load_providers(get_app_config().product_pack.path).providers)
    assert admin.delete(f"{ROOT}/{added}").status_code == 200
    assert company_keys.held().keys == ()
    assert asked() == SEED


def test_each_key_change_through_the_routes_builds_the_next_messages_line(admin, remote):
    """Adding a key, asking it first, asking it as a backup and removing it each change the line the next run reads."""
    from app.gateway.deps import get_config
    from deerflow.models.fallbacks import resolve_model_fallbacks

    def line():
        # What a run's context is given, and the line the lead agent resolves from it.
        config = get_config()
        places = [config.key_ref_of(place.name).kind for place in resolve_model_fallbacks("gpt-6.1-terra", app_config=config)]
        return config.key_ref_of("gpt-6.1-terra").kind, places

    own, places = line()
    assert own == "provider" and places and "company" not in places
    added = last(admin.post(ROOT, json=ADD))["id"]
    # The company's key stands first in the row's line, behind the list's key; it also brings
    # gpt-4.1, which no list row offers, at the end.
    assert line() == ("provider", ["company", *places, "company"])
    assert admin.put(f"{ROOT}/{added}/first", json={"first": True}).status_code == 200
    assert line() == ("company", ["provider", *places, "company"])
    assert admin.put(f"{ROOT}/{added}/first", json={"first": False}).status_code == 200
    assert line() == ("provider", ["company", *places, "company"])
    assert admin.delete(f"{ROOT}/{added}").status_code == 200
    assert line() == ("provider", places)


def test_a_key_the_secret_cannot_open_is_named_in_the_log(caplog):
    """A key used first that the secret cannot open gives way to the lists' key, and the log says so without the key."""
    import logging

    from app.gateway.provider_keys.company import _held

    row = SimpleNamespace(id="kept", sequence=1, provider=None, address="https://llm.example.test/v1", ciphertext=b"sealed", models=[{"id": "m"}], first=True)
    with caplog.at_level(logging.WARNING, logger="app.gateway.provider_keys.company"):
        (held,) = _held([row], None, {})
    assert held.key is None
    assert "1 of 1 company model keys cannot be opened" in caplog.text
    assert "sealed" not in caplog.text


def test_a_key_is_at_its_providers_own_address_only_there():
    from app.gateway.provider_keys.company import _own_address
    from app.gateway.provider_keys.discovery import address

    providers = load_providers(None).providers
    own = address(providers["openai"].address)
    assert _own_address(SimpleNamespace(provider="openai", address=own), providers)
    assert not _own_address(SimpleNamespace(provider="openai", address="https://elsewhere.example.test/v1"), providers)
    assert not _own_address(SimpleNamespace(provider=None, address=own), providers)
    assert not _own_address(SimpleNamespace(provider="no-such-provider", address=own), providers)


def test_alias_and_path_boundaries(admin, catalogue, remote):
    provider = catalogue["openai"]
    provider.same_as["narrow"] = "openai:gpt-6.1-terra"
    response = admin.post(ROOT + "/check", json=CANDIDATE)
    choices = {row["id"]: row for row in response.json()["models"]}
    assert choices["narrow"]["same_as"] == "openai:gpt-6.1-terra" and choices["narrow"]["offered"]
    assert choices["gpt-4.1"]["capabilities"]["supports_vision"] is True
    assert KEY not in choices
    provider.same_as["narrow"] = "openai:gpt-4.1"
    choices = {m["id"]: m for m in admin.post(ROOT + "/check", json=CANDIDATE).json()["models"]}
    assert choices["narrow"]["name"] == "gpt-4.1" and choices["narrow"]["capabilities"]["supports_vision"]
    provider.listing.path = "/../outside"
    refused = admin.post(ROOT + "/check", json=CANDIDATE)
    assert refused.json()["detail"]["code"] == "address"
    assert len(remote) == 2


@pytest.mark.parametrize("field", ["x-api-key", "x-goog-api-key"])
@pytest.mark.asyncio
async def test_provider_specific_listing_and_message(monkeypatch, field):
    from app.gateway.provider_keys.discovery import Destination

    provider = load_providers(None).providers["anthropic" if field == "x-api-key" else "gemini"]
    dest = Destination(provider, provider.address)
    seen = []

    async def reply(self, request):
        seen.append(request.url.path)
        assert request.headers[field] == KEY and "authorization" not in request.headers
        if request.method == "GET":
            data = {"data": [{"id": "demo"}]} if field == "x-api-key" else {"models": [{"name": "models/demo"}]}
        else:
            data = {"content": [{"text": "ok"}]} if field == "x-api-key" else {"candidates": [{"content": {}}]}
        return httpx.Response(200, json=data)

    monkeypatch.setattr("deerflow.mcp.personal_network.resolve_host_addresses", lambda host: [ipaddress.ip_address("93.184.216.34")])
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reply)
    assert await dest.discover(KEY) == ["demo"]
    await dest.test(KEY, "demo")
    assert seen == (["/v1/models", "/v1/messages"] if field == "x-api-key" else ["/v1beta/models", "/v1beta/models/demo:generateContent"])


def test_reject_invalid_body(admin, remote, caplog):
    for content in (KEY, KEY * 5000, json.dumps(dict(ADD, unexpected=KEY))):
        response = admin.post(ROOT, content=content)
        assert response.status_code == 422 and "no-store" in response.headers["cache-control"]
        assert KEY not in response.text + caplog.text
    assert not remote


def test_unavailable_upgrade_destination(tmp_path):
    path = tmp_path / "settings"
    env = dict(os.environ)
    env.pop(WRAPPING_KEY_ENV, None)
    path.write_text("OTHER=1\n")
    path.chmod(0o400)
    run = subprocess.run([sys.executable, str(SCRIPT), str(path)], env=env, capture_output=True, text=True)
    assert run.returncode and WRAPPING_KEY_ENV in run.stderr
    assert path.read_text() == "OTHER=1\n"
    env[WRAPPING_KEY_ENV] = "a" * 44
    assert subprocess.run([sys.executable, str(SCRIPT), str(path)], env=env, capture_output=True).returncode == 0
    assert path.read_text() == "OTHER=1\n"


def test_disallows_key_in_custom_address(admin, remote, caplog):
    data = {"address": "https://service.example/v1/" + KEY, "key": KEY}
    for url, body in [(ROOT + "/check", data), (ROOT, dict(data, models=IDS))]:
        response = admin.post(url, json=body)
        assert response.status_code == 422 and KEY not in response.text
    assert not remote
    assert KEY not in admin.get(ROOT).text + caplog.text


def test_same_provider_different_endpoint(admin, remote, catalogue):
    assert last(admin.post(ROOT, json=ADD))["id"]
    catalogue["openai"].address = "https://another.example/v1"
    count = len(remote)
    assert admin.post(ROOT, json=ADD).json()["detail"]["code"] == "duplicate"
    assert len(remote) == count


def test_batch_deadline_keeps_completed_selections(admin, remote, monkeypatch):
    import asyncio

    from app.gateway.routers import company_model_keys as api

    async def test_model(self, key, name):
        if name != IDS[0]:
            await asyncio.sleep(5)

    monkeypatch.setattr(api.Destination, "test", test_model)
    monkeypatch.setattr(api, "TEST_WINDOW", 0.05, raising=False)
    reply = admin.post(ROOT, json=dict(ADD, models=IDS + ["narrow"]))
    assert [r.get("code") for r in last(reply)["results"]] == [None, "timeout", "timeout"]
    assert admin.get(ROOT).json()["keys"][0]["models"] == IDS[:1]


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["anthropic", "gemini"])
async def test_follows_bounded_native_pages(provider, monkeypatch):
    from app.gateway.provider_keys.discovery import Destination

    p = load_providers(None).providers[provider]
    seen = []

    async def reply(self, request):
        seen.append(request.url)
        name = "alpha" if len(seen) == 1 else "beta"
        if provider == "anthropic":
            body = {"data": [{"id": name}], "has_more": len(seen) == 1, "last_id": "cursor"}
        else:
            body = {"models": [{"name": "models/" + name}]}
            if len(seen) == 1:
                body["nextPageToken"] = "cursor"
        return httpx.Response(200, json=body)

    monkeypatch.setattr("deerflow.mcp.personal_network.resolve_host_addresses", lambda host: [ipaddress.ip_address("93.184.216.34")])
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reply)
    assert await Destination(p, p.address).discover(KEY) == ["alpha", "beta"]
    assert seen[0].path == seen[1].path
    assert seen[1].params["after_id" if provider == "anthropic" else "pageToken"] == "cursor"


@pytest.mark.asyncio
async def test_error_classification_and_log_isolation(monkeypatch, caplog):
    import logging

    from app.gateway.provider_keys.discovery import Destination, ProbeError

    caplog.set_level(logging.INFO, logger="httpx")

    async def reply(self, request):
        if request.url.path.endswith("/responses"):
            return httpx.Response(200, json={"error": None, "output": [{"text": "ok"}]})
        return httpx.Response(400, json={"error": {"message": "API_KEY_INVALID " + NOTE}}, extensions={"reason_phrase": NOTE.encode()})

    monkeypatch.setattr("deerflow.mcp.personal_network.resolve_host_addresses", lambda host: [ipaddress.ip_address("93.184.216.34")])
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reply)
    p = load_providers(None).providers["openai"]
    dest = Destination(p, p.address)
    with pytest.raises(ProbeError) as err:
        await dest.discover(KEY)
    assert NOTE not in caplog.text
    assert err.value.code == "refused"
    await dest.test(KEY, "gpt-6-astra")
