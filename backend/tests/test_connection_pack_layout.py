"""Connection catalogues in multi-area packs."""

import json
import shutil

import pytest
from support.service_examples import EXAMPLE_PACK

from app.connections.pack_report import main
from deerflow.config.channel_catalog import load_channels
from deerflow.config.identity_pack import read_identity
from deerflow.config.model_provider_catalog import load_providers
from deerflow.mcp.service_catalog import load_service_pack
from deerflow.mcp.service_pack import pack_summary
from deerflow.mcp.theme_pack import load_themes


@pytest.fixture
def root(tmp_path):
    return shutil.copytree(EXAMPLE_PACK, tmp_path / "pack")


def check_other_areas(root):
    assert read_identity(root).name == "Example Assist"
    assert "offered: slack: 2026-12-01, with a guide" in load_channels(root).lines()
    assert "harbor" in load_providers(root).providers
    assert load_themes(root).state == "ready"


@pytest.mark.parametrize("label", [None, "{", '{"format":1,"revision":"older"}'])
def test_bad_label_does_not_change_the_catalogue(root, label):
    original = load_service_pack(root)
    path = root / "pack.json"
    if label is None:
        path.unlink()
    else:
        path.write_text(label, encoding="utf-8")
    check_other_areas(root)
    current = load_service_pack(root)
    assert current.valid_entries() == original.valid_entries()
    assert current.report.digest == original.report.digest
    assert current.report.revision is load_themes(root).revision is None
    assert len([line for line in current.report.problems if "pack.json:" in line]) == 1


def test_label_and_independent_sections(root):
    original = load_service_pack(root)
    (root / "pack.json").write_text('{"format":2,"revision":"changed"}', encoding="utf-8")
    assert load_service_pack(root).report.digest == original.report.digest
    index = root / "connections/connections.json"
    with index.open("a", encoding="utf-8") as file:
        file.write(" ")
    assert load_service_pack(root).report.digest != original.report.digest
    doc = json.loads(index.read_text(encoding="utf-8"))
    doc["categories"][0]["id"] = "!"
    index.write_text(json.dumps(doc), encoding="utf-8")
    assert load_service_pack(root).categories == original.categories[1:]
    index.unlink()
    missing = load_service_pack(root)
    assert missing.report.state == "unreadable"
    assert "connections/connections.json" in " ".join(missing.report.problems)
    assert load_themes(root).revision == "changed"
    check_other_areas(root)


def test_top_level_directories(root, capsys):
    for name in ("services", "clients", "pictures"):
        (root / name).mkdir()
    current = load_service_pack(root)
    assert current.entries()
    check_other_areas(root)
    for name in ("services", "clients", "pictures"):
        assert any(f": {name}:" in line and "ignored" in line for line in current.report.problems)
    shutil.rmtree(root / "connections")
    assert load_service_pack(root).report.state == "unreadable"
    check_other_areas(root)
    assert main([str(root), "--name-today", "Example Assist"]) == 1
    assert "connections/" in capsys.readouterr().out
    assert main([str(EXAMPLE_PACK), "--name-today", "Example Assist", "--previous", str(root)]) == 0
    assert "not compared" in capsys.readouterr().out
    for name in ("services", "clients", "pictures"):
        (root / name).rmdir()
    check_other_areas(root)
    assert "no services" in pack_summary(load_service_pack(root))
    assert main([str(root), "--name-today", "Example Assist"]) == 0


@pytest.mark.parametrize(
    ("name", "field", "value", "message"),
    [
        ("sample-notes", None, None, "removed"),
        ("sample-notes", "mcp_url", "https://new.example.com/mcp", "hosts changed"),
        ("sample-notes", "token_endpoint", "https://notes.example.com/auth", "token endpoint changed"),
        ("sample-notes", "client_key", "alternate", "client key changed"),
        ("sample-pay", "name", "other", "key field names changed"),
        ("sample-pay", "header", "X-Sample", "key delivery changed"),
        ("sample-pay", "prefix", "Token ", "key delivery changed"),
    ],
)
def test_catalogue_comparison(root, tmp_path, capsys, name, field, value, message):
    path = root / "connections/services" / f"{name}.json"
    if field is None:
        path.unlink()
    else:
        data = json.loads(path.read_text(encoding="utf-8"))
        target = data["key_fields"][0] if "key_fields" in data else data
        target[field] = value
        path.write_text(json.dumps(data), encoding="utf-8")
    args = [str(root), "--name-today", "Example Assist", "--previous", str(EXAMPLE_PACK)]
    assert main(args) == 1
    lines = capsys.readouterr()
    assert message in lines.out and name in lines.err
    notes = tmp_path / "changes.md"
    args.extend(["--notes", str(notes)])
    notes.write_text(f"other-{name}", encoding="utf-8")
    assert main(args) == 1
    notes.write_text(f"Review {name}.", encoding="utf-8")
    assert main(args) == 0


@pytest.mark.parametrize("text", ["{", "format: 3\nmodels: []", "format: 2\nmodels: [false]"])
def test_model_validation(root, capsys, text):
    (root / "models").mkdir(exist_ok=True)
    path = root / "models/models.yaml"
    path.write_text(text, encoding="utf-8")
    assert main([str(root), "--name-today", "Example Assist"]) == 1
    assert "pack models.yaml:" in capsys.readouterr().out
    path.write_text("format: 2\nmodels: []", encoding="utf-8")
    assert main([str(root), "--name-today", "Example Assist"]) == 0
