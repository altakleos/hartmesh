"""Serve the disposable key-store test app with a local catalogue and chat server."""

import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import pytest
import uvicorn
from test_provider_keys_routes import gateway

from app.connections.service import build_service
from app.gateway.provider_keys import discovery
from deerflow.config.app_config import get_app_config
from deerflow.config.model_provider_catalog import load_providers
from deerflow.persistence.agents.sql import get_sync_sessionmaker
from support.model_provider_stand_in import ModelProviderStandIn


def write_catalogue(root: Path):
    folder = root / "models" / "providers"
    folder.mkdir(parents=True)
    original = load_providers(None).providers["openai"]
    sample = original.model_copy(
        update={
            "id": "relayco",
            "name": "Relayco",
            "verified": "2026-01-01",
            "address": "https://relayco.example/v1",
            "same_as": {},
            "models": [original.models[0].model_copy(update={"id": name, "name": name.title()}) for name in ("blue", "amber")],
        }
    )
    (folder / "relayco.json").write_text(sample.model_dump_json(by_alias=True, exclude_none=True), encoding="utf-8")


def provider_calls(server: ModelProviderStandIn):
    async def send(request):
        if request.url.host == "relayco.example":
            if request.method == "GET" and request.url.path == "/v1/models":
                if request.headers["authorization"].endswith("-blue-only"):
                    return httpx.Response(200, json={"data": [{"id": "blue"}]})
                return httpx.Response(200, json={"data": [{"id": "blue"}, {"id": "amber"}]})
            if request.method == "POST" and request.url.path == "/v1/chat/completions":
                async with httpx.AsyncClient(trust_env=False) as client:
                    return await client.post(server.base_url() + "/chat/completions", content=request.content, headers={"Authorization": request.headers["authorization"]})
        raise httpx.ConnectError("Unexpected destination")

    return lambda **options: httpx.AsyncClient(transport=httpx.MockTransport(send), trust_env=False, **options)


def main():
    with TemporaryDirectory() as temporary, pytest.MonkeyPatch.context() as changes, ModelProviderStandIn() as server:
        root = Path(temporary)
        for name in ("HARTMESH_PRODUCT_PACK", "HARTMESH_PRODUCT_PACK_PATH", "HARTMESH_MODEL_VERIFY"):
            changes.delenv(name, raising=False)
        changes.setattr(discovery, "personal_httpx_client_factory", provider_calls(server))
        # Use the SQLite app fixture outside pytest, including its teardown.
        with contextmanager(gateway.__wrapped__)(root, changes) as app:
            pack = root / "example"
            write_catalogue(pack)
            config = get_app_config()
            config.product_pack.path = str(pack)
            sessions = get_sync_sessionmaker(f"sqlite:///{root / 'gateway.db'}")
            app.state.connection_service = build_service(config, sessions=sessions)
            catalogue = app.state.connection_service.model_providers
            if catalogue.problems or "relayco" not in catalogue.providers:
                raise ValueError("Invalid example provider")

            @app.get("/fixture")
            async def probes():
                return dict(server.models())

            uvicorn.run(app, host="127.0.0.1", port=int(os.environ["MODEL_FIXTURE_PORT"]), lifespan="off")


if __name__ == "__main__":
    main()
