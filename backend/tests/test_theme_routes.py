"""Theme endpoints, conditional reads and the operator's two comparison paths."""

import hashlib
import json
import shutil
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_compose_tenant_bundle import render_config as render_config
from test_service_pack import pack as pack
from test_service_pack_routes import build
from test_service_pack_routes import fresh_snapshot as fresh_snapshot
from test_service_pack_routes import sessions as sessions

from app.connections import cli, pack_report
from app.gateway.auth.pat import is_pat_allowed_route
from app.gateway.routers import themes
from deerflow.persistence.user.model import UserPreferenceRow

BASE = "/api/v1/themes"


def test_browser_snapshot(pack):
    app = FastAPI()
    app.state.connection_service = build(None, pack)
    app.include_router(themes.router)

    @app.middleware("http")
    async def authenticate(request, call_next):
        if "x-user" in request.headers:
            request.state.user = object()
            request.state.auth_source = request.headers["x-user"]
        return await call_next(request)

    answers = json.loads((Path(__file__).parent / "fixtures/theme_responses.json").read_bytes())
    font = (pack / "themes/sample-full/sample-squares.woff2").read_bytes()
    font_url = f"{BASE}/fonts/{hashlib.sha256(font).hexdigest()[:32]}.woff2"
    shutil.rmtree(pack)
    with TestClient(app) as client:
        for url in [BASE, BASE + "/default", BASE + "/sample-full", font_url]:
            assert client.get(url).status_code == 401
            assert client.get(url, headers={"x-user": "pat"}).status_code == 403
            assert not is_pat_allowed_route("GET", url)
        client.headers.update({"x-user": "session"})
        for url, answer in answers.items():
            response = client.get(url)
            assert response.json() == answer
            assert response.headers["cache-control"] == "private, no-cache"
            assert response.headers["x-content-type-options"] == "nosniff"
            tag = response.headers["etag"]
            assert tag == '"' + hashlib.sha256(response.content).hexdigest() + '"'
            for condition in (tag, "W/" + tag, '"other", W/' + tag):
                check = client.get(url, headers={"if-none-match": condition})
                assert check.status_code == 304 and check.content == b""
                assert check.headers["etag"] == tag
        assert client.get(BASE + "/default").json() == answers[BASE + "/sample-plain"]
        response = client.get(font_url)
        assert response.content == font
        assert response.headers["cache-control"] == "private, max-age=31536000, immutable"
        assert response.headers["content-type"] == "font/woff2"
        assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cross-origin-resource-policy"] == "same-origin"
        for key in ("..%2Fsample-full", "Sample-full", "missing", "fonts/abc.woff2", "fonts/" + "a" * 33 + ".woff2"):
            missing = client.get(BASE + "/" + key)
            assert missing.status_code == 404 and not missing.content
            assert missing.headers["cache-control"] == "no-store"
            assert missing.headers["x-content-type-options"] == "nosniff"
        app.state.connection_service = None
        assert client.get(BASE).json() == {"categories": [], "default": None}
        assert client.get(BASE + "/default").status_code == 404


def test_writer_changes_validator():
    assert themes.json_response({"cards": "fill"}, "").headers["etag"] != themes.json_response({"cards": "outline"}, "").headers["etag"]


def test_operator_reports(pack, sessions, monkeypatch, capsys, tmp_path):
    service = build(sessions, pack)
    with sessions.begin() as session:
        UserPreferenceRow.__table__.create(session.connection())
        for i, theme in enumerate(["retired", "sample-full", "retired"] + [f"missing-{n}" for n in range(24)]):
            session.add(UserPreferenceRow(user_id=str(i), key="theme_id", value=theme))
    monkeypatch.setattr(cli, "_load_service", lambda: service)
    monkeypatch.setattr(cli, "_OPERATOR_DIRECTORY", tmp_path)

    def report(*args):
        assert cli.main(["pack", *args]) == 0
        result = json.loads(capsys.readouterr().out)["pack"]
        assert result["verdict"] == result["themes"]["verdict"]
        return result["themes"]

    current = report()
    assert current["verdict"] == "clean" and len(current["not_offered"]) == 20
    assert current["not_offered"][0] == {"theme": "retired", "accounts": 2}
    assert "lost" not in current
    candidate = shutil.copytree(pack, tmp_path / "test")
    args = ["--candidate", str(candidate)]
    assert report(*args) == dict(current, lost=[])
    index = candidate / "themes/themes.json"
    doc = json.loads(index.read_bytes())
    index.write_text(json.dumps(dict(doc, default="sample-night")), encoding="utf-8")
    assert report(*args)["verdict"] == "attention"
    index.write_text(json.dumps(doc), encoding="utf-8")
    (candidate / "themes/sample-full/theme.json").unlink()
    changed = report(*args)
    assert changed["verdict"] == "attention"
    assert changed["lost"] == [{"theme": "sample-full", "accounts": 1}]
    assert changed["left_out"] == ["sample-full"]
    assert pack_report.main([str(candidate), "--name-today", "Example Assist", "--previous", str(pack)]) == 0
    text = capsys.readouterr().out
    assert "removed theme: sample-full" in text and changed["problems"][0] in text
    index.unlink()
    assert report(*args)["state"] == "unreadable"
    shutil.rmtree(candidate / "themes")
    absent = report(*args)
    assert absent["state"] == "none" and absent["verdict"] == "attention"
    assert len(absent["lost"]) == 4


def test_unnamed_omissions_set_attention(pack, monkeypatch, tmp_path, capsys):
    index = pack / "themes/themes.json"
    doc = json.loads(index.read_bytes())
    doc["categories"][1]["themes"].append("default")
    index.write_text(json.dumps(doc), encoding="utf-8")
    service = build(None, pack)
    monkeypatch.setattr(cli, "_load_service", lambda: service)
    monkeypatch.setattr(cli, "_OPERATOR_DIRECTORY", tmp_path)
    for args in ([], ["--candidate", str(pack)]):
        assert cli.main(["pack", *args]) == 0
        result = json.loads(capsys.readouterr().out)["pack"]
        assert result["themes"]["left_out"] == []
        assert result["themes"]["offered"] == 4
        assert result["themes"]["verdict"] == result["verdict"] == "attention"


def test_rendered_summaries_keep_separate_lines(render_config, pack, tmp_path, capsys, monkeypatch):
    import yaml
    from test_compose_tenant_bundle import CATALOG, TEMPLATE

    from deerflow.mcp.service_pack import pack_summary

    service = build(None, pack, verification=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://deerflow:x@postgres:5432/deerflow")
    monkeypatch.setenv("DEER_FLOW_STREAM_BRIDGE_REDIS_URL", "redis://:x@redis:6379/0")
    monkeypatch.setenv("HARTMESH_LOCAL_PASSWORDS", "allowed")
    monkeypatch.setenv("HARTMESH_LOCAL_REGISTRATION", "closed")
    template = tmp_path / "sample.yaml"
    doc = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    doc["product_pack"] = {"path": str(pack)}
    template.write_text(yaml.safe_dump(doc), encoding="utf-8")
    for mode in (["--check"], ["--output", str(tmp_path / "generated.yaml")]):
        assert render_config.main(["--template", str(template), "--catalog", str(CATALOG), *mode]) == 0
        assert capsys.readouterr().out.endswith(pack_summary(service.catalog) + ")\n" + service.themes.summary() + "\n")


def test_candidate_includes_name_comparison(pack, sessions, monkeypatch, capsys, tmp_path):
    service = build(sessions, pack)
    monkeypatch.setattr(cli, "_load_service", lambda: service)
    monkeypatch.setattr(cli, "_OPERATOR_DIRECTORY", tmp_path)
    candidate = shutil.copytree(pack, tmp_path / "next")
    path = candidate / "identity/identity.json"
    for body, expected in [('{"format":1,"product":{"name":"Another"}}', 'the name changes: people see "Example Assist" today'), ("{", "identity: unusable")]:
        path.write_text(body)
        assert cli.main(["pack", "--candidate", str(candidate)]) == 0
        result = json.loads(capsys.readouterr().out)["pack"]
        assert result["verdict"] == "attention" and expected in result["identity_lines"]
