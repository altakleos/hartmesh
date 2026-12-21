"""Rows switched off and the default row, as the merge applies what the Gateway holds.

Each configuration is built by the product's own ``get_app_config()`` from a
configuration file (``test_company_keys``' lists), with company keys and
choices held as the Gateway holds them. The holder's names are imported in
each test, so a missing one fails that test alone.
"""

from __future__ import annotations

import itertools
import random
from datetime import UTC, datetime

import yaml
from test_company_keys import CONFIG, key, lists  # noqa: F401 - fixture

from deerflow.config import company_keys
from deerflow.config.app_config import get_app_config, reset_app_config

AT = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
ROWS = ["large", "large-precise", "small"]
_versions = itertools.count(1)


def hold(off=(), on=(), default=None, kept=False, by="admin"):
    """Hold switches and a default as the Gateway does after a stored change."""
    from deerflow.config import model_choices

    switches = {name: model_choices.RowSwitch(name, True, f"{by}-id", by, AT) for name in off}
    switches.update({name: model_choices.RowSwitch(name, False, f"{by}-id", by, AT) for name in on})
    chosen = model_choices.DefaultChoice(default, kept, f"{by}-id", by, AT) if default else None
    version = next(_versions)
    assert model_choices.hold_choices(model_choices.Choices(switches, chosen, version), version=version)


def names(config) -> list[str]:
    return [model.name for model in config.rows()]


def with_policy(lists, **policy):  # noqa: F811
    """The lists' file with a ``model_policy``, as the profile's render writes one."""
    document = yaml.safe_load(CONFIG)
    document["model_policy"] = policy
    lists.path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    reset_app_config()


def every_name(config) -> set[str]:
    return {model.name for model in config.models}


# ── the holder ────────────────────────────────────────────────────────────────


def test_effective_default_tries_choice_then_lists_then_kept_then_first():
    from deerflow.config.model_choices import DefaultChoice, effective_default

    chosen = DefaultChoice("small", False, "a", "admin", AT)
    kept = DefaultChoice("small", True, "gateway-upgrade", "", AT)
    order = ["large", "large-precise", "small"]
    assert effective_default(order, order, chosen, "large") == ("small", "administrator")
    assert effective_default(order, ["large", "large-precise"], chosen, "large-precise") == ("large-precise", "lists")
    assert effective_default(order, order, kept, "large-precise") == ("large-precise", "lists")
    assert effective_default(order, order, kept, None) == ("small", "upgrade")
    assert effective_default(order, ["large-precise", "small"], kept, "large") == ("small", "upgrade")
    assert effective_default(order, ["large-precise"], kept, "large") == ("large-precise", "first")
    assert effective_default(order, [], chosen, "large") is None


def test_hold_choices_keeps_the_later_version():
    from deerflow.config import model_choices

    later = model_choices.Choices({}, None, 5)
    earlier = model_choices.Choices({"small": model_choices.RowSwitch("small", True, "a", "admin", AT)}, None, 4)
    assert model_choices.hold_choices(later, version=5)
    assert not model_choices.hold_choices(earlier, version=4)
    assert model_choices.held_choices().switches == {}
    model_choices.forget_choices()
    assert model_choices.held_choices() is model_choices.NO_CHOICES


# ── a row switched off ────────────────────────────────────────────────────────


def test_an_off_row_drops_out_of_models_entries_included(lists):  # noqa: F811
    lists.hold(key("one", 1, "gpt-4.1", first=True), key("two", 2, "gpt-4.1-mini"))
    before = get_app_config()
    assert {"large", "large~provider", "small~two"} <= every_name(before)

    hold(off=["large"])
    config = get_app_config()

    assert names(config) == ["large-precise", "small"]
    assert not any(name == "large" or name.startswith("large~") for name in every_name(config))
    for reader in (config.get_model_config, config.get_row_config, config.row_of, config.key_of):
        assert reader("large") is None
    assert all(not entry.startswith("large~") for row in config.rows() for entry in row.fallbacks)
    assert all(entry != "large" for row in config.rows() for entry in row.fallbacks)
    # ``listed_models()`` is untouched: approvals and "offered" read it.
    assert [model.name for model in config.listed_models()] == ROWS
    infos = {info.name: info for info in config.row_infos()}
    assert [info.name for info in config.row_infos()] == names(before)
    assert infos["large"].off is not None and infos["large"].off.by == "admin"
    assert [source.kind for source in infos["large"].sources] == ["company", "provider"]
    assert infos["large"].sources[0].key == "one" and infos["small"].off is None


def test_switching_a_row_on_again_puts_back_its_place_and_its_line(lists):  # noqa: F811
    lists.hold(key("one", 1, "gpt-4.1", first=True))
    before = get_app_config()
    hold(off=["large-precise"])
    assert "large-precise" not in names(get_app_config())
    hold(on=["large-precise"])
    after = get_app_config()
    assert names(after) == names(before)
    assert [(model.name, list(model.fallbacks)) for model in after.models] == [(model.name, list(model.fallbacks)) for model in before.models]


def test_a_run_keeps_its_snapshot_and_the_next_one_loses_the_switched_off_row(lists):  # noqa: F811
    started = get_app_config()
    hold(off=["small"])
    following = get_app_config()
    # The configuration a run started with is never changed.
    assert "small" in names(started) and "small" in started.get_model_config("large").fallbacks
    assert "small" not in names(following) and "small" not in following.get_model_config("large").fallbacks
    assert following is not started


def test_another_key_leaves_an_off_row_off(lists):  # noqa: F811
    hold(off=["small"])
    lists.hold(key("one", 1, "gpt-4.1-mini", first=True))
    config = get_app_config()
    assert "small" not in names(config) and not any(name.startswith("small") for name in every_name(config))
    (info,) = [info for info in config.row_infos() if info.name == "small"]
    assert info.off is not None and info.sources[0].key == "one"


def held_choice(switches=(), default=None, version=900):
    from deerflow.config import model_choices

    assert model_choices.hold_choices(model_choices.Choices({switch.name: switch for switch in switches}, default, version), version=version)
    return get_app_config()


def test_a_switch_stays_on_the_row_of_its_name_whatever_model_that_row_is_now(lists):  # noqa: F811
    from deerflow.config import model_choices

    # Switched off while large was another model: the lists moved the row to gpt-4.1 since.
    before = model_choices.RowSwitch("large", True, "admin-id", "admin", AT, identity=("openai", "gpt-4o"))
    config = held_choice([before])
    assert names(config) == ["large-precise", "small"]
    assert [(info.name, info.off) for info in config.row_infos() if info.off is not None] == [("large", before)]


def test_a_chosen_or_kept_default_stays_on_the_row_of_its_name_whatever_model_that_row_is_now(lists):  # noqa: F811
    from deerflow.config import model_choices

    for kept, source in ((False, "administrator"), (True, "upgrade")):
        chosen = model_choices.DefaultChoice("small", kept, "admin-id", "admin", AT, identity=("openai", "gpt-4o"))
        facts = held_choice(default=chosen, version=901 + kept).default_facts()
        assert (facts.name, facts.source) == ("small", source)


def test_a_lists_rows_switch_never_reaches_another_row_of_the_lists_once_its_name_is_gone(lists):  # noqa: F811
    from deerflow.config import model_choices

    # large-precise was another row of gpt-4.1 (a row the lists call the same model, through same_as too), and left the lists.
    gone = model_choices.RowSwitch("large-gone", True, "admin-id", "admin", AT, identity=("openai", "gpt-4.1"), listed=True)
    config = held_choice([gone], version=903)
    assert names(config) == ROWS and all(info.off is None for info in config.row_infos())
    chosen = model_choices.DefaultChoice("large-gone", False, "admin-id", "admin", AT, identity=("openai", "gpt-4.1"), listed=True)
    assert held_choice(default=chosen, version=904).default_facts().source == "first"


def test_a_choice_made_on_a_row_only_keys_brought_follows_its_model_to_the_lists_row(lists):  # noqa: F811
    from deerflow.config import model_choices

    # The key-only row of gpt-4.1-mini, renamed small once the lists' row is offered.
    gone = model_choices.RowSwitch("openai:gpt-4.1-mini", True, "admin-id", "admin", AT, identity=("openai", "gpt-4.1-mini"), listed=False)
    config = held_choice([gone], version=905)
    assert [(info.name, info.off) for info in config.row_infos() if info.off is not None] == [("small", gone)]
    for kept, source in ((False, "administrator"), (True, "upgrade")):
        chosen = model_choices.DefaultChoice("openai:gpt-4.1-mini", kept, "admin-id", "admin", AT, identity=("openai", "gpt-4.1-mini"), listed=False)
        facts = held_choice(default=chosen, version=906 + kept).default_facts()
        assert (facts.name, facts.source, facts.by) == ("small", source, "admin")


def test_a_lists_rows_choice_follows_its_model_to_the_row_only_keys_bring_once_the_lists_row_is_gone():
    from deerflow.config.model_choices import Choices, DefaultChoice, Row, RowSwitch, carried, following, switches_of

    model = ("deepseek", "deepseek-v4-pro")
    off = RowSwitch("deepseek-v4", True, "admin-id", "admin", AT, identity=model, listed=True)
    rows = [Row("kimi", ("moonshot", "kimi"), True), Row("deepseek:deepseek-v4-pro", model, False)]
    assert switches_of(rows, Choices({off.name: off})) == {"deepseek:deepseek-v4-pro": off}
    chosen = DefaultChoice("deepseek-v4", True, "gateway-upgrade", "", AT, identity=model, listed=True)
    assert following(chosen, rows).name == "deepseek:deepseek-v4-pro"
    assert carried(Row("deepseek-v4", model, True), rows)
    # Another row of the lists that is the same model (same_as) is never reached.
    sibling = [Row("deepseek-direct", model, True)]
    assert switches_of(sibling, Choices({off.name: off})) == {} and following(chosen, sibling) is None
    assert not carried(Row("deepseek-v4", model, True), sibling)


def test_switching_a_row_on_leaves_the_other_rows_its_inherited_switch_reached_off():
    from deerflow.config.model_choices import Choices, Row, RowSwitch, inherited, switches_of

    model = ("deepseek", "deepseek-v4-pro")
    gone = RowSwitch("deepseek:deepseek-v4-pro", True, "admin-id", "admin", AT, identity=model, listed=False)
    rows = [Row("deepseek-v4", model, True), Row("deepseek-v4-fast", model, True)]
    assert set(switches_of(rows, Choices({gone.name: gone}))) == {"deepseek-v4", "deepseek-v4-fast"}
    kept, stale = inherited(rows, Choices({gone.name: gone}), "deepseek-v4")
    assert stale == [gone.name]
    assert kept == {"deepseek-v4-fast": RowSwitch("deepseek-v4-fast", True, "admin-id", "admin", AT, identity=model, listed=True)}


def test_switches_and_default_apply_to_the_lists_alone(lists):  # noqa: F811
    # Nothing is held but the choices: the merge runs anyway.
    assert company_keys.held().keys == ()
    hold(off=["large"], default="small")
    config = get_app_config()
    assert names(config) == ["small", "large-precise"]
    assert config.models[0].name == "small" and config.default_facts().source == "administrator"


def test_states_and_switches_together_keep_the_line_before_states_switched_off_too(lists):  # noqa: F811
    from deerflow.config import key_states
    from deerflow.config.company_keys import KeyRef

    lists.hold(key("one", 1, "gpt-4.1", first=True))
    hold(off=["small"], default="large-precise")
    refused = key_states.KeyState(key=KeyRef("company", "one"), model=None, kind="refused", provider="openai", began_at=AT, wait=60, due_at=AT)
    assert key_states.hold_states([refused], version=1)
    config = get_app_config()
    plain = config.without_states()
    assert plain is not config
    assert "small" not in every_name(plain) and plain.models[0].name == "large-precise"
    assert plain.default_facts() == config.default_facts()


# ── the default ───────────────────────────────────────────────────────────────


def test_chosen_default_goes_first_and_takes_the_defaults_place_in_every_line(lists):  # noqa: F811
    before = get_app_config()
    assert before.models[0].name == "large" and before.get_model_config("large-precise").fallbacks[0] == "large"

    hold(default="small", by="pat")
    config = get_app_config()

    assert names(config) == ["small", "large", "large-precise"]
    assert config.default_row() == "small"
    facts = config.default_facts()
    assert (facts.name, facts.source, facts.by, facts.at) == ("small", "administrator", "pat", AT)
    assert config.get_model_config("large-precise").fallbacks[0] == "small"
    assert config.get_model_config("large").fallbacks[0] == "small"
    # The list's own order is kept beside it.
    assert [info.name for info in config.row_infos()] == ROWS


def test_lists_default_outranks_a_kept_one_and_yields_to_an_administrator(lists):  # noqa: F811
    with_policy(lists, requested_default="large-precise")
    hold(default="small", kept=True)
    assert (get_app_config().default_row(), get_app_config().default_facts().source) == ("large-precise", "lists")
    hold(default="small")
    assert (get_app_config().default_row(), get_app_config().default_facts().source) == ("small", "administrator")


def test_kept_default_holds_while_the_lists_name_none(lists):  # noqa: F811
    hold(default="large-precise", kept=True)
    config = get_app_config()
    assert config.models[0].name == "large-precise"
    assert (config.default_facts().source, config.default_facts().by) == ("upgrade", "admin")


def test_a_chosen_default_switched_off_or_left_out_gives_way_and_comes_back(lists):  # noqa: F811
    hold(default="small", off=["small"])
    assert get_app_config().default_facts().name == "large" and get_app_config().default_facts().source == "first"
    hold(default="small")
    assert get_app_config().default_row() == "small"
    # The lists leave the row out (``leave_out``): the choice stays stored, and holds again when it is back.
    document = yaml.safe_load(CONFIG)
    document["models"] = [row for row in document["models"] if row["name"] != "small"]
    lists.path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    reset_app_config()
    assert get_app_config().default_row() == "large"
    lists.path.write_text(CONFIG, encoding="utf-8")
    reset_app_config()
    assert get_app_config().default_row() == "small"


def test_no_row_switched_on_leaves_no_default_and_no_line(lists):  # noqa: F811
    lists.hold(key("one", 1, "gpt-4.1", first=True))
    hold(off=ROWS, default="small")
    config = get_app_config()
    assert config.models == [] and config.rows() == []
    assert config.default_row() is None and config.default_facts() is None
    assert [info.name for info in config.row_infos()] == ROWS


def test_title_generation_survives_an_empty_list(lists):  # noqa: F811
    import asyncio

    from langchain_core.messages import AIMessage, HumanMessage

    from deerflow.agents.middlewares.title_middleware import TitleMiddleware
    from deerflow.config.title_config import TitleConfig

    hold(off=ROWS)
    config = get_app_config()
    state = {"messages": [HumanMessage(content="Plan the quarterly budget review"), AIMessage(content="Here is a plan.")]}
    # With no title model, and with one that is switched off: the person's own words.
    for named in (None, "large"):
        middleware = TitleMiddleware(app_config=config, title_config=TitleConfig(enabled=True, model_name=named), extensions=[])
        result = asyncio.run(middleware._agenerate_title_result(state))
        assert "quarterly budget" in result["title"].lower()


def test_a_failed_merge_still_leaves_switched_off_rows_out_and_puts_the_default_first(lists, monkeypatch, caplog):  # noqa: F811
    def broken(*args):
        raise RuntimeError("merge failed")

    lists.hold(key("one", 1, "gpt-4.1", first=True))
    hold(off=["large"], default="small")
    monkeypatch.setattr(company_keys, "_merge", broken)
    with caplog.at_level("ERROR", logger="deerflow.config.company_keys"):
        config = get_app_config()
    assert "could not be added" in caplog.text
    assert names(config) == ["small", "large-precise"]
    assert "large" not in every_name(config) and all("large" not in model.fallbacks for model in config.models)
    # Nothing held from the keys store: the lists' own entries alone.
    assert all(model.model_extra.get("api_key") != "one-stand-in" for model in config.models)
    assert config.default_facts().source == "administrator"
    assert [(info.name, info.off is not None) for info in config.row_infos()] == [("large", True), ("large-precise", False), ("small", False)]

    # As a merge that worked: a field replaced on the loaded configuration is laid over again.
    from deerflow.config.app_config import peek_loaded_app_config
    from deerflow.config.company_keys import apply_company_keys

    loaded = peek_loaded_app_config()
    assert apply_company_keys(loaded) is config
    monkeypatch.setattr(loaded, "models", [model for model in loaded.models if model.name != "small"])
    again = apply_company_keys(loaded)
    assert names(again) == ["large-precise"] and again.default_facts().source == "first"


def test_preview_applies_what_it_is_given_and_leaves_every_cache_alone(lists):  # noqa: F811
    from deerflow.config.key_states import NO_STATES
    from deerflow.config.model_choices import Choices, RowSwitch

    current = get_app_config()
    cached = current._company_base._company_merged
    candidate = company_keys.preview(current, company_keys.held(), NO_STATES, Choices({"large": RowSwitch("large", True, "a", "admin", AT)}, None, 1))
    assert names(candidate) == ["large-precise", "small"]
    assert current._company_base._company_merged is cached
    assert get_app_config() is current


# ── the default is always offered ─────────────────────────────────────────────


def _assert_default_offered(config) -> None:
    offered = names(config)
    if offered:
        assert config.default_row() == offered[0] == config.models[0].name
    else:
        assert config.default_row() is None and config.models == []


def test_default_after_choosing_then_switching_off(lists):  # noqa: F811
    for step in ({"default": "small"}, {"default": "small", "off": ["small"]}, {"default": "small", "off": ["small", "large"]}):
        hold(**step)
        _assert_default_offered(get_app_config())


def test_default_after_its_only_key_goes(lists):  # noqa: F811
    lists.hold(key("one", 1, "gpt-4.1-nano"))
    hold(default="openai:gpt-4.1-nano")
    assert get_app_config().default_row() == "openai:gpt-4.1-nano"
    # Its key gone, the row it alone brought is gone too.
    lists.hold()
    _assert_default_offered(get_app_config())
    assert get_app_config().default_row() == "large"


def test_default_after_its_model_is_unticked(lists):  # noqa: F811
    lists.hold(key("one", 1, "gpt-4.1", "gpt-4.1-nano"))
    hold(default="openai:gpt-4.1-nano")
    lists.hold(key("one", 1, "gpt-4.1"))
    _assert_default_offered(get_app_config())


def test_default_after_a_restart_whose_lists_leave_it_out(lists):  # noqa: F811
    hold(default="small", kept=True)
    document = yaml.safe_load(CONFIG)
    document["models"] = [row for row in document["models"] if row["name"] != "small"]
    lists.path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    reset_app_config()
    _assert_default_offered(get_app_config())


def test_default_stays_offered_over_a_seeded_random_sequence(lists):  # noqa: F811
    chance = random.Random(171)
    models = ["gpt-4.1", "gpt-4.1-mini", "gpt-4.1-nano"]
    rows = [*ROWS, "openai:gpt-4.1-nano"]
    for _ in range(60):
        move = chance.choice(("keys", "switches", "default"))
        if move == "keys":
            lists.hold(*(key(f"k{n}", n, *chance.sample(models, chance.randint(0, 3)), first=chance.random() < 0.5) for n in range(1, chance.randint(1, 3))))
        else:
            hold(off=chance.sample(rows, chance.randint(0, len(rows))), default=chance.choice([None, *rows]), kept=chance.random() < 0.3)
        _assert_default_offered(get_app_config())


def test_voice_notes_take_no_key_from_a_model_switched_off(lists):  # noqa: F811
    from app.telegram_bots import voice
    from app.telegram_bots.config import TelegramBotsConfig

    openai = TelegramBotsConfig(voice={"provider": "openai"})
    hold(off=("large", "large-precise"))
    assert isinstance(voice.resolve_transcriber(openai), voice.OpenAITranscriber)
    hold(off=ROWS)
    assert voice.resolve_transcriber(openai) is None


def test_the_features_route_says_no_voice_when_every_model_with_a_key_is_off(lists, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    from app.telegram_bots import router
    from app.telegram_bots.config import TelegramBotsConfig

    monkeypatch.setattr(router, "section_present", lambda config: True)
    monkeypatch.setattr(router, "load_config", lambda config: TelegramBotsConfig(enabled=True, public_base_url="https://example.test", voice={"provider": "openai"}))
    app = SimpleNamespace(state=SimpleNamespace(telegram_bots=SimpleNamespace(reason=lambda: None)))
    hold(off=("large",))
    assert router.telegram_feature(app, get_app_config()).voice == "available"
    hold(off=ROWS)
    assert router.telegram_feature(app, get_app_config()).voice == "unavailable"


def test_the_embedded_client_follows_the_lists_without_a_database(lists, monkeypatch):  # noqa: F811
    """``DeerFlowClient`` sees ``NO_CHOICES`` and never opens a database: all listed rows, the lists' default first."""
    import sqlalchemy

    from deerflow.client import DeerFlowClient
    from deerflow.config import model_choices

    def no_database(*args, **kwargs):
        raise AssertionError("the embedded client opened a database")

    monkeypatch.setattr(sqlalchemy, "create_engine", no_database)
    monkeypatch.setattr("sqlalchemy.ext.asyncio.create_async_engine", no_database)
    with_policy(lists, requested_default="large-precise")
    client = DeerFlowClient(config_path=str(lists.path))
    assert model_choices.held_choices() is model_choices.NO_CHOICES
    config = client._app_config
    assert [info.name for info in config.row_infos()] == ROWS and all(info.off is None for info in config.row_infos())
    assert names(config) == ["large-precise", "large", "small"]
    assert (config.default_row(), config.default_facts().source) == ("large-precise", "lists")
