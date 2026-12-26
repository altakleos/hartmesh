"""One rule for characters nobody sees, at every place a configuration names something.

An upgrade takes no name and no entry away. What was refused or left out before
still is; what is only newly caught is taken out, said once in the log, and the
rest stays.
"""

import json
import logging

import pytest

from deerflow.config.hidden_characters import without_unseen
from deerflow.config.identity_pack import read_identity
from deerflow.config.job_catalog import load_jobs
from deerflow.config.pack_list import Fault, read_text
from deerflow.config.product_identity import Product
from deerflow.config.starter_catalog import load_starters
from deerflow.config.tenant_bundle import load_tenant_bundle
from deerflow.config.ui_config import RoleConfig, UiConfig
from deerflow.config.work_policy import WorkPolicy
from deerflow.mcp.service_catalog import current_service_catalog

TAG = "\U000e0041"
#: Only newly caught: each of these was shown before.
NEW = [TAG, "\ue000", "\U000f0000", "\u0378", "\ufffe", "\u2800", "\u00ad", "\u2060"]
SEEN = [
    "Müller & Söhne",
    "Mu\u0308ller",
    "Nguye\u0302\u0303n",
    "Ελλάδα",
    "Україна",
    "שָׁלוֹם",
    "العربية",
    "می\u200cخواهم",
    "क\u094d\u200dष",
    "ශ්\u200dරී",
    "ไทยที่นี่",
    "བསྒྲུབས",
    "ᠠ\u180bᠠ",
    "商店\u3000東京",
    "葛\U000e0100城",
    "Example\u200dAssist",
    "\U000323b0",  # an ideograph newer than these tables
    "\U0001fae9 Tea",  # an emoji newer than these tables
    "Tea ☕\ufe0f",
    "1\ufe0f\u20e3 Bakery",
    "👩🏽\u200d🚀 🏳\ufe0f\u200d🌈",
    "\U0001f3f4\U000e0067\U000e0062\U000e0073\U000e0063\U000e0074\U000e007f",
]


def cleaned(value):
    return without_unseen(value, where="a setting", stand_in="")


@pytest.fixture(autouse=True)
def heard(caplog):
    caplog.set_level(logging.WARNING)


def warned(caplog, setting):
    return [record.getMessage() for record in caplog.records if setting in record.getMessage()]


@pytest.mark.parametrize("unseen", NEW)
def test_what_nobody_sees_is_taken_out(unseen):
    assert cleaned(f"Acme{unseen} Works") == "Acme Works"


@pytest.mark.parametrize("text", ["a" + "\u0301" * 30, "Acme\ufe0f\ufe0f", "Acme\U000e0100\U000e0101", "Acme\u200d\u200c"])
def test_piles_of_marks_and_runs_of_selectors_are_cut(text):
    assert cleaned(text) != text
    assert cleaned(cleaned(text)) == cleaned(text)


@pytest.mark.parametrize("text", SEEN)
def test_names_in_the_scripts_people_write_are_left_alone(text):
    assert cleaned(text) == text
    assert UiConfig(product_name=text).product_name == text
    assert read_text(text, "name", 60) == text


def starter(identifier, title):
    return {"id": identifier, "does": "speak", "title": {"en": title, "zh": title}, "text": {"en": "Say it", "zh": "说"}}


@pytest.mark.parametrize("unseen", NEW)
def test_a_starter_stays(unseen, tmp_path, caplog):
    rows = [starter("one", f"Talk{unseen}"), starter("two", "Talk")]
    (tmp_path / "starters.json").write_text(json.dumps({"format": 1, "starters": rows}), encoding="utf-8")
    for _ in range(2):
        found = load_starters(None, tmp_path)
    # Two rows may come to read alike; only an id written twice leaves one out.
    assert [(row.id, row.title["en"]) for row in found.rows] == [("one", "Talk"), ("two", "Talk")]
    assert found.problems == ()
    assert len(warned(caplog, "customer's starters.json: starters[1].title.en")) <= 1


def test_the_warning_names_the_setting_once(tmp_path, caplog):
    (tmp_path / "starters.json").write_text(json.dumps([{"id": "once", "title": "Only\u2800 once", "prompt": "Write "}]), encoding="utf-8")
    for _ in range(3):
        load_starters(None, tmp_path)
    assert len(warned(caplog, "customer's starters.json: starters[1].title")) == 1


def job(**changes):
    words = {"en": "Buy", "zh": "买"}
    return {"id": "buying", "title": words, "text": words, "name": words, "instructions": words, **changes}


def jobs(tmp_path, *entries, document=None):
    (tmp_path / "roles.json").write_text(json.dumps(document or {"format": 1, "roles": list(entries)}), encoding="utf-8")
    return load_jobs(None, str(tmp_path), [], current_service_catalog())


@pytest.mark.parametrize("unseen", ["\ue000", "\u0378", "\u2800", "\U000f0000"])
def test_a_job_stays(unseen, tmp_path, caplog):
    found = jobs(tmp_path, job(name={"en": f"Buy{unseen}er", "zh": "买"}, first={"en": f"Buy{unseen} ", "zh": "买"}))
    assert [(entry.id, entry.name["en"], entry.first["en"]) for entry in found.jobs] == [("buying", "Buyer", "Buy ")]
    assert len(warned(caplog, "roles[1].name.en")) == 1


@pytest.mark.parametrize("unseen", [TAG, "\u00ad", "\u2060", "\u0085"])
def test_a_job_left_out_before_is_still_left_out(unseen, tmp_path):
    found = jobs(tmp_path, job(name={"en": f"Buy{unseen}er", "zh": "买"}))
    assert "buying" not in [entry.id for entry in found.jobs] and found.problems


def test_an_entry_with_nothing_left_to_read_is_left_out():
    for text in ("\ue000", TAG, "\u2800"):
        with pytest.raises(Fault, match="nothing that can be seen"):
            read_text(text, "title", 60)
    with pytest.raises(Fault, match="control or reordering"):
        read_text("Bu\u200byer", "title", 60)


@pytest.mark.parametrize("unseen", NEW)
def test_the_names_of_a_tenant_bundle_stay(unseen, tmp_path, caplog):
    (tmp_path / "brand.json").write_text(json.dumps({"company_name": f"Acme{unseen}"}), encoding="utf-8")
    (tmp_path / "provider.json").write_text(json.dumps({"display_name": f"Host{unseen}"}), encoding="utf-8")
    for _ in range(2):
        bundle = load_tenant_bundle(tmp_path)
    assert (bundle.company_name, bundle.provider_name, bundle.problems) == ("Acme", "Host", ())
    assert len(warned(caplog, "brand.json: company_name")) <= 1


def test_a_tenant_name_with_nothing_left_is_left_out(tmp_path):
    (tmp_path / "brand.json").write_text(json.dumps({"company_name": "\ue000"}), encoding="utf-8")
    (tmp_path / "provider.json").write_text(json.dumps({"display_name": "\u2800"}), encoding="utf-8")
    bundle = load_tenant_bundle(tmp_path)
    assert bundle.company_name is None and bundle.provider_name is None and len(bundle.problems) == 2


def identity(tmp_path, product, provider):
    folder = tmp_path / "identity"
    folder.mkdir()
    url = "https://support.example.com/\u00adhelp"
    (folder / "identity.json").write_text(json.dumps({"format": 1, "product": {"name": product}, "provider": {"name": provider, "support_url": url}}), encoding="utf-8")
    return read_identity(str(tmp_path)), url


@pytest.mark.parametrize("unseen", NEW)
def test_the_identity_of_a_pack_stays(unseen, tmp_path, caplog):
    record, url = identity(tmp_path, f"Acme{unseen}", f"Host{unseen}")
    # The address is no name: it is used as it is written, as before.
    assert (record.name, record.provider, record.problems) == ("Acme", {"name": "Host", "support_url": url}, [])
    assert record.report(f"Acme{unseen}")[1] is False
    assert len(warned(caplog, "identity.json: product.name")) <= 1


def test_an_identity_with_nothing_left_is_unusable(tmp_path):
    record, _ = identity(tmp_path, "\ue000", "Host")
    assert record.name is None and record.problems


def role(**changes):
    return {"id": "buyer", "name": "Buyer", "description": "Buys", "soul": "Buy.\nCarefully.", **changes}


def test_a_configured_name_that_started_before_still_starts(caplog):
    ui = UiConfig(product_name=f"Ac{TAG}me\u2800", roles=[role(name="Bu\ue000yer", soul=f"Buy.\n{TAG}Carefully.")])
    assert ui.product_name == "Acme"
    assert (ui.roles[0].name, ui.roles[0].soul) == ("Buyer", "Buy.\nCarefully.")
    assert warned(caplog, "ui.product_name") and warned(caplog, "role buyer: name")
    assert TAG not in caplog.text
    assert Product(name="Acme\ue000", logo="assets/a.png", browser_icon="assets/b.png").name == "Acme"


def test_a_required_name_of_nothing_anybody_sees_gets_a_stand_in():
    ui = UiConfig(product_name=TAG, roles=[role(name="\u2800", description=TAG, soul="\ue000")])
    assert ui.product_name == "HartMesh"
    assert (ui.roles[0].name, ui.roles[0].description, ui.roles[0].soul) == ("buyer", "buyer", "buyer")


def test_what_was_refused_before_is_still_refused():
    with pytest.raises(ValueError, match="control or reordering"):
        UiConfig(product_name="Ac\u202eme")
    with pytest.raises(ValueError, match="control or reordering"):
        RoleConfig(**role(name="Bu\u200byer"))


def test_a_work_policy_label_is_cleaned_wherever_it_is_read(caplog):
    labels = [f"Ord{TAG}ers\u202e", "Returns\nand\trefunds", "\u2800"]
    policy = WorkPolicy(responsibilities=[{"key": f"k{n}", "label": label} for n, label in enumerate(labels)])
    assert [item.label for item in policy.responsibilities] == ["Orders", "Returns and refunds", "k2"]
    assert warned(caplog, "work_policy")


def test_the_old_role_list_read_as_jobs_keeps_its_entry(tmp_path):
    found = jobs(tmp_path, document=[role(name=f"Bu{TAG}yer")])
    assert [entry.title["en"] for entry in found.jobs] == ["Buyer"]


def test_the_operator_check_prints_no_none_for_a_name_of_nothing_visible(tmp_path):
    record, _ = identity(tmp_path, "Acme", "Host")
    lines, attention = record.report("\ue000")
    assert "the name changes: people see nothing readable today" in lines and attention
    assert not any("None" in line for line in lines)


@pytest.mark.parametrize("value", ["A" * 41, "Ac\u0007me", "Ac\u202eme", "\ue000", "Other"])
def test_the_operator_check_still_reports_an_environment_name_that_is_not_used(value, tmp_path):
    record, _ = identity(tmp_path, "Acme", "Host")
    assert "HARTMESH_PRODUCT_NAME: will not be used" in record.report("Acme", environ={"HARTMESH_PRODUCT_NAME": value})[0]


@pytest.mark.parametrize("value", ["", " Acme ", f"Ac{TAG}me"])
def test_the_operator_check_is_quiet_about_the_same_environment_name(value, tmp_path):
    record, _ = identity(tmp_path, "Acme", "Host")
    assert "HARTMESH_PRODUCT_NAME: will not be used" not in record.report("Acme", environ={"HARTMESH_PRODUCT_NAME": value})[0]


#: Khmer and Thai part words with the first, Mongolian a last vowel with the second. Neither is drawn.
SEPARATORS = ["\u200b", "\u180e"]


def label(text):
    return WorkPolicy(responsibilities=[{"key": "k", "label": text}]).responsibilities[0].label


@pytest.mark.parametrize("separator", SEPARATORS)
def test_one_word_separator_between_letters_stays_where_it_was_accepted(separator):
    for text in (f"ក្រុម{separator}ការងារ", f"ไทย{separator}ดี", f"ᠠ{separator}ᠠ"):
        assert cleaned(text) == text
        assert label(text) == text
    for text in (f"ab{separator * 2}cd", f"{separator}abcd", f"abcd{separator}", f"ab {separator}cd", f"12{separator}34", f"ab{separator}\u200dcd"):
        assert separator not in cleaned(text)
        assert separator not in label(text)


def test_what_refused_a_separator_before_still_does(tmp_path):
    with pytest.raises(ValueError, match="control or reordering"):
        UiConfig(product_name="ក\u200bក")
    assert UiConfig(product_name="ᠠ\u180eᠠ").product_name == "ᠠ\u180eᠠ"
    for separator in SEPARATORS:
        found = jobs(tmp_path, job(name={"en": f"ab{separator}cd", "zh": "买"}))
        assert "buying" not in [entry.id for entry in found.jobs] and found.problems
