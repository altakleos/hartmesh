"""``GET /api/where-text-goes`` and the administrator's answer read files only in a worker thread."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.gateway.routers import where_text_goes as route
from deerflow.config import place_names
from deerflow.config.app_config import AppConfig
from deerflow.config.model_provider_catalog import load_providers

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("answer", [route.where_text_goes_here, route.where_each_models_text_goes])
@pytest.mark.parametrize("started", [False, True])
async def test_the_answer_reads_no_file_on_the_event_loop(tmp_path, monkeypatch, answer, started):
    folder = tmp_path / "models/companies"

    def prepare():
        folder.mkdir(parents=True)
        (folder / "harbour.json").write_text('{"format": 1, "id": "harbour", "name": "Harbour", "web_search": ["built-in"], "facts": {"based_in": "HM"}}', encoding="utf-8")
        config = AppConfig.model_validate({"sandbox": {"use": "test"}, "product_pack": {"path": str(tmp_path)}, "models": [{"name": "small", "use": "stand_in:Client", "model": "small"}]})
        return config, load_providers(tmp_path)

    config, catalog = await asyncio.to_thread(prepare)
    monkeypatch.setattr(route, "get_app_config", lambda: config)
    monkeypatch.setattr(route, "searches_here", lambda app, config: [route.answers.Search()])
    # The names of the places are read from the package's files the first time.
    place_names._names.cache_clear()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(connection_service=SimpleNamespace(model_providers=catalog) if started else None)))

    found = await answer(request, "zh-CN")

    assert found["web_search"][0]["companies"][0]["based_in"]["code"] == "HM"
    assert [entry["kind"] for entry in found["companies"]] == ["unknown"]
