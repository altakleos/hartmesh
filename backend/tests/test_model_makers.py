"""Check maker data independently of provider routing."""

import json
from pathlib import Path
from shutil import copytree

import pytest

from deerflow.config import model_provider_catalog as catalog

EXAMPLE = Path(__file__).resolve().parents[2] / "deploy/compose/examples/product"


@pytest.fixture
def root(tmp_path):
    copytree(EXAMPLE / "models/providers", tmp_path / "models/providers")
    (tmp_path / "models/makers").mkdir()
    return tmp_path


def write(root, stem, prefixes, **extra):
    record = {"format": 1, "id": stem, "name": stem.title(), "models": prefixes, **extra}
    (root / f"models/makers/{stem}.json").write_text(json.dumps(record), encoding="utf-8")


def test_resolution_applies_alias_then_specificity(root):
    write(root, "first", ["harbor:", "orchard:wave"])
    write(root, "last", ["harbor:wa", "orchard:plum/"])
    data = catalog.load_providers(root)
    assert list(data.makers) == ["first", "last"]
    assert catalog.maker_of(data, "harbor", "wave").id == "last"
    assert catalog.maker_of(data, "orchard", "wave").id == "last"
    assert catalog.maker_of(data, "orchard", "plum/new").id == "last"
    assert catalog.maker_of(data, "harbor", "other").id == "first"
    assert catalog.maker_of(data, "orchard", "other") is None
    assert catalog.maker_of(data, None, "wave") is None
    assert "Maker Last: 2 prefixes, no picture" in data.lines()


def test_equal_lengths_choose_lexical_id(root):
    for stem in ("second", "first"):
        write(root, stem, ["harbor:w"])
    data = catalog.load_providers(root)
    assert len(data.makers) == 2
    data.makers = dict(reversed(data.makers.items()))
    assert catalog.maker_of(data, "harbor", "wave").id == "first"


def test_aliases_share_artwork_without_replacing_catalog_icons():
    data = catalog.load_providers(EXAMPLE)
    (maker,) = data.makers.values()
    image = data.maker_pictures[maker.id]
    route = "/api/provider-keys/catalog"
    expected = {"picture": f"{route}/makers/{maker.id}/picture?v={image.token}", "letter": maker.name[0].upper()}
    for source in ("harbor", "orchard"):
        assert catalog.logo_of(data, source, "wave", "Public label") == expected
        assert next(p["picture"] for p in data.public() if p["id"] == source) == f"{route}/{source}/picture?v={data.pictures[source].token}"


def test_missing_artwork_tries_same_id_before_initial(root):
    write(root, "orchard", ["harbor:wave"], name="  meadow")
    write(root, "ash", ["harbor:new"], name="白桦")
    data = catalog.load_providers(root)
    pictures = {p["id"]: p["picture"] for p in data.public()}
    assert catalog.logo_of(data, "harbor", "wave", "Wave") == {"picture": pictures["orchard"], "letter": "M"}
    assert catalog.logo_of(data, "harbor", "new-v2", "Wave") == {"picture": None, "letter": "白"}
    assert catalog.logo_of(data, "harbor", "different", "Wave") == {"picture": pictures["harbor"], "letter": "H"}
    assert catalog.logo_of(data, None, "wave", "  spring") == {"picture": None, "letter": "S"}
    data.pictures.clear()
    assert catalog.logo_of(data, "harbor", "different", "Wave") == {"picture": None, "letter": "H"}
    assert catalog.logo_of(data, "orchard", "wave", "Wave") == {"picture": None, "letter": "M"}


@pytest.mark.parametrize(
    "overrides,content,place",
    [
        ({"format": True}, None, "format"),
        ({"format": 2}, None, "format"),
        ({"id": "unmatched"}, None, "id"),
        ({"name": "hidden\nvalue"}, None, "name"),
        ({"unexpected": "marker"}, None, "file"),
        ({"models": []}, None, "models"),
        ({"models": ["harbor"]}, None, "models"),
        ({"models": ["harbor:", "missing:marker"]}, None, "models"),
        ({"picture": "marker.png"}, None, "picture"),
        ({"picture": "bad.png"}, None, "picture"),
        ({"picture": "bad.png"}, b"marker", "picture"),
        ({"picture": "bad.png"}, b"large", "picture"),
        ({"picture": "bad.png"}, b"tiny", "picture"),
    ],
)
def test_invalid_record_preserves_its_neighbors(root, overrides, content, place):
    write(root, "good", ["harbor:"])
    before = catalog.load_providers(root)
    write(root, "bad", ["harbor:wave"], **overrides)
    if content is not None:
        if content in (b"large", b"tiny"):
            sample = (root / "models/providers/harbor.png").read_bytes()
            content = sample.ljust(1024 * 1024 + 1, b"\0") if content == b"large" else sample[:16] + (63).to_bytes(4, "big") + sample[20:]
        (root / "models/makers/bad.png").write_bytes(content)
    data = catalog.load_providers(root)
    assert data.providers == before.providers
    assert list(data.public()) == list(before.public())
    (line,) = data.problems
    assert line.startswith(f"models/makers/bad.json: {place}: ")
    assert not any(word in line for word in ("hidden", "marker", "unexpected", "unmatched"))
    assert set(data.makers) == {"good"}
    assert not data.maker_pictures


def test_missing_directory_preserves_provider_output(root):
    before = catalog.load_providers(root)
    (root / "models/makers").rmdir()
    assert before == catalog.load_providers(root)
    assert before.makers == before.maker_pictures == {}
    assert catalog.maker_of(before, "harbor", "wave") is None


def test_example_artwork_and_diagnostic(capsys):
    from app.connections import pack_report

    data = catalog.load_providers(EXAMPLE)
    assert not data.problems
    pack_report.main([str(EXAMPLE)])
    lines = capsys.readouterr().out.splitlines()
    assert any(line.startswith("Maker ") for line in lines)
    (maker,) = data.makers.values()
    assert catalog.maker_of(data, "harbor", "wave") == maker
    assert data.maker_pictures[maker.id].path.name == maker.picture
    assert f"Maker {maker.name}: 1 prefix, picture" in lines
