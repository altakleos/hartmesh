"""The operator's commands on recipients: their three sections, for the installed pack and for a candidate."""

from __future__ import annotations

import json
import logging
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from support.recipient_pack import company, provider, put
from test_migration_0059_synths import template as template
from test_model_choice_store import choose, cn, switch, tables  # noqa: F401 - fixtures
from test_model_list_marks import row
from test_move_saved_keys import install, seeded  # noqa: F401 -- fixture
from test_recipients import ELSEWHERE, HERE, Pack, pack  # noqa: F401 - fixture

from app.connections import model_recipients
from app.connections.model_recipients import Use

NOBODY = Use({}, {})


@pytest.fixture
def ready(monkeypatch):
    monkeypatch.setattr("deerflow.config.where_text_goes.WHERE_TEXT_GOES_READY", True)


@pytest.fixture
def closed(monkeypatch):
    monkeypatch.setattr("deerflow.config.where_text_goes.WHERE_TEXT_GOES_READY", False)


def told(pack, use=NOBODY, **options):  # noqa: F811
    return model_recipients.report(pack.config(), pack.catalog, use, **options)


def test_each_models_way_is_a_line_and_everybodys_one_more(pack):  # noqa: F811
    pack.models[1]["starts_off"] = True
    pack.key("own", address="https://box.test/v1")
    assert told(pack)["where_text_goes"] == [
        "own: Rillgate Works; or the address box.test, of which nothing is known",
        "passed: Rillgate Works, then Fallowmere; the model list starts it switched off",
        "several: Rillgate Works, then one of Fallowmere, Oakrun",
        "nobody: Rillgate Works, then companies that are not known",
        "alone: Direct (no file in models/companies/)",
        "everybody's chats can go to: Rillgate Works, box.test, Fallowmere, Oakrun, Direct, others that are not known",
    ]
    pack.extra = {"memory": {"manager_class": "mem0"}}
    assert "memory: handled by an external service, not known" in told(pack)["where_text_goes"]


def test_what_the_pack_lacks_is_named(pack):  # noqa: F811
    company(pack.root, "oakrun", runs=["relay:several", "relay:gone", "absent:model"], facts={"trains": "perhaps-private"})
    put(pack.root, "companies/fallowmere.json", {"format": 1, "id": "another", "name": "Fallowmere"})
    lines = told(pack)["companies"]
    assert "Direct: no file in models/companies/ names this model provider" in lines
    assert "passed: Rillgate Works passes it on, and no file in models/companies/ says to whom" in lines
    assert "models/companies/oakrun.json: runs: no model here has the identifier relay:gone" in lines
    assert any("fallowmere.json: id:" in line and "left out" in line for line in lines)
    assert any("oakrun.json: facts.trains:" in line for line in lines) and any("no model provider absent here" in line for line in lines)
    assert "perhaps-private" not in "".join(lines)


def test_without_the_folder_one_line_says_so(tmp_path):
    provider(tmp_path, "relay", "own", passes_on=True)
    pack = Pack(tmp_path)  # noqa: F811
    pack.models = [row("own")]
    assert told(pack)["companies"] == [model_recipients.NO_COMPANIES]


@pytest.mark.parametrize("would,words", [(False, "switches off"), (True, "would switch off")])
def test_marks_come_with_usage_numbers(ready, pack, would, words):  # noqa: F811
    for index in (1, 2, 3):
        pack.models[index]["starts_off"] = True
    use = Use({"passed": 3, "several": 1, "own": 9}, {"passed": 1, "own": 4})
    found = told(pack, use, would=would)["marks"]
    assert found[:2] == [
        f"the mark {words} passed. Users within 30 days: 3. Custom agents: 1",
        f"the mark {words} several. Users within 30 days: 1. Custom agents: 0",
    ]
    assert found[2:] == [f"the mark {words} nobody. Users within 30 days: 0. Custom agents: 0"]
    assert told(pack, Use(None, None), would=would)["marks"][0].endswith("passed. Users within 30 days: not known. Custom agents: not known")
    # A model somebody switched, on or off, is not the mark's.
    pack.off = {"passed", "several", "nobody"}
    assert told(pack, use, would=would)["marks"] == []


# ── the commands, on an installation ─────────────────────────────────────────


def write_pack(root: Path, *, marked=()) -> Path:
    provider(root, "relay", "own", "passed", passes_on=True)
    company(root, "rillgate-works", model_providers=["relay"], runs=["relay:own"], facts=HERE)
    company(root, "fallowmere", runs=["relay:passed"], facts=ELSEWHERE)
    models = [row(name, **({"starts_off": True} if name in marked else {})) for name in ("own", "passed")]
    (root / "models/models.yaml").write_text(yaml.safe_dump({"format": 2, "models": models}), encoding="utf-8")
    return root


@pytest.fixture
def installed(install, monkeypatch, tmp_path):  # noqa: F811
    """An installation with a pack of two models, started, and people who used the second."""
    root = write_pack(tmp_path / "pack")
    path = install.profile / "config.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    document["product_pack"] = {"path": str(root)}
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    seeded(install, RELAY_KEY="stand-in-for-testing")
    install.start()
    answered(install, "passed", "ann", "ben", "ben")
    from deerflow.persistence import agents

    store = SimpleNamespace(list_all=lambda: [("ann", SimpleNamespace(model="passed")), ("ben", SimpleNamespace(model=None))])
    monkeypatch.setattr(agents, "make_agent_store", lambda config: store)
    return install


def answered(install, name: str, *people: str) -> None:  # noqa: F811
    import asyncio

    from deerflow.persistence.engine import get_session_factory
    from deerflow.persistence.run.model import RunModelAnswerRow, RunRow
    from deerflow.persistence.thread_meta.model import ThreadMetaRow

    async def write():
        async with get_session_factory().begin() as db:
            for index, person in enumerate(people):
                db.add(ThreadMetaRow(thread_id=f"t{index}", user_id=person))
                db.add(RunRow(run_id=f"r{index}", thread_id=f"t{index}", user_id=person, model_name=name, model_record={}))
                for age in (1, 40):
                    db.add(
                        RunModelAnswerRow(
                            run_id=f"r{index}", user_id=person if age == 1 else "cara", row=name, display_name=name, message_id=f"m{index}-{age}", key_kind="provider", subagent=False, at=datetime.now(UTC) - timedelta(days=age)
                        )
                    )

    asyncio.run(write())


COUNTED = "Users within 30 days: 2. Custom agents: 1"


def test_cn_models_says_where_text_goes_and_whom_a_mark_switched_off(ready, installed, cn):  # noqa: F811
    code, report = cn()
    assert code == 0, report
    assert report["where_text_goes"] == ["own: Rillgate Works", "passed: Rillgate Works, then Fallowmere", "everybody's chats can go to: Rillgate Works, Fallowmere"]
    assert report["marks"] == report["companies"] == []
    write_pack(installed.root / "pack", marked=("passed",))
    installed.start()
    code, report = cn()
    assert code == 0 and report["marks"] == [f"the mark switches off passed. {COUNTED}"]
    assert report["where_text_goes"][-1] == "everybody's chats can go to: Rillgate Works"
    switch("passed", True)
    assert cn()[1]["marks"] == []


def test_while_the_pages_are_closed_a_mark_is_counted_and_switches_nothing_off(closed, installed, cn, capsys, monkeypatch, tmp_path):  # noqa: F811
    waits = [f"the mark on passed does not act yet; once the pages about it are open, it switches the model off. {COUNTED}"]
    found = candidate(write_pack(tmp_path / "next", marked=("passed",)), capsys, monkeypatch)
    assert found["marks"] == waits
    assert found["where_text_goes"][-1] == "everybody's chats can go to: Rillgate Works, Fallowmere"
    write_pack(installed.root / "pack", marked=("passed",))
    installed.start()
    code, report = cn()
    assert code == 0 and report["marks"] == waits
    assert "passed: on; the model list starts it switched off, which acts only once the pages about it are open" in report["choices"]
    # It is on already, so only off and on again records that an administrator wants it.
    switch("passed", False)
    switch("passed", True)
    assert cn()[1]["marks"] == []


def test_while_the_pages_are_closed_a_former_default_is_said_to_stay(closed, installed, cn, capsys, monkeypatch, tmp_path):  # noqa: F811
    choose("passed")
    choose("own")
    found = candidate(write_pack(tmp_path / "next", marked=("passed",)), capsys, monkeypatch)
    assert found["marks"] == ["passed: the mark has no effect, an administrator had it as the default before"]


def test_only_a_mark_that_would_act_after_the_opening_is_counted(closed, pack):  # noqa: F811
    for model in pack.models[1:4]:
        model["starts_off"] = True
    pack.key("several")
    pack.off = {"nobody"}
    assert [line.split(" does")[0] for line in told(pack)["marks"]] == ["the mark on passed"]


def candidate(directory: Path, capsys, monkeypatch) -> dict:
    from app.connections import cli

    monkeypatch.setattr(cli, "_OPERATOR_DIRECTORY", directory.parent)
    plain = cli._load_service()
    service = SimpleNamespace(store=plain.store, close=plain.close, catalog=None, verification=False, pack=lambda catalogue: {"verdict": "ready"})
    monkeypatch.setattr(cli, "_load_service", lambda: service)
    assert cli.main(["pack", "--candidate", str(directory)]) == 0
    return json.loads(capsys.readouterr().out)["pack"]


def test_a_candidate_pack_says_what_its_marks_would_switch_off(ready, installed, cn, capsys, monkeypatch, tmp_path):  # noqa: F811
    found = candidate(write_pack(tmp_path / "next", marked=("passed",)), capsys, monkeypatch)
    assert found["marks"] == [f"the mark would switch off passed. {COUNTED}"]
    assert found["where_text_goes"] == ["own: Rillgate Works", "passed: Rillgate Works, then Fallowmere; the model list starts it switched off", "everybody's chats can go to: Rillgate Works"]
    assert (found["companies"], found["verdict"], "models_refused" in found) == ([], "ready", False)
    # Nothing was written, and the installation runs on as it did.
    assert cn()[1]["marks"] == []


def test_a_candidate_keeps_a_model_that_was_the_default_once(ready, installed, cn, capsys, monkeypatch, tmp_path):  # noqa: F811
    choose("passed")
    choose("own")
    found = candidate(write_pack(tmp_path / "next", marked=("passed",)), capsys, monkeypatch)
    assert found["marks"] == ["passed: the mark has no effect, an administrator had it as the default before"]
    assert found["where_text_goes"][-1] == "everybody's chats can go to: Rillgate Works, Fallowmere"
    shutil.copytree(tmp_path / "next", tmp_path / "pack", dirs_exist_ok=True)
    installed.start()
    assert "passed" in {line.split(":")[0] for line in cn()[1]["choices"] if ": on" in line}


def test_moving_the_default_off_a_flagged_model_is_warned_about(ready, installed, cn, capsys, monkeypatch, tmp_path):  # noqa: F811
    def named(root: Path, default: str) -> Path:
        path = root / "models/models.yaml"
        path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text(encoding="utf-8")), "default": default}), encoding="utf-8")
        return root

    following = named(write_pack(tmp_path / "next", marked=("own",)), "passed")
    # The start kept the default of a list that named none, so its mark does not count.
    assert candidate(following, capsys, monkeypatch)["marks"] == []
    named(installed.root / "pack", "own")
    installed.start()
    found = candidate(following, capsys, monkeypatch)
    assert found["marks"] == [
        "the default would change from own to passed, and the mark would switch off own: whoever chose no model gets passed from then on",
        "the mark would switch off own. Users within 30 days: 0. Custom agents: 0",
    ]
    # What an administrator ever chose stays, so nothing of this happens.
    choose("passed")
    choose("own")
    assert not any("would" in told for told in candidate(following, capsys, monkeypatch)["marks"])


def test_a_candidate_with_a_faulty_list_or_company_asks_for_attention(ready, installed, cn, capsys, monkeypatch, tmp_path):  # noqa: F811
    root = write_pack(tmp_path / "next")
    company(root, "fallowmere", runs=["relay:Passed"], facts={"based_in": "nowhere-at-all"})
    found = candidate(root, capsys, monkeypatch)
    assert "models/companies/fallowmere.json: runs: no model here has the identifier relay:Passed" in found["companies"]
    assert any("fallowmere.json: facts.based_in:" in line for line in found["companies"]) and "nowhere-at-all" not in json.dumps(found)
    (root / "models/models.yaml").write_text(yaml.safe_dump({"format": 2, "models": [row("own", starts_off="perhaps")]}), encoding="utf-8")
    found = candidate(root, capsys, monkeypatch)
    assert found["verdict"] == "attention" and "starts_off" in found["models_refused"] and "perhaps" not in found["models_refused"]


def test_while_the_pages_are_closed_a_pack_that_says_nothing_new_is_reported_as_before(closed, installed, cn, capsys, monkeypatch, tmp_path):  # noqa: F811
    root = tmp_path / "plain"
    provider(root, "relay", models=[{"id": "Passed", "name": "Passed"}])
    put(root, "models/models.yaml", yaml.safe_dump({"format": 2, "models": [row("own"), row("passed")], "default": "own"}))
    put(root, "pack.json", {"format": 2, "revision": "r2"})
    new = {"where_text_goes", "marks", "companies", "models_refused"}
    assert not new & candidate(root, capsys, monkeypatch).keys()
    (root / "models/models.yaml").write_text(yaml.safe_dump({"format": 2, "models": [row("own", starts_off="perhaps")]}), encoding="utf-8")
    assert not new & candidate(root, capsys, monkeypatch).keys()

    monkeypatch.setattr("deerflow.config.where_text_goes.WHERE_TEXT_GOES_READY", True)
    assert "models_refused" in candidate(root, capsys, monkeypatch)


def test_the_check_of_a_customers_file_says_the_same(ready, installed, cn, capsys, tmp_path):  # noqa: F811
    from app.connections import cli

    proposed = tmp_path / "proposed.yaml"
    proposed.write_text(yaml.safe_dump({"format": 2, "models": [row("passed", starts_off=True)]}), encoding="utf-8")
    assert cli.main(["models", "--check", str(proposed)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["marks"] == [f"the mark would switch off passed. {COUNTED}"]


# Each entry spoils a file of its own, so a message can be traced to it: what is written, and the key to be named.
FAULTY = {
    "format": ({"format": 2}, "format"),
    "identity": ({"id": "marker"}, "id"),
    "nameless": ({"name": None}, "name"),
    "providers": ({"model_providers": "marker"}, "model_providers"),
    "makers": ({"makers": [7]}, "makers"),
    "runs": ({"runs": ["marker"]}, "runs"),
    "search": ({"web_search": ["mar ker"]}, "web_search"),
    "read": ({"read": "marker"}, "read"),
    "sources": ({"sources": ["http://marker.test"]}, "sources"),
    "based": ({"facts": {"based_in": "marker"}}, "facts.based_in"),
    "owner": ({"facts": {"owner_in": "XX"}}, "facts.owner_in"),
    "handles": ({"facts": {"handles_in": {"places": ["marker"]}}}, "facts.handles_in"),
    "trains": ({"facts": {"trains": "marker"}}, "facts.trains"),
    "note": ({"facts": {"trains_note": "marker"}}, "facts.trains_note"),
    "through": ({"through": {"relay": {"trains": "marker"}}}, "through.relay.trains"),
}


def faulty_companies(root: Path) -> None:
    for stem, (change, _) in FAULTY.items():
        record = {"format": 1, "id": stem, "name": stem.title(), **change}
        put(root, f"companies/{stem}.json", {name: value for name, value in record.items() if value is not None})


def assert_each_fault_is_named(lines: list[str]) -> None:
    for stem, (_, field) in FAULTY.items():
        assert any(line.startswith(f"models/companies/{stem}.json: {field}") for line in lines), (stem, field)
    assert not any("marker" in line.lower() or "mar ker" in line for line in lines)


def test_each_broken_company_description_is_pointed_out_by_both_commands(ready, installed, cn, capsys, monkeypatch, tmp_path):  # noqa: F811
    for root in (installed.root / "pack", tmp_path / "next"):
        write_pack(root)
        faulty_companies(root)
    installed.start()
    code, report = cn()
    assert code == 0, report
    assert_each_fault_is_named(report["companies"])
    assert_each_fault_is_named(candidate(tmp_path / "next", capsys, monkeypatch)["companies"])


def test_startup_survives_broken_company_descriptions_and_logs_where(ready, tmp_path, caplog):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from support.provider_app import build

    from deerflow.mcp.service_catalog import reset_configured_service_catalog
    from deerflow.persistence.base import Base

    root = write_pack(tmp_path / "pack")
    faulty_companies(root)
    put(root, "pack.json", {"format": 2, "revision": "r1"})
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    reset_configured_service_catalog()
    try:
        service = build(root, sessionmaker(engine))
        with caplog.at_level(logging.WARNING):
            service.startup()
    finally:
        reset_configured_service_catalog()
    assert service.started
    assert_each_fault_is_named([record.getMessage().removeprefix("connections: ") for record in caplog.records])
    # Three of the spoilt files are not loaded at all; the rest are, short of what was spoilt.
    assert set(service.model_providers.recipients) == {"rillgate-works", "fallowmere", *FAULTY} - {"format", "identity", "nameless"}


# A list spoilt in one of these ways stops a start, so only the two checks can report it.
LIST_FAULTS = {
    "starts_off": ({"starts_off": "marker"}, {}, "starts_off"),
    "good_for": ({"good_for": "marker"}, {}, "good_for"),
    "listed": ({"pricing": {"currency": "AAA", "input_per_million": 1, "output_per_million": 1, "listed": "marker"}}, {}, "pricing.listed"),
    "included": ({}, {"included": "marker"}, "included"),
    "default marked": ({"starts_off": True}, {"default": "own"}, "default"),
}


@pytest.mark.parametrize("fault", LIST_FAULTS)
def test_checking_a_new_pack_refuses_a_broken_model_list_and_says_why(ready, installed, cn, capsys, monkeypatch, tmp_path, fault):  # noqa: F811
    model, shared, field = LIST_FAULTS[fault]
    root = write_pack(tmp_path / "next")
    (root / "models/models.yaml").write_text(yaml.safe_dump({"format": 2, "models": [row("own", **model), row("passed")], **shared}), encoding="utf-8")
    found = candidate(root, capsys, monkeypatch)
    assert found["verdict"] == "attention"
    assert field in found["models_refused"] and "marker" not in found["models_refused"]


@pytest.mark.parametrize("fault", LIST_FAULTS)
def test_a_check_against_an_installed_pack_with_a_broken_list_says_why(ready, installed, cn, capsys, tmp_path, fault):  # noqa: F811
    """``cn models --check`` renders with the installed pack, whose list was broken after the start."""
    from app.connections import cli

    model, shared, field = LIST_FAULTS[fault]
    (tmp_path / "pack" / "models/models.yaml").write_text(yaml.safe_dump({"format": 2, "models": [row("own", **model), row("passed")], **shared}), encoding="utf-8")
    proposed = tmp_path / "proposed.yaml"
    proposed.write_text(yaml.safe_dump({"format": 2, "models": [row("passed")]}), encoding="utf-8")
    assert cli.main(["models", "--check", str(proposed)]) == 1
    error = json.loads(capsys.readouterr().out)["error"]
    assert field in error and "marker" not in error
