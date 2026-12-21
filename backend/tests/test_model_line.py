"""The stand-ins of each model: which entries may answer for it, in what order, and through which key.

Every configuration is the product's own, read by ``get_app_config()`` from a
configuration file, with company keys held as the Gateway holds them. A row's
setting (the environment variable its key is read from) is given the way the
rendered configuration gives it, in ``model_policy.rows``.
"""

from __future__ import annotations

import itertools
import logging
from types import SimpleNamespace

import pytest
import yaml

from deerflow.config import company_keys
from deerflow.config.app_config import get_app_config, reset_app_config
from deerflow.config.company_keys import CompanyKey, KeyRef
from deerflow.config.model_provider_catalog import load_providers

OPENAI = "https://api.openai.com/v1"
PROVIDER_KEY = "provider-key-for-lines"
_AMBIENT = ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_API_BASE", "DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", "DEER_FLOW_PRIVATE_ENDPOINTS")


def row(name: str, setting: str | None = None, *, model: str | None = None, **extra) -> dict:
    entry = {"name": name, "display_name": f"{name} shown", "model_provider": "openai", "use": "langchain_openai:ChatOpenAI", "model": model or f"model-{name}", "api_key": PROVIDER_KEY, "max_retries": 0, **extra}
    return {"entry": entry, "setting": setting}


@pytest.fixture
def lists(tmp_path, monkeypatch):
    from deerflow.config import managed_models
    from deerflow.config.extensions_config import reset_extensions_config

    home = tmp_path / "home"
    home.mkdir()
    path = tmp_path / "config.yaml"
    extensions = tmp_path / "extensions_config.json"
    extensions.write_text('{"mcpServers": {}, "skills": {}}', encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_HOME", str(home))
    monkeypatch.setenv("DEER_FLOW_CONFIG_PATH", str(path))
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(extensions))
    for name in _AMBIENT:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(managed_models, "_cache", None)
    providers = load_providers(None).providers
    versions = itertools.count(1)

    def configure(*rows: dict):
        document = {
            "sandbox": {"use": "test"},
            "models": [item["entry"] for item in rows],
            "model_policy": {"rows": [{"name": item["entry"]["name"], "setting": item["setting"]} for item in rows if item["setting"]]},
        }
        path.write_text(yaml.safe_dump(document), encoding="utf-8")
        reset_app_config()
        reset_extensions_config()
        return get_app_config()

    def hold(*keys: CompanyKey):
        assert company_keys.hold(keys, providers, version=next(versions))
        return get_app_config()

    assert company_keys.hold((), providers, version=next(versions))
    yield SimpleNamespace(configure=configure, hold=hold)
    company_keys.forget()
    reset_app_config()
    reset_extensions_config()


def key(id: str, sequence: int, *models: str, first: bool = False) -> CompanyKey:
    return CompanyKey(id=id, sequence=sequence, provider="openai", address=OPENAI, key=f"{id}-secret", models=models, first=first)


def line(config, name: str) -> list[str]:
    return list(config.get_model_config(name).fallbacks)


def test_without_company_keys_each_row_still_gets_stand_ins(lists):
    config = lists.configure(row("first", "FIRST_KEY"), row("second", "SECOND_KEY"), row("third"))

    assert line(config, "first") == ["second", "third"]
    # The default comes first, then the others in the list's order.
    assert line(config, "third") == ["first", "second"]
    assert line(config, "second") == ["first", "third"]
    # Nothing new is listed: every entry is still a row.
    assert [model.name for model in config.rows()] == ["first", "second", "third"]


def test_a_rows_other_keys_come_before_the_default_and_the_other_rows(lists):
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"), row("beta", "BETA_KEY"), row("gamma", "GAMMA_KEY"))
    config = lists.hold(key("co", 1, "model-alpha"))

    assert line(config, "alpha") == ["alpha~co", "first", "beta", "gamma"]
    # The company key reaches only alpha, whose name goes through the provider's key:
    # a free place at the end is its, through alpha.
    assert line(config, "first") == ["alpha", "beta", "gamma", "alpha~co"]
    assert line(config, "beta") == ["first", "alpha", "gamma", "alpha~co"]
    # A key's own entry stands in for nothing itself.
    assert line(config, "alpha~co") == []


def test_a_model_no_list_entry_offers_stands_in_too(lists):
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"))
    config = lists.hold(key("co", 1, "gpt-4.1-nano"))

    added = [model.name for model in config.rows()][-1]
    assert added not in ("first", "alpha")
    assert line(config, "first") == ["alpha", added]
    assert line(config, added) == ["first", "alpha"]


def test_a_key_marked_first_carries_the_rows_name_in_other_lines(lists):
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"))
    config = lists.hold(key("co", 1, "model-alpha", first=True))

    assert line(config, "alpha") == ["alpha~provider", "first"]
    # The provider's key of alpha has no place through alpha itself in the default's line, so it takes a free one.
    assert line(config, "first") == ["alpha", "alpha~provider"]


def test_eight_places_and_a_key_that_would_have_none_takes_the_last(lists):
    shared = [row(f"r{n}", "SHARED_KEY") for n in range(1, 10)]
    config = lists.configure(*shared, row("other", "OTHER_KEY"))

    # The other key's only row would come ninth: it takes the last place, from a key that has seven more.
    assert line(config, "r1") == ["r2", "r3", "r4", "r5", "r6", "r7", "r8", "other"]
    assert len(line(config, "r5")) == 8 and line(config, "r5")[-1] == "other"
    # The other row's own line is the default and the next seven.
    assert line(config, "other") == ["r1", "r2", "r3", "r4", "r5", "r6", "r7", "r8"]


def test_places_taken_from_the_back_keep_the_lists_order(lists):
    shared = [row(f"r{n}", "SHARED_KEY") for n in range(1, 10)]
    config = lists.configure(*shared, row("ten", "TEN_KEY"), row("eleven", "ELEVEN_KEY"))

    assert line(config, "r1") == ["r2", "r3", "r4", "r5", "r6", "r7", "ten", "eleven"]


def test_rows_sharing_the_chosen_rows_key_yield_their_slots_first(lists):
    own = [row("r1", "OWN_KEY"), row("r2", "OWN_KEY"), row("r3", "OWN_KEY")]
    others = [row(f"o{n}", f"KEY_{n}") for n in range(4, 12)]
    config = lists.configure(*own, *others)

    # r2 and r3 go through r1's own key, which r1 itself already asks; their places go to o10 and o11.
    assert line(config, "r1") == ["o10", "o11", "o4", "o5", "o6", "o7", "o8", "o9"]


def test_a_key_left_without_a_slot_is_logged_once(lists, caplog):
    rows_ = [row(f"r{n}", f"KEY_{n}") for n in range(1, 11)]
    with caplog.at_level(logging.INFO, logger="deerflow.config.company_keys"):
        config = lists.configure(*rows_)

    # No two places share a key: none can be given up.
    assert line(config, "r1") == ["r2", "r3", "r4", "r5", "r6", "r7", "r8", "r9"]
    about_r1 = [record.getMessage() for record in caplog.records if record.getMessage().startswith("r1:")]
    assert len(about_r1) == 1 and "r10" in about_r1[0]


def test_the_fill_takes_the_keys_next_row_the_predicate_admits(lists, monkeypatch):
    shared = [row(f"r{n}", "SHARED_KEY") for n in range(1, 10)]
    lists.configure(*shared, row("hidden", "OTHER_KEY"), row("shown", "OTHER_KEY"))
    offered = company_keys._may_stand_in

    def without_hidden(config, entry):
        return config.row_of(entry) != "hidden" and offered(config, entry)

    monkeypatch.setattr(company_keys, "_may_stand_in", without_hidden)
    config = lists.hold()  # A new snapshot: the merge runs again.

    assert "hidden" not in line(config, "r1")
    assert line(config, "r1")[-1] == "shown"


def test_ten_keys_of_one_model_keep_eight_places(lists, caplog):
    lists.configure(row("large", "LARGE_KEY", model="gpt-4.1"), row("small", "SMALL_KEY"))
    with caplog.at_level(logging.INFO, logger="deerflow.config.company_keys"):
        config = lists.hold(*(key(f"k{n}", n, "gpt-4.1", first=True) for n in range(1, 11)))

    large = config.get_model_config("large")
    assert large.model_extra["api_key"] == "k1-secret"
    assert large.fallbacks == [f"large~k{n}" for n in range(2, 10)]
    # Every key still has an entry; the line holds only eight of them.
    assert config.get_model_config("large~k10") is not None and config.get_model_config("large~provider") is not None
    assert "finds no place" in caplog.text


def test_fallbacks_written_in_the_lists_give_way_to_the_built_line(lists):
    config = lists.configure(row("first", "FIRST_KEY", fallbacks=["third"]), row("second", "SECOND_KEY"), row("third", "THIRD_KEY"))

    assert line(config, "first") == ["second", "third"]
    # The lists' own text is what the skill check reads, untouched.
    assert [model.fallbacks for model in config.listed_models()] == [["third"], [], []]


def test_an_entry_of_another_rows_key_builds_only_for_a_line_that_holds_it(lists):
    from deerflow.models.factory import create_chat_model

    # Ten rows with a key each: the company key of the tenth finds no place in r1's line.
    lists.configure(*(row(f"r{n}", f"KEY_{n}") for n in range(1, 11)))
    config = lists.hold(key("co", 1, "model-r10"))
    assert "r10~co" not in line(config, "r1") and "r10~co" in line(config, "r10")
    for stand_in_for in ("r1", None, "nothing"):
        with pytest.raises(ValueError, match="not found"):
            create_chat_model("r10~co", app_config=config, attach_tracing=False, stand_in_for=stand_in_for)
    assert create_chat_model("r10~co", app_config=config, attach_tracing=False, stand_in_for="r10") is not None

    # When r1 shares its key with eight more rows, the other row's company key takes a place in r1's line, and is built for it.
    lists.configure(*(row(f"r{n}", "SHARED_KEY") for n in range(1, 10)), row("other", "OTHER_KEY"))
    config = lists.hold(key("co", 1, "model-other"))
    assert line(config, "r1")[-2:] == ["other", "other~co"]
    assert create_chat_model("other~co", app_config=config, attach_tracing=False, stand_in_for="r1") is not None


def test_each_entry_knows_its_key_its_address_and_its_model(lists):
    lists.configure(
        row("first", "FIRST_KEY"),
        row("written", None, base_url="https://written.example.test/v1/"),
        {"entry": {"name": "bare", "use": "langchain_openai:ChatOpenAI", "model": "bare-model", "api_key": PROVIDER_KEY}, "setting": None},
    )
    config = lists.hold(key("co", 7, "model-first"))

    assert config.key_ref_of("first") == KeyRef("provider", "FIRST_KEY")
    assert config.key_ref_of("first~co") == KeyRef("company", "co")
    assert config.key_ref_of("written") == KeyRef("provider", "row:written")
    assert config.key_ref_of("nothing-by-that-name") is None
    # The host: the entry's address field first, then its provider's catalogue address, then the entry's name.
    assert config.address_of("written") == "https://written.example.test/v1"
    assert config.address_of("first") == OPENAI
    assert config.address_of("first~co") == OPENAI
    assert config.address_of("bare") == "bare"
    assert config.model_id_of("first~co") == "model-first"
    assert config.model_id_of("bare") == "bare-model"


def test_a_field_replaced_on_the_loaded_configuration_reaches_the_next_merge(lists, monkeypatch):
    from deerflow.config.app_config import peek_loaded_app_config
    from deerflow.config.authorization_config import AuthorizationConfig
    from deerflow.config.company_keys import apply_company_keys

    before = lists.configure(row("first", "FIRST_KEY"), row("second", "SECOND_KEY"))
    loaded = peek_loaded_app_config()
    assert before is not loaded and apply_company_keys(loaded) is before
    revoked = AuthorizationConfig.model_validate({"enabled": True})
    monkeypatch.setattr(loaded, "authorization", revoked)

    after = apply_company_keys(loaded)
    assert after.authorization is revoked
    assert line(after, "first") == ["second"]
    # A run that took the earlier snapshot keeps it.
    assert before.authorization is not revoked
    assert apply_company_keys(loaded) is after

    # Rows replaced on it are merged again too.
    monkeypatch.setattr(loaded, "models", loaded.models[:1])
    assert [model.name for model in apply_company_keys(loaded).rows()] == ["first"]
