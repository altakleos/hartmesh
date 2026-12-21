"""Catalog discovery is read-only; an import is refused, as models are no longer saved here."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.gateway.routers import managed_models as router
from deerflow.config.app_config import AppConfig
from deerflow.config.managed_models import ManagedModel, ManagedModelStore

ADMIN = SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(system_role="admin")))


@pytest.fixture
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path))
    monkeypatch.setattr(router, "get_app_config", lambda: AppConfig.model_validate({"sandbox": {"use": "test"}}))
    return ManagedModelStore()


def connection(**kw):
    return router.ModelConnection(provider="openai", api_key="catalog-secret", **kw)


@pytest.mark.asyncio
@pytest.mark.parametrize("provider,endpoint", [("openai", "https://api.openai.com/v1/models"), ("stepfun", "https://api.stepfun.com/v1/models")])
async def test_discovery_uses_saved_key_and_never_writes(setup, monkeypatch, provider, endpoint):
    saved = setup.save(ManagedModel(provider=provider, model="existing", api_key="catalog-secret"), expected_revision=None)
    before = setup.path.read_bytes()

    async def send(client, request, **kwargs):
        assert str(request.url) == endpoint
        assert request.headers["authorization"] == "Bearer catalog-secret"
        return httpx.Response(200, request=request, json={"data": [{"id": "existing"}, {"id": "new"}, {"id": "new"}, {"id": "bad\n"}, {"id": 5}]})

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    body = router.ModelConnection(provider=provider, saved_model_name=saved.name, expected_revision=saved.revision)
    result = await router.discover_models(ADMIN, body)
    assert result == {"models": [{"id": "existing", "configured": True}, {"id": "new", "configured": False}], "truncated": False}
    assert setup.path.read_bytes() == before
    assert "catalog-secret" not in str(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("status,code", [(401, "authentication_failed"), (403, "authentication_failed"), (404, "discovery_unsupported"), (302, "discovery_failed"), (500, "discovery_failed")])
async def test_discovery_errors_redact_provider_details(setup, monkeypatch, status, code):
    async def send(client, request, **kwargs):
        return httpx.Response(status, request=request, text="catalog-secret", headers={"location": "https://other.invalid"})

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    with pytest.raises(HTTPException) as exc:
        await router.discover_models(ADMIN, connection())
    assert exc.value.detail["code"] == code
    assert "catalog-secret" not in str(exc.value.detail)


@pytest.mark.asyncio
async def test_non_admin_cannot_discover_or_import(setup):
    member = SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(system_role="user")))
    for fn, body in [(router.discover_models, connection()), (router.import_model, router.ImportModelRequest(connection=connection(), model="new"))]:
        with pytest.raises(HTTPException) as exc:
            await fn(member, body)
        assert exc.value.status_code == 403
    assert not setup.path.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("saved_source", [False, True])
async def test_an_import_is_refused_without_asking_the_provider_or_writing(setup, monkeypatch, saved_source):
    """A model is brought in with one of the company's keys now: nothing is probed, nothing is saved here."""
    source = setup.save(ManagedModel(provider="openai", model="source", api_key="old-key"), expected_revision=None) if saved_source else None
    before = setup.path.read_bytes() if saved_source else None

    async def forbidden(*args, **kwargs):
        pytest.fail("A refused import must not call the provider")

    monkeypatch.setattr(router, "test_model", forbidden)
    monkeypatch.setattr(httpx.AsyncClient, "send", forbidden)
    link = router.ModelConnection(provider="openai", saved_model_name=source.name, expected_revision=source.revision) if source else connection()
    with pytest.raises(HTTPException) as exc:
        await router.import_model(ADMIN, router.ImportModelRequest(connection=link, model="new"))
    assert (exc.value.status_code, exc.value.detail["code"]) == (409, "saved_models_moved")
    if saved_source:
        assert setup.path.read_bytes() == before
    else:
        assert not setup.path.exists()


@pytest.mark.asyncio
async def test_saved_key_cannot_cross_connection_or_revision(setup):
    saved = setup.save(ManagedModel(provider="openai", model="existing", api_key="catalog-secret"), expected_revision=None)
    for overrides in [{"provider": "anthropic"}, {"expected_revision": "stale"}]:
        body = router.ModelConnection(**{"provider": "openai", "saved_model_name": saved.name, "expected_revision": saved.revision, **overrides})
        with pytest.raises(HTTPException):
            await router.discover_models(ADMIN, body)


@pytest.mark.asyncio
async def test_native_pagination_and_auth_headers(setup, monkeypatch):
    requests = []

    async def send(client, request, **kwargs):
        requests.append(request)
        assert request.url.path == "/v1/models"
        assert request.headers["x-api-key"] == "native-secret"
        assert "authorization" not in request.headers
        page = {"data": [{"id": "first"}], "has_more": True, "last_id": "first"} if len(requests) == 1 else {"data": [{"id": "second"}], "has_more": False}
        return httpx.Response(200, request=request, json=page)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    result = await router.discover_models(ADMIN, router.ModelConnection(provider="anthropic", api_key="native-secret"))
    assert requests[1].url.params["after_id"] == "first"
    assert [m["id"] for m in result["models"]] == ["first", "second"]


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [{}, {"data": "bad"}, [], {"data": [{"id": "x"}], "has_more": True}])
async def test_malformed_native_catalog_fails_without_writing(setup, monkeypatch, payload):
    async def send(client, request, **kwargs):
        return httpx.Response(200, request=request, json=payload)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    with pytest.raises(HTTPException):
        await router.discover_models(ADMIN, router.ModelConnection(provider="anthropic", api_key="test"))
    assert not setup.path.exists()


@pytest.mark.asyncio
async def test_catalog_limits_and_cancellation(setup, monkeypatch):
    from app.gateway import model_discovery as discovery

    monkeypatch.setattr(discovery, "MAX_MODELS", 2)

    async def send(client, request, **kwargs):
        return httpx.Response(200, request=request, json={"data": [{"id": "a"}, {"id": "b"}, {"id": "c"}]})

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    result = await router.discover_models(ADMIN, connection())
    assert len(result["models"]) == 2 and result["truncated"]
    monkeypatch.setattr(discovery, "MAX_BYTES", 5)
    with pytest.raises(HTTPException) as exc:
        await router.discover_models(ADMIN, connection())
    assert exc.value.detail["code"] == "response_limit"

    async def cancelled(*args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(httpx.AsyncClient, "send", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await router.discover_models(ADMIN, connection())
    assert not setup.path.exists()


def test_provider_projection_is_metadata_not_an_sdk_argument():
    from app.gateway.routers.models import _model_response
    from deerflow.models.factory import create_chat_model

    profile = ManagedModel(provider="openai", model="gpt-6.1-sol", api_key="secret")
    config = profile.runtime_config()
    app = AppConfig.model_validate({"models": [config], "sandbox": {"use": "test"}})
    assert _model_response(config, app, admin=True, default=None).provider == "OpenAI"
    assert "provider" not in _model_response(config, app, admin=False, default=None).model_dump(exclude_unset=True)
    assert "_managed_provider" not in config.model_dump()
    client = create_chat_model(config.name, app_config=app, attach_tracing=False)
    assert "_managed_provider" not in client.model_kwargs


@pytest.mark.asyncio
@pytest.mark.parametrize("encoding", ["gzip", "br", "deflate", "identity, gzip"])
async def test_compressed_catalog_is_rejected_before_reading(setup, monkeypatch, encoding):
    reads = []
    encodings = []

    class CompressedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            import gzip

            reads.append(True)
            yield gzip.compress(b" " * (8 * 1024 * 1024))

    async def send(client, request, **kwargs):
        encodings.append(request.headers["accept-encoding"])
        return httpx.Response(200, request=request, headers={"content-encoding": encoding}, stream=CompressedStream())

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    with pytest.raises(HTTPException) as exc:
        await router.discover_models(ADMIN, connection())
    assert exc.value.detail["code"] == "discovery_failed"
    assert not reads
    assert encodings == ["identity"]
    assert not setup.path.exists()


def test_import_source_must_still_exist_before_deduplication(setup):
    profile = ManagedModel(provider="openai", model="existing", api_key="key")
    setup.save(profile, expected_revision=None)
    before = setup.path.read_bytes()
    with pytest.raises(FileExistsError):
        setup.save(profile, expected_revision=None, deduplicate=True, expected_source=("deleted-source", "old-revision"))
    assert setup.path.read_bytes() == before
