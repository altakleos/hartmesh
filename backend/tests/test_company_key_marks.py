"""``NamedModel`` entries on a held ``CompanyKey``, and how ``get_app_config()`` builds rows from them.

A named entry carries a row name, an optional ``place`` and the fields of the
entry to build; the Gateway holds moved models this way. These tests hold
``CompanyKey``s directly, over the product's own ``get_app_config()``, and send
requests through the ``stand_in`` fixture.
"""

from __future__ import annotations

import yaml
from test_company_keys import ANSWER, CONFIG, PROVIDER_KEY, agent, ask, key, keys_asked, lists, stand_in  # noqa: F401 -- fixtures

from deerflow.config.app_config import get_app_config
from deerflow.config.company_keys import CompanyKey, NamedModel

OWN_ADDRESS = "https://llm.example.test/v1"
# What an earlier release called a saved model with, without its key.
SAVED_ENTRY = {
    "display_name": "Mine",
    "use": "langchain_openai:ChatOpenAI",
    "model": "gpt-4.1",
    "base_url": "https://api.openai.com/v1",
    "temperature": 0.3,
    "max_tokens": 1500,
}


def named(id: str, name: str, *, place: int | None = None, **entry) -> NamedModel:
    return NamedModel(id=id, name=name, entry={"display_name": name.title(), "use": "langchain_openai:ChatOpenAI", "model": id, **entry}, place=place)


def saved_key(id: str, sequence: int, *models: NamedModel, provider: str | None = "openai", address: str = "https://api.openai.com/v1", first: bool = False) -> CompanyKey:
    return CompanyKey(id=id, sequence=sequence, provider=provider, address=address, key=f"{id}-stand-in", named=models, first=first)


def own_keys(config, row: str) -> list[str]:
    """The row's own keys in its line; the other models standing in after them are left out.

    They lead the line: a stand-in mixed in among them fails here.
    """
    line = list(config.get_model_config(row).fallbacks)
    own = [name for name in line if config.row_of(name) == row]
    assert line[: len(own)] == own
    return own


def with_policy(lists, *names: str) -> None:  # noqa: F811 - the imported fixture
    """The lists as a render writes them: ``model_policy.rows`` names every row in order, unavailable ones included."""
    document = yaml.safe_load(CONFIG)
    document["model_policy"] = {"mode": "bundle", "rows": [{"name": name} for name in names]}
    lists.path.write_text(yaml.safe_dump(document), encoding="utf-8")


def test_named_entry_builds_its_own_row_from_its_entry(lists, stand_in):  # noqa: F811
    lists.hold(saved_key("saved", 1, NamedModel(id="gpt-4.1", name="mine", entry=SAVED_ENTRY)))
    config = get_app_config()

    # Its own row under the name it had, after the lists' rows; not a second key of "large".
    assert [model.name for model in config.rows()] == ["large", "large-precise", "small", "mine"]
    assert own_keys(config, "large") == []
    mine = config.get_model_config("mine")
    assert mine.model_dump(exclude_unset=True, exclude={"fallbacks", "aliases", "description"}) == {**SAVED_ENTRY, "name": "mine", "api_key": "saved-stand-in"}

    assert ask(agent("mine")) == ANSWER
    (request,) = stand_in.seen
    assert (request.key, request.body["temperature"], request.body["max_completion_tokens"]) == ("saved-stand-in", 0.3, 1500)


def test_named_entry_missing_from_the_lists_is_inserted_at_its_policy_row(lists):  # noqa: F811
    with_policy(lists, "earlier-first", "large", "earlier-middle", "large-precise", "small")
    lists.hold(saved_key("moved", 1, named("gpt-4.1-nano", "earlier-middle"), named("gpt-4.1-nano", "earlier-first")))
    config = get_app_config()

    assert [model.name for model in config.rows()] == ["earlier-first", "large", "earlier-middle", "large-precise", "small"]
    # So the default, the first row, is the one it was.
    assert config.models[0].name == "earlier-first"


def test_place_orders_named_entries_across_keys(lists):  # noqa: F811
    lists.hold(
        saved_key("one", 1, named("gpt-4.1-nano", "first", place=0), named("gpt-4.1-nano", "third", place=2), provider=None, address=OWN_ADDRESS),
        saved_key("two", 2, named("gpt-4.1-nano", "second", place=1), provider=None, address=OWN_ADDRESS),
    )
    assert [model.name for model in get_app_config().rows()] == ["large", "large-precise", "small", "first", "second", "third"]


def test_named_entry_matching_a_listed_row_becomes_its_first_key(lists, stand_in):  # noqa: F811
    lists.hold(saved_key("moved", 1, named("gpt-4.1", "large"), first=True))
    config = get_app_config()

    assert [model.name for model in config.rows()] == ["large", "large-precise", "small"]
    assert own_keys(config, "large") == ["large~provider"]
    stand_in.refused = {"moved-stand-in"}
    assert ask(agent("large")) == ANSWER
    assert keys_asked(stand_in) == ["moved-stand-in", PROVIDER_KEY]
    # The row's own request both times; only the key differs.
    first, second = stand_in.seen
    assert first.body == second.body


def test_named_entry_with_another_model_id_than_the_listed_row_is_skipped(lists):  # noqa: F811
    # "small" is gpt-4.1-mini in the lists.
    lists.hold(saved_key("moved", 1, named("gpt-4.1", "small")))
    config = get_app_config()

    assert [model.name for model in config.rows()] == ["large", "large-precise", "small"]
    assert own_keys(config, "small") == []
    assert config.get_model_config("small").model_extra["api_key"] == PROVIDER_KEY


def test_plain_key_for_a_named_entrys_model_becomes_its_next_key(lists, stand_in):  # noqa: F811
    kept = named("gpt-4.1-nano", "kept", model_provider="openai", base_url="https://api.openai.com/v1", request_timeout=600.0)
    lists.hold(saved_key("moved", 1, kept), key("later", 2, "gpt-4.1-nano"))
    config = get_app_config()

    # No second row for the model: the later key is the named row's next key.
    assert [model.name for model in config.rows()] == ["large", "large-precise", "small", "kept"]
    assert own_keys(config, "kept") == ["kept~later"]
    later = config.get_model_config("kept~later")
    assert (later.model_extra["api_key"], later.model_extra["request_timeout"]) == ("later-stand-in", 600.0)
    stand_in.refused = {"moved-stand-in"}
    assert ask(agent("kept")) == ANSWER
    assert keys_asked(stand_in) == ["moved-stand-in", "later-stand-in"]


def test_unreadable_key_builds_no_entry(lists):  # noqa: F811
    unreadable = CompanyKey(id="lost", sequence=1, provider="openai", address="https://api.openai.com/v1", key=None, named=(named("gpt-4.1-nano", "kept"),))
    lists.hold(unreadable)
    assert [model.name for model in get_app_config().models] == ["large", "large-precise", "small"]
