"""Exercise the startup path with independently damaged copies of the example."""

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest
from test_service_pack import pack as pack
from test_service_pack_routes import build
from test_service_pack_routes import fresh_snapshot as fresh_snapshot

from deerflow.mcp import service_pack
from deerflow.mcp.theme_pack import load_themes

DATA = Path(__file__).parent / "fixtures"
EDITS = json.loads((DATA / "theme_edits.json").read_text(encoding="utf-8"))


def edit(path, action, value):
    if action in {"remove", "pipe", "link"}:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        if action == "link":
            path.symlink_to(Path(__file__).resolve())
        if action == "pipe":
            os.mkfifo(path)
    elif action == "closed":
        path.chmod(0)
    elif action == "patch":
        offset, encoded = value
        data = bytearray(path.read_bytes())
        patch = bytes.fromhex(encoded)
        data[offset : offset + len(patch)] = patch
        path.write_bytes(data)
    elif action == "cut":
        path.write_bytes(path.read_bytes()[:value])
    elif action == "fill":
        with path.open("ab") as stream:
            stream.write(b" " * value)
    elif action == "text":
        path.write_text(value, encoding="utf-8")
    elif action == "integer":
        path.write_text('{"shape":' + "9" * value + "}", encoding="utf-8")
    elif action == "groups":
        source = path.read_text(encoding="utf-8")
        path.write_text(source.replace("</svg>", "<g/>" * value + "</svg>"), encoding="utf-8")
    elif action == "replace":
        before, after = value
        source = path.read_text(encoding="utf-8")
        assert before in source
        if "@dark" in after:
            after = after.replace("@dark", json.dumps(json.loads(source)["dark"]["colours"]))
        path.write_text(source.replace(before, after), encoding="utf-8")
    else:
        assert action in {"set", "drop"}
        doc = json.loads(path.read_bytes())
        for address in value:
            *keys, key = address.split(".")
            obj = doc
            for part in keys:
                obj = obj[int(part) - 1] if isinstance(obj, list) else obj[part]
            if action == "drop":
                obj.pop(key, None)
            else:
                obj[key] = value[address]
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


@pytest.mark.parametrize(("changes", "expected"), EDITS)
def test_startup_isolation(pack, caplog, changes, expected):
    for name, action, value in changes:
        if action == "closed" and os.geteuid() == 0:
            pytest.skip("root bypasses directory permissions")
        edit(pack / name, action, value)
    try:
        baseline = service_pack.read_service_pack(pack, verification=True)
        service = build(None, pack)
        service.startup()
        assert service.catalog.entries() == baseline.entries()
        result = service.themes
        assert result.state == expected["state"]
        assert result.revision == expected["revision"]
        assert result.default == expected["default"]
        assert result.left_out == expected["left_out"]
        assert sorted(result.records) == expected["offered"]
        assert result.problems == ["product pack: themes" + suffix for suffix in expected["diagnostics"]]
        assert "UNPRINTABLE" not in caplog.text + result.summary() + json.dumps(result.records)
    finally:
        for name, action, _ in changes:
            if action == "closed":
                (pack / name).chmod(0o700)


def test_example(pack):
    result = load_themes(pack)
    assert result.summary() == f"product pack themes at {pack}: format 1, revision fixture-1, sha256 74da4183ce91; 4 themes in 2 categories, 0 left out; 1 font; default sample-plain; 0 problems"
    expected = json.loads((DATA / "theme_responses.json").read_bytes())
    assert result.index == expected.pop("/api/v1/themes")
    assert {"/api/v1/themes/" + k: v for k, v in result.records.items()} == expected
    font = (pack / "themes/sample-full/sample-squares.woff2").read_bytes()
    assert result.fonts == {hashlib.sha256(font).hexdigest()[:32]: font}


def test_read_race(pack, monkeypatch):
    open_file = service_pack._open_pack_file

    def disappear(path):
        if path.name == "edge.svg":
            path.unlink()
        return open_file(path)

    monkeypatch.setattr(service_pack, "_open_pack_file", disappear)
    assert load_themes(pack).left_out == ["sample-full"]


def test_pack_folders_and_large_integer(pack):
    (pack / "README.md").rename(pack / "note.txt")
    (pack / "service").mkdir()
    catalogue = service_pack.read_service_pack(pack, verification=True)
    assert "product pack: service: not a folder this release reads" in catalogue.report.problems
    assert "product pack: 1 file is not part of the pack" in catalogue.report.problems
    shutil.rmtree(pack / "themes")
    assert service_pack.read_service_pack(pack, verification=True).report.digest == catalogue.report.digest
    edit(pack / "connections/services/sample-mail.json", "integer", 5000)
    result = service_pack.read_service_pack(pack, verification=True)
    assert len(result.entries()) == 8
    assert any("sample-mail.json: not valid JSON" in line for line in result.report.problems)


@pytest.mark.parametrize("limit", ["categories", "catalogue", "duplicates"])
def test_limits(pack, limit):
    index = pack / "themes/themes.json"
    lost = []
    keys = ["sample-plain"]
    if limit == "categories":
        categories = [{"id": f"group-{n}", "name": {"en": "Group", "zh": "组"}, "themes": keys if n == 0 else []} for n in range(26)]
        edit(index, "set", {"categories": categories})
        expected = ["themes/themes.json: categories: more than 24 categories; the rest are not read", "themes: 3 entries not listed in themes.json"]
    elif limit == "catalogue":
        lost = [f"missing-{n}" for n in range(199)]
        edit(index, "set", {"categories.1.themes": lost + keys, "categories.2.themes": ["sample-contrast", "sample-night"]})
        expected = [f"themes/{k}/theme.json: missing; theme left out" for k in lost]
        expected += ["themes/themes.json: categories.2.themes.1: more than 200 themes; the rest are not read", "themes: 1 more problem"]
    else:
        keys += ["sample-full", "sample-contrast", "sample-night"]
        edit(index, "set", {"categories.2.themes": ["sample-contrast"] * 240})
        expected = ["themes/themes.json: categories.2.themes: more than 200 themes; the rest are not read"]
        expected.extend(f"themes/themes.json: categories.2.themes.{n}: used more than once; listed where it stands first" for n in range(2, 201))
    service = build(None, pack)
    service.startup()
    assert len(service.catalog.entries()) == 9
    result = service.themes
    assert result.state == "ready"
    assert result.default == "sample-plain"
    assert result.revision == "fixture-1"
    assert sorted(result.records) == sorted(keys)
    assert result.left_out == lost
    assert result.problems == ["product pack: " + line for line in expected]


def test_file_in_place_of_directory_still_counts(pack):
    shutil.rmtree(pack / "themes")
    (pack / "themes").touch()
    assert "product pack: 2 files are not part of the pack" in service_pack.read_service_pack(pack, verification=False).report.problems


def test_nested_additions_are_counted_without_echoing_names(pack):
    edit(pack / "themes/themes.json", "set", {"categories.1.private": True, "categories.1.name.private": "value"})
    edit(pack / "themes/sample-full/theme.json", "set", {"name.private": "value"})
    result = load_themes(pack)
    assert result.problems == ["product pack: themes/themes.json: 2 fields this release does not know were ignored", "product pack: themes/sample-full/theme.json: 1 field this release does not know was ignored"]
