"""Nobody meets anything of a synth's new beginning while it is built in parts.

``fixtures/synth_start_closed.json`` holds what the release before this work
answered to files and requests that already carry it. The whole answers are
compared, as text where a client reads them, so one added field fails. If
another change alters an answer on purpose, record again with
``RECORD_AS_BEFORE=1`` and read the difference: it must hold that change alone.
Each part of the work that reaches a released answer adds that answer here.
"""

import json
import os
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from support.provider_app import write_pack
from test_agent_instances import instances as instances
from test_agent_instances import request_app
from test_compose_tenant_bundle import render_config as render_config
from test_features_router import _app_with_config
from test_synth_tasks_closed import _names
from test_tenant_bundle import _role

from app.connections import pack_report
from deerflow.config import synth_start
from deerflow.config.app_config import AppConfig
from deerflow.mcp.service_catalog import load_service_pack

RECORDED = Path(__file__).parent / "fixtures" / "synth_start_closed.json"
# Every route, schema and field the work adds to the Gateway's description.
# Each part of the work adds its own here.
ADDED_NAMES = {"synth_start", "job", "copy_of", "digest", "needs", "for", "service", "time", "ReadJob", "NeededFile", "NeededService", "NeededTime"}


def _words(english):
    return {"en": english, "zh": "中" + english}


JOB = {"id": "orchard", "title": _words("Mind the orchard"), "text": _words("Says what is ripe"), "name": _words("Orchard helper"), "instructions": _words("Count the trees.")}
CUSTOMER_FILES = {
    "none": None,
    "today's form": [_role(id="toni-s-role", skills=[])],
    "today's form with a fault": [_role(skills=[]), _role(id="long", skills=[], name="N" * 61)],
    "empty": [],
    "the new form": {"format": 1, "roles": [JOB]},
    "broken": "{",
}


def test_this_release_keeps_it_closed():
    assert synth_start.SYNTH_START_READY is False


@pytest.mark.parametrize(("words", "never_shared"), [("en-US-base.ts", "never be shared"), ("zh-CN.ts", "永远无法共享")])
def test_it_opens_only_once_a_private_synth_no_longer_rules_sharing_out(words, never_shared):
    """The page would deny what its own button offers."""
    text = (Path(__file__).parents[2] / "frontend-hm/src/core/i18n/locales" / words).read_text(encoding="utf-8")
    _, found, notice = text.partition("privateNotice: (name) =>")
    assert found, "the sentence has moved; look for it in its new place"
    assert not (synth_start.SYNTH_START_READY and never_shared in notice[:120])


def test_the_features_and_the_description_name_it_only_while_the_gate_is_open(monkeypatch):
    from app.gateway.app import create_app
    from app.gateway.routers import features

    monkeypatch.setattr(features, "local_registration_open", lambda: False)
    with TestClient(_app_with_config(agents_api_enabled=True)) as client:
        closed, described = client.get("/api/features").json(), create_app().openapi()
        monkeypatch.setattr(synth_start, "SYNTH_START_READY", True)
        opened, described_open = client.get("/api/features").json(), create_app().openapi()
    assert opened == {**closed, "synth_start": True}
    assert "synth_start" not in json.dumps(described)
    assert _names(described_open) - _names(described) == ADDED_NAMES


@pytest.mark.asyncio
async def test_every_released_answer_is_the_one_from_before(tmp_path, monkeypatch, capsys, instances, render_config):
    from app.gateway.routers import agent_instances as routes
    from app.gateway.routers import features
    from deerflow.agent_instances import roles

    monkeypatch.delenv("HARTMESH_PRODUCT_NAME", raising=False)
    monkeypatch.setattr(features, "local_registration_open", lambda: False)
    monkeypatch.setattr(routes, "get_agents_api_config", lambda: type("Enabled", (), {"enabled": True}))
    pack = write_pack(tmp_path / "pack")
    (pack / "roles").mkdir()
    (pack / "roles/roles.json").write_text(json.dumps({"format": 1, "roles": [JOB, {"id": "faulty"}]}), encoding="utf-8")
    said = {"the pack's problems": list(load_service_pack(pack).report.problems)}

    app = request_app(instances[0])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for name, document in CUSTOMER_FILES.items():
            tenant = tmp_path / name.replace(" ", "-")
            tenant.mkdir()
            if document is not None:
                (tenant / "roles.json").write_text(document if isinstance(document, str) else json.dumps(document), encoding="utf-8")
            blocks = {"tenant_bundle": {"path": str(tenant)}, "product_pack": {"path": str(pack)}}
            config = AppConfig.model_validate({"sandbox": {"use": "test"}, "ui": {"roles": [_role(skills=[])]}, **blocks})
            monkeypatch.setattr(roles, "get_app_config", lambda config=config: config)
            capsys.readouterr()
            pack_report.main([str(pack), "--tenant", str(tenant)])
            with TestClient(_app_with_config(agents_api_enabled=True, tenant_bundle_path=str(tenant))) as feature_client:
                said[f"customer's file: {name}"] = {
                    "roles": (await client.get("/api/agent-instances/roles")).text,
                    "features": feature_client.get("/api/features").text,
                    # The models and their pictures are other people's work.
                    "pack report": [line for line in capsys.readouterr().out.splitlines() if not line.endswith("no picture")],
                    "render check": [render_config.bundle_report(blocks), render_config.pack_report(blocks)],
                }
        answer = await client.get("/api/agent-instances/jobs")
        said["a synth called jobs"] = [answer.status_code, answer.text]
        body = {"creation_id": "a" * 32, "name": "Orchard helper", "sharing": "private", "brief": ""}
        for field, value in (("job", "orchard"), ("needs", []), ("copy_of", "b" * 32)):
            answer = await client.post("/api/agent-instances", json={**body, field: value})
            said[f"created with {field}"] = [answer.status_code, answer.text]

    said = json.loads(json.dumps(said).replace(str(tmp_path), "<folder>"))
    if os.getenv("RECORD_AS_BEFORE"):
        RECORDED.write_text(json.dumps(said, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert said == json.loads(RECORDED.read_text(encoding="utf-8"))
