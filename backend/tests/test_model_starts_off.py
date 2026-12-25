"""A model the list starts switched off: when the mark counts, and what an administrator's act makes of it.

The first part asks the merge alone, on ``test_company_keys``' lists. The
second runs the Gateway's own start and write paths on ``test_move_saved_keys``'
deployment, with a pack whose list carries the marks.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from support.recipient_pack import provider
from test_company_keys import CONFIG, key, lists  # noqa: F401 - fixture
from test_model_choice_store import ACTOR, COLLEAGUE, add_key, cn, events, refused, remove, select_models, stored, switch, tables  # noqa: F401 - fixture
from test_model_choice_store import choose as choose_default
from test_model_choices import ROWS, hold, names, with_policy
from test_model_list_marks import row
from test_move_saved_keys import install, seeded  # noqa: F401 -- fixture

from app.gateway.provider_keys import company
from deerflow.agents.lead_agent.agent import _resolve_model_name
from deerflow.config import company_keys, where_text_goes
from deerflow.config.app_config import get_app_config
from deerflow.persistence.engine import get_session_factory

# The identifier of the list's model ``small``.
SMALL = yaml.safe_load(CONFIG)["models"][2]["model"]


@pytest.fixture(autouse=True)
def pages_open(monkeypatch):
    """A mark counts only then. The tests on the time before close them again."""
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)


@pytest.fixture
def closed(monkeypatch, pages_open):
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", False)


# ── the merge ─────────────────────────────────────────────────────────────────


def marked(lists, *off, **policy):  # noqa: F811
    with_policy(lists, rows=[{"name": name, **({"starts_off": True} if name in off else {})} for name in ROWS], **policy)


def infos() -> dict:
    return {info.name: info for info in get_app_config().row_infos()}


def test_a_marked_row_is_off_with_every_entry_and_nobody_did_it(lists):  # noqa: F811
    marked(lists, "small")
    config = get_app_config()
    assert names(config) == ["large", "large-precise"]
    assert config.get_model_config("small") is None and all("small" not in entry.fallbacks for entry in config.models)
    info = infos()["small"]
    assert (info.on, info.starts_off, info.off) == (False, True, None)
    assert infos()["large"].on and not infos()["large"].starts_off
    assert [model.name for model in config.listed_models()] == ROWS


def test_a_switch_wins_over_the_mark_either_way(lists):  # noqa: F811
    marked(lists, "small", "large-precise")
    hold(on=["small"], off=["large-precise"])
    assert names(get_app_config()) == ["large", "small"]
    found = infos()
    assert found["small"].on and not found["small"].starts_off
    assert found["large-precise"].off is not None and not found["large-precise"].starts_off
    # The mark taken away again changes neither.
    marked(lists)
    assert names(get_app_config()) == ["large", "small"]


@pytest.mark.parametrize("how", ["lists", "chosen", "kept"])
def test_defaults_are_exempt(lists, how):  # noqa: F811
    marked(lists, "small", **({"requested_default": "small"} if how == "lists" else {}))
    if how != "lists":
        hold(default="small", kept=how == "kept")
    config = get_app_config()
    assert set(names(config)) == set(ROWS) and config.default_row() == "small"


@pytest.mark.parametrize("secret", ["opens", None])
def test_models_of_a_company_key_are_exempt(lists, secret):  # noqa: F811
    marked(lists, "small")
    held = key("one", 1, SMALL)
    if secret is None:
        held = replace(held, key=None)
    lists.hold(held)
    assert names(get_app_config()) == ROWS


@pytest.mark.parametrize("default", [None, "large-precise"])
def test_marks_on_every_model_leave_one_on(lists, default):  # noqa: F811
    marked(lists, *ROWS, **({"requested_default": default} if default else {}))
    assert names(get_app_config()) == [default or "large"]
    # Never one that somebody switched off.
    if default is None:
        hold(off=["large"])
        assert names(get_app_config()) == ["large-precise"]


def test_the_lists_alone_keep_to_the_marks_when_the_merge_fails(lists, monkeypatch):  # noqa: F811
    marked(lists, "small", "large-precise")
    lists.hold(key("one", 1, SMALL))

    def broken(*args, **kwargs):
        raise RuntimeError("stand-in")

    monkeypatch.setattr(company_keys, "_merge", broken)
    assert names(get_app_config()) == ["large", "small"]
    assert infos()["large-precise"].starts_off


def test_voice_notes_never_use_a_model_that_starts_off(lists):  # noqa: F811
    from app.telegram_bots.voice import voice_rows

    marked(lists, "small")
    assert [entry.name for entry in voice_rows(get_app_config())] == ["large", "large-precise"]


def test_no_mark_counts_while_the_pages_are_closed(lists, closed):  # noqa: F811
    from app.telegram_bots.voice import voice_rows

    marked(lists, "small", "large-precise")
    config = get_app_config()
    assert names(config) == [entry.name for entry in voice_rows(config)] == ROWS
    assert all(info.on and not info.starts_off for info in infos().values())
    # What an administrator switched stays off.
    hold(off=["small"])
    assert names(get_app_config()) == ["large", "large-precise"]


# ── the Gateway's starts and writes ───────────────────────────────────────────


class Site:
    """A deployment whose pack's list can be rewritten between two starts."""

    def __init__(self, install):  # noqa: F811
        self.install = install
        self.pack = install.root / "pack"
        provider(self.pack, "relay", "small", "large", "third")
        template = yaml.safe_load((install.profile / "config.yaml").read_text(encoding="utf-8"))
        template["product_pack"]["path"] = str(self.pack)
        (install.profile / "config.yaml").write_text(yaml.safe_dump(template, sort_keys=False), encoding="utf-8")

    def write(self, *off, default=None, among=("small", "large", "third")) -> None:
        models = [row(name, **({"starts_off": True} if name in off else {})) for name in among]
        document = {"format": 2, "models": models, **({"default": default} if default else {})}
        (self.pack / "models/models.yaml").write_text(yaml.safe_dump(document), encoding="utf-8")

    def start(self, *off, **options) -> list[str]:
        self.write(*off, **options)
        self.install.start()
        return self.on()

    @staticmethod
    def on() -> list[str]:
        return [model.name for model in get_app_config().rows()]

    def switches(self) -> dict:
        return {entry.name: (bool(entry.off), entry.by_id) for entry in stored(self.install, tables()[0])}


@pytest.fixture
def site(install):  # noqa: F811
    seeded(install, RELAY_KEY="provider-stand-in")
    return Site(install)


def add(*models: str) -> str:
    made = company.new_key("relay", "https://relay.test/v1", ACTOR, False)
    return asyncio.run(company.change(get_session_factory(), made, ACTOR, "added", key="company-stand-in-key", models=[{"id": model} for model in models]))


def test_a_new_installation_starts_with_the_marked_model_off(site):
    assert site.start("large", default="small") == ["small", "third"]
    assert site.switches() == {}


def test_an_installation_that_runs_already_gets_the_mark_where_nobody_acted(site):
    assert site.start(default="small") == ["small", "large", "third"]
    switch("third", False)
    switch("third", True, COLLEAGUE)
    assert site.start("large", "third", default="small") == ["small", "third"]
    switch("third", False)
    assert site.start("large", default="small") == ["small"]
    assert site.start(default="small") == ["small", "large"]


def test_a_customers_mark_takes_a_model_from_nobody_before_the_pages_open(site, cn, closed, monkeypatch):  # noqa: F811
    """*large* is what a person picked for a chat, or what a custom agent is set to: both are resolved here."""
    site.start(default="small")
    customer = site.install.root / "customer.yaml"
    customer.write_text(yaml.safe_dump({"format": 2, "models": [row("large", starts_off=True), row("third", starts_off=True)]}), encoding="utf-8")
    site.install.monkeypatch.setenv("HARTMESH_MODELS_FILE", str(customer))
    before = events(site.install)
    assert set(site.start(default="small")) == {"small", "large", "third"}
    assert _resolve_model_name("large") == "large" and events(site.install) == before
    _, report = cn()
    assert "large: on; the model list starts it switched off, which does not count before the pages about it are open" in report["choices"]
    # An act of this time holds.
    switch("third", False)
    switch("third", True)

    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)
    assert set(site.start(default="small")) == {"small", "third"}
    assert _resolve_model_name("large") == "small"
    _, report = cn()
    assert "large: off, the model list starts it switched off" in report["choices"]


def test_ticking_a_marked_model_for_a_key_counts_before_the_pages_open_too(site, closed, monkeypatch):
    site.start("large", default="small")
    held = add("large")
    remove(site.install, held)
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)
    assert set(site.start("large", default="small")) == {"small", "large", "third"}


def test_a_marked_model_is_switched_on_and_the_second_administrator_is_told(site):
    site.start("large", default="small")
    facts = switch("large", True)
    assert (facts["on"], facts["by"]) == (True, "admin")
    assert "large" in site.on()
    # The same page again; then a colleague who still saw it off.
    assert switch("large", True) == facts
    assert refused(lambda: switch("large", True, COLLEAGUE)) == ("changed", facts)
    assert site.start("large", default="small") == ["small", "large", "third"]


def test_switching_a_marked_model_off_says_that_it_is_off_and_by_nobody(site):
    site.start("large", default="small")
    assert refused(lambda: switch("large", False)) == ("changed", {"name": "large", "on": False, "by": None, "at": None})
    assert refused(lambda: choose_default("large")) == ("off", None)


def test_the_default_that_gets_the_mark_stays_on_when_another_is_chosen(site):
    site.start()
    assert site.start("small") == ["small", "large", "third"]
    assert site.switches() == {"small": (False, "gateway-start")}
    assert ("on", "small", "gateway-start") in events(site.install)
    choose_default("third")
    assert set(site.on()) == {"small", "large", "third"}
    # Started again, nothing more is written.
    before = events(site.install)
    assert set(site.start("small")) == {"small", "large", "third"} and events(site.install) == before


def test_a_kept_default_stays_on_when_one_update_names_another_and_marks_it(site):
    site.start()
    assert site.start("small", default="third") == ["third", "small", "large"]
    assert get_app_config().default_facts().source == "lists"


def test_a_model_that_was_chosen_as_the_default_before_stays_on(site):
    site.start(default="small")
    choose_default("large")
    choose_default("third")
    assert set(site.start("large", default="small")) == {"small", "large", "third"}


def test_choosing_a_marked_default_is_an_act(site):
    """The customer's list names it, so it is on; chosen, it stays on when the list names another."""
    site.start("large", default="small")
    customer = site.install.root / "customer.yaml"
    customer.write_text(yaml.safe_dump({"format": 2, "default": "large"}), encoding="utf-8")
    site.install.monkeypatch.setenv("HARTMESH_MODELS_FILE", str(customer))
    assert site.start("large", default="small") == ["large", "small", "third"]
    choose_default("small")
    site.install.monkeypatch.delenv("HARTMESH_MODELS_FILE")
    assert set(site.start("large", default="small")) == {"small", "large", "third"}


def test_a_company_keys_model_stays_on_when_the_mark_comes_and_after_the_key_goes(site):
    site.start(default="small")
    held = add("large")
    assert site.start("large", "third", default="small") == ["small", "large"]
    assert site.switches() == {"large": (False, "gateway-start")}
    remove(site.install, held)
    assert site.on() == ["small", "large"]


def test_ticking_a_marked_model_for_a_key_switches_it_on_by_that_person(site):
    site.start("large", "third", default="small")
    held = add("large")
    assert site.on() == ["small", "large"]
    assert site.switches() == {"large": (False, ACTOR.id)} and ("on", "large", ACTOR.id) in events(site.install)
    select_models(site.install, held, "large", "third")
    assert site.on() == ["small", "large", "third"]
    remove(site.install, held)
    assert site.on() == ["small", "large", "third"]


def test_ticking_a_model_that_somebody_switched_off_leaves_it_off(site):
    site.start("large", default="small")
    switch("large", True)
    switch("large", False)
    add("large")
    assert site.on() == ["small", "third"]


def test_a_fully_flagged_list_starts_with_the_default_recorded_as_on(site):
    assert site.start("small", "large", "third") == ["small"]
    assert site.switches() == {"small": (False, "gateway-start")}
    switch("large", True)
    assert site.on() == ["small", "large"]


def test_without_the_secret_a_company_keys_model_stays_on(site):
    from app.gateway.provider_keys.cipher import WRAPPING_KEY_ENV

    site.start(default="small")
    add("large")
    site.install.monkeypatch.delenv(WRAPPING_KEY_ENV)
    assert site.start("large", "third", default="small") == ["small", "large"]


def test_the_page_says_no_person_and_no_day(site):
    from app.gateway.provider_keys import model_overview
    from deerflow.persistence.agents import sql as agents
    from deerflow.persistence.managed_subagents import sql as subagents

    site.start("large", default="small")
    site.install.monkeypatch.setattr(subagents, "get_sync_sessionmaker", agents.get_sync_sessionmaker)
    answer = asyncio.run(model_overview.read(get_session_factory()))
    found = {entry["name"]: (entry["on"], entry["switched_off"]) for entry in answer["rows"]}
    assert found == {"small": (True, None), "large": (False, None), "third": (True, None)}


def test_cn_models_names_a_model_the_list_starts_off(site, cn):  # noqa: F811
    site.start("large", default="small")
    _, report = cn()
    assert "large: off, the model list starts it switched off" in report["choices"]


def test_the_customer_file_may_default_to_a_flagged_model(site, cn):  # noqa: F811
    customer: Path = site.install.root / "customer.yaml"
    customer.write_text(yaml.safe_dump({"format": 2, "default": "large"}), encoding="utf-8")
    site.install.monkeypatch.setenv("HARTMESH_MODELS_FILE", str(customer))
    assert site.start("large", default="small") == ["large", "small", "third"]
    code, report = cn()
    assert code == 0
    assert "large: on; the model list starts it switched off, which a default ignores" in report["choices"]
