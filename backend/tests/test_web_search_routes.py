"""Web search settings use interactive administrator sessions and fixed errors."""

import asyncio
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401
from fastapi.testclient import TestClient
from test_provider_keys_routes import _admin, _csrf, _person
from test_provider_keys_routes import gateway as gateway

from app.gateway.provider_keys import company
from deerflow.mcp.service_catalog import ServicePicture
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository

ROOT = "/api/ai-models/web-search"
PICTURE = ROOT + "/pictures/example"
SECRET = "standin-test-value-4567"
ADD = dict(action="add", id="example", version=3, key=SECRET)
VIEW = dict(
    version=3,
    chosen="builtin",
    by=None,
    at=None,
    after_removal="builtin",
    provider_keeps_keys=False,
    problem=None,
    rows=[dict(id="builtin", name="builtin", picture=None, source="builtin", state="working", since=None)],
    offers=[dict(id="example", name="Example", picture=PICTURE, verified=None, found={"en": "Keys", "zh": "密钥"}, page="https://example.test", web_fetch=True)],
)


@pytest.fixture
def service(gateway):
    view = {**VIEW, "key": SECRET, "rows": [{**VIEW["rows"][0], "key": SECRET}]}
    gateway.state.search_service = SimpleNamespace(describe=AsyncMock(return_value=view), change=AsyncMock(return_value=view), picture=AsyncMock(return_value=None))
    return gateway.state.search_service


@pytest.fixture
def admin(gateway):
    client = _admin(gateway)
    client.headers.update(_csrf(client))
    return client


def test_interactive_admin_and_csrf_required(gateway, service):
    gateway.state.pat_repo = PersonalAccessTokenRepository(get_session_factory())
    owner = _admin(gateway)
    assert owner.post(ROOT, json=ADD).status_code == 403
    minted = owner.post("/api/v1/auth/pats", json={"name": "automation", "scopes": ["threads:read", "threads:write"]}, headers=_csrf(owner))
    bearer = TestClient(gateway, headers={"Authorization": f"Bearer {minted.json()['token']}"})
    for client in (_person(gateway), TestClient(gateway), bearer):
        for response in (client.get(ROOT), client.get(PICTURE), client.post(ROOT, json=ADD, headers=_csrf(client))):
            assert response.status_code in {401, 403}
            assert "no-store" in response.headers["cache-control"]
    for method in vars(service).values():
        method.assert_not_called()


def test_admin_reads_and_changes_only_public_fields(admin, service, caplog):
    response = admin.get(ROOT)
    assert response.status_code == 200
    assert response.json() == VIEW
    assert "no-store" in response.headers["cache-control"]
    service.describe.assert_awaited_once_with()
    minimal_offer = dict(VIEW["offers"][0], found=None, page=None)
    service.describe.return_value = dict(VIEW, offers=[minimal_offer])
    assert admin.get(ROOT).json()["offers"] == [minimal_offer]
    for action, identifier in (("choose", "builtin"), ("check", "provider:example"), ("add", "example"), ("replace", "company:example"), ("remove", "company:example")):
        data = dict(action=action, id=identifier, version=3)
        if action in ("add", "replace"):
            data["key"] = SECRET
        response = admin.post(ROOT, json=data)
        assert response.status_code == 200
        assert response.json() == VIEW
        assert "no-store" in response.headers["cache-control"]
        actor = service.change.await_args.args[0]
        assert actor.id and actor.label == "owner@example.com"
        service.change.assert_awaited_with(actor, action, identifier, 3, key=data.get("key"))
    assert SECRET not in caplog.text


def test_rejects_invalid_input_before_service(admin, service, caplog):
    for update in (
        dict(version=True),
        dict(version=-1),
        dict(version="1"),
        dict(id="company:example"),
        dict(action="remove"),
        dict(action="replace"),
        dict(action=[]),
        dict(id=[]),
        dict(action="unexpected"),
        dict(extra=SECRET),
        dict(key=None),
        dict(key=""),
        dict(key="invalid key"),
        dict(key="x" * 4097),
    ):
        response = admin.post(ROOT, json={**ADD, **update})
        assert response.status_code == 422
        assert SECRET not in response.text
    for raw in (SECRET, SECRET * 1024, "[]", "{}", '{"action":"add","id":"example","version":3}'):
        response = admin.post(ROOT, content=raw)
        assert response.status_code == 422
        assert SECRET not in response.text
    service.change.assert_not_called()
    assert SECRET not in caplog.text


def test_only_known_error_codes_cross_the_boundary(admin, service, caplog):
    service.describe.return_value = dict(VIEW, rows=[dict(VIEW["rows"][0], last_four=SECRET)])
    invalid = admin.get(ROOT)
    assert invalid.status_code == 503
    assert SECRET not in invalid.text
    for code in ("key_refused", "at_limit", "not_answering", "slow", "invalid_key", "stale", "too_many", SECRET):
        service.change.side_effect = company.Conflict(code, facts={"key": SECRET})
        response = admin.post(ROOT, json=ADD)
        assert response.status_code == {"too_many": 429, "stale": 409}.get(code, 422)
        assert response.json() == {"detail": {"code": code if code != SECRET else "invalid"}}
        assert "no-store" in response.headers["cache-control"]
    for method in vars(service).values():
        method.side_effect = RuntimeError(SECRET)
    for response in (admin.get(ROOT), admin.post(ROOT, json=ADD), admin.get(PICTURE)):
        assert response.status_code == 503
        assert response.json() == {"detail": {"code": "unavailable"}}
    assert SECRET not in caplog.text


def test_service_absent(admin):
    for response in (admin.get(ROOT), admin.post(ROOT, json=ADD), admin.get(PICTURE)):
        assert response.status_code == 503
        assert "no-store" in response.headers["cache-control"]


def test_search_set_in_the_configuration_is_no_failure(gateway, admin):
    gateway.state.search_in_configuration = True
    response = admin.get(ROOT)
    assert response.status_code == 200
    assert response.json() == {"source": "configuration"}
    assert "no-store" in response.headers["cache-control"]
    for response in (admin.post(ROOT, json=ADD), admin.get(PICTURE)):
        assert response.status_code == 503
    for client in (_person(gateway), TestClient(gateway)):
        assert client.get(ROOT).status_code in {401, 403}


def test_only_original_pack_picture_is_served(admin, service, tmp_path):
    assert admin.get(PICTURE).status_code == 404
    service.picture.assert_awaited_once_with("example")
    path = tmp_path / "search.png"
    data = b"picture"
    path.write_bytes(data)
    info = path.stat()
    service.picture.return_value = ServicePicture(path, "image/png", sha256(data).digest(), len(data), info.st_mtime_ns, info.st_dev, info.st_ino)
    response = admin.get(PICTURE)
    assert response.content == data
    assert "no-store" in response.headers["cache-control"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-type"] == "image/png"
    path.write_bytes(b"changed")
    assert admin.get(PICTURE).status_code == 404
    assert admin.get(PICTURE + ".png").status_code == 404
    assert service.picture.await_count == 3


@pytest.mark.asyncio
async def test_change_drains_on_disconnect():
    from app.gateway.routers.ai_models import change_search

    started, done = asyncio.Event(), asyncio.Event()

    async def change(*args, **kwargs):
        started.set()
        await asyncio.sleep(0.01)
        done.set()
        return VIEW

    async def stream():
        yield b'{"action":"choose","id":"builtin","version":0}'

    request = SimpleNamespace(stream=stream, app=SimpleNamespace(state=SimpleNamespace(search_service=SimpleNamespace(change=change))))
    task = asyncio.create_task(change_search(request, company.Actor("owner", "Owner")))
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert done.is_set()
