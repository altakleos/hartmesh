"""What the server answers about where text goes: to each person, and to an administrator, in both languages."""

from __future__ import annotations

import json
import re
from dataclasses import replace

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from support.page_answers import pages_read
from support.recipient_pack import company, provider, put
from test_ai_models_routes import ROOT, _person, admin, app, gateway, rows  # noqa: F401 - fixtures
from test_company_model_keys import ADD, last
from test_company_model_keys import catalogue as catalogue
from test_company_model_keys import remote as remote
from test_model_list_marks import row
from test_recipients import ELSEWHERE, HERE, Pack, pack  # noqa: F401 - fixture

from app.gateway.where_text_goes import Search, for_a_person, for_an_administrator
from deerflow.config import where_text_goes
from deerflow.config.place_names import language_of, place_in_text, place_name
from deerflow.config.recipient_catalog import _COUNTRIES, _REGIONS

PERSON = "/api/where-text-goes"
PER_MODEL = ROOT + "/where-text-goes"


def person(pack, *searches, language="en", provider=None):  # noqa: F811
    return for_a_person(pack.config(), pack.catalog, searches, language=language, provider=provider)


def administrator(pack, *searches, language="en", provider=None):  # noqa: F811
    return for_an_administrator(pack.config(), pack.catalog, searches, language=language, provider=provider)


def by_name(answer) -> dict:
    return {entry["name"] or entry["kind"]: entry for entry in answer["companies"]}


# ── each person ───────────────────────────────────────────────────────────────


def test_a_person_reads_the_companies_their_facts_and_the_models_each_runs(pack):  # noqa: F811
    answer = person(pack)
    found = by_name(answer)
    refs = {name: entry["ref"] for name, entry in found.items()}
    assert list(found) == ["Rillgate Works", "Fallowmere", "Oakrun", "unknown_onward", "Direct"]
    assert found["Rillgate Works"] == {
        "ref": "1",
        "kind": "company",
        "name": "Rillgate Works",
        "is_your_provider": False,
        "based_in": {"code": "HM", "name": place_name("HM", "en"), "in_text": place_in_text("HM", "en")},
        "owner_in": None,
        "handles_in": {"places": [{"code": "HM", "name": place_name("HM", "en"), "in_text": place_in_text("HM", "en")}], "mostly": False, "note": None, "names_every_country": True},
        "trains": "no",
        "trains_note": None,
        "read": "2026-12-01",
        "gets_text": True,
        "gets_it_first": True,
        "gets_it_from": [],
        "runs": [{"model": "Own", "one_of": 1}],
    }
    # Two companies name it, so it is one of them.
    assert found["Fallowmere"]["runs"] == [{"model": "Passed", "one_of": 1}, {"model": "Several", "one_of": 2}]
    assert found["Oakrun"]["runs"] == [{"model": "Several", "one_of": 2}]
    assert found["Fallowmere"]["gets_it_from"] == found["unknown_onward"]["gets_it_from"] == [refs["Rillgate Works"]]
    assert (found["unknown_onward"]["name"], found["unknown_onward"]["runs"]) == (None, [{"model": "Nobody", "one_of": 1}])
    assert (found["Direct"]["kind"], found["Direct"]["based_in"], found["Direct"]["handles_in"], found["Direct"]["trains"]) == ("provider", None, None, None)
    assert answer["handling"]["state"] == "anywhere"


@pytest.mark.parametrize("language", ["en", "zh"])
def test_a_model_its_provider_runs_is_told_with_an_owner_in_another_country(pack, language):  # noqa: F811
    company(pack.root, "rillgate-works", model_providers=["relay"], runs=["relay:own"], facts={**HERE, "owner_in": "AQ"})
    pack.off = {"passed", "several", "nobody", "alone"}
    for answer in (person(pack, language=language), administrator(pack, language=language)):
        (entry,) = [found for found in answer["companies"] if found["gets_text"]]
        assert (entry["name"], entry["gets_it_from"], entry["runs"]) == ("Rillgate Works", [], [{"model": "Own", "one_of": 1}])
        assert [(entry[fact]["code"], entry[fact]["name"], entry[fact]["in_text"]) for fact in ("based_in", "owner_in")] == [(code, place_name(code, language), place_in_text(code, language)) for code in ("HM", "AQ")]


def test_the_same_company_with_other_facts_stands_once_for_each(pack):  # noqa: F811
    company(pack.root, "fallowmere", runs=["relay:passed", "direct:alone"], facts=ELSEWHERE, through={"relay": {"trains": "no"}})
    entries = [entry for entry in person(pack)["companies"] if entry["name"] == "Fallowmere"]
    assert [(entry["trains"], entry["runs"][0]["model"]) for entry in entries] == [("no", "Passed"), ("may", "Alone")]


def test_a_reader_gets_the_names_and_notes_of_their_language(pack):  # noqa: F811
    note = {"en": "It says so", "zh": "它这么说"}
    company(pack.root, "fallowmere", runs=["relay:passed"], facts={"based_in": "BV", "owner_in": "AQ", "handles_in": {"places": ["150"], "note": note}, "trains": "may", "trains_note": note})
    pack.off = {"own", "several", "nobody", "alone"}
    for language in ("en", "zh"):
        found = by_name(person(pack, language=language))["Fallowmere"]
        assert (found["based_in"]["name"], found["owner_in"]["name"]) == (place_name("BV", language), place_name("AQ", language))
        assert found["handles_in"]["places"][0]["name"] == place_name("150", language)
        assert found["handles_in"]["note"] == found["trains_note"] == note[language]
    assert person(pack)["handling"]["state"] == "partly"


def test_a_note_without_places_is_told_and_the_company_counts_as_anywhere(pack):  # noqa: F811
    note = {"en": "It says it depends", "zh": "它说视情况而定"}
    company(pack.root, "rillgate-works", model_providers=["relay"], runs=["relay:own"], facts={**HERE, "handles_in": {"note": note}})
    pack.off = {"passed", "several", "nobody", "alone"}
    for language in ("en", "zh"):
        for answer in (person(pack, language=language), administrator(pack, language=language)):
            assert by_name(answer)["Rillgate Works"]["handles_in"] == {"places": [], "mostly": False, "note": note[language], "names_every_country": False}
            assert answer["handling"] == {"state": "anywhere", "places": []}


def test_a_model_without_a_name_to_show_is_told_by_its_name_in_the_lists(pack):  # noqa: F811
    # Only a configuration written by hand can leave it out.
    pack.models = []
    pack.extra = {"models": [{"name": "plain", "use": "langchain_openai:ChatOpenAI", "model": "hosted-identifier-7", "api_key": "stand-in"}]}
    for answer in (person(pack), administrator(pack)):
        assert "hosted-identifier-7" not in json.dumps(answer)
        assert [entry["runs"] for entry in answer["companies"]] == [[{"model": "plain", "one_of": 1}]]


def test_every_code_a_pack_can_give_has_a_name_in_both_languages():
    for code in _COUNTRIES | _REGIONS:
        for language in ("en", "zh"):
            assert place_name(code, language) != code
    assert re.search("[\u4e00-\u9fff]", place_name("150", "zh"))
    # English alone puts a word before some, and only inside a sentence.
    assert place_in_text("NL", "en") == "the " + place_name("NL", "en") and place_in_text("NL", "zh") == place_name("NL", "zh")
    assert [language_of(value) for value in ("zh-CN", "zh_Hans", "en-US", None, "", "fr")] == ["zh", "zh", "en", "en", "en", "en"]


@pytest.mark.parametrize("name", ["Rillgate Works", "Direct", " rillgate WORKS "])
def test_a_person_never_reads_the_name_of_the_products_provider(pack, name):  # noqa: F811
    wanted = " ".join(name.split()).title()
    note = {"en": f"Only for safety, {wanted.upper()} says", "zh": f"{wanted} 这么说"}
    company(pack.root, "fallowmere", runs=["relay:passed"], facts={"trains": "may", "trains_note": note})
    company(pack.root, "oakrun", web_search=["built-in"], facts={"handles_in": {"places": ["HM"], "note": note}})
    seen = Search("seek", wanted, True)
    for language in ("en", "zh"):
        told = json.dumps(person(pack, seen, Search(), language=language, provider=name), ensure_ascii=False)
        assert wanted.casefold() not in told.casefold()
    answer = person(pack, seen, Search(), provider=name)
    hidden = [entry for entry in answer["companies"] if entry["is_your_provider"]]
    assert [entry["name"] for entry in hidden] == [None] and hidden[0]["runs"]
    assert (answer["web_search"][0]["name"], answer["web_search"][0]["is_your_provider"]) == (None, True)
    assert by_name(answer)["Fallowmere"]["trains_note"] == "Only for safety, the IT company that runs your company's server says"
    # An administrator reads all of it.
    answer = administrator(pack, seen, provider=name)
    assert [entry["name"] for entry in answer["companies"] if entry["is_your_provider"]] == [wanted]
    assert by_name(answer)["Fallowmere"]["trains_note"] == note["en"]


@pytest.mark.parametrize("called", ["Orchard", "Orchard Works", "Orchard Labs"])
def test_every_name_of_the_products_provider_is_kept_from_a_person(tmp_path, called):
    """The company's file, its model provider and its maker each have a name; the file says they are one."""
    provider(tmp_path, "direct", "own", name="Orchard")
    provider(tmp_path, "relay", "passed", passes_on=True)
    put(tmp_path, "makers/orchard-labs.json", {"format": 1, "id": "orchard-labs", "name": "Orchard Labs", "models": ["direct:own"]})
    company(tmp_path, "orchard-works", model_providers=["direct"], makers=["orchard-labs"], runs=["direct:own"])
    # Whoever is another company keeps its name, though one is part of the other.
    company(tmp_path, "orchard-street", model_providers=["relay"], runs=["relay:passed"], facts={"trains": "may", "trains_note": {"en": "Orchard Works asks it to", "zh": "据其说明"}})
    pack = Pack(tmp_path)  # noqa: F811
    pack.models = [row("own", model_provider="direct", api_key="$DIRECT_KEY"), row("passed")]
    found = person(pack, provider=called)["companies"]
    assert [(entry["name"], entry["is_your_provider"]) for entry in found] == [(None, True), ("Orchard Street", False)]
    assert found[1]["trains_note"] == "the IT company that runs your company's server asks it to"
    found = administrator(pack, provider=called)["companies"]
    assert [(entry["name"], entry["is_your_provider"]) for entry in found] == [("Orchard Works", True), ("Orchard Street", False)]


HIDDEN = {"en": "the IT company that runs your company's server", "zh": "运行你公司服务器的 IT 公司"}


@pytest.mark.parametrize(
    "called,note,told",
    [
        # Inside a word it is no name.
        ("Ace", "The place is ACE, and Ace's peace", "The place is {en}, and {en}'s peace"),
        ("Ace", "Ace2, Ace_x and Ace-owned", "Ace2, Ace_x and {en}-owned"),
        # Another company, model provider or maker of the pack keeps its longer name.
        ("Orchard", "Orchard Street asks Orchard, not ORCHARD HILL or Orchard Mint", "Orchard Street asks {en}, not ORCHARD HILL or Orchard Mint"),
        # Of two names of the provider the longer one is meant.
        ("Orchard", "Orchard Works says so", "{en} says so"),
        # Where another's name only overlaps it, the provider's is hidden still.
        ("Street Systems", "Orchard Street Systems asks Orchard Street", "Orchard {en} asks Orchard Street"),
        ("Mint Street", "Mint Street Systems, Orchard Mint Street", "{en} Systems, Orchard {en}"),
        ("Orchard", "Orchard Works Orchard", "{en} {en}"),
        # Chinese has no spaces between words, also around a name in Latin letters.
        ("Ace", "据Ace说明，Ace公司在place处理", "据{zh}说明，{zh}公司在place处理"),
        ("果园", "据果园说明，果园街不同", "据{zh}说明，果园街不同"),
        ("A+B (C)", "a+b (c) says", "{en} says"),
    ],
)
def test_only_the_whole_name_of_the_provider_is_replaced_in_a_note(tmp_path, called, note, told):
    chinese = bool(re.search("[\u4e00-\u9fff]", note))
    provider(tmp_path, "relay", "own")
    provider(tmp_path, "direct", name="Orchard Hill")
    provider(tmp_path, "lane", name="果园街")
    put(tmp_path, "makers/orchard-mint.json", {"format": 1, "id": "orchard-mint", "name": "Orchard Mint", "models": ["relay:own"]})
    company(tmp_path, "orchard-street")
    put(tmp_path, "makers/orchard.json", {"format": 1, "id": "orchard", "name": "Orchard", "models": ["relay:own-too"]})
    company(tmp_path, "orchard-works", makers=["orchard"])
    company(tmp_path, "fallowmere", model_providers=["relay"], facts={"trains": "may", "trains_note": {"en": note, "zh": note}})
    pack = Pack(tmp_path)  # noqa: F811
    pack.models = [row("own")]
    (entry,) = person(pack, language="zh" if chinese else "en", provider=called)["companies"]
    assert entry["trains_note"] == told.format(**HIDDEN)


def test_a_person_reads_no_key_address_or_identifier(tmp_path):
    provider(tmp_path, "secretive-id", "own", name="Harbour", passes_on=True, key={"settings": ["RELAY_KEY"], "starts_with": []})
    pack = Pack(tmp_path)  # noqa: F811
    pack.models = [row("own", model_provider="secretive-id", api_key="$RELAY_KEY")]
    pack.key("own", provider="secretive-id", address="https://box.test/v1")
    pack.key("own", provider="secretive-id")
    pack.key("fresh", provider="secretive-id")
    pack.key("typed", provider=None, address="https://other.test/v1")
    text = json.dumps(person(pack, Search("seek", "Seek")))
    for hidden in ("secretive-id", "key-", "box.test", "other.test", "https:", "stand-in", "RELAY_KEY", '"id"'):
        assert hidden not in text, hidden
    addresses = [entry for entry in json.loads(text)["companies"] if entry["kind"] == "address"]
    assert [(entry["name"], entry["runs"]) for entry in addresses] == [(None, [{"model": "Own", "one_of": 1}]), (None, [{"model": "typed", "one_of": 1}])]


def test_search_recipients(pack):  # noqa: F811
    company(pack.root, "oakrun", web_search=["seek"], facts=HERE)
    chosen, built_in, configured = person(pack, Search("seek", "Seek", True), Search(), Search(described=False))["web_search"]
    assert (chosen["built_in"], chosen["name"], chosen["opens_pages"], chosen["companies"][0]["name"], chosen["companies"][0]["trains"]) == (False, "Seek", True, "Oakrun", "no")
    # Nobody says who gets the built-in one's words, nor those of a tool of the configuration.
    assert (built_in["built_in"], built_in["companies"], configured["built_in"], configured["companies"]) == (True, [], False, [])
    assert person(pack)["web_search"] == []


def test_external_memory_is_listed(pack):  # noqa: F811
    pack.extra = {"memory": {"manager_class": "mem0"}}
    entry = person(pack)["companies"][-1]
    assert (entry["kind"], entry["gets_text"], entry["runs"], entry["based_in"]) == ("memory", True, [], None)


# ── an administrator ──────────────────────────────────────────────────────────


def test_an_administrator_reads_each_model_and_what_a_switch_changes(pack, monkeypatch):  # noqa: F811
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)
    pack.off = {"several", "nobody", "alone"}
    pack.key("passed", address="https://box.test:8443/v1")
    pack.models[0]["starts_off"] = True
    pack.models[1]["good_for"] = "most_work"
    answer = administrator(pack)
    names = {entry["ref"]: entry["name"] or entry["kind"] for entry in answer["companies"]}
    models = {model["name"]: model for model in answer["models"]}

    def told(name, what):
        return [names[ref] for ref in models[name][what]]

    assert {name: (told(name, "adds"), told(name, "drops")) for name in models} == {
        "own": ([], []),
        "passed": ([], ["Rillgate Works", "Fallowmere", "box.test:8443"]),
        "several": (["Oakrun"], []),
        "nobody": (["unknown_onward"], []),
        "alone": (["Direct"], []),
    }
    assert (models["own"]["on"], models["own"]["starts_off"]) == (False, True)
    first, second = models["passed"]["ways"]
    assert (first["key"], names[first["first"]], [names[ref] for ref in first["runs"]]) == (None, "Rillgate Works", ["Fallowmere"])
    assert (second["key"], names[second["first"]], [names[ref] for ref in second["runs"]]) == ("key-0", "box.test:8443", ["box.test:8443"])
    # The companies of models that are off are described, and said to get nothing.
    gets = {names[entry["ref"]]: entry["gets_text"] for entry in answer["companies"]}
    assert gets == {"Rillgate Works": True, "Fallowmere": True, "box.test:8443": True, "Oakrun": False, "unknown_onward": False, "Direct": False}
    assert not any(entry["runs"] for entry in answer["companies"] if not entry["gets_text"])
    # Whoever gets text is the same, in the same order, as every person reads.
    assert [entry["name"] for entry in person(pack)["companies"] if entry["kind"] != "address"] == ["Rillgate Works", "Fallowmere"]


def test_colleagues_do_not_get_the_included_line(pack):  # noqa: F811
    assert administrator(pack)["included"] is None
    pack.shared = {"included": {"en": "Enough for all", "zh": "够用"}}
    for language, line in (("en", "Enough for all"), ("zh", "够用")):
        assert administrator(pack, language=language)["included"] == line
    assert "included" not in person(pack)


def cost(once: float, **more) -> dict:
    """Pricing with the given totals for the sample request."""
    return {"pricing": {"currency": "AAA", "input_per_million": once * 25, "output_per_million": once * 500, "listed": "2026-12-01", **more}}


def costs(pack) -> dict:  # noqa: F811
    return {model["name"]: model["cost"] for model in administrator(pack)["models"]}


def test_an_administrator_reads_what_each_model_costs_beside_the_default(pack):  # noqa: F811
    for model, more in zip(pack.models, (cost(1), cost(2.5), cost(0.1, listed="2026-01-02"), cost(1, currency="BBB"), {}), strict=True):
        model.update(more)
    told = {"step": "times", "times": "2.5", "costly": True, "prices_of": "2026-12-01"}
    assert costs(pack) == {
        # The unit of the comparison.
        "own": {"step": "same", "times": "1", "costly": False, "prices_of": "2026-12-01"},
        "passed": told,
        "several": {"step": "much_less", "times": "0.1", "costly": False, "prices_of": "2026-01-02"},
        "nobody": None,
        "alone": None,
    }
    # Beside another default all of it is another.
    pack.shared["default"] = "passed"
    assert (costs(pack)["own"]["times"], costs(pack)["passed"]["times"]) == ("0.4", "1")
    # Also of a model that is off.
    pack.off = {"own"}
    assert costs(pack)["own"]["step"] == "half"
    text = json.dumps(person(pack))
    assert not any(word in text for word in ("cost", "times", "0.4", "much_less", "billed", "prices", "budget"))
    # With nothing to compare it with, the default has no number either.
    for model in pack.models[1:]:
        model.pop("pricing", None)
    pack.shared["default"] = "own"
    assert set(costs(pack).values()) == {None}


def test_billed_by_replaces_the_comparison_for_a_company_key(pack):  # noqa: F811
    for model in pack.models:
        model.update(cost(2))
    pack.models[0].update(cost(1))
    pack.key("passed")
    pack.keys[0] = replace(pack.keys[0], first=True)
    pack.key("fresh", provider="direct")
    pack.key("typed", provider=None, address="https://other.test/v1")
    found = costs(pack)
    assert (found["passed"], found["direct:fresh"]) == ({"billed_by": "Relay"}, {"billed_by": "Direct"})
    assert next(value for name, value in found.items() if name.startswith("typed@")) == {"billed_by": "other.test"}
    assert found["several"]["times"] == "2"
    # The default asked by a key of their own first: there is nothing to compare with.
    pack.key("own")
    pack.keys[-1] = replace(pack.keys[-1], first=True)
    found = costs(pack)
    assert (found["own"], found["several"]) == ({"billed_by": "Relay"}, None)


def test_the_pages_read_these_very_answers(pack):  # noqa: F811
    """With each kind of company, a place that is known and one that isn't, and each kind of cost."""
    for model, more in zip(pack.models, (cost(1), cost(2.5), cost(0.1, listed="2026-01-02"), cost(4), cost(1.5)), strict=True):
        model.update(more)
    pack.off = {"several"}
    pack.models[1]["good_for"] = "most_work"
    pack.key("alone", provider="direct")
    pack.keys[-1] = replace(pack.keys[-1], first=True)
    pack.key("passed", address="https://box.test:8443/v1")
    company(pack.root, "fallowmere", runs=["relay:passed", "relay:several"], facts={**ELSEWHERE, "owner_in": "HM", "trains": "may", "trains_note": {"en": "Unless one asks", "zh": "除非提出要求"}})
    pack.shared = {"included": {"en": "Enough for all", "zh": "够用"}}
    pack.shared["default"] = "own"
    answer = administrator(pack)
    assert {model["name"]: (model["cost"] or {}).get("times") for model in answer["models"]}["passed"] == "2.5"
    pages_read("each_model", answer)
    pages_read("each_person", person(pack))


def test_a_budget_is_spoken_of_only_with_the_providers_line_and_its_key_first(pack):  # noqa: F811
    assert administrator(pack)["budget"] is False
    pack.shared = {"included": {"en": "Enough for all", "zh": "够用"}}
    assert administrator(pack)["budget"] is True
    pack.customer = {"format": 2, "company_keys": {"first": True}}
    assert administrator(pack)["budget"] is False


def test_the_maker_is_told_where_it_is_one_of_those_that_get_the_text(tmp_path):
    put(tmp_path, "makers/orchard.json", {"format": 1, "id": "orchard", "name": "Orchard", "models": ["relay:own", "relay:passed"]})
    provider(tmp_path, "relay", "own", "passed", "else", passes_on=True)
    company(tmp_path, "fallowmere", runs=["relay:own", "relay:passed", "relay:else"])
    company(tmp_path, "orchard-works", makers=["orchard"], runs=["relay:own"])
    pack = Pack(tmp_path)  # noqa: F811
    pack.models = [row(name) for name in ("own", "passed", "else")]
    answer = administrator(pack)
    ids = {entry["ref"]: entry["name"] for entry in answer["companies"]}
    assert {model["name"]: ids.get(model["maker"]) for model in answer["models"]} == {"own": "Orchard Works", "passed": None, "else": None}


def test_the_maker_is_told_to_get_nothing_only_where_that_is_known(tmp_path):
    put(tmp_path, "makers/orchard.json", {"format": 1, "id": "orchard", "name": "Orchard", "models": ["relay:own", "relay:passed", "relay:nobody", "direct:alone"]})
    provider(tmp_path, "relay", "own", "passed", "nobody", "else", passes_on=True)
    provider(tmp_path, "direct", "alone")
    company(tmp_path, "rillgate-works", model_providers=["relay"])
    company(tmp_path, "fallowmere", runs=["relay:passed", "relay:else"])
    company(tmp_path, "orchard-works", makers=["orchard"], runs=["relay:own"])
    pack = Pack(tmp_path)  # noqa: F811
    pack.models = [row(name) for name in ("own", "passed", "nobody", "else")]
    pack.models.append(row("alone", model_provider="direct", api_key="$DIRECT_KEY"))

    def left_out() -> list[str]:
        return [model["name"] for model in administrator(pack)["models"] if model["maker_left_out"]]

    # Runs it itself; another does; nobody known; nobody known made it; the model provider has no file.
    assert left_out() == ["passed"]
    # One more way that leads to somebody unknown.
    pack.key("passed", address="https://box.test/v1")
    assert left_out() == []


def test_an_administrator_reads_of_a_model_provider_before_there_is_a_key(pack):  # noqa: F811
    provider(pack.root, "open", passes_on=True)
    provider(pack.root, "untested", verified=None)
    found = administrator(pack)["model_providers"]
    assert set(found) == {"relay", "direct", "open"}
    assert (found["relay"]["id"], found["relay"]["name"], found["relay"]["based_in"]["code"], found["relay"]["read"]) == ("company:rillgate-works", "Rillgate Works", "HM", "2026-12-01")
    assert (found["direct"]["kind"], found["direct"]["name"], found["direct"]["based_in"]) == ("provider", "Direct", None)
    # Said only where no company is known to run any of its models.
    assert {name: entry["passes_on"] for name, entry in found.items()} == {"relay": False, "direct": False, "open": True}
    assert "model_providers" not in person(pack)


# ── the routes ────────────────────────────────────────────────────────────────


def test_while_closed_neither_path_is_there(admin, monkeypatch):  # noqa: F811
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", False)
    absent = admin.get("/api/there-is-no-such-path")
    for path in (PERSON, PER_MODEL):
        found = admin.get(path)
        assert (found.status_code, found.json()) == (404, absent.json())


def test_the_pages_are_open_and_the_api_description_shows_them():
    from app.gateway.app import create_app

    assert where_text_goes.WHERE_TEXT_GOES_READY is True
    description = create_app().openapi()
    paths = {PERSON, PER_MODEL, "/api/who-can-see", "/api/threads/{thread_id}/model-choice", "/api/model-choices/new-chats", "/api/model-choices/from-browser"}
    assert paths <= description["paths"].keys()
    schemas = description["components"]["schemas"]
    assert "good_for" in schemas["ModelResponse"]["properties"]
    assert {"where_text_goes", "chat_model_choice"} <= schemas["FeaturesResponse"]["properties"].keys()


def test_the_routes_answer_whoever_may_ask_and_follow_each_act(admin, app, remote, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient

    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)
    assert TestClient(app).get(PERSON).status_code == TestClient(app).get(PER_MODEL).status_code == 401
    somebody = _person(app)
    assert somebody.get(PER_MODEL).status_code == 403
    answer = somebody.get(PERSON, params={"language": "zh-CN"})
    assert answer.status_code == 200, answer.text
    assert "no-store" in answer.headers["cache-control"]

    def running() -> set[str]:
        return {run["model"] for entry in somebody.get(PERSON).json()["companies"] for run in entry["runs"]}

    def models() -> dict:
        found = admin.get(PER_MODEL)
        assert found.status_code == 200 and "no-store" in found.headers["cache-control"], found.text
        return {model["name"]: model for model in found.json()["models"]}

    names = rows(admin)
    assert set(models()) == set(names) and all(model["on"] for model in models().values())
    before = running()
    assert len(before) == len(names)
    # Switched off, and on again: in the next answer.
    assert admin.put(ROOT + "/switch", json={"name": names[-1], "on": False}).status_code == 200
    assert len(running()) == len(names) - 1 and models()[names[-1]]["on"] is False
    assert admin.put(ROOT + "/switch", json={"name": names[-1], "on": True}).status_code == 200
    assert running() == before
    # Add a key that brings a model, then remove it.
    key = last(admin.post("/api/company-model-keys", json=ADD))["id"]
    assert any(way["key"] == key for model in models().values() for way in model["ways"])
    assert admin.delete(f"/api/company-model-keys/{key}").status_code == 200
    assert running() == before and not any(way["key"] for model in models().values() for way in model["ways"])


def test_a_pack_that_says_nothing_new_is_answered_the_same_with_the_pages_open_and_closed(admin, monkeypatch):  # noqa: F811
    paths = ("/api/models", ROOT, ROOT + "/summary")

    def answers() -> dict:
        found = {path: admin.get(path) for path in paths}
        assert {response.status_code for response in found.values()} == {200}
        return {path: response.json() for path, response in found.items()}

    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", False)
    closed = answers()
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)
    assert answers() == closed and closed["/api/models"]["models"]


@pytest.mark.parametrize("fetches", [False, True])
def test_the_searches_are_the_one_chosen_and_the_built_in_one(fetches):
    from types import SimpleNamespace

    from app.gateway.who_can_see_here import searches_here

    tools = {"web_search", *(["web_fetch"] if fetches else [])}
    entry = SimpleNamespace(id="seek", name="Seek", tools=[SimpleNamespace(name=name) for name in tools])

    def started(**state):
        return SimpleNamespace(state=SimpleNamespace(**state))

    def config(builtin=(), own=()):
        return SimpleNamespace(get_builtin_search_tool=lambda name: name if name in builtin else None, get_tool_config=lambda name: name if name in own else None)

    chosen = SimpleNamespace(selected=SimpleNamespace(entry=entry))
    built_in = Search(opens_pages=fetches)
    assert searches_here(started(search_service=chosen), config(builtin=tools)) == [Search("seek", "Seek", fetches), built_in]
    assert searches_here(started(search_service=SimpleNamespace(selected=SimpleNamespace(entry=None))), config(builtin=tools)) == [built_in]
    # Not started yet, or no service at all: the built-in one answers.
    assert searches_here(started(search_service=SimpleNamespace()), config(builtin=tools)) == searches_here(started(), config(builtin=tools)) == [built_in]
    # The configuration's own tools: nothing is known of them; and no search at all.
    assert searches_here(started(search_in_configuration=True), config(own=tools)) == [Search(described=False, opens_pages=fetches)]
    assert searches_here(started(search_in_configuration=True), config()) == searches_here(started(), config()) == []


def test_without_the_providers_name_nobody_is_answered(admin, monkeypatch):  # noqa: F811
    from app.gateway import where_text_goes as answers

    def unavailable(config):
        raise ValueError("stand-in")

    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)
    monkeypatch.setattr(answers, "identity_for", unavailable)
    assert admin.get(PERSON).status_code == admin.get(PER_MODEL).status_code == 503
