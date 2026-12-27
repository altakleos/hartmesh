"""Acts that gain a recipient need a confirmation naming it.

The companies are invented and laid over the test's own pack: each model of the
lists is run by one of its own, and all of them are bought from one more.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from support.page_answers import pages_read
from test_ai_models_routes import COLLEAGUE, KEYS, ROOT, _person, admin, app, events, gateway, rows  # noqa: F401 - fixtures
from test_company_model_keys import ADD, IDS, last
from test_company_model_keys import catalogue as catalogue
from test_company_model_keys import remote as remote

from app.gateway.provider_keys import company, model_choices
from deerflow.config import where_text_goes
from deerflow.config.app_config import get_app_config
from deerflow.config.model_provider_catalog import Maker, load_providers
from deerflow.config.recipient_catalog import Facts, Recipient
from deerflow.persistence.engine import get_session_factory

PER_MODEL = ROOT + "/where-text-goes"
ADDRESS = "https://own.example.test/v1"


@pytest.fixture
def pack(app, monkeypatch):  # noqa: F811
    """The companies, by the model each runs; ``ready`` opens the screens."""
    config, catalog = get_app_config(), load_providers(None)
    infos = config.row_infos()
    recipients = {}
    for number, info in enumerate(infos):
        recipients[f"runner-{number}"] = Recipient(f"runner-{number}", f"Runner {number}", runs=(f"{info.model_provider}:{info.model_id}",), facts=Facts(based_in="HM"))
    recipients["rillgate-works"] = Recipient("rillgate-works", "Rillgate Works", model_providers=tuple({info.model_provider for info in infos}))
    catalog = replace(catalog, recipients=recipients)
    app.state.connection_service = SimpleNamespace(model_providers=catalog)
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)
    return catalog


def give(app, pack, name, **runs):  # noqa: F811
    """Another pack: *name* runs what *runs* says."""
    app.state.connection_service.model_providers = replace(pack, recipients={**pack.recipients, name: Recipient(name, name.title(), **runs)})


def switch(client, name, on, **more):
    return client.put(ROOT + "/switch", json={"name": name, "on": on, **more})


def off(client, name):
    answer = switch(client, name, False)
    assert answer.status_code == 200, answer.text
    return answer.json()


def adds(client, name) -> list[str]:
    """The ids the page shows before *name* is switched on."""
    answer = client.get(PER_MODEL).json()
    refs = next(model for model in answer["models"] if model["name"] == name)["adds"]
    return [entry["id"] for entry in answer["companies"] if entry["ref"] in refs]


def names(companies) -> list[str | None]:
    return [entry["name"] for entry in companies]


def is_on(client, name) -> bool:
    return name in rows(client)


# ── a switch ──────────────────────────────────────────────────────────────────


def test_switching_on_is_refused_until_the_new_company_was_shown(admin, pack):  # noqa: F811
    name = rows(admin)[-1]
    number = len(rows(admin)) - 1
    gone = off(admin, name)
    assert (names(gone["gone"]), gone["added"]) == ([f"Runner {number}"], [])
    recorded = events()
    for shown in ({}, {"companies": []}, {"companies": ["company:rillgate-works", "company:somebody"]}):
        refused = switch(admin, name, True, **shown)
        assert refused.status_code == 409, refused.text
        detail = refused.json()["detail"]
        assert detail["code"] == "new_companies" and detail["message"]
        (told,) = detail["companies"]
        assert (told["id"], told["name"], told["kind"], told["based_in"]["code"], told["trains"]) == (f"company:runner-{number}", f"Runner {number}", "company", "HM", None)
        assert not is_on(admin, name) and events() == recorded
    ids = adds(admin, name)
    assert ids == [f"company:runner-{number}"]
    done = switch(admin, name, True, companies=ids).json()
    assert (done["on"], names(done["added"]), done["gone"]) == (True, [f"Runner {number}"], [])
    assert is_on(admin, name)
    pages_read("switch_refused", refused.json(), name)
    pages_read("switched_on", {**done, "at": "2026-12-01T10:00:00+00:00"}, name)
    pages_read("switched_off", {**gone, "at": "2026-12-01T10:00:00+00:00"}, name)
    # The page repeats itself, as after an answer that got lost: nothing came with it this time.
    again = switch(admin, name, True).json()
    assert (again["on"], again["added"], again["gone"]) == (True, [], [])


def test_the_refusal_is_told_in_the_readers_language(admin, pack):  # noqa: F811
    name = rows(admin)[-1]
    off(admin, name)
    told = [admin.put(ROOT + "/switch", params={"language": language}, json={"name": name, "on": True}).json()["detail"]["companies"][0]["based_in"]["name"] for language in ("en", "zh-CN")]
    assert told[0] != told[1]


def test_a_pack_that_changed_since_the_question_is_asked_about_again(admin, app, pack):  # noqa: F811
    name = rows(admin)[-1]
    info = next(info for info in get_app_config().row_infos() if info.name == name)
    off(admin, name)
    shown = adds(admin, name)
    give(app, pack, "newcomer", runs=(f"{info.model_provider}:{info.model_id}",))
    refused = switch(admin, name, True, companies=shown)
    assert refused.status_code == 409
    # Everybody the switch would bring now, for the question that takes the place of the first.
    assert sorted(names(refused.json()["detail"]["companies"])) == sorted(["Newcomer", "Runner " + shown[0].rsplit("-", 1)[1]])
    assert not is_on(admin, name)
    # One that is gone meanwhile is no reason to refuse.
    app.state.connection_service.model_providers = pack
    assert switch(admin, name, True, companies=[*shown, "company:newcomer"]).status_code == 200


def test_two_administrators_at_once(admin, app, pack, catalogue, remote):  # noqa: F811
    """The company the question calls new gets the text of another model meanwhile."""
    # The lists have too few models for it; this one brings nobody.
    assert last(admin.post(KEYS, json={**ADD, "models": IDS[1:]}))["added"] == []
    _, first, *_, second = rows(admin)
    assert first != second
    info = next(info for info in get_app_config().row_infos() if info.name == second)
    other = next(info for info in get_app_config().row_infos() if info.name == first)
    runs = tuple(f"{one.model_provider}:{one.model_id}" for one in (info, other))
    both = {key: value for key, value in pack.recipients.items() if not set(runs) & set(value.runs)}
    both["shared"] = Recipient("shared", "Shared", runs=runs)
    app.state.connection_service.model_providers = replace(pack, recipients=both)
    assert off(admin, second)["gone"] == []
    assert names(off(admin, first)["gone"]) == ["Shared"]
    shown = adds(admin, second)
    assert shown == ["company:shared"]
    asyncio.run(model_choices.switch(get_session_factory(), first, True, COLLEAGUE))
    done = switch(admin, second, True, companies=shown).json()
    assert (done["on"], done["added"]) == (True, [])


def test_what_is_no_list_of_companies_is_refused(admin, pack):  # noqa: F811
    name = rows(admin)[-1]
    off(admin, name)
    for wrong in ("company:runner-1", [1], [""], ["x" * 256], ["a\nb"], ["x"] * 201, None):
        refused = switch(admin, name, True, companies=wrong)
        assert (refused.status_code, refused.json()["detail"]["code"]) == (422, "invalid"), wrong


def test_while_closed_a_switch_is_as_released(admin, pack, monkeypatch):  # noqa: F811
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", False)
    name = rows(admin)[-1]
    assert set(off(admin, name)) == {"name", "on", "by", "at"}
    assert switch(admin, name, True, companies=[]).json()["detail"]["code"] == "invalid"
    assert set(switch(admin, name, True).json()) == {"name", "on", "by", "at"}


# ── a key ─────────────────────────────────────────────────────────────────────


# A model of the key's provider that no list and no company names.
UNNAMED = "narrow"


@pytest.fixture
def key_pack(app, pack, catalogue):  # noqa: F811
    """The key's model provider passes text on: its listed models to one company, the key's second model to another."""
    provider, infos = ADD["provider"], get_app_config().row_infos()
    providers = {name: entry.model_copy(update={"passes_on": name == provider}) for name, entry in pack.providers.items()}
    others = {name: replace(found, runs=tuple(run for run in found.runs if not run.startswith(f"{provider}:"))) for name, found in pack.recipients.items()}
    listed = tuple(f"{provider}:{info.model_id}" for info in infos if info.model_provider == provider)
    assert listed and f"{provider}:{IDS[1]}" not in listed
    recipients = {
        **others,
        "steady": Recipient("steady", "Steady", runs=listed),
        "newcomer": Recipient("newcomer", "Newcomer", runs=(f"{provider}:{IDS[1]}",), facts=Facts(based_in="BV")),
    }
    catalogue.update(providers)
    app.state.connection_service.model_providers = replace(pack, providers=providers, recipients=recipients)
    return app.state.connection_service.model_providers


def by_id(answer) -> tuple[dict, dict]:
    return {model["id"]: model for model in answer["models"]}, {entry["id"]: entry for entry in answer["companies"]}


def test_a_key_is_checked_before_it_is_kept(admin, key_pack, remote):  # noqa: F811
    before = admin.get(KEYS).json()["keys"]
    models, companies = by_id(admin.post(KEYS + "/check", json={name: value for name, value in ADD.items() if name != "models"}).json())
    assert {name: (models[name]["first"], models[name]["runs"], models[name]["adds"]) for name in (*IDS, UNNAMED)} == {
        IDS[0]: ("company:rillgate-works", ["company:steady"], []),
        IDS[1]: ("company:rillgate-works", ["company:newcomer"], ["company:newcomer"]),
        UNNAMED: ("company:rillgate-works", ["unknown:onward"], ["unknown:onward"]),
    }
    assert {name: entry["gets_text"] for name, entry in companies.items()} == {"company:rillgate-works": True, "company:steady": True, "company:newcomer": False, "unknown:onward": False}
    assert (companies["company:newcomer"]["based_in"]["code"], companies["unknown:onward"]["kind"]) == ("BV", "unknown_onward")
    # Nothing in the pack says who built them, whatever their names are.
    assert {models[name]["maker"] for name in (*IDS, UNNAMED)} == {None}

    asked = {**ADD, "models": [*IDS, UNNAMED]}
    for shown in ([], ["unknown:onward"]):
        refused = last(admin.post(KEYS, json={**asked, "companies": shown}))
        assert (refused["id"], refused["code"], sorted(entry["id"] for entry in refused["companies"])) == (None, "new_companies", ["company:newcomer", "unknown:onward"]) and refused["message"]
        # The tests before it were not in vain: the page still shows them.
        assert all(result["ok"] for result in refused["results"])
        assert admin.get(KEYS).json()["keys"] == before
    assert last(admin.post(KEYS, json=asked))["code"] == "new_companies"
    added = last(admin.post(KEYS, json={**asked, "companies": ["company:newcomer", "unknown:onward"]}))
    assert added["id"] and "code" not in added and sorted(entry["id"] for entry in added["added"]) == ["company:newcomer", "unknown:onward"]


def test_a_key_names_the_maker_only_where_it_gets_the_text(admin, app, key_pack, remote):  # noqa: F811
    maker = Maker(format=1, id="newmaker", name="Newmaker", models=[f"{ADD['provider']}:"])
    recipients = {**key_pack.recipients, "newcomer": replace(key_pack.recipients["newcomer"], makers=("newmaker",))}
    app.state.connection_service.model_providers = replace(key_pack, makers={"newmaker": maker}, recipients=recipients)
    models, _ = by_id(admin.post(KEYS + "/check", json={name: value for name, value in ADD.items() if name != "models"}).json())
    # It built both, and runs only the second.
    assert [models[name]["maker"] for name in IDS] == [None, "company:newcomer"]


def test_a_model_that_is_not_kept_brings_nobody(admin, key_pack, remote):  # noqa: F811
    """What fails its test isn't stored, so its company isn't asked about."""
    added = last(admin.post(KEYS, json={**ADD, "models": [IDS[0], "skip"]}))
    assert added["id"] and added["added"] == []


def test_a_model_ticked_later_is_checked_too(admin, key_pack, remote):  # noqa: F811
    key = last(admin.post(KEYS, json={**ADD, "models": IDS[:1]}))["id"]
    models, _ = by_id(admin.get(f"{KEYS}/{key}/choices").json())
    assert (models[IDS[0]]["adds"], models[IDS[1]]["adds"]) == ([], ["company:newcomer"])
    path = f"{KEYS}/{key}/models"
    refused = last(admin.put(path, json={"models": IDS}))
    assert (refused["code"], names(refused["companies"])) == ("new_companies", ["Newcomer"])
    pages_read("key_choices", admin.get(f"{KEYS}/{key}/choices").json(), *IDS)
    pages_read("key_refused", {**refused, "id": "key"}, *IDS)
    assert admin.get(KEYS).json()["keys"][0]["models"] == IDS[:1]
    done = last(admin.put(path, json={"models": IDS, "companies": ["company:newcomer"]}))
    assert "code" not in done and names(done["added"]) == ["Newcomer"]
    # Taking a model away brings nobody in and tests nothing.
    done = last(admin.put(path, json={"models": IDS[:1]}))
    assert (names(done["gone"]), done["added"]) == (["Newcomer"], [])


def test_a_model_somebody_switched_off_brings_nobody(admin, key_pack, remote):  # noqa: F811
    key = last(admin.post(KEYS, json={**ADD, "companies": ["company:newcomer"]}))["id"]
    name = next(row["name"] for row in admin.get(ROOT).json()["rows"] if any(asked.get("model_id") == IDS[1] for asked in row["asked"]))
    assert names(off(admin, name)["gone"]) == ["Newcomer"]
    models, _ = by_id(admin.get(f"{KEYS}/{key}/choices").json())
    assert models[IDS[1]]["adds"] == []
    # So choosing it again for the key needs no word about the company.
    path = f"{KEYS}/{key}/models"
    assert "code" not in last(admin.put(path, json={"models": IDS[:1]}))
    assert "code" not in last(admin.put(path, json={"models": IDS}))
    assert not is_on(admin, name)


def test_what_everybodys_chats_and_each_switch_say_follows_a_key_that_is_added_replaced_and_removed(admin, app, pack, catalogue, remote):  # noqa: F811
    """A key that brings a model of a company nobody gets text through yet."""
    model = f"{ADD['provider']}:{IDS[1]}"
    others = {name: replace(found, runs=tuple(run for run in found.runs if run != model)) for name, found in pack.recipients.items()}
    app.state.connection_service.model_providers = replace(pack, recipients={**others, "newcomer": Recipient("newcomer", "Newcomer", runs=(model,))})

    def everybody() -> set[str]:
        return {entry["name"] for entry in admin.get("/api/where-text-goes").json()["companies"]}

    def switches() -> dict:
        answer = admin.get(PER_MODEL).json()
        called = {entry["ref"]: entry["name"] for entry in answer["companies"]}
        return {found["name"]: ([called[ref] for ref in found["adds"]], [called[ref] for ref in found["drops"]]) for found in answer["models"]}

    before, switched = everybody(), switches()
    assert "Newcomer" not in before
    key = last(admin.post(KEYS, json={**ADD, "companies": ["company:newcomer"]}))["id"]
    added, with_key = everybody(), switches()
    assert added == before | {"Newcomer"}
    (brought,) = set(with_key) - set(switched)
    assert with_key[brought] == ([], ["Newcomer"])
    assert last(admin.put(f"{KEYS}/{key}", json={"key": "another-stand-in-key-1234"}))["replaced"] is True
    assert (everybody(), switches()) == (added, with_key)
    assert admin.delete(f"{KEYS}/{key}").status_code == 200
    assert (everybody(), switches()) == (before, switched)


def test_a_new_key_for_an_address_that_changed_is_checked_too(admin, app, key_pack, catalogue, remote):  # noqa: F811
    """No other provider sees the old key, so its models are off until there is a new one: then the text goes elsewhere."""
    key = last(admin.post(KEYS, json={**ADD, "companies": ["company:newcomer"]}))["id"]
    path = f"{KEYS}/{key}"
    # The same address: nobody new, and nothing to say.
    same = last(admin.put(path, json={"key": "another-stand-in-key-1234"}))
    assert (same["replaced"], same["added"], same["gone"]) == (True, [], [])
    catalogue[ADD["provider"]] = catalogue[ADD["provider"]].model_copy(update={"address": "https://moved.example.test/v1"})
    app.state.connection_service.model_providers = replace(key_pack, providers=dict(catalogue))
    asyncio.run(company.load(get_session_factory(), get_app_config()))
    fresh = {"key": "fresh-stand-in-key-4321"}
    before = admin.get(KEYS).json()["keys"]
    refused = last(admin.put(path, json=fresh))
    assert (refused["replaced"], refused["code"], names(refused["companies"])) == (False, "new_companies", ["Newcomer"])
    pages_read("key_not_replaced", {**refused, "id": "key"}, *IDS)
    assert admin.get(KEYS).json()["keys"] == before
    done = last(admin.put(path, json={**fresh, "companies": ["company:newcomer"]}))
    assert (done["replaced"], names(done["added"])) == (True, ["Newcomer"])
    assert admin.get(KEYS).json()["keys"][0]["address_changed"] is False


def test_an_address_of_ones_own_is_told_by_its_host_and_nothing_is_known(admin, pack, remote):  # noqa: F811
    asked = {"address": ADDRESS, "key": ADD["key"]}
    found = admin.post(KEYS + "/check", json=asked).json()
    (entry,) = found["companies"]
    assert (entry["kind"], entry["name"], entry["based_in"], entry["read"], entry["gets_text"]) == ("address", "own.example.test", None, None, False)
    assert all((model["first"], model["runs"], model["adds"]) == (entry["id"], [], [entry["id"]]) for model in found["models"])
    assert ADDRESS not in json.dumps(found["companies"])
    assert last(admin.post(KEYS, json={**asked, "models": IDS[:1]}))["code"] == "new_companies"
    key = last(admin.post(KEYS, json={**asked, "models": IDS[:1], "companies": [entry["id"]]}))["id"]
    # The same one as the stored key's.
    stored = admin.get(f"{KEYS}/{key}/choices").json()
    assert [(one["id"], one["gets_text"]) for one in stored["companies"]] == [(entry["id"], True)]


def test_while_closed_a_key_is_as_released(admin, pack, remote, monkeypatch):  # noqa: F811
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", False)
    found = admin.post(KEYS + "/check", json={name: value for name, value in ADD.items() if name != "models"}).json()
    assert set(found) == {"models", "first"} and not {"first", "runs", "adds"} & set(found["models"][0])
    assert admin.post(KEYS, json={**ADD, "companies": []}).json()["detail"]["code"] == "invalid"
    added = last(admin.post(KEYS, json=ADD))
    assert set(added) == {"id", "results"}
    assert admin.put(f"{KEYS}/{added['id']}/models", json={"models": IDS[:1], "companies": []}).json()["detail"]["code"] == "invalid"
    assert set(last(admin.put(f"{KEYS}/{added['id']}/models", json={"models": IDS[:1]}))) == {"id", "results"}
    fresh = {"key": "fresh-stand-in-key-4321"}
    assert admin.put(f"{KEYS}/{added['id']}", json={**fresh, "companies": []}).json()["detail"]["code"] == "invalid"
    assert set(last(admin.put(f"{KEYS}/{added['id']}", json=fresh))) == {"id", "replaced", "results"}
