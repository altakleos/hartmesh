"""The search catalogue must reproduce the installer without loading a tool."""

import json
from pathlib import Path

import pytest
import yaml

from deerflow.config.search_catalog import carried, load_searches

COMPOSE = Path(__file__).resolve().parents[2] / "deploy/compose"


def test_bundle_round_trip_in_priority_order():
    entries = carried()
    fragments = sorted((COMPOSE / "providers/tools").glob("*.yaml"))
    assert len(fragments) == 9
    assert list(entries) == [f.stem.split("-", 1)[1] for f in fragments]
    for path, provider in zip(fragments, entries.values(), strict=True):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert provider.key.settings == [raw["env"]]
        assert provider.tool_settings(raw["env"]) == raw["tools"]
        assert provider.verified is None
        assert not load_searches(None).offered(provider)
        assert load_searches(None, verification=True).offered(provider)
        assert provider.classify(401, {}, "") is None
        with pytest.raises(ValueError):
            provider.tool_settings("UNRELATED")


def document(**changes):
    return {
        "format": 1,
        "id": "coast",
        "name": "Coast",
        "verified": "2025-08-09",
        "check": {"address": "https://coast.test/query", "key_in": "bearer"},
        "key": {
            "settings": ["COAST_TOKEN"],
            "starts_with": ["c_"],
            "found": {"en": "Account access", "zh": "账户权限"},
            "page": "https://coast.test/account",
        },
        "tools": [{"name": "web_search", "use": "deerflow.community.tavily.tools:web_search_tool", "max_results": 4}],
        "signs": {"key_refused": [{"status": 403, "where": "detail.id", "is": [3]}], "limit_reached": [{"status": 429, "message_has": ["balance"]}]},
        **changes,
    }


def write(root, stem="coast", **changes):
    path = root / f"models/search/{stem}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document(**changes)), encoding="utf-8")
    return path


def test_reload_reports_art_and_matches_only_explicit_signs(tmp_path):
    file = write(tmp_path)
    before = load_searches(tmp_path)
    assert not before.problems and not before.pictures
    assert not before.verification_notice()
    item = before.searches["coast"]
    assert before.offered(item)
    assert item.classify(401, {}, "") is None
    assert item.classify(403, {"detail": {"id": 3}}, "") == "key_refused"
    assert item.classify(403, {"detail": {"id": 1}}, "") is None
    assert item.classify(429, {}, "balance low") == "limit_reached"
    assert item.classify(429, {}, "slow down") is None
    write(tmp_path, picture="coast.png", verified=None)
    file.with_suffix(".png").write_bytes((COMPOSE / "examples/product/models/providers/harbor.png").read_bytes())
    later = load_searches(tmp_path, verification=True)
    assert not later.problems
    assert later.offered(later.searches["coast"])
    assert later.pictures["coast"].token
    assert "Coast" in later.verification_notice()
    assert any("Coast" in line and "picture" in line and "limit recognised" in line for line in later.lines())
    assert any("limit not recognised" in line for line in later.lines())
    assert before.searches["coast"].verified == "2025-08-09"


TOOL = document()["tools"][0]


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "another"),
        ("format", True),
        ("verified", "2025-02-30"),
        ("picture", "../hidden.png"),
        ("picture", "coast.png"),
        ("key", {"settings": ["not a setting"], "starts_with": []}),
        ("key", {"settings": [], "starts_with": [], "page": "http://hidden.test"}),
        ("check", {"address": "http://hidden.test", "key_in": "bearer"}),
        ("check", {"address": "https://hidden.test", "key_in": "unsupported"}),
        ("signs", {"key_refused": [{"status": 403, "where": "missing"}]}),
        ("signs", {"unknown": [{"status": 200}]}),
        ("tools", []),
        ("tools", [TOOL, TOOL]),
        ("tools", [{**TOOL, "max_results": True}]),
        ("tools", [{**TOOL, "api_key": "hidden"}]),
        ("tools", [{**TOOL, "name": "image_search"}]),
        ("tools", [{**TOOL, "use": "hidden.module:run"}]),
        ("tools", [TOOL, {"name": "image_search", "use": "deerflow.community.serper.tools:image_search_tool"}]),
    ],
)
def test_invalid_entry_is_local_and_reason_is_fixed(tmp_path, field, value):
    write(tmp_path, name="hidden", **{field: value})
    write(tmp_path, "ferry", id="ferry")
    catalog = load_searches(tmp_path)
    assert "ferry" in catalog.searches and "coast" not in catalog.searches
    assert "coast" not in catalog.pictures
    (problem,) = catalog.problems
    assert "coast.json" in problem and field in problem
    assert "hidden" not in problem and "another" not in problem and "unknown" not in problem
    assert problem in list(catalog.lines())


def test_replacement_retains_position_and_bad_file_falls_back(tmp_path):
    first = next(iter(carried()))
    write(tmp_path, first, id=first)
    loaded = load_searches(tmp_path)
    assert next(iter(loaded.searches)) == first
    assert loaded.searches[first].name == "Coast"
    write(tmp_path, first, id=first, picture="wrong.png")
    invalid = load_searches(tmp_path)
    assert invalid.searches == carried()
    assert invalid.problems


def test_symlink_cannot_read_from_outside(tmp_path):
    original = write(tmp_path)
    root = tmp_path / "pack"
    folder = root / "models/search"
    folder.mkdir(parents=True)
    (folder / original.name).symlink_to(original)
    catalog = load_searches(root)
    assert catalog.searches == carried()
    assert "outside" in catalog.problems[0]
