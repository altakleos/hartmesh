"""Reading a chat app's guide from the pack, and what each caller of the routes receives."""

import copy
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs, urlsplit

import pytest

from deerflow.config.channel_catalog import load_channels

EXAMPLE = Path(__file__).resolve().parents[2] / "deploy/compose/examples/product/channels"


def both(text):
    return {"en": text, "zh": f"{text} zh"}


GUIDE = {
    "format": 1,
    "intro": both("Give **{product}** two keys of {app} from {provider}."),
    "steps": [
        {
            "title": both("Make it"),
            "text": both("A made-up sentence."),
            "link": {"label": both("Go there"), "url": "https://chat.example.com/new?settings={settings}"},
            "do": [both("First"), both("Second")],
            "note": both("A quiet remark."),
            "paste": {"label": both("Empty there?"), "text": both("Copy them for {product}.")},
        },
        {"title": both("One key"), "do": [both("Fetch it")], "key": "app_token"},
        {"title": both("Another key"), "do": [both("Fetch it")], "note": both("Perhaps wait."), "key": "bot_token"},
    ],
    "settings": {"name": "{product}", "list": [both("Write to {bot}."), 3, True, None]},
    "keys": {"app_token": {"begins": "aa-", "again": both("Look left.")}, "bot_token": {"begins": "bb-", "again": both("Look right.")}},
    "refusals": {reason: both(f"Said {reason}.") for reason in ("bot-token-refused", "app-token-refused", "app-token-scope", "no-connection", "link-disabled")},
    "open": "https://chat.example.com/go?app={app_id}&team={team}&bot={bot_user}",
    "find": both("look up {bot}"),
    "channel": {"title": both("In a room"), "text": both("Invite @{bot}.")},
}


def write_pack(root, guide=GUIDE):
    shutil.copytree(EXAMPLE, root / "channels")
    if guide is not None:
        (root / "channels/slack.json").write_text(guide if isinstance(guide, str) else json.dumps(guide), encoding="utf-8")
    return root


VALUES = {"product": 'Müller & "Söhne" {app}', "app": "Slack", "provider": "Example Host", "bot": "helper"}


def rendered(root, values=VALUES):
    return load_channels(root).guides["slack"].render(values)


def test_complete_file(tmp_path):
    catalog = load_channels(write_pack(tmp_path))
    assert catalog.problems == []
    assert "offered: slack: 2026-12-01, with a guide" in catalog.lines()
    assert "awaiting test: discord, no guide" in catalog.lines()
    guide = catalog.guides["slack"].render(VALUES)
    product = VALUES["product"]
    assert guide.intro.en == f"Give **{product}** two keys of Slack from Example Host."
    assert guide.intro.zh.endswith("Example Host. zh")
    first, second, third = guide.steps
    assert (first.title.en, first.text.en, [item.en for item in first.do], first.note.en) == ("Make it", "A made-up sentence.", ["First", "Second"], "A quiet remark.")
    assert first.link.label.en == "Go there"
    assert first.paste.text.en == f"Copy them for {product}."
    assert (second.key, third.key) == ("app_token", "bot_token")
    assert guide.keys["app_token"].begins == "aa-" and guide.keys["bot_token"].again.en == "Look right."
    assert set(guide.refusals) == set(GUIDE["refusals"])
    assert guide.channel.text.en == "Invite @helper."

    # The settings arrive in the link as they are copied: same JSON, texts filled.
    expected = {"name": product, "list": [{"en": "Write to helper.", "zh": "Write to helper. zh"}, 3, True, None]}
    (sent,) = parse_qs(urlsplit(first.link.url).query, strict_parsing=True)["settings"]
    assert json.loads(sent) == expected == json.loads(first.paste.settings)
    assert "\n" in first.paste.settings and "Müller" in first.paste.settings

    learned = {"team": "T 1&", "bot_user": "U/2", "app_id": "A3"}
    assert catalog.open_link("slack", learned) == "https://chat.example.com/go?app=A3&team=T%201%26&bot=U%2F2"
    for missing in learned:
        assert catalog.open_link("slack", {**learned, missing: None}) is None
    assert catalog.find_text("slack", VALUES).en == "look up helper"


def test_no_file(tmp_path):
    catalog = load_channels(write_pack(tmp_path, None))
    assert catalog.guides == {} and catalog.problems == []
    assert "offered: slack: 2026-12-01, no guide" in catalog.lines()


def test_own_program_scheme_and_unneeded_values(tmp_path):
    catalog = load_channels(write_pack(tmp_path, {**GUIDE, "open": "slack://app?team={team}"}))
    assert catalog.problems == []
    assert catalog.open_link("slack", {"team": "T1", "bot_user": None, "app_id": None}) == "slack://app?team=T1"


def _set(path, value):
    def change(guide):
        *parents, last = path
        for key in parents:
            guide = guide[key]
        if value is DROP:
            del guide[last]
        else:
            guide[last] = value

    return change


DROP = object()


def _gone(*path):
    def check(guide):
        value = guide.model_dump()
        for key in path:
            value = value[key]
        assert not value
        assert guide.steps[1].key == "app_token"  # The rest is shown.

    return check


# change, the named field, what is shown instead (None: the whole file is not used)
FAULTS = {
    "placeholder": (_set(("intro", "en"), "Hello {stranger}"), "intro.en: unknown placeholder", _gone("intro")),
    "brace": (_set(("intro", "zh"), "Hello {"), "intro.zh: unknown placeholder", _gone("intro")),
    "html": (_set(("steps", 0, "text", "en"), "A <b>word</b>"), "steps[1].text: markup is not shown", _gone("steps", 0, "text")),
    "language": (_set(("steps", 0, "note"), {"en": "Only one"}), "steps[1].note: both en and zh are needed", _gone("steps", 0, "note")),
    "bold": (_set(("steps", 0, "note", "en"), "**open"), "steps[1].note.en: unbalanced bold mark", _gone("steps", 0, "note")),
    "javascript": (_set(("steps", 0, "link", "url"), "javascript:alert(1)"), "steps[1].link.url: not an address", _gone("steps", 0, "link")),
    "http": (_set(("steps", 0, "link", "url"), "http://chat.example.com/{settings}"), "steps[1].link.url: not an address", _gone("steps", 0, "link")),
    "link-placeholder": (_set(("steps", 0, "link", "url"), "https://chat.example.com/?a={secret}"), "steps[1].link.url: not an address", _gone("steps", 0, "link")),
    "host": (_set(("steps", 0, "link", "url"), "https://{settings}.example.com/"), "steps[1].link.url: not an address", _gone("steps", 0, "link")),
    "open-scheme": (_set(("open",), "discord://app?team={team}"), "open: not an address", None),
    "open-http": (_set(("open",), "http://chat.example.com/{team}"), "open: not an address", None),
    "open-placeholder": (_set(("open",), "https://chat.example.com/{settings}"), "open: not an address", None),
    "paste": (_set(("steps", 0, "link", "url"), "https://chat.example.com/new"), "steps[1].paste: only a link with {settings}", _gone("steps", 0, "paste")),
    "settings": (_set(("settings",), {"name": "{stranger}"}), "settings: unknown placeholder", _gone("steps", 0, "paste")),
    "no-settings": (_set(("settings",), DROP), "steps[1].link.url: {settings} without settings", _gone("steps", 0, "link")),
    "empty-do": (_set(("steps", 0, "do"), []), "steps[1].do: needs one to eight texts", _gone("steps", 0, "do")),
    "nine": (_set(("steps", 0, "do"), [both("Again")] * 9), "steps[1].do: needs one to eight texts", _gone("steps", 0, "do")),
    "key": (_set(("steps", 0, "key"), "private-value"), "steps[1].key: names no field of this app", _gone("steps", 0, "key")),
    "key-twice": (_set(("steps", 0, "key"), "app_token"), "steps[2].key: already in an earlier step", lambda guide: None if [step.key for step in guide.steps] == ["app_token", None, "bot_token"] else pytest.fail("repeated key shown")),
    "keys": (_set(("keys", "private-value"), {"begins": "x"}), "keys: names no field of this app", None),
    "begins": (_set(("keys", "app_token", "begins"), "a b"), "keys.app_token.begins: not the start of a key", _gone("keys", "app_token", "begins")),
    "reason": (_set(("refusals", "private-value"), both("x")), "refusals: a reason this release does not know", None),
    "channel": (_set(("channel", "title"), DROP), "channel.title: both en and zh are needed", _gone("channel")),
    "unknown": (_set(("private-value",), 1), "1 field this release does not know was ignored", None),
}


@pytest.mark.parametrize("name", FAULTS)
def test_a_fault_costs_the_field(tmp_path, name):
    change, line, check = FAULTS[name]
    guide = copy.deepcopy(GUIDE)
    change(guide)
    catalog = load_channels(write_pack(tmp_path, guide))
    assert len(catalog.problems) == 1, catalog.problems
    assert catalog.problems[0].startswith("channels/slack.json: ") and line in catalog.problems[0]
    assert "private-value" not in str(catalog.lines()) and "stranger" not in str(catalog.lines())
    assert catalog.offered == ["slack"]
    shown = catalog.guides["slack"].render(VALUES)
    assert [step.title.en for step in shown.steps] == ["Make it", "One key", "Another key"]
    assert bool(catalog.open_link("slack", {"team": "T", "bot_user": "U", "app_id": "A"})) is not name.startswith("open")
    if check:
        check(shown)


@pytest.mark.parametrize(
    "name",
    ["not-json", "too-large", "link-out", "twice", "format", "steps", "thirteen", "title", "empty-step", "only-do", "array"],
)
def test_a_fault_that_costs_the_file(tmp_path, name):
    guide = copy.deepcopy(GUIDE)
    if name == "format":
        guide["format"] = 2
    if name == "steps":
        guide["steps"] = []
    if name == "thirteen":
        guide["steps"] = [guide["steps"][1]] * 13
    if name == "title":
        del guide["steps"][0]["title"]
    if name == "empty-step":
        guide["steps"][0] = {"title": both("Nothing under it")}
    if name == "only-do":
        guide["steps"][1]["do"] = []
    root = write_pack(tmp_path / "pack", guide)
    file = root / "channels/slack.json"
    if name == "not-json":
        file.write_text("{private-value", encoding="utf-8")
    if name == "array":
        file.write_text("[]", encoding="utf-8")
    if name == "twice":
        file.write_text('{"format":1,"format":1}', encoding="utf-8")
    if name == "too-large":
        file.write_text(json.dumps(GUIDE) + " " * 65536, encoding="utf-8")
    if name == "link-out":
        outside = tmp_path / "outside.json"
        outside.write_text(json.dumps(GUIDE), encoding="utf-8")
        file.unlink()
        file.symlink_to(outside)
    catalog = load_channels(root)
    assert catalog.guides == {} and catalog.offered == ["slack"] and catalog.pictures
    assert catalog.problems[-1].startswith("channels/slack.json: ") and catalog.problems[-1].endswith("the file is not used")
    assert "private-value" not in str(catalog.lines())
    assert "offered: slack: 2026-12-01, no guide" in catalog.lines()
    assert catalog.open_link("slack", {"team": "T", "bot_user": "U", "app_id": "A"}) is None


def test_an_unlisted_guide_is_named_and_ignored(tmp_path):
    root = write_pack(tmp_path)
    (root / "channels/qq.json").write_text(json.dumps(GUIDE), encoding="utf-8")
    (root / "channels/A name of its own.json").write_text("{}", encoding="utf-8")
    catalog = load_channels(root)
    assert catalog.problems == ["channels/: 1 file named like no app, not used", "channels/qq.json: app not listed by channels.json, not used"]
    assert list(catalog.guides) == ["slack"]


def test_a_pipe_does_not_hold_the_start(tmp_path):
    root = write_pack(tmp_path, None)
    os.mkfifo(root / "channels/slack.json")
    catalog = load_channels(root)
    assert catalog.offered == ["slack"] and catalog.problems[0].endswith("the file is not used")


def test_field_names_are_the_routes():
    from app.gateway.routers.channel_connections import _CREDENTIAL_FIELDS
    from deerflow.config.channel_catalog import SUPPORTED
    from deerflow.config.channel_guide import FIELDS

    assert FIELDS == {name: tuple(field["name"] for field in _CREDENTIAL_FIELDS[name]) for name in SUPPORTED}


def test_routes(tmp_path, monkeypatch):
    import anyio
    from fastapi.testclient import TestClient
    from test_channel_connections_router import _make_app, _make_repo, _non_admin_user, _user

    from app.channels.runtime_config_store import ChannelRuntimeConfigStore
    from deerflow.config.app_config import AppConfig, reset_app_config, set_app_config
    from deerflow.persistence.engine import close_engine

    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "0")
    root = write_pack(tmp_path)
    repo = anyio.run(_make_repo, root)
    store = ChannelRuntimeConfigStore(root / "store.json")
    config = AppConfig.model_validate({"sandbox": {"use": "test"}, "product_pack": {"path": str(root)}, "ui": {"product_name": "Sample Product"}})
    set_app_config(config)

    def client(user):
        return TestClient(_make_app(config.channel_connections, repo, user_factory=user, runtime_config_store=store, set_channels_config_state=False))

    def row(c):
        (result,) = c.get("/api/channels/providers").json()["providers"]
        return result

    keys = {"values": {"bot_token": "bb-made-up", "app_token": "aa-made-up"}}
    try:
        with client(_non_admin_user) as c:
            # A person is not told of an app without keys, only that there is one.
            assert c.get("/api/channels/providers").json() == {"enabled": True, "providers": [], "not_set_up": True}
        with client(_user) as c:
            assert "not_set_up" not in c.get("/api/channels/providers").json()
            # Before any keys the bot goes by the product's name; nothing is learned.
            before = row(c)
            assert before["guide"]["intro"]["en"] == "Give **Sample Product** two keys of Slack from Sample Product."
            assert before["guide"]["channel"]["text"]["en"] == "Invite @Sample Product."
            assert "open" not in before and "find" not in before
            assert c.post("/api/channels/slack/runtime-config", json=keys).status_code == 200

        channel = SimpleNamespace(bot_name="helper", link_values={"team": "T1", "bot_user": "U2", "app_id": None})
        service = SimpleNamespace(
            get_channel=lambda name: channel,
            get_status=lambda: {"service_running": True, "channels": {"slack": {"running": True}}},
            manages_app=lambda name: True,
            configure_channel=AsyncMock(),
        )
        monkeypatch.setattr("app.channels.service.get_channel_service", lambda: service)
        with client(_non_admin_user) as c:
            person = row(c)
            assert "guide" not in person and "open" not in person
            assert person["find"] == {"en": "look up helper", "zh": "look up helper zh"}
            channel.link_values["app_id"] = "A3"
            assert row(c)["open"] == "https://chat.example.com/go?app=A3&team=T1&bot=U2"
            assert "guide" not in row(c)
            assert "not_set_up" not in c.get("/api/channels/providers").json()
            with monkeypatch.context() as faulty:
                # A guide is rendered only for who receives it.
                faulty.setattr("deerflow.config.channel_guide.AppGuide.render", MagicMock(side_effect=ValueError))
                assert row(c)["open"]
        with client(_user) as c:
            admin = row(c)
            assert admin["open"].endswith("bot=U2") and admin["guide"]["channel"]["text"]["en"] == "Invite @helper."
            assert admin["guide"]["steps"][0]["link"]["url"].startswith("https://chat.example.com/new?settings=%7B")
    finally:
        reset_app_config()
        anyio.run(close_engine)


@pytest.mark.asyncio
async def test_slack_learns_what_open_needs(monkeypatch):
    import slack_sdk.socket_mode
    import slack_sdk.web.async_client

    from app.channels.message_bus import MessageBus
    from app.channels.slack import SlackChannel

    class Socket:
        def __init__(self, **kwargs):
            self.message_listeners = []
            self.socket_mode_request_listeners = []
            self.on_close_listeners = []

        def connect(self):
            pass

        def close(self):
            pass

        def is_connected(self):
            return True

    web = SimpleNamespace(
        auth_test=AsyncMock(return_value={"user_id": "U2", "user": "helper", "team_id": "T1"}),
        apps_connections_open=AsyncMock(return_value={"url": "wss://example.invalid"}),
    )
    monkeypatch.setattr(slack_sdk.web.async_client, "AsyncWebClient", lambda **kwargs: web)
    monkeypatch.setattr(slack_sdk.socket_mode, "SocketModeClient", Socket)
    channel = SlackChannel(MessageBus(), {"bot_token": "bb-made-up", "app_token": "aa-made-up", "catalog_login": True, "web_client_factory": lambda **kwargs: MagicMock()})
    assert channel.link_values == {"team": None, "bot_user": None, "app_id": None}
    try:
        await channel.start()
        await channel.wait_for_start()
        assert channel.link_values == {"team": "T1", "bot_user": "U2", "app_id": None}
        (listener,) = channel._socket_client.message_listeners
        listener(channel._socket_client, {"type": "events_api"}, "{}")
        listener(channel._socket_client, {"type": "hello", "connection_info": "odd"}, "{}")
        assert channel.link_values["app_id"] is None
        listener(channel._socket_client, {"type": "hello", "connection_info": {"app_id": "A3"}}, "{}")
        assert channel.link_values["app_id"] == "A3"
    finally:
        await channel.stop()


def _deep(levels):
    node = "x"
    for _ in range(levels):
        node = [node]
    return node


@pytest.mark.parametrize(
    "settings,rule",
    [
        ('{"n": "\\ud800"}', "a text that cannot be encoded"),
        ('{"\\ud800": "x"}', "a text that cannot be encoded"),
        ('{"n": 1e999}', "a number that is not finite"),
        ('{"n": [-1e999]}', "a number that is not finite"),
        (json.dumps({"n": _deep(2500)}), "nested more than 20 deep"),
        ('{"{product}": "x"}', "unknown placeholder"),
        ('{"a": {"{stranger}": "x"}}', "unknown placeholder"),
    ],
    ids=["surrogate", "surrogate-name", "infinity", "negative-infinity", "deep", "placeholder-name", "unknown-name"],
)
def test_settings_that_cannot_be_served_are_left_out(tmp_path, settings, rule):
    text = json.dumps({**GUIDE, "settings": "HERE"}).replace('"HERE"', settings)
    catalog = load_channels(write_pack(tmp_path, text))
    assert catalog.problems == [f"channels/slack.json: settings: {rule}, not shown"]
    first = catalog.guides["slack"].render(VALUES).steps[0]
    assert first.link is None and first.paste is None and first.do


def test_one_settings_in_a_link(tmp_path):
    guide = copy.deepcopy(GUIDE)
    guide["steps"][0]["link"]["url"] = "https://chat.example.com/?a={settings}&b={settings}"
    catalog = load_channels(write_pack(tmp_path, guide))
    assert catalog.problems == ["channels/slack.json: steps[1].link.url: {settings} more than once, not shown"]


@pytest.mark.parametrize("repeats,fits", [(7, True), (30, False)])
def test_a_link_too_long_to_open_is_left_out_and_the_copy_stays(tmp_path, repeats, fits):
    # Measured with the longest names, so the short ones of an installation cannot hide it.
    catalog = load_channels(write_pack(tmp_path, {**GUIDE, "settings": {"name": ["{product}"] * repeats}}))
    longest = {"product": "\U0001f600" * 40, "app": "\U0001f600" * 90, "provider": "\U0001f600" * 90, "bot": "\U0001f600" * 500}
    first = catalog.guides["slack"].render(longest).steps[0]
    assert json.loads(first.paste.settings) == {"name": [longest["product"]] * repeats}
    if fits:
        assert catalog.problems == [] and len(first.link.url) <= 8000
    else:
        assert catalog.problems == ["channels/slack.json: steps[1].link.url: longer than 8000 characters once filled, not shown"]
        assert first.link is None


def test_a_step_keeps_its_copy_when_the_long_link_was_all_it_had(tmp_path):
    guide = copy.deepcopy(GUIDE)
    guide["settings"] = {"name": "x" * 8000}
    for name in ("text", "do", "note"):
        del guide["steps"][0][name]
    catalog = load_channels(write_pack(tmp_path, guide))
    assert len(catalog.problems) == 1
    first = catalog.guides["slack"].render(VALUES).steps[0]
    assert first.link is None and first.paste.settings


def test_many_unknown_names_are_one_line(tmp_path):
    guide = copy.deepcopy(GUIDE)
    guide["keys"].update({f"odd{n}": {} for n in range(300)})
    guide["refusals"].update({f"odd{n}": both("x") for n in range(300)})
    catalog = load_channels(write_pack(tmp_path, guide))
    assert catalog.problems == [
        "channels/slack.json: keys: 300 names are no field of this app, not used",
        "channels/slack.json: refusals: 300 reasons this release does not know, not used",
    ]


def test_a_name_cannot_move_the_bold(tmp_path):
    guide = copy.deepcopy(GUIDE)
    guide["intro"] = both("**Ask** {bot} about **this**")
    guide["find"] = both("find **{bot}**")
    catalog = load_channels(write_pack(tmp_path, guide))
    values = {**VALUES, "bot": "a** x **b"}
    assert catalog.guides["slack"].render(values).intro.en == "**Ask** a∗∗ x ∗∗b about **this**"
    assert catalog.find_text("slack", values).en == "find **a∗∗ x ∗∗b**"
    # What is pasted into the service keeps the name as it is.
    assert "a** x **b" in catalog.guides["slack"].render(values).steps[0].paste.settings
