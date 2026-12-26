"""Which tools of a service are critical, as the provider's pack says it, and the words for the choice.

``actions`` is read as strictly as ``tools``: one fault leaves the service out.
``display.choices`` is read as leniently as the notes: a fault gives general
words. The services and tools here are invented.

``fixtures/service_actions_closed.json`` holds what the release before this
work answered to a pack that already has both. If another change alters an
answer on purpose, record again with ``RECORD_AS_BEFORE=1`` and read the
difference: it must hold that change alone.
"""

import json
import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from support.provider_app import _operator, _people, build, read_answers, seed, write_pack

from app.connections import pack_report
from deerflow.config import synth_start
from deerflow.mcp.service_catalog import load_service_pack
from deerflow.persistence.base import Base

RECORDED = Path(__file__).parent / "fixtures" / "service_actions_closed.json"
FILE = "connections/services/fern-calendar.json"
GENERAL = {
    "without": {
        "name": {"en": "Limited", "zh": "受限"},
        "text": {"en": "{product} holds some actions back, such as those that reach other people.", "zh": "{product} 会阻止部分操作，例如会影响到其他人的操作。"},
    },
    "with": {
        "name": {"en": "Everything", "zh": "全部"},
        "text": {"en": "It can do everything {service} offers.", "zh": "它可以使用 {service} 提供的所有功能。"},
    },
    "note": None,
}


def words(english):
    return {"en": english, "zh": "中" + english}


def actions(**changes):
    entry = {"critical": ["water_neighbours", "Ring-bell2"], "ordinary": ["count_leaves"], "sorted": "2026-12-02", **changes}
    return {field: value for field, value in entry.items() if value is not ...}


def choices(**changes):
    entry = {"without": {"name": words("Look only"), "text": words("Counts what grows for {product}.")}, "with": {"name": words("Also water"), "text": words("Waters {service} too.")}, "note": words("{service} rings first."), **changes}
    return {field: value for field, value in entry.items() if value is not ...}


def side(**changes):
    return {**choices()["without"], **changes}


def change(pack, service="fern-calendar", **fields):
    file = pack / f"connections/services/{service}.json"
    document = json.loads(file.read_text(encoding="utf-8"))
    if "choices" in fields:
        document["display"]["choices"] = fields.pop("choices")
    file.write_text(json.dumps(document | fields), encoding="utf-8")
    return pack


def shown(entry):
    return entry.display.choices.model_dump(by_alias=True)


@pytest.fixture
def pack(tmp_path):
    return write_pack(tmp_path / "pack")


@pytest.fixture
def opened(monkeypatch):
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", True)


@pytest.fixture
def sessions():
    engine = sa.create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    yield sessionmaker(engine, expire_on_commit=False)
    engine.dispose()


def test_both_are_read(opened, pack):
    catalogue = load_service_pack(change(pack, actions=actions(), choices=choices()))

    assert catalogue.report.problems == ()
    entry = catalogue.entry("fern-calendar")
    assert entry.actions.model_dump() == {"critical": ("water_neighbours", "Ring-bell2"), "ordinary": ("count_leaves",), "sorted": "2026-12-02"}
    assert shown(entry) == choices()


def test_a_service_without_them_has_no_choice(opened, pack):
    catalogue = load_service_pack(pack)

    assert catalogue.report.problems == ()
    assert {(entry.actions, entry.display.choices) for entry in catalogue.valid_entries()} == {(None, None)}


@pytest.mark.parametrize(
    ("value", "said"),
    [
        (None, "actions: not a JSON object"),
        (["SECRET"], "actions: not a JSON object"),
        ({}, "actions.critical: missing"),
        *((actions(**{field: ...}), f"actions.{field}: missing") for field in ("critical", "ordinary", "sorted")),
        *((actions(**{field: None}), f"actions.{field}: not a list") for field in ("critical", "ordinary")),
        *((actions(**{field: "SECRET"}), f"actions.{field}: not a list") for field in ("critical", "ordinary")),
        *((actions(**{field: {"SECRET": 1}}), f"actions.{field}: not a list") for field in ("critical", "ordinary")),
        *((actions(**{field: []}), f"actions.{field}: empty") for field in ("critical", "ordinary")),
        *((actions(**{field: ["ok", bad]}), f"actions.{field}.2: not a tool's name") for field in ("critical", "ordinary") for bad in ("SECRET tool", "", "SECRET\n", "SECRET.x", "sécret", 7, None, ["SECRET"])),
        *((actions(**{field: ["SECRET", "ok", "SECRET"]}), f"actions.{field}: a tool is named twice") for field in ("critical", "ordinary")),
        (actions(ordinary=["count_leaves", "Ring-bell2"]), "actions: a tool is in both lists"),
        *((actions(sorted=bad), "actions.sorted: not a calendar date") for bad in ("2026-02-30", "20261202", "2026-W49-3", "2026-12-02T00:00", "", "SECRET", 20261202, None)),
    ],
)
def test_one_fault_leaves_the_service_out_and_no_other(opened, pack, value, said):
    catalogue = load_service_pack(change(pack, actions=value, choices="also faulty"))

    assert catalogue.report.problems == (f"product pack: {FILE}: {said}; service left out",)
    assert catalogue.report.left_out == ((FILE, said.split(":")[0]),)
    assert catalogue.entry("fern-calendar") is None and len(catalogue.entries()) == 6


def test_a_field_of_a_later_release_in_it_leaves_the_service_out(opened, pack):
    catalogue = load_service_pack(change(pack, actions=actions(SECRET=[])))

    assert catalogue.report.problems == (f"product pack: {FILE}: actions: a field this release does not know; service left out (the pack may be written for a newer release)",)


def test_a_key_written_twice_leaves_the_service_out(opened, pack):
    file = pack / FILE
    file.write_text(file.read_text(encoding="utf-8")[:-1] + ', "actions": {"critical": ["a"], "critical": ["b"], "ordinary": ["c"], "sorted": "2026-12-02"}}', encoding="utf-8")

    assert load_service_pack(pack).report.problems == (f"product pack: {FILE}: a key is written twice; service left out",)


BOTH = "general words are shown for both"


@pytest.mark.parametrize(
    ("value", "said"),
    [
        (None, f"display.choices: not a JSON object; {BOTH}"),
        (["SECRET"], f"display.choices: not a JSON object; {BOTH}"),
        *((choices(**{name: ...}), f"display.choices.{name}: missing; {BOTH}") for name in ("without", "with")),
        *((choices(**{name: "SECRET"}), f"display.choices.{name}: not a JSON object; {BOTH}") for name in ("without", "with")),
        *((choices(**{name: {"text": words("T")}}), f"display.choices.{name}.name: both en and zh are needed; {BOTH}") for name in ("without", "with")),
        *((choices(**{name: {"name": words("N")}}), f"display.choices.{name}.text: both en and zh are needed; {BOTH}") for name in ("without", "with")),
        (choices(without=side(name={"en": "SECRET"})), f"display.choices.without.name: both en and zh are needed; {BOTH}"),
        (choices(without=side(name={"en": "SECRET", "zh": "S" * 41})), f"display.choices.without.name.zh: longer than 40 characters; {BOTH}"),
        (choices(without=side(text={"en": "S" * 161, "zh": "SECRET"})), f"display.choices.without.text.en: longer than 160 characters; {BOTH}"),
        (choices(**{"with": side(text=words("SECRET {vendor}"))}), f"display.choices.with.text.en: unknown placeholder or stray brace; {BOTH}"),
        (choices(**{"with": side(name=words("SECRET\nline"))}), f"display.choices.with.name.en: more than one line, or a control or reordering character; {BOTH}"),
        (choices(**{"with": side(name={"en": " ", "zh": "SECRET"})}), f"display.choices.with.name.en: empty; {BOTH}"),
        (choices(**{"with": side(name={"en": 7, "zh": "SECRET"})}), f"display.choices.with.name.en: not text; {BOTH}"),
    ],
)
def test_one_wrong_word_gives_both_the_general_words(opened, pack, value, said):
    catalogue = load_service_pack(change(pack, actions=actions(), choices=value))

    assert catalogue.report.problems == (f"product pack: {FILE}: {said}",)
    assert shown(catalogue.entry("fern-calendar")) == {**GENERAL, "note": value.get("note") if isinstance(value, dict) else None}


def test_without_words_the_general_ones_are_said_to_be_shown(opened, pack):
    catalogue = load_service_pack(change(pack, actions=actions()))

    assert catalogue.report.problems == (f"product pack: {FILE}: display.choices: missing; {BOTH}",)
    assert shown(catalogue.entry("fern-calendar")) == GENERAL


@pytest.mark.parametrize(("note", "said"), [("SECRET", ": both en and zh are needed"), (words("S" * 301), ".en: longer than 300 characters"), (words("SECRET {name}"), ".en: unknown placeholder or stray brace")])
def test_a_wrong_note_costs_only_itself(opened, pack, note, said):
    catalogue = load_service_pack(change(pack, actions=actions(), choices=choices(note=note)))

    assert catalogue.report.problems == (f"product pack: {FILE}: display.choices.note{said}; the note is not shown",)
    assert shown(catalogue.entry("fern-calendar")) == {**choices(), "note": None}


def test_the_longest_words_are_read_and_the_note_may_be_left_out(opened, pack):
    longest = {"name": {"en": "n" * 40, "zh": "名" * 40}, "text": {"en": "t" * 160, "zh": "字" * 160}}
    value = {"without": longest, "with": longest}
    catalogue = load_service_pack(change(pack, actions=actions(), choices=value))

    assert catalogue.report.problems == () and shown(catalogue.entry("fern-calendar")) == {**value, "note": None}


def test_words_without_the_lists_are_dropped(opened, pack):
    catalogue = load_service_pack(change(pack, choices=choices()))

    assert catalogue.report.problems == (f"product pack: {FILE}: display.choices: the entry has no actions; the words are dropped",)
    assert catalogue.entry("fern-calendar").display.choices is None


def test_fields_of_a_later_release_among_the_words_are_counted_and_ignored(opened, pack):
    value = choices(later=1, without=side(later=1, name={**words("Look only"), "fr": "SECRET"}))
    catalogue = load_service_pack(change(pack, actions=actions(), choices=value))

    assert catalogue.report.problems == (f"product pack: {FILE}: display.choices: 3 fields this release does not know were ignored",)
    assert shown(catalogue.entry("fern-calendar")) == choices()


def test_the_reports_list_them_with_their_day(opened, pack, tmp_path, sessions, monkeypatch, capsys):
    before = write_pack(tmp_path / "before")
    change(pack, actions=actions(), choices=choices())
    change(pack, "alder-forms", actions=actions(sorted="2026-11-30"), choices=choices())

    pack_report.main([str(pack), "--previous", str(before)])
    out = capsys.readouterr().out.splitlines()
    assert [line for line in out if "choice" in line] == ["with a choice: alder-forms: tools sorted 2026-11-30", "with a choice: fern-calendar: tools sorted 2026-12-02"]
    assert "changed: fern-calendar: actions; tested day: 2026-11-20" in out

    service = build(pack, sessions)
    seed(sessions, service.catalog)
    assert dict(_operator(service, pack, monkeypatch, capsys))["cn pack"]["pack"]["choices"] == [{"id": "alder-forms", "sorted": "2026-11-30"}, {"id": "fern-calendar", "sorted": "2026-12-02"}]


@pytest.mark.parametrize("value", [actions(), {"critical": "not a list"}, None])
def test_closed_a_catalogue_file_to_compare_with_may_have_them_and_nothing_is_said(pack, tmp_path, capsys, monkeypatch, value):
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", False)
    entries = [entry.model_dump(mode="json", by_alias=True, exclude={"actions": True, "display": {"choices"}}) for entry in load_service_pack(pack).valid_entries()]

    def report(**fields):
        file = tmp_path / "before.json"
        file.write_text(json.dumps({"version": 1, "services": [entry | fields for entry in entries]}), encoding="utf-8")
        code = pack_report.main([str(pack), "--previous", str(file)])
        return code, *capsys.readouterr()

    without = report()
    assert "Cannot compare" not in without[2]
    assert report(actions=value) == without


def test_the_list_of_services_has_the_words_and_is_otherwise_as_without_them(opened, pack, tmp_path, sessions, monkeypatch):
    before = build(write_pack(tmp_path / "before"), sessions)
    seed(sessions, before.catalog)
    after = build(change(pack, actions=actions(), choices=choices()), sessions)

    def read(service):
        answers = dict(_people(service, monkeypatch))
        words = {(person, row["service_id"]): row.pop("choices") for person, answer in answers.items() for row in answer["list"]["services"]}
        return answers, {of: found for of, found in words.items() if found}

    (earlier, none), (later, found) = read(before), read(after)
    assert earlier == later and none == {}
    assert found == dict.fromkeys([("administrator", "fern-calendar"), ("member", "fern-calendar")], after.catalog.entry("fern-calendar").display.choices.model_dump(by_alias=True))


def test_closed_every_answer_is_the_released_one(pack, sessions, monkeypatch, capsys):
    monkeypatch.delenv("HARTMESH_PRODUCT_NAME", raising=False)
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", False)
    seed(sessions, load_service_pack(pack))
    change(pack, actions=actions(), choices=choices())
    change(pack, "reed-docs", choices=choices())
    answers = read_answers(build(pack, sessions), pack, monkeypatch, capsys)
    if os.getenv("RECORD_AS_BEFORE"):
        RECORDED.write_text(json.dumps(answers, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")

    assert answers == json.loads(RECORDED.read_text(encoding="utf-8"))
    unknown = "a field this release does not know; service left out (the pack may be written for a newer release)"
    assert answers["operator"]["cn pack"]["pack"]["problems"] == [f"product pack: {FILE}: {unknown}", "product pack: connections/services/reed-docs.json: display: 1 field this release does not know was ignored"]
