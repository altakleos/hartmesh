"""``good_for`` groups and the resulting sequence on every surface."""

from __future__ import annotations

import json

import pytest
import yaml
from support.recipient_pack import provider
from test_company_keys import CONFIG, key, lists, models_route  # noqa: F401 - fixture
from test_model_choices import ROWS, hold, names, with_policy

from deerflow.config import company_keys
from deerflow.config.app_config import get_app_config
from deerflow.config.model_provider_catalog import load_providers

LARGE = yaml.safe_load(CONFIG)["models"][0]
SECOND, OTHER, FIRST = "large", "large-precise", "small"


def headed(lists, headings=None, **policy):  # noqa: F811
    """``CONFIG``'s rows, as the render writes their headings; by default the last row stands under the first heading."""
    headings = {SECOND: "harder_work", FIRST: "most_work"} if headings is None else headings
    rows = [{"name": name, **({"good_for": headings[name]} if name in headings else {})} for name in ROWS]
    with_policy(lists, rows=rows, order=ROWS, **policy)


def listed(monkeypatch) -> list[dict]:
    with models_route(monkeypatch) as client:
        return client.get("/api/models").json()["models"]


def page() -> list[str]:
    return [info.name for info in get_app_config().row_infos()]


def test_groups_apply_to_every_surface(lists, monkeypatch):  # noqa: F811
    headed(lists)
    config = get_app_config()
    assert names(config) == page() == [FIRST, SECOND, OTHER]
    assert [row["name"] for row in listed(monkeypatch)] == [FIRST, SECOND, OTHER]
    assert {row.name: list(row.fallbacks) for row in config.rows()} == {FIRST: [SECOND, OTHER], SECOND: [FIRST, OTHER], OTHER: [FIRST, SECOND]}
    assert [info.good_for for info in config.row_infos()] == ["most_work", "harder_work", None]


def test_the_default_leads_the_fallbacks_and_its_group_in_the_picker(lists, monkeypatch):  # noqa: F811
    headings = {"large": "most_work", "large-precise": "harder_work", "small": "harder_work"}
    headed(lists, headings, requested_default="small")
    config = get_app_config()
    assert config.default_row() == "small" and names(config) == ["small", "large", "large-precise"]
    assert config.get_row_config("large-precise").fallbacks == ["small", "large"]
    assert page() == ["large", "large-precise", "small"]
    found = listed(monkeypatch)
    assert [row["name"] for row in found] == ["large", "small", "large-precise"]
    assert [row["name"] for row in found if row["default"]] == ["small"]


def test_one_heading_puts_the_others_after_it(lists):  # noqa: F811
    headed(lists, {"small": "harder_work"})
    assert names(get_app_config()) == ["small", "large", "large-precise"]


def test_without_a_heading_the_order_and_the_answer_are_as_they_were(lists, monkeypatch):  # noqa: F811
    lists.hold(key("one", 1, "fresh"))
    hold(default="small")
    before, answer = names(get_app_config()), listed(monkeypatch)
    headed(lists, {})
    assert names(get_app_config()) == before == ["small", "large", "large-precise", f"{LARGE['model_provider']}:fresh"]
    assert listed(monkeypatch) == answer and "good_for" not in json.dumps(answer)


@pytest.mark.parametrize("broken", [False, True])
def test_models_from_a_company_key_end_their_group(lists, tmp_path, monkeypatch, broken):  # noqa: F811
    root = tmp_path / "another-pack"
    provider(root, "relay", {"id": "known", "name": "Known", "entry": {}, "good_for": "most_work"})
    providers = {**lists.providers, "relay": load_providers(root).providers["relay"]}
    headed(lists)
    address = providers["relay"].address
    assert company_keys.hold([key("one", 1, "unknown", "known", provider="relay", address=address)], providers, version=99)
    if broken:

        def fail(*args, **kwargs):
            raise RuntimeError("stand-in")

        # The lists alone, when the keys cannot be laid over them, keep the order.
        monkeypatch.setattr(company_keys, "_merge", fail)
        assert names(get_app_config()) == [FIRST, SECOND, OTHER]
        return
    assert names(get_app_config()) == page() == [FIRST, "relay:known", SECOND, OTHER, "relay:unknown"]
    answer = {row["name"]: row.get("good_for") for row in listed(monkeypatch)}
    assert answer == {FIRST: "most_work", "relay:known": "most_work", SECOND: "harder_work", OTHER: None, "relay:unknown": None}


def test_a_group_in_the_list_beats_the_provider_file(lists, tmp_path):  # noqa: F811
    entry = lists.providers[LARGE["model_provider"]].model_copy(deep=True)
    next(model for model in entry.models if model.id == LARGE["model"]).good_for = "most_work"
    assert company_keys.hold([], {**lists.providers, entry.id: entry}, version=99)
    headed(lists, {"large": "harder_work"})
    # ``large-precise`` is the same model, and the list says nothing of it.
    assert [(info.name, info.good_for) for info in get_app_config().row_infos()] == [("large-precise", "most_work"), ("large", "harder_work"), ("small", None)]


def test_a_default_moved_up_by_the_renderer_returns_to_its_place(lists):  # noqa: F811
    """As the render writes it: the default's row first, and the list's own order beside it."""
    document = yaml.safe_load(CONFIG)
    document["models"] = [document["models"][2], *document["models"][:2]]
    rows = [{"name": name, "good_for": "most_work"} for name in ("small", "large", "large-precise")]
    document["model_policy"] = {"rows": rows, "order": ROWS, "requested_default": "small"}
    lists.path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    from deerflow.config.app_config import reset_app_config

    reset_app_config()
    assert page() == ROWS and names(get_app_config()) == ["small", "large", "large-precise"]
