"""Optional metadata must not affect service availability."""

import json
import os

import pytest
from support.provider_app import build, write_pack
from test_service_actions import sessions  # noqa: F401

from app.connections import pack_report
from deerflow.mcp.service_catalog import load_service_pack


def describe(root, service="fern-calendar", **changes):
    path = root / "connections" / "tool-descriptions" / (service + ".json")
    path.parent.mkdir(exist_ok=True)
    data = {"version": 1, "service_id": service, "tools": {"inspect": {"effect": "lookup", "fields": {}, "trust": "internal"}}}
    path.write_text(json.dumps(data | changes), encoding="utf-8")
    return path


def test_restart_and_removal(tmp_path, capsys):
    root = write_pack(tmp_path / "pack")
    old = load_service_pack(root)
    path = describe(root)
    current = load_service_pack(root)
    assert current.report.digest != old.report.digest
    assert current.entries() == old.entries()
    assert set(current.descriptions["fern-calendar"].tools) == {"inspect"}
    previous = write_pack(tmp_path / "previous")
    describe(previous)
    path.unlink()
    assert load_service_pack(root).report.digest == old.report.digest
    assert not load_service_pack(root).descriptions
    assert pack_report.main([str(root), "--previous", str(previous)]) == 0
    assert "fern-calendar: tool descriptions removed" in capsys.readouterr().out


def test_candidate_verdict_and_neighbors(tmp_path, sessions, capsys):  # noqa: F811
    root = write_pack(tmp_path / "pack")
    clean = build(root, sessions)
    assert clean.pack()["verdict"] == "clean"
    describe(root, "alder-forms")
    describe(root, tools={"inspect": {"effect": "lookup", "fields": {}}, "publish": {"effect": "private-marker", "fields": {}}})
    bad = build(root, sessions)
    assert bad.catalog.entries() == clean.catalog.entries()
    assert set(bad.catalog.descriptions["fern-calendar"].tools) == {"inspect"}
    assert "alder-forms" in bad.catalog.descriptions
    assert clean.pack(bad.catalog)["verdict"] == bad.pack()["verdict"] == "attention"
    assert "fern-calendar: tool descriptions added" in clean.pack(bad.catalog)["description_changes"]
    assert pack_report.main([str(root)]) != 0
    text = capsys.readouterr().out
    assert "publish" in text and "private-marker" not in text
    describe(root)
    assert clean.pack(load_service_pack(root))["verdict"] == "clean"
    assert pack_report.main([str(root)]) == 0
    report = bad.pack(load_service_pack(root))
    assert report["description_changes"] == ["fern-calendar: tool trust changed"]
    describe(root, tools={})
    assert "fern-calendar: tool coverage changed" in bad.pack(load_service_pack(root))["description_changes"]
    assert "fern-calendar: tool descriptions removed" in bad.pack(clean.catalog)["description_changes"]


@pytest.mark.parametrize("problem", ["duplicate", "version", "id", "orphan", "size", "link", "fifo", "folder", "syntax"])
def test_unusable_descriptions_leave_services_alone(tmp_path, problem):
    root = write_pack(tmp_path / "pack")
    old = load_service_pack(root)
    path = describe(root)
    if problem == "duplicate":
        path.write_text('{"a":1,"a":2}', encoding="utf-8")
    elif problem == "version":
        describe(root, version=2)
    elif problem == "id":
        describe(root, service_id="other")
    elif problem == "orphan":
        path.rename(path.with_name("other.json"))
    elif problem == "size":
        path.write_bytes(b" " * (256 * 1024) + b"{}")
    elif problem == "link":
        path.unlink()
        path.symlink_to(tmp_path / "outside")
    elif problem == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("requires a FIFO")
        path.unlink()
        os.mkfifo(path)
    elif problem == "folder":
        path.unlink()
        path.mkdir()
    else:
        path.write_bytes(b"{")
    current = load_service_pack(root)
    assert current.entries() == old.entries()
    assert current.report.problems and not current.report.left_out
    assert not current.descriptions and current.description_faults
