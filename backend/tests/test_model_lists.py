"""Deployment lists resolve identically for startup and operator inspection."""

import shutil

import httpx
import pytest
import yaml
from test_compose_operator_models import PROFILE, _base_environ

from app.connections import cli
from app.gateway.provider_keys.profile import ProfileRenderer, RenderRefused


def row(name, **kwargs):
    return {"name": name, "display_name": name.title(), "model": name, "model_provider": "harbor", "api_key": "$HARBOR_ACCESS_KEY", **kwargs}


@pytest.fixture
def site(tmp_path, monkeypatch):
    root = tmp_path / "bundle"
    for d in ("gateway", "providers", "examples/product"):
        shutil.copytree(PROFILE / d, root / d)
    pack = root / "examples/product"
    template = yaml.safe_load((PROFILE / "config.yaml").read_text())
    template["product_pack"]["path"] = str(pack)
    (root / "config.yaml").write_text(yaml.safe_dump(template))
    shared = pack / "models/models.yaml"
    shared.write_text(yaml.safe_dump({"format": 2, "models": [row("blue"), row("gray"), row("gold")], "default": "gray", "try_again": {"not_answering": {"first": 3, "longest": 17}}}))
    tenant = tmp_path / "candidate.yaml"
    tenant.write_text(
        yaml.safe_dump(
            {
                "format": 2,
                "models": [row("gray", temperature=0.1), row("rose")],
                "leave_out": ["gold"],
                "default": "blue",
                "company_keys": {"first": True},
                "web_search": {"default": "standard"},
                "try_again": {"not_answering": {"longest": 22}},
            }
        )
    )
    env = _base_environ(HARTMESH_PROFILE_DIR=str(root), HARBOR_ACCESS_KEY="synthetic-value", DEER_FLOW_CONFIG_PATH=str(tmp_path / "config.yaml"))
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("HARTMESH_MODELS_FILE", raising=False)
    renderer = ProfileRenderer(root)
    (tmp_path / "config.yaml").write_text(renderer.render(env))
    return renderer, shared, tenant, env


def test_overlay_and_check(site, capsys):
    renderer, shared, tenant, env = site
    original = renderer.render(env)
    assert [r["name"] for r in yaml.safe_load(original)["models"]] == ["gray", "blue", "gold"]
    doc = yaml.safe_load(renderer.render(dict(env, HARTMESH_MODELS_FILE=str(tenant))))
    assert [r["name"] for r in doc["models"]] == ["blue", "gray", "rose"]
    assert doc["models"][1]["temperature"] == 0.1
    assert doc["model_policy"]["company_keys"] == dict(first=True, allowed=True)
    assert doc["model_policy"]["web_search"] == {"default": "standard"}
    assert cli.main(["models", "--check", str(tenant)]) == 0
    report = capsys.readouterr().out
    for text in ["replaces", "new", "gold", "rose", "HARBOR_ACCESS_KEY", "limit recognised", "not_answering", "22", "pack", "customer"]:
        assert text in report
    assert "synthetic-value" not in report
    assert renderer.render(env) == original


@pytest.mark.parametrize(
    "fault",
    [
        {"default": "marker"},
        {"leave_out": ["marker"]},
        {"leave_out": ["gray"]},
        {"models": [row("marker", api_key="$DATABASE_URL")]},
        {"models": [row("marker", model_provider="marker")]},
        {"models": [row("marker"), row("marker")]},
        {"try_again": {"refused": {"first": 0}}},
        {"try_again": {"gone": {"longest": 1441}}},
        {"try_again": {"gone": {"first": 61}}},
        {"try_again": {"gone": {"first": True}}},
        {"marker": "marker"},
        {"models": [row("marker", extra_body={"text": "$DATABASE_URL"})]},
    ],
)
def test_render_and_check_refuse_at_location(site, fault, capsys):
    renderer, shared, tenant, env = site
    tenant.write_text(yaml.safe_dump({"format": 2, **fault}))
    with pytest.raises(RenderRefused) as err:
        renderer.render(dict(env, HARTMESH_MODELS_FILE=str(tenant)))
    assert "customer" in str(err.value) and "marker" not in str(err.value)
    assert cli.main(["models", "--check", str(tenant)]) == 1
    report = capsys.readouterr().out
    assert "customer" in report and "marker" not in report and "synthetic-value" not in report


@pytest.mark.parametrize("key", ["leave_out", "company_keys"])
def test_shared_forbids_local_settings(site, key, capsys):
    renderer, shared, tenant, env = site
    shared.write_text(yaml.safe_dump({"format": 2, key: []}))
    with pytest.raises(RenderRefused, match="pack"):
        renderer.render(env)
    assert cli.main(["models", "--check", str(tenant)]) == 1
    assert "pack" in capsys.readouterr().out


def test_empty_default_and_legacy_file(site, monkeypatch, capsys):
    renderer, shared, tenant, env = site
    shared.write_text(yaml.safe_dump({"format": 2, "models": [row("blue"), row("gray", api_key="$ORCHARD_ACCESS_KEY", model_provider="orchard")], "default": "gray"}))
    doc = yaml.safe_load(renderer.render(env))
    assert [r["name"] for r in doc["models"]] == ["blue"]
    from pathlib import Path

    config = Path(env["DEER_FLOW_CONFIG_PATH"])
    config.write_text(renderer.render(env))
    assert cli.main(["models"]) == 0
    out = capsys.readouterr().out
    assert "left out: ORCHARD_ACCESS_KEY is not set" in out and "blue" in out
    legacy = row("green", use="langchain_openai:ChatOpenAI", base_url="https://harbor.example.com/v1")
    del legacy["model_provider"]
    tenant.write_text(yaml.safe_dump({"models": [legacy]}))
    config.write_text(renderer.render(dict(env, HARTMESH_MODELS_FILE=str(tenant))))
    assert yaml.safe_load(config.read_text())["models"] == [dict(legacy, model_provider="harbor")]
    monkeypatch.setenv("HARTMESH_MODELS_FILE", str(tenant))
    assert cli.main(["models"]) == 0
    assert "earlier form" in capsys.readouterr().out
    tenant.write_text(yaml.safe_dump({"format": 2, "models": [legacy]}))
    assert cli.main(["models", "--check", str(tenant)]) == 0
    assert "blue" in capsys.readouterr().out


def test_reach(site, monkeypatch, capsys):
    calls = []

    def send(self, request, **kwargs):
        calls.append(request)
        return httpx.Response(200, json={"data": [{"id": "sail"}, {"id": "synthetic-value"}]}, request=request)

    monkeypatch.setattr(httpx.Client, "send", send)
    assert cli.main(["models", "reach", "DATABASE_URL"]) == 1
    assert not calls
    assert cli.main(["models", "reach", "HARBOR_ACCESS_KEY"]) == 0
    assert len(calls) == 1 and str(calls[0].url) == "https://harbor.example.com/v1/models"
    assert calls[0].headers["Authorization"] == "Bearer synthetic-value"
    report = capsys.readouterr().out
    assert "sail" in report and "synthetic-value" not in report


def test_reach_does_not_send_to_pending_address(site, monkeypatch):
    _, shared, _, _ = site
    provider = shared.parent / "providers/harbor.json"
    provider.write_text(provider.read_text().replace("https://harbor.example.com/v1", "https://alternate.example.com/v1"))
    monkeypatch.setattr(httpx.Client, "send", lambda *a, **kw: pytest.fail("unexpected request"))
    assert cli.main(["models", "reach", "HARBOR_ACCESS_KEY"]) == 1


def test_omitted_backup_does_not_block_start(site):
    renderer, shared, _, env = site
    shared.write_text(yaml.safe_dump({"format": 2, "models": [row("blue", fallbacks=["gray"]), row("gray", model_provider="orchard", api_key="$ORCHARD_ACCESS_KEY")]}))
    doc = yaml.safe_load(renderer.render(env))
    assert doc["models"][0]["fallbacks"] == []


def test_bundle_rows_keep_their_settings(site):
    renderer, shared, _, env = site
    shared.unlink()
    keys = {}
    expected = []
    for f in sorted((PROFILE / "providers/models").glob("*.yaml")):
        fragment = yaml.safe_load(f.read_text())
        keys[fragment["env"]] = "demo"
        expected.extend(fragment["models"])
    active = yaml.safe_load(renderer.render({**env, **keys}))["models"]
    assert active == expected
    assert all(row["model_provider"] for row in active)
