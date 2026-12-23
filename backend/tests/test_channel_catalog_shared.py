"""The provider's own Slack app in the pack: read strictly, checked, and offered by its test day."""

import json

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from support.provider_app import ADDRESS, SETTINGS, build
from support.slack_app import DAY, PERMISSIONS, guide, ready_to_sign_in, write_slack_pack

from app.connections import pack_report
from app.connections.service import build_service
from app.connections.sign_in_service import SignInServiceSettings, sign_in_service_report
from deerflow.config.app_config import AppConfig
from deerflow.config.channel_catalog import load_channels
from deerflow.mcp.service_catalog import load_service_pack
from deerflow.persistence.base import Base

NOT_OFFERED = "the provider's app is not offered"


def _pack(tmp_path, **options):
    return write_slack_pack(tmp_path / "pack", **options)


@pytest.mark.parametrize(("verified", "verification", "offered"), [(DAY, False, True), (None, False, False), (None, True, True), ("absent", True, False)])
@pytest.mark.parametrize("own", [DAY, None], ids=["own tested", "own not tested"])
def test_the_day_decides(tmp_path, verified, verification, offered, own):
    shared = "absent" if verified == "absent" else {"verified": verified}
    pack = _pack(tmp_path, shared=shared, verified=own, address=ADDRESS)
    catalog = load_channels(pack, verification)
    assert catalog.problems == []
    assert catalog.own_offered("slack") is bool(own or verification)
    if shared != "absent":
        assert (catalog.shared["slack"].verified, catalog.shared["slack"].permissions) == (verified, tuple(PERMISSIONS))

    assert catalog.shared_offered("slack") is offered
    # Offered if either of the two ways is.
    assert ("slack" in catalog.offered) is (bool(own or verification) or offered)


PUBLIC = "connection_sign_in"
LACKS = [
    ({}, {}, None),
    ({"address": None}, {}, "address missing"),
    ({"address": "not an address"}, {}, "address missing"),
    ({}, {"HARTMESH_SIGN_IN_SERVICE_ID": ""}, "ID missing"),
    ({}, {"HARTMESH_SIGN_IN_SERVICE_SECRET": "two words"}, "secret unreadable"),
    ({}, {"HARTMESH_PROVIDER_KEYS_SECRET": ""}, "HARTMESH_PROVIDER_KEYS_SECRET missing"),
    ({}, {"HARTMESH_PROVIDER_KEYS_SECRET": "short"}, "HARTMESH_PROVIDER_KEYS_SECRET unreadable"),
    ({}, {"HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS": "short"}, "HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS unreadable"),
    ({}, {"DEER_FLOW_CREDENTIALS_KEY": "short"}, "DEER_FLOW_CREDENTIALS_KEY unreadable"),
    ({}, {PUBLIC: {"public_base_url": "https://localhost"}}, "HARTMESH_PUBLIC_HOST is not a public host name"),
    ({}, {"database": {"backend": "memory"}}, "the database is neither PostgreSQL nor SQLite"),
]


@pytest.mark.parametrize(("pack", "installation", "lack"), LACKS, ids=[lack or "nothing" for *_, lack in LACKS])
def test_so_does_everything_that_adding_it_needs(tmp_path, monkeypatch, pack, installation, lack):
    """Without one of them the app cannot be added, so nothing counts as offered, and the operator reads which."""
    variables = {name: value for name, value in installation.items() if isinstance(value, str)}
    monkeypatch.setenv("DEER_FLOW_CREDENTIALS_KEY", "")
    monkeypatch.setenv("HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS", "")
    blocks = ready_to_sign_in(monkeypatch, SETTINGS | variables) | {name: value for name, value in installation.items() if name not in variables}
    path = _pack(tmp_path, **{"shared": {"verified": DAY}, "verified": None, "address": ADDRESS} | pack)
    config = AppConfig.model_validate({"sandbox": {"use": "test"}, "product_pack": {"path": str(path)}, **blocks})
    catalog = config.channel_connections._catalog
    offered = lack is None
    assert catalog.offered == ["slack"] * offered and catalog.shared_offered("slack") is offered and config.channel_connections.slack.enabled is offered
    if lack:
        assert catalog.lines()[:2] == ["chat apps: ready, 0 offered, 0 pictures", "awaiting test: slack, with a guide"]
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    service = build_service(config, sessions=sessionmaker(engine), read_extensions=lambda: {"mcpServers": {}}, catalog=load_service_pack(path))
    # What the configuration goes by and what the administrator's pages go by is one and the same.
    assert service.channels.shared_offered("slack") is offered
    [line] = [line for line in service.status()["sign_in_service"]["lines"] if line.startswith("chat app slack")]
    engine.dispose()
    assert line.endswith(f"is not offered: {lack}" if lack else "is offered (tested 2026-12-01)")


@pytest.mark.parametrize(
    ("shared", "problem"),
    [
        (None, "shared: not a JSON object"),
        (["2026-12-01"], "shared: not a JSON object"),
        ("2026-12-01", "shared: not a JSON object"),
        ({"verified": "2026-02-30"}, "shared.verified: invalid date"),
        ({"verified": "20261201"}, "shared.verified: invalid date"),
        ({"verified": ""}, "shared.verified: invalid date"),
        ({"verified": True}, "shared.verified: invalid date"),
    ],
)
def test_a_bad_value_is_one_line_and_leaves_out_only_the_providers_app(tmp_path, shared, problem):
    catalog = load_channels(_pack(tmp_path, shared=shared))
    assert catalog.problems == [f"channels.json: apps[1].{problem}, {NOT_OFFERED}"]
    assert catalog.shared == {} and not catalog.shared_offered("slack")
    assert catalog.offered == ["slack"] and catalog.days == {"slack": DAY, "discord": None} and "slack" in catalog.guides


def test_a_field_of_a_later_release_is_counted_and_ignored(tmp_path):
    catalog = load_channels(_pack(tmp_path, shared={"verified": DAY, "later": 1}))
    assert catalog.problems == ["channels.json: apps[1].shared: unknown fields ignored"]
    assert catalog.shared["slack"].verified == DAY


def test_only_slack_has_an_app_of_the_provider(tmp_path):
    pack = _pack(tmp_path)
    file = pack / "channels/channels.json"
    document = json.loads(file.read_text())
    document["apps"][1]["shared"] = {"verified": DAY}
    file.write_text(json.dumps(document))
    catalog = load_channels(pack)
    assert catalog.problems == ["channels.json: apps[2].unknown fields ignored"]
    assert catalog.shared == {} and catalog.offered == ["slack"]


def _scopes(value):
    return guide() | {"settings": {"oauth_config": {"scopes": {"bot": value}}}}


@pytest.mark.parametrize(
    "slack_guide",
    [
        {name: value for name, value in guide().items() if name != "settings"},
        guide() | {"settings": {}},
        guide() | {"settings": {"oauth_config": []}},
        guide() | {"settings": {"oauth_config": {"scopes": {"user": PERMISSIONS}}}},
        _scopes([]),
        _scopes("chat:write"),
        _scopes(["chat:write", 1]),
        _scopes(["chat:write", ""]),
        _scopes(["chat:write im:history"]),
        _scopes(["chat:write,im:history"]),
    ],
    ids=["no settings", "empty settings", "a list on the way", "no bot", "none", "not a list", "a number", "an empty one", "a space", "a comma"],
)
def test_without_permissions_the_providers_app_is_not_offered(tmp_path, slack_guide):
    catalog = load_channels(_pack(tmp_path, shared={"verified": DAY}, slack_guide=slack_guide))
    assert catalog.problems == [f"channels/slack.json: settings.oauth_config.scopes.bot: no usable list of permissions, {NOT_OFFERED}"]
    assert catalog.shared["slack"].permissions == () and not catalog.shared_offered("slack")
    assert catalog.offered == ["slack"]


def test_a_pack_without_the_providers_app_is_not_asked_for_permissions(tmp_path):
    assert load_channels(_pack(tmp_path, slack_guide=_scopes([]))).problems == []


@pytest.mark.parametrize(
    ("slack_guide", "problem"),
    [
        (guide() | {"format": 2}, "format: format is not one this release reads, the file is not used"),
        (guide() | {"settings": []}, "settings: not a JSON object, not shown"),
    ],
    ids=["the whole guide", "its settings"],
)
def test_a_dropped_guide_says_what_that_means_for_the_providers_app(tmp_path, slack_guide, problem):
    pack = _pack(tmp_path, shared={"verified": DAY}, slack_guide=slack_guide)
    catalog = load_channels(pack)
    consequence = f"settings.oauth_config.scopes.bot: no usable list of permissions, {NOT_OFFERED}"
    assert [line for line in catalog.problems if line.startswith("channels/slack.json: ")] == [f"channels/slack.json: {line}" for line in (problem, consequence)]
    assert catalog.shared["slack"].permissions == ()
    assert _report(pack)["lines"][-1].endswith("no usable list of permissions")


def test_a_permission_named_twice_is_asked_for_once(tmp_path):
    catalog = load_channels(_pack(tmp_path, shared={"verified": DAY}, slack_guide=_scopes(["im:history", "chat:write", "im:history"])))
    assert catalog.shared["slack"].permissions == ("im:history", "chat:write")


LEFT_OUT = "chat app slack: the pack has the provider's app, left out for a fault that cn pack names"


@pytest.mark.parametrize(
    "options",
    [{"shared": {"verified": "2026-13-01"}}, {"shared": []}, {"shared": {"verified": DAY}, "verified": "2026-13-01"}],
    ids=["a bad date", "no object", "a bad date of the company's own app"],
)
def test_an_app_that_was_left_out_is_not_said_to_be_missing_from_the_pack(tmp_path, capsys, options):
    pack = _pack(tmp_path, address=ADDRESS, **options)
    report = _report(pack)
    assert report["lines"][1:] == [LEFT_OUT] and "chat_apps" not in report
    pack_report.main([str(pack)])
    assert LEFT_OUT in capsys.readouterr().out.splitlines()


def test_a_pack_without_the_entry_reads_as_it_did(tmp_path):
    assert _report(_pack(tmp_path, address=ADDRESS))["lines"][1:] == ["sign-in service: the pack has no app of the provider"]


@pytest.mark.parametrize("now", ["absent", {"verified": "2026-13-01"}], ids=["gone", "unusable"])
def test_the_offline_report_names_a_removed_app(tmp_path, capsys, now):
    before = write_slack_pack(tmp_path / "before", shared={"verified": DAY})
    pack_report.main([str(_pack(tmp_path, shared=now)), "--previous", str(before)])
    assert "removed: chat app slack: the provider's app" in capsys.readouterr().out.splitlines()
    pack_report.main([str(before), "--previous", str(before)])
    assert not [line for line in capsys.readouterr().out.splitlines() if line.startswith("removed:")]


def test_an_app_offered_only_as_the_providers_is_not_listed_as_merely_awaiting(tmp_path):
    lines = load_channels(_pack(tmp_path, shared={"verified": DAY}, verified=None, address=ADDRESS)).lines()
    assert lines[0] == "chat apps: ready, 1 offered, 0 pictures"
    assert "offered: slack: the provider's app only, with a guide" in lines and "awaiting test: slack, with a guide" not in lines


def _report(pack, settings=SETTINGS, verification=False):
    return sign_in_service_report(load_service_pack(pack), SignInServiceSettings.from_environ(settings), channels=load_channels(pack, verification))


@pytest.mark.parametrize(
    ("verified", "verification", "address", "missing", "permissions", "line", "offered"),
    [
        (DAY, False, ADDRESS, None, PERMISSIONS, f"is offered (tested {DAY})", True),
        (None, True, ADDRESS, None, PERMISSIONS, "is offered (not tested yet)", True),
        (None, False, ADDRESS, None, PERMISSIONS, "is not offered until tested", False),
        (DAY, False, ADDRESS, "HARTMESH_SIGN_IN_SERVICE_ID", PERMISSIONS, f"(tested {DAY}) is not offered: ID missing", False),
        (DAY, False, ADDRESS, None, [], f"(tested {DAY}) is not offered: no usable list of permissions", False),
        (DAY, False, None, "HARTMESH_SIGN_IN_SERVICE_SECRET", [], f"(tested {DAY}) is not offered: address missing, secret missing, no usable list of permissions", False),
    ],
)
def test_the_operator_reads_whether_it_is_offered_and_what_is_missing(tmp_path, verified, verification, address, missing, permissions, line, offered):
    pack = _pack(tmp_path, shared={"verified": verified}, address=address, slack_guide=guide(permissions))
    report = _report(pack, {name: value for name, value in SETTINGS.items() if name != missing}, verification)
    # The pack's connections have no app of the provider here, and the report does not say that it has none at all.
    assert report["lines"][1:] == [f"chat app slack: the provider's app {line}"]
    assert report["apps"] == [] and report["chat_apps"] == [{"app": "slack", "verified": verified, "offered": offered}]


def test_status_and_pack_say_it_also_of_a_candidate(tmp_path, caplog):
    engine = create_engine(f"sqlite:///{tmp_path / 'connections.db'}")
    event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA synchronous=OFF").close())
    Base.metadata.create_all(engine)
    service = build(_pack(tmp_path), sessionmaker(engine))
    with caplog.at_level("INFO", logger="app.connections"):
        service.startup()
    assert "sign_in_service" not in service.status() and "sign_in_service" not in service.pack()
    candidate = load_service_pack(write_slack_pack(tmp_path / "candidate", shared={"verified": DAY}, address=ADDRESS))
    assert service.pack(candidate)["sign_in_service"]["chat_apps"] == [{"app": "slack", "verified": DAY, "offered": False}]
    engine.dispose()


@pytest.mark.parametrize(("permissions", "tail"), [(PERMISSIONS, ""), ([], "; no usable list of permissions")])
def test_the_offline_report_names_it(tmp_path, capsys, monkeypatch, permissions, tail):
    monkeypatch.delenv("HARTMESH_CHANNEL_VERIFY", raising=False)
    pack = _pack(tmp_path, shared={"verified": DAY}, slack_guide=guide(permissions))
    pack_report.main([str(pack)])
    lines = capsys.readouterr().out.splitlines()
    assert "sign-in service: address missing" in lines
    assert f"chat app slack: the provider's app: tested {DAY}{tail}" in lines
    pack_report.main([str(write_slack_pack(tmp_path / "plain"))])
    assert not [line for line in capsys.readouterr().out.splitlines() if "sign-in service" in line or "provider's app" in line]
