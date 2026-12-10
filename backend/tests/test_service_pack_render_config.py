"""The configuration check reports the pack from the rendered profile."""

import yaml
from test_compose_tenant_bundle import CATALOG, TEMPLATE
from test_compose_tenant_bundle import render_config as render_config
from test_service_pack import pack as pack

from deerflow.mcp.service_catalog import load_service_pack
from deerflow.mcp.service_pack import pack_summary


def test_check_prints_the_example_pack_summary_and_problems(render_config, pack, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://deerflow:x@postgres:5432/deerflow")
    monkeypatch.setenv("DEER_FLOW_STREAM_BRIDGE_REDIS_URL", "redis://:x@redis:6379/0")
    monkeypatch.setenv("HARTMESH_LOCAL_PASSWORDS", "allowed")
    monkeypatch.setenv("HARTMESH_LOCAL_REGISTRATION", "closed")
    template = tmp_path / "config.yaml"
    document = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    document["product_pack"] = {"path": str(pack)}
    template.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    assert render_config.main(["--template", str(template), "--catalog", str(CATALOG), "--check"]) == 0
    output = capsys.readouterr()
    catalogue = load_service_pack(pack)
    assert pack_summary(catalogue) in output.out
    assert [line.removeprefix("render_config: warning: ") for line in output.err.splitlines() if line.startswith("render_config: warning: product pack:")] == list(catalogue.report.problems)
