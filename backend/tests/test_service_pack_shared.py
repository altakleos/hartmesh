"""The provider's app in the pack, the settings that go with it, and what the operator reads."""

import json
import shutil

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from support.provider_app import ADDRESS, SERVICE_ID, SERVICE_SECRET, SETTINGS, SHARED, build, write_pack

from app.connections import pack_report
from app.connections.sign_in_service import SignInServiceSettings, sign_in_service_report
from deerflow.mcp import service_catalog
from deerflow.mcp.service_catalog import load_service_pack
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow

HIDDEN = "the provider's app is not offered"


@pytest.fixture
def pack(tmp_path):
    return write_pack(tmp_path / "pack", shared=SHARED, address=ADDRESS)


def _edit(pack, name, **changes):
    path = pack / name
    path.write_text(json.dumps(json.loads(path.read_text(encoding="utf-8")) | changes), encoding="utf-8")


def _states(catalogue, environ=SETTINGS):
    return sign_in_service_report(catalogue, SignInServiceSettings.from_environ(environ))


def test_the_address_and_each_app_are_read(pack):
    catalogue = load_service_pack(pack)
    assert catalogue.sign_in_address == ADDRESS
    assert list(catalogue.shared_apps()) == ["alder", "brook", "fennel", "moss", "reed"]
    assert catalogue.shared_apps()["fennel"].model_dump() == SHARED
    assert catalogue.report.problems == ()


@pytest.mark.parametrize("address", [ADDRESS + ":8443", "https://a.sign-in.example.test"])
def test_another_origin_is_an_address_too(pack, address):
    _edit(pack, "pack.json", sign_in_service={"address": address})
    assert load_service_pack(pack).sign_in_address == address


@pytest.mark.parametrize(
    "address",
    [
        None,
        7,
        "",
        "http://sign-in.example.test",
        f"{ADDRESS}/",
        f"{ADDRESS}/path",
        f"{ADDRESS}?a=1",
        f"{ADDRESS}?",
        f"{ADDRESS}#a",
        f"{ADDRESS}:",
        "https://Sign-In.example.test",
        "https://me@sign-in.example.test",
        "https://192.0.2.7",
        "https://" + "a." * 100 + "test",
    ],
)
def test_a_bad_address_is_one_problem_and_leaves_the_pack_as_it_is(pack, address):
    services = load_service_pack(pack).entries()
    _edit(pack, "pack.json", sign_in_service={"address": address})
    catalogue = load_service_pack(pack)
    assert catalogue.sign_in_address is None
    assert catalogue.report.problems == ("product pack: pack.json: sign_in_service.address: not an HTTPS address without a path; no app of the provider is offered",)
    assert (catalogue.entries(), catalogue.report.revision) == (services, "as-before")


def test_a_sign_in_service_that_is_no_object_is_one_problem(pack):
    _edit(pack, "pack.json", sign_in_service=ADDRESS)
    assert load_service_pack(pack).report.problems == ("product pack: pack.json: sign_in_service: not a JSON object; no app of the provider is offered",)


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"verified": "2026-02-30"}, "shared.verified: not a calendar date"),
        ({"verified": "20261201"}, "shared.verified: not a calendar date"),
        ({"verified": ""}, "shared.verified: not a calendar date"),
        ({"verified": True}, "shared.verified: not a calendar date"),
        ({"trouble": None}, "shared.trouble: both en and zh are needed"),
        ({"trouble": {"en": "Only one language."}}, "shared.trouble: both en and zh are needed"),
        ({"trouble": {"en": "Ask {provider}.", "zh": "说明"}}, "shared.trouble.en: unknown placeholder or stray brace"),
        ({"trouble": {"en": "x" * 601, "zh": "说明"}}, "shared.trouble.en: longer than 600 characters"),
        ({"work_account_claim": None}, "shared.work_account_claim: not the name of a claim"),
        ({"work_account_claim": ""}, "shared.work_account_claim: not the name of a claim"),
        ({"work_account_claim": "two words"}, "shared.work_account_claim: not the name of a claim"),
    ],
)
def test_a_bad_value_hides_the_app_and_keeps_its_services(pack, changes, problem):
    before = load_service_pack(pack)
    _edit(pack, "connections/clients/fennel.json", shared=SHARED | changes)
    after = load_service_pack(pack)
    assert after.report.problems == (f"product pack: connections/clients/fennel.json: {problem}; {HIDDEN}",)
    assert "fennel" not in after.shared_apps() and "moss" in after.shared_apps()
    assert after.entries() == before.entries()
    assert after.client_display("fennel").model_copy(update={"shared": None}) == before.client_display("fennel").model_copy(update={"shared": None})


def test_an_app_that_is_no_object_or_belongs_to_no_client_set_up_by_hand_is_a_problem(pack):
    _edit(pack, "connections/clients/fennel.json", shared=["2026-12-01"])
    for key in ("larch", "hazel"):
        (pack / f"connections/clients/{key}.json").write_text(json.dumps({"client_key": key, "shared": SHARED}), encoding="utf-8")
    catalogue = load_service_pack(pack)
    assert catalogue.report.problems == (
        f"product pack: connections/clients/fennel.json: shared: not a JSON object; {HIDDEN}",
        f"product pack: connections/clients/hazel.json: shared: given for a client that is not set up by hand; {HIDDEN}",
        f"product pack: connections/clients/larch.json: shared: given for a client that is not set up by hand; {HIDDEN}",
    )
    assert not catalogue.shared_apps().keys() & {"fennel", "larch", "hazel"}


def test_a_claim_needs_the_scope_that_brings_it(pack):
    _edit(pack, "connections/services/fern-calendar.json", scopes=["fern-calendar.use"])
    catalogue = load_service_pack(pack)
    assert catalogue.report.problems == (f"product pack: connections/clients/fennel.json: shared.work_account_claim: needs the scope openid in every service of the client; {HIDDEN}",)
    assert catalogue.entry("fern-calendar") is not None
    _edit(pack, "connections/clients/fennel.json", shared={"verified": "2026-12-01"})
    assert "fennel" in load_service_pack(pack).shared_apps()


def test_a_field_of_a_later_release_is_counted_and_ignored(pack):
    _edit(pack, "pack.json", sign_in_service={"address": ADDRESS, "later": 1})
    _edit(pack, "connections/clients/fennel.json", shared=SHARED | {"later": 1})
    catalogue = load_service_pack(pack)
    assert catalogue.sign_in_address and "fennel" in catalogue.shared_apps()
    assert catalogue.report.problems == (
        "product pack: pack.json: sign_in_service: 1 field this release does not know was ignored",
        "product pack: connections/clients/fennel.json: shared: 1 field this release does not know was ignored",
    )


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, ("set", "set")),
        ({"HARTMESH_SIGN_IN_SERVICE_ID": " \n"}, ("missing", "set")),
        ({"HARTMESH_SIGN_IN_SERVICE_ID": "a:b"}, ("unreadable", "set")),
        ({"HARTMESH_SIGN_IN_SERVICE_ID": "x" * 256}, ("unreadable", "set")),
        ({"HARTMESH_SIGN_IN_SERVICE_SECRET": ""}, ("set", "missing")),
        ({"HARTMESH_SIGN_IN_SERVICE_SECRET": "two\nlines"}, ("set", "unreadable")),
        ({"HARTMESH_SIGN_IN_SERVICE_SECRET": "x" * 1001}, ("set", "unreadable")),
    ],
)
def test_the_settings_are_read_from_the_installation_and_never_shown(changes, expected):
    settings = SignInServiceSettings.from_environ(SETTINGS | changes)
    assert (settings.id_state, settings.secret_state) == expected
    assert (settings.client_id is None, settings.client_secret is None) == tuple(state != "set" for state in expected)
    assert SERVICE_ID not in repr(settings) and SERVICE_SECRET not in repr(settings)


def test_no_app_is_offered_by_this_release(pack):
    report = _states(load_service_pack(pack, verification=True))
    assert report["lines"][:2] == [
        f"sign-in service: address {ADDRESS}, ID set, secret set",
        "alder: the pack has the provider's app (tested 2026-12-01); this release does not offer it",
    ]
    assert not any(app["offered"] for app in report["apps"])


@pytest.mark.parametrize(
    ("missing", "verified", "verification", "line"),
    [
        (None, "2026-12-01", False, "the provider's app is offered (tested 2026-12-01)"),
        (None, None, False, "the provider's app is not offered until tested"),
        (None, None, True, "the provider's app is offered (not tested yet)"),
        ("address", "2026-12-01", True, "the provider's app (tested 2026-12-01) is not offered: address missing"),
        ("HARTMESH_SIGN_IN_SERVICE_ID", "2026-12-01", True, "the provider's app (tested 2026-12-01) is not offered: ID missing"),
        ("HARTMESH_SIGN_IN_SERVICE_SECRET", "2026-12-01", True, "the provider's app (tested 2026-12-01) is not offered: secret missing"),
    ],
)
def test_the_day_the_address_and_both_settings_decide_once_it_is_open(tmp_path, monkeypatch, missing, verified, verification, line):
    monkeypatch.setattr(service_catalog, "PROVIDER_APPS_READY", True)
    pack = write_pack(tmp_path / "pack", shared={**SHARED, "verified": verified}, address=None if missing == "address" else ADDRESS)
    report = _states(load_service_pack(pack, verification=verification), {name: value for name, value in SETTINGS.items() if name != missing})
    assert report["lines"][1] == f"alder: {line}"
    assert {app["offered"] for app in report["apps"]} == {"is offered" in line}


def test_the_operator_reads_what_is_there_and_no_value(pack, tmp_path, caplog):
    """The start lines, ``cn status`` and ``cn pack`` say the same, also about a candidate pack."""
    engine = create_engine(f"sqlite:///{tmp_path / 'connections.db'}")
    for row in (ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow):
        row.__table__.create(engine)
    service = build(pack, sessionmaker(engine), settings=SETTINGS | {"HARTMESH_SIGN_IN_SERVICE_SECRET": ""})
    with caplog.at_level("INFO", logger="app.connections"):
        service.startup()
    status, listed = service.status()["sign_in_service"], service.pack()["sign_in_service"]
    assert status == listed
    assert (status["address"], status["id"], status["secret"]) == (ADDRESS, "set", "missing")
    assert [f"connections: {line}" for line in status["lines"]] == [message for message in caplog.messages if "sign-in service" in message or "provider's app" in message]
    assert SERVICE_ID not in caplog.text + json.dumps([service.status(), service.pack()])
    candidate = load_service_pack(write_pack(tmp_path / "candidate"))
    assert service.pack(candidate)["sign_in_service"]["lines"] == ["sign-in service: address missing, ID set, secret missing", "sign-in service: the pack has no app of the provider"]
    engine.dispose()


def test_the_offline_report_names_the_address_and_what_changed(pack, tmp_path, capsys):
    """The digest does not cover ``pack.json``, so a moved address would otherwise go unseen."""
    before = shutil.copytree(pack, tmp_path / "before")
    _edit(pack, "pack.json", sign_in_service={"address": "https://moved.example.test"})
    _edit(pack, "connections/clients/moss.json", shared=None)
    pack_report.main([str(pack), "--previous", str(before)])
    lines = capsys.readouterr().out.splitlines()
    assert "sign-in service: address https://moved.example.test" in lines
    assert "fennel: the provider's app: tested 2026-12-01; this release does not offer it" in lines
    assert f"changed: sign-in service address: {ADDRESS} to https://moved.example.test" in lines
    assert "removed: moss: the provider's app" in lines


def test_the_offline_report_follows_the_constant(pack, monkeypatch, capsys):
    monkeypatch.setattr(service_catalog, "PROVIDER_APPS_READY", True)
    pack_report.main([str(pack)])
    assert "fennel: the provider's app: tested 2026-12-01" in capsys.readouterr().out.splitlines()
