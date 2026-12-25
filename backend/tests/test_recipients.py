"""Deriving recipients, by way and for the whole installation."""

from __future__ import annotations

import itertools
from datetime import UTC, datetime

import pytest
import yaml
from support.recipient_pack import company, provider
from test_model_list_marks import row

from deerflow.config import recipients
from deerflow.config.app_config import AppConfig
from deerflow.config.company_keys import CompanyKey, Held, KeyRef, merge
from deerflow.config.key_states import NO_STATES, KeyState, States
from deerflow.config.model_choices import Choices, RowSwitch
from deerflow.config.model_lists import read_lists, resolve_lists
from deerflow.config.model_provider_catalog import load_providers

NOW = datetime(2026, 12, 1, tzinfo=UTC)
HERE = {"based_in": "HM", "handles_in": {"places": ["HM"]}, "trains": "no"}
ELSEWHERE = {"based_in": "BV", "owner_in": "AQ", "handles_in": {"places": ["BV", "150"]}, "trains": "may"}


class Pack:
    """An installation's configuration, built as the render and the merge build it."""

    def __init__(self, root):
        self.root = root
        self.models: list[dict] = []
        self.keys: list[CompanyKey] = []
        self.off: set[str] = set()
        self.extra: dict = {}
        self.shared: dict = {}
        self.customer = None
        self.states = NO_STATES

    def key(self, *models, provider="relay", address=None):
        address = address or f"https://{provider}.test/v1"
        self.keys.append(CompanyKey(f"key-{len(self.keys)}", len(self.keys), provider, address, "stand-in", tuple(models), own_address=provider is not None and address == f"https://{provider}.test/v1"))

    def config(self) -> AppConfig:
        if self.models:
            (self.root / "models/models.yaml").write_text(yaml.safe_dump({"format": 2, "models": self.models, **self.shared}), encoding="utf-8")
        environ = {"RELAY_KEY": "stand-in", "DIRECT_KEY": "stand-in"}
        active, policy = resolve_lists(read_lists(self.root, self.customer), (), environ, lambda entry: None)
        config = AppConfig.model_validate({"sandbox": {"use": "test"}, "models": active, "model_policy": policy, **self.extra})
        switches = {name: RowSwitch(name, True, "ann", "Ann", NOW) for name in self.off}
        return merge(config, Held(tuple(self.keys), self.catalog.providers), self.states, Choices(switches))

    @property
    def catalog(self):
        return load_providers(self.root)

    def ways(self, name):
        return self.everybody().ways[name]

    def everybody(self):
        return recipients.everybody(self.config(), self.catalog)


@pytest.fixture
def pack(tmp_path):
    provider(tmp_path, "relay", "own", "passed", "several", "nobody", passes_on=True)
    provider(tmp_path, "direct", "alone")
    company(tmp_path, "rillgate-works", model_providers=["relay"], runs=["relay:own"], facts=HERE, read="2026-12-01")
    company(tmp_path, "fallowmere", runs=["relay:passed", "relay:several"], facts=ELSEWHERE)
    company(tmp_path, "oakrun", runs=["relay:several"])
    made = Pack(tmp_path)
    made.models = [row(name) for name in ("own", "passed", "several", "nobody")]
    made.models.append(row("alone", model_provider="direct", api_key="$DIRECT_KEY"))
    return made


def told(way) -> tuple:
    return way.first.name, [party.name for party in way.runs]


def test_who_gets_the_text_of_each_kind_of_model(pack):
    found = {name: ways for name, ways in pack.everybody().ways.items()}
    assert {name: [told(way) for way in ways] for name, ways in found.items()} == {
        "own": [("Rillgate Works", ["Rillgate Works"])],
        "passed": [("Rillgate Works", ["Fallowmere"])],
        "several": [("Rillgate Works", ["Fallowmere", "Oakrun"])],
        "nobody": [("Rillgate Works", [None])],
        # No company names the model provider: it stands under its own name, and nothing more is known.
        "alone": [("Direct", [])],
    }
    assert [party.id for party in found["own"][0].parties()] == ["company:rillgate-works"]
    assert found["nobody"][0].runs == (recipients.ONWARD,)
    alone = found["alone"][0].first
    assert (alone.kind, alone.facts, alone.read) == ("provider", recipients.Facts(), None)
    passed = found["passed"][0].runs[0].facts
    assert (passed.based_in, passed.owner_in, passed.trains) == ("BV", "AQ", "may")
    assert found["own"][0].first.read == "2026-12-01"


def test_facts_of_one_way_do_not_reach_another(pack):
    company(pack.root, "fallowmere", runs=["relay:passed", "direct:alone"], facts=ELSEWHERE, through={"relay": {"trains": "no", "handles_in": None}})
    ways = pack.everybody().ways
    relayed, direct = ways["passed"][0].runs[0], ways["alone"][0].runs[0]
    assert relayed.id == direct.id == "company:fallowmere"
    assert (relayed.facts.trains, relayed.facts.handles_in) == ("no", None)
    assert direct.facts.trains == "may" and direct.facts.handles_in is not None
    # A company that is the model provider has its facts of that way, too.
    company(pack.root, "rillgate-works", model_providers=["relay"], facts=HERE, through={"relay": {"based_in": None}})
    assert pack.ways("own")[0].first.facts.based_in is None


def test_no_fuzzy_match_of_model_strings(pack):
    company(pack.root, "fallowmere", runs=["relay:Passed", "relay:pass", "direct:passed"])
    assert pack.ways("passed")[0].runs == (recipients.ONWARD,)


def test_each_key_is_a_way_of_its_own(pack):
    pack.key("passed")
    pack.key("passed", address="https://box.test/v1")
    pack.key("passed", provider=None, address="https://other.test/v1")
    pack.key("fresh")
    ways = pack.everybody().ways
    own, relayed, moved = ways["passed"]
    assert (own.source.kind, relayed.source.key, moved.source.key) == ("provider", "key-0", "key-1")
    assert told(relayed) == told(own)
    # Sent to an address somebody wrote, whatever model provider it is said to be.
    assert (moved.first.kind, moved.first.name, moved.runs) == ("address", "box.test", ())
    (typed,) = [ways for name, ways in ways.items() if name.startswith("passed@")]
    assert typed[0].first.name == "other.test" and typed[0].first.facts == recipients.Facts()
    assert typed[0].first.id != moved.first.id and "other" not in typed[0].first.id
    assert ways["relay:fresh"][0].runs == (recipients.ONWARD,)


def test_a_company_keys_model_is_told_by_the_identifier_that_is_sent(pack):
    """A name of the model that means another provider's: the key sends its own identifier, and that decides who runs it."""
    provider(pack.root, "relay", "own", "passed", "several", "nobody", passes_on=True, same_as={"lab/alone": "direct:alone"})
    company(pack.root, "fallowmere", runs=["relay:lab/alone"])
    pack.key("lab/alone")
    config = pack.config()
    own, relayed = recipients.everybody(config, pack.catalog).ways["alone"]
    assert (own.first.name, relayed.first.name, relayed.runs[0].name) == ("Direct", "Rillgate Works", "Fallowmere")
    # The same as the entries of the merge say.
    assert [config.model_id_of("alone"), config.model_id_of("alone~key-0")] == ["alone", "lab/alone"]


def test_a_row_lacking_its_provider_is_one_gap(pack):
    """Also where a file of the earlier form names one and sends elsewhere."""
    address = {"use": "langchain_openai:ChatOpenAI", "model": "m", "api_key": "$RELAY_KEY"}
    pack.customer = {
        "models": [
            {"name": "bare", **address, "base_url": "https://somewhere.test/v1"},
            {"name": "pretends", "model_provider": "relay", **address, "base_url": "https://somewhere.test/v1"},
            {"name": "honest", **address, "model": "passed", "base_url": "https://relay.test/v1"},
        ]
    }
    ways = pack.everybody().ways
    assert [ways[name][0].first.id for name in ("bare", "pretends")] == ["unknown:model:bare", "unknown:model:pretends"]
    assert told(ways["honest"][0]) == ("Rillgate Works", ["Fallowmere"])


def test_everybodys_chats_follow_the_switches_and_the_keys(pack):
    everyone = {"company:rillgate-works", "company:fallowmere", "company:oakrun", "provider:direct", recipients.ONWARD.id}

    def ids():
        return {party.id for party, _ in pack.everybody().parties()}

    assert ids() == everyone
    pack.off = {"several", "nobody", "alone"}
    assert ids() == {"company:rillgate-works", "company:fallowmere"}
    found = pack.everybody()
    assert {name: found.adds(name) for name in found.ways} == {"own": [], "passed": [], "several": ["company:oakrun"], "nobody": [recipients.ONWARD.id], "alone": ["provider:direct"]}
    assert {name: found.drops(name) for name in found.ways} == {"own": [], "passed": ["company:fallowmere"], "several": [], "nobody": [], "alone": []}
    # Two models that go on to companies nobody knows bring them once.
    pack.off = {"several", "alone"}
    provider(pack.root, "relay", "own", "passed", "several", "nobody", "second", passes_on=True)
    pack.models.append(row("second"))
    pack.off.add("second")
    assert pack.everybody().adds("second") == []


def test_a_key_adds_replaces_and_removes_its_companies(pack):
    pack.off = {"passed", "several", "nobody", "alone"}
    before = pack.everybody().parties()
    pack.key("passed", provider="relay")
    pack.key("fresh", provider="direct")
    assert "provider:direct" in {party.id for party, _ in pack.everybody().parties()}
    pack.keys.clear()
    assert pack.everybody().parties() == before


def test_an_outage_changes_no_recipients(pack):
    pack.off = {"several", "nobody", "alone"}
    before = pack.everybody().parties()
    subject = KeyRef("provider", "RELAY_KEY")
    pack.states = States({(subject, None): KeyState(subject, None, "refused", "relay", NOW, 60, NOW)})
    config = pack.config()
    assert not any(config.answers(model.name) for model in config.rows())
    assert pack.everybody().parties() == before


@pytest.mark.parametrize(
    "memory,elsewhere",
    [
        ({}, False),
        ({"enabled": False, "backend_config": {"model": {"model": "m"}}}, False),
        ({"backend_config": {"model": {"model": "m", "base_url": "https://memory.test"}}}, True),
        ({"backend_config": {"model": {"model": None}}}, False),
        ({"manager_class": "noop"}, False),
        ({"manager_class": "mem0"}, True),
        ({"prescreen": {"mode": "shadow", "use": "stand_in:Judge"}}, True),
        ({"signal_classification": {"mode": "hints", "use": "stand_in:Judge"}}, True),
    ],
)
def test_external_memory_is_a_gap(pack, memory, elsewhere):
    pack.extra = {"memory": memory}
    pack.off = {"several", "nobody", "alone"}
    found = pack.everybody()
    assert (recipients.MEMORY in [party for party, _ in found.parties()]) is elsewhere
    assert found.handling().state == ("anywhere" if elsewhere else "partly")
    assert all(recipients.MEMORY.id not in found.adds(name) + found.drops(name) for name in found.ways)


def test_references_to_a_disabled_model_add_nothing(pack):
    from deerflow.models.factory import offered_or_default

    pack.off = {"several", "nobody", "alone"}
    pack.extra = {"summarization": {"model_name": "alone"}, "title": {"model_name": "alone"}, "subagents": {"agents": {"general-purpose": {"model": "alone"}}}}
    config = pack.config()
    ids = {party.id for party, _ in recipients.everybody(config, pack.catalog).parties()}
    assert ids == {"company:rillgate-works", "company:fallowmere"}
    # Nor is anything sent there: whoever names it is given one that is on.
    assert offered_or_default(config, "alone") is None and offered_or_default(config, "own") == "own"
    assert config.get_model_config("alone") is None


PLACES = {
    "countries": {"places": ["HM", "BV"]},
    "part": {"places": ["HM", "150"]},
    "mostly": {"places": ["HM"], "mostly": True},
    "note": {"places": ["HM"], "note": {"en": "a caveat", "zh": "说明"}},
    # A note alone names no place: it could be anywhere.
    "note alone": {"note": {"en": "a caveat", "zh": "说明"}},
    "none": None,
}


@pytest.mark.parametrize("kinds", itertools.combinations_with_replacement(PLACES, 2))
def test_the_three_states_of_where_it_is_handled(tmp_path, kinds):
    provider(tmp_path, "relay", "own", "passed", passes_on=True)
    company(tmp_path, "first", model_providers=["relay"], runs=["relay:own"], facts={"handles_in": PLACES[kinds[0]]})
    company(tmp_path, "second", runs=["relay:passed"], facts={"handles_in": PLACES[kinds[1]]})
    pack = Pack(tmp_path)
    pack.models = [row("own"), row("passed")]
    expected = "anywhere" if {"none", "note alone"} & set(kinds) else "countries" if set(kinds) == {"countries"} else "partly"
    assert pack.everybody().handling().state == expected
    if expected == "countries":
        assert pack.everybody().handling().places == ("HM", "BV")


def test_with_no_model_on_nobody_gets_anything(pack):
    pack.models = []
    pack.extra = {"memory": {"manager_class": "mem0"}}
    found = pack.everybody()
    assert found.ways == {} and found.parties() == [] and found.handling() == recipients.Handling(None)


def test_recipients_of_search_queries(pack):
    company(pack.root, "fallowmere", web_search=["built-in"])
    company(pack.root, "oakrun", web_search=["seek", "built-in"])
    catalog = pack.catalog
    assert [party.name for party in recipients.search_companies(catalog, None)] == ["Fallowmere", "Oakrun"]
    assert [party.name for party in recipients.search_companies(catalog, "seek")] == ["Oakrun"]
    assert recipients.search_companies(catalog, "another") == ()
