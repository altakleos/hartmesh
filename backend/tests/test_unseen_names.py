"""One check for characters nobody sees, at every place a configuration names something.

What a place did with a bad value before is what it does with a new one, except
that nothing which started before may stop starting: where a bad value refused
the start, what was accepted until now is taken out and said in the log.
"""

import json
import logging

import pytest

from deerflow.config.hidden_characters import first_unseen_character
from deerflow.config.identity_pack import plain
from deerflow.config.job_catalog import load_jobs
from deerflow.config.pack_list import Fault, read_text
from deerflow.config.product_identity import Product
from deerflow.config.tenant_bundle import load_tenant_bundle
from deerflow.config.ui_config import RoleConfig, UiConfig
from deerflow.config.work_policy import WorkPolicy

TAG = "\U000e0041"
UNSEEN = [
    TAG,
    "\ue000",  # private use
    "\U000f0000",  # private use, a further plane
    "\u0378",  # unassigned
    "\ufffe",  # no character at all
    "\u2800",  # blank braille
    "\u00ad",
    "\u2060",
    "\ud800",
    "a" + "\u0301" * 9,
]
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
    "\U000323b0",  # an ideograph newer than these tables
    "\U0001fae9 Tea",  # an emoji newer than these tables
    "Tea ☕\ufe0f",
    "1\ufe0f\u20e3 Bakery",
    "👩🏽\u200d🚀 🏳\ufe0f\u200d🌈",
    "\U0001f3f4\U000e0067\U000e0062\U000e0073\U000e0063\U000e0074\U000e007f",
]


@pytest.mark.parametrize("text", UNSEEN)
def test_what_nobody_sees_is_found(text):
    assert first_unseen_character(f"Acme {text} Works", joiners_anywhere=True) is not None


@pytest.mark.parametrize("text", SEEN)
def test_names_in_the_scripts_people_write_are_left_alone(text):
    assert first_unseen_character(text, joiners_anywhere=True) is None
    assert UiConfig(product_name=text).product_name == text
    assert read_text(text, "name", 60) == text
    assert plain(text)


@pytest.mark.parametrize("unseen", UNSEEN[:8])
def test_the_lists_that_leave_an_entry_out_do_so(unseen, tmp_path):
    with pytest.raises(Fault, match="an invisible character"):
        read_text(f"Acme{unseen}", "title", 60)
    assert not plain(f"Acme{unseen}")
    (tmp_path / "brand.json").write_text(json.dumps({"company_name": f"Acme{unseen}"}), encoding="utf-8")
    (tmp_path / "provider.json").write_text(json.dumps({"display_name": f"Acme{unseen}"}), encoding="utf-8")
    bundle = load_tenant_bundle(tmp_path)
    assert bundle.company_name is None and bundle.provider_name is None
    assert any("company_name" in problem for problem in bundle.problems)
    assert any("display_name" in problem for problem in bundle.problems)


def role(**changes):
    return {"id": "buyer", "name": "Buyer", "description": "Buys", "soul": "Buy.\nCarefully.", **changes}


def test_a_configured_name_that_started_before_still_starts(caplog):
    caplog.set_level(logging.WARNING)
    ui = UiConfig(product_name=f"Ac{TAG}me\u2800", roles=[role(name="Bu\ue000yer", soul=f"Buy.\n{TAG}Carefully.")])
    assert ui.product_name == "Acme"
    assert (ui.roles[0].name, ui.roles[0].soul) == ("Buyer", "Buy.\nCarefully.")
    assert "ui.product_name" in caplog.text and "role buyer: name" in caplog.text
    assert TAG not in caplog.text
    assert Product(name="Acme\ue000", logo="assets/a.png", browser_icon="assets/b.png").name == "Acme"


def test_a_name_of_nothing_anybody_sees_gets_a_stand_in():
    ui = UiConfig(product_name=TAG, roles=[role(name="\u2800", description=TAG, soul="\ue000")])
    assert ui.product_name == "HartMesh"
    assert (ui.roles[0].name, ui.roles[0].description, ui.roles[0].soul) == ("buyer", "buyer", "buyer")


def test_what_was_refused_before_is_still_refused():
    with pytest.raises(ValueError, match="control or reordering"):
        UiConfig(product_name="Ac\u202eme")
    with pytest.raises(ValueError, match="control or reordering"):
        RoleConfig(**role(name="Bu\u200byer"))


def test_a_work_policy_label_is_cleaned_wherever_it_is_read(caplog):
    caplog.set_level(logging.WARNING)
    labels = [f"Ord{TAG}ers\u202e", "Returns\nand\trefunds", "\u2800"]
    policy = WorkPolicy(responsibilities=[{"key": f"k{n}", "label": label} for n, label in enumerate(labels)])
    assert [item.label for item in policy.responsibilities] == ["Orders", "Returns and refunds", "k2"]
    assert "work_policy" in caplog.text


def test_the_old_role_list_read_as_jobs_is_checked_too(tmp_path):
    (tmp_path / "roles.json").write_text(json.dumps([role(name=f"Bu{TAG}yer")]), encoding="utf-8")
    from deerflow.mcp.service_catalog import current_service_catalog

    found = load_jobs(None, str(tmp_path), [], current_service_catalog())
    assert [job.title["en"] for job in found.jobs] == ["Buyer"]


@pytest.mark.parametrize("run", ["\ufe0f\ufe0f", "\U000e0100\U000e0101", "\u200d\u200c"])
def test_a_run_of_selectors_or_joiners_is_found_in_a_name(run):
    assert first_unseen_character(f"Acme{run} Works", joiners_anywhere=True) is not None
    assert first_unseen_character(f"Acme{run[0]} Works", joiners_anywhere=True) is None
    assert first_unseen_character(f"Acme{run[0]} Works") is not None
