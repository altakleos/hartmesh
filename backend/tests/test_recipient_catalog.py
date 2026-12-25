"""Loading of ``models/companies/``: valid files, mistakes and what each costs, the pack report."""

from __future__ import annotations

import pytest
from support.recipient_pack import company, provider, put

from deerflow.config.model_provider_catalog import load_providers
from deerflow.config.recipient_catalog import Facts, Note, Places

NOTE = {"en": "Only for tests, it says", "zh": "据其说明，仅用于测试"}
FACTS = {
    "based_in": "HM",
    "owner_in": "BV",
    "handles_in": {"places": ["AQ", "150"], "mostly": True, "note": NOTE},
    "trains": "may",
    "trains_note": NOTE,
}
READ = Facts("HM", "BV", Places(("AQ", "150"), True, Note(**NOTE)), "may", Note(**NOTE))
WHOLE = {
    "model_providers": ["relay"],
    "makers": ["mint"],
    "runs": ["relay:lab/large", "direct:small"],
    "web_search": ["built-in"],
    "facts": FACTS,
    "through": {"direct": {"trains": "no", "handles_in": None}},
    "read": "2026-12-01",
    "sources": ["https://fallowmere.test/privacy"],
}


@pytest.fixture
def root(tmp_path):
    provider(tmp_path, "relay", "small", passes_on=True)
    provider(tmp_path, "direct", "small")
    put(tmp_path, "makers/mint.json", {"format": 1, "id": "mint", "name": "Mint", "models": ["direct:small"]})
    return tmp_path


def test_every_field_is_read(root):
    company(root, "fallowmere", **WHOLE)
    catalog = load_providers(root)
    assert catalog.problems == [] and catalog.notes == []
    found = catalog.recipients["fallowmere"]
    assert (found.name, found.model_providers, found.makers, found.web_search) == ("Fallowmere", ("relay",), ("mint",), ("built-in",))
    assert found.runs == ("relay:lab/large", "direct:small")
    assert (found.facts, found.read, found.sources) == (READ, "2026-12-01", ("https://fallowmere.test/privacy",))


def test_deviations_swap_entire_facts(root):
    company(root, "fallowmere", **WHOLE)
    found = load_providers(root).recipients["fallowmere"]
    assert found.facts_by("relay") == found.facts_by(None) == READ
    assert found.facts_by("direct") == Facts("HM", "BV", None, "no", None)

    company(root, "fallowmere", facts=FACTS, through={"relay": {"trains": "no", "trains_note": NOTE}, "direct": {"trains": None}})
    found = load_providers(root).recipients["fallowmere"]
    assert (found.facts_by("relay").trains, found.facts_by("relay").trains_note) == ("no", Note(**NOTE))
    assert (found.facts_by("direct").trains, found.facts_by("direct").trains_note) == (None, None)


def test_a_minimal_file(root):
    company(root, "fallowmere")
    catalog = load_providers(root)
    found = catalog.recipients["fallowmere"]
    assert catalog.problems == []
    assert found.facts == Facts() and found.model_providers == found.runs == () and found.read is None


@pytest.mark.parametrize(
    "stem,record,field",
    [
        ("fallowmere", {"format": 2, "id": "fallowmere", "name": "Fallowmere"}, "format"),
        ("fallowmere", {"format": True, "id": "fallowmere", "name": "Fallowmere"}, "format"),
        ("fallowmere", {"id": "fallowmere", "name": "Fallowmere"}, "format"),
        ("fallowmere", {"format": 1, "id": "marker", "name": "Fallowmere"}, "id"),
        ("fallowmere", {"format": 1, "id": 7, "name": "Fallowmere"}, "id"),
        ("fallowmere", {"format": 1, "id": "fallowmere"}, "name"),
        ("fallowmere", {"format": 1, "id": "fallowmere", "name": "marker\nline"}, "name"),
        ("fallowmere", "{marker", ""),
        ("fallowmere", "[]", ""),
    ],
)
def test_an_invalid_mandatory_key_drops_the_recipient(root, stem, record, field):
    put(root, f"companies/{stem}.json", record)
    company(root, "oakrun")
    catalog = load_providers(root)
    assert set(catalog.recipients) == {"oakrun"}
    (line,) = catalog.problems
    assert line.startswith(f"models/companies/{stem}.json: {field}")
    assert "marker" not in line
    # The rest of the pack is as it was.
    assert {"relay", "direct"} <= catalog.providers.keys() and "mint" in catalog.makers


BAD_NOTE = {"en": "marker"}


@pytest.mark.parametrize(
    "change,place",
    [
        ({"model_providers": "marker"}, "model_providers"),
        ({"model_providers": ["relay", "MARKER!"]}, "model_providers"),
        ({"makers": [7]}, "makers"),
        ({"runs": ["marker"]}, "runs"),
        ({"runs": ["relay:"]}, "runs"),
        ({"runs": {"relay": "marker"}}, "runs"),
        ({"web_search": ["mar ker"]}, "web_search"),
        ({"read": "marker"}, "read"),
        ({"read": "2026-02-30"}, "read"),
        ({"read": 20261201}, "read"),
        ({"sources": ["http://marker.test"]}, "sources"),
        ({"sources": "https://marker.test"}, "sources"),
    ],
)
def test_an_invalid_optional_key_is_emptied(root, change, place):
    company(root, "fallowmere", **{**WHOLE, **change})
    catalog = load_providers(root)
    found = catalog.recipients["fallowmere"]
    assert getattr(found, place) in ((), None)
    for field in {"model_providers", "makers", "runs", "web_search", "read", "sources"} - {place}:
        assert getattr(found, field)
    assert found.facts == READ
    (line,) = catalog.problems
    assert line.startswith(f"models/companies/fallowmere.json: {place}: ") and "marker" not in line.lower()


FACT_FAULTS = [
    ("based_in", "marker"),
    ("based_in", "hm"),
    ("based_in", "ZZ"),
    ("based_in", "150"),
    ("based_in", 7),
    ("owner_in", "XX"),
    ("handles_in", "HM"),
    ("handles_in", {}),
    ("handles_in", {"places": []}),
    ("handles_in", {"places": ["HM", "marker"]}),
    ("handles_in", {"places": ["001"]}),
    ("handles_in", {"places": ["HM"], "mostly": "yes"}),
    ("handles_in", {"places": ["HM"], "note": BAD_NOTE}),
    # A note may stand alone; "mostly" says something of places, and an empty list of them nothing.
    ("handles_in", {"mostly": True}),
    ("handles_in", {"mostly": False, "note": NOTE}),
    ("handles_in", {"places": [], "note": NOTE}),
    ("handles_in", {"places": None, "note": NOTE}),
    ("handles_in", {"note": BAD_NOTE}),
    ("handles_in", {"note": None}),
    # A field this release does not know could take something back.
    ("handles_in", {"places": ["HM"], "marker": True}),
    ("trains", "marker"),
    ("trains", False),
    ("trains_note", "marker"),
    ("trains_note", BAD_NOTE),
    ("trains_note", {"en": "x" * 301, "zh": "x"}),
]


@pytest.mark.parametrize("fact,value", FACT_FAULTS)
def test_an_invalid_fact_becomes_a_gap(root, fact, value):
    company(root, "fallowmere", facts={**FACTS, fact: value})
    catalog = load_providers(root)
    found = catalog.recipients["fallowmere"].facts
    for name in FACTS:
        assert getattr(found, name) == (None if name == fact else getattr(READ, name))
    (line,) = catalog.problems
    assert line.startswith(f"models/companies/fallowmere.json: facts.{fact}") and "marker" not in line


@pytest.mark.parametrize("fact,value", FACT_FAULTS)
def test_an_invalid_deviation_does_not_restore_the_general_value(root, fact, value):
    # The general fact does not step in: the file means to say something else there.
    company(root, "fallowmere", facts=FACTS, through={"relay": {fact: value}})
    catalog = load_providers(root)
    found = catalog.recipients["fallowmere"]
    assert getattr(found.facts_by("relay"), fact) is None
    assert found.facts_by("direct") == READ
    (line,) = catalog.problems
    assert line.startswith(f"models/companies/fallowmere.json: through.relay.{fact}") and "marker" not in line


def test_faults_of_facts_and_through_as_a_whole(root):
    company(root, "fallowmere", facts=["marker"], runs=["relay:x"])
    catalog = load_providers(root)
    assert catalog.recipients["fallowmere"].facts == Facts() and catalog.recipients["fallowmere"].runs == ("relay:x",)
    assert len(catalog.problems) == 1

    company(root, "fallowmere", facts=FACTS, through={"relay": "marker", "Mar Ker": {"trains": "no"}})
    catalog = load_providers(root)
    found = catalog.recipients["fallowmere"]
    # Something else holds on that way, and nobody can say what.
    assert found.facts_by("relay") == Facts() and found.facts_by("direct") == READ
    assert len(catalog.problems) == 2 and not any("arker" in line or "Ker" in line for line in catalog.problems)

    company(root, "fallowmere", facts=FACTS, through=[])
    catalog = load_providers(root)
    assert catalog.recipients["fallowmere"].facts_by("relay") == READ and len(catalog.problems) == 1


def test_an_owner_in_the_same_country_is_a_fault_of_the_owner(root):
    company(root, "fallowmere", facts={"based_in": "HM", "owner_in": "HM"})
    catalog = load_providers(root)
    assert catalog.recipients["fallowmere"].facts == Facts(based_in="HM")
    assert "facts.owner_in" in catalog.problems[0]


@pytest.mark.parametrize("general,way", [({"based_in": "HM", "owner_in": "BV"}, {"based_in": "BV"}), ({"based_in": "HM"}, {"owner_in": "HM"})])
def test_an_owner_in_the_same_country_on_one_way_is_said_once(root, general, way):
    company(root, "fallowmere", facts=general, through={"relay": way})
    catalog = load_providers(root)
    found = catalog.recipients["fallowmere"]
    assert found.facts_by("relay") == Facts(based_in=way.get("based_in", "HM"))
    assert found.facts_by("direct") == Facts(**general)
    assert catalog.problems == []


def test_a_note_can_stand_without_places(root):
    company(root, "fallowmere", facts={"handles_in": {"note": NOTE}}, through={"relay": {"handles_in": {"places": ["HM"]}}, "direct": {"handles_in": {"note": NOTE}}})
    catalog = load_providers(root)
    found = catalog.recipients["fallowmere"]
    assert catalog.problems == []
    assert found.facts.handles_in == found.facts_by("direct").handles_in == Places((), note=Note(**NOTE))
    assert not found.facts.handles_in.names_every_country()
    assert found.facts_by("relay").handles_in == Places(("HM",))


def test_null_is_a_deliberate_gap(root):
    company(root, "fallowmere", facts={name: None for name in FACTS})
    catalog = load_providers(root)
    assert catalog.recipients["fallowmere"].facts == Facts() and catalog.problems == []


def test_unknown_fields_are_counted_and_never_quoted(root):
    company(root, "fallowmere", marker=1, facts={"based_in": "HM", "marker": 1, "other_marker": 2})
    catalog = load_providers(root)
    assert catalog.recipients["fallowmere"].facts == Facts(based_in="HM")
    assert len(catalog.problems) == 2 and not any("marker" in line for line in catalog.problems)


def test_a_contested_model_provider_goes_to_nobody(root):
    company(root, "fallowmere", model_providers=["relay", "direct"])
    company(root, "oakrun", model_providers=["relay"], runs=["relay:x"])
    catalog = load_providers(root)
    assert catalog.recipients["fallowmere"].model_providers == ("direct",)
    assert catalog.recipients["oakrun"].model_providers == () and catalog.recipients["oakrun"].runs == ("relay:x",)
    (line,) = catalog.problems
    assert "fallowmere.json" in line and "oakrun.json" in line and "relay" in line


def test_a_contested_maker_goes_to_nobody(root):
    put(root, "makers/oak.json", {"format": 1, "id": "oak", "name": "Oak", "models": ["relay:small"]})
    company(root, "fallowmere", makers=["mint", "oak"])
    company(root, "oakrun", makers=["mint"])
    catalog = load_providers(root)
    assert (catalog.recipients["fallowmere"].makers, catalog.recipients["oakrun"].makers) == (("oak",), ())
    (line,) = catalog.problems
    assert line == "models/companies/fallowmere.json and models/companies/oakrun.json: makers: mint is named by 2 files; it belongs to none of them"


def test_two_files_may_run_the_same_model(root):
    company(root, "fallowmere", runs=["relay:x"])
    company(root, "oakrun", runs=["relay:x"])
    catalog = load_providers(root)
    assert catalog.problems == [] and len(catalog.recipients) == 2


def test_names_the_pack_does_not_have_are_noted(root):
    company(root, "fallowmere", model_providers=["gone"], makers=["nobody"], runs=["absent:x"], through={"missing": {"trains": "no"}})
    catalog = load_providers(root)
    assert catalog.problems == []
    assert [line.split(": ", 2)[1] for line in catalog.notes] == ["model_providers", "makers", "runs", "through"]


def test_the_report_names_each_company_and_a_pack_without_the_folder_has_none(root, tmp_path):
    before = list(load_providers(root).lines())
    company(root, "fallowmere", **WHOLE)
    added = [line for line in load_providers(root).lines() if line not in before]
    assert added == ["Company Fallowmere: 2 models it runs, facts read 2026-12-01"]
    assert load_providers(None).recipients == {}
