"""Which key is wrong, or why the service refused, with A made-up Slack."""

import asyncio
import logging
import threading
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from slack_sdk.errors import SlackApiError
from test_channel_guides import GUIDE, write_pack

from app.channels.catalog import CHANNEL_DEFINITIONS
from app.channels.runtime_config_store import ChannelRuntimeConfigStore
from app.channels.service import ChannelService
from app.gateway.routers import channel_connections as router
from deerflow.config.channel_catalog import load_channels
from deerflow.config.channel_connections_config import ChannelConnectionsConfig

pytestmark = pytest.mark.asyncio

BOT, APP = "bb-made-up-old", "aa-made-up-old"
NEW_BOT, NEW_APP = "bb-made-up-new", "aa-made-up-new"
ROTATING = "xx.aa-made-up-rotating"
SECRETS = (BOT, APP, NEW_BOT, NEW_APP, ROTATING, "zz-made-up-else")


def _config(tmp_path, guide=GUIDE):
    config = ChannelConnectionsConfig.model_validate({"enabled": True, "slack": {"enabled": True}})
    if guide is not None:
        config._catalog = load_channels(write_pack(tmp_path, guide))
    return config


@pytest.fixture
def route(monkeypatch, tmp_path):
    """Save keys through the route; record what reaches the service and the store."""
    applied = AsyncMock(return_value="saved")
    monkeypatch.setattr(router, "_apply_runtime_channel_config", applied)
    monkeypatch.setattr(router, "_get_channels_config", AsyncMock(return_value={"slack": {"enabled": True, "bot_token": BOT, "app_token": APP}}))

    async def save(values, guide=GUIDE):
        config = _config(tmp_path / str(len(list(tmp_path.iterdir()))), guide)
        monkeypatch.setattr(router, "_get_channel_connections_config", AsyncMock(return_value=config))
        return await router._configure_channel_provider_runtime("slack", router.ChannelRuntimeConfigRequest(values=values), SimpleNamespace())

    save.applied = applied
    return save


@pytest.mark.parametrize(
    ("bot", "app", "code", "fields"),
    [
        (NEW_APP, NEW_BOT, "keys-swapped", ["bot_token", "app_token"]),
        (f" {NEW_APP}\n", f"\r\n{NEW_BOT} ", "keys-swapped", ["bot_token", "app_token"]),
        (NEW_BOT, NEW_BOT, "key-repeated", ["app_token"]),
        (f"{NEW_APP}\n", NEW_APP, "key-repeated", ["bot_token"]),
        ("********", BOT, "key-repeated", ["app_token"]),
        ("zz-made-up-else", NEW_APP, "key-wrong", ["bot_token"]),
        (NEW_BOT, ROTATING, "key-wrong", ["app_token"]),
        ("zz-made-up-else", "zz-made-up-else", "key-wrong", ["bot_token", "app_token"]),
        (APP, "********", "key-repeated", ["bot_token"]),
        (NEW_APP, "********", "key-wrong", ["bot_token"]),
        ("", NEW_APP, "keys-missing", ["bot_token"]),
        (" \n ", "", "keys-missing", ["bot_token", "app_token"]),
    ],
)
async def test_pasted_keys_are_checked_before_anything_is_sent(route, bot, app, code, fields):
    with pytest.raises(HTTPException) as failure:
        await route({"bot_token": bot, "app_token": app})
    assert failure.value.status_code == 400
    assert failure.value.detail["code"] == code
    assert failure.value.detail["params"] == {"fields": fields}
    assert not any(secret in str(failure.value.detail) for secret in SECRETS)
    route.applied.assert_not_called()


async def test_good_keys_pass_trimmed(route):
    assert await route({"bot_token": f" {NEW_BOT}\n", "app_token": "********"}) == "saved"
    runtime = route.applied.await_args.args[3]
    assert (runtime["bot_token"], runtime["app_token"]) == (NEW_BOT, APP)


async def test_without_a_guide_the_released_checks_stay(route):
    assert await route({"bot_token": NEW_APP, "app_token": NEW_BOT}, None) == "saved"
    with pytest.raises(HTTPException) as failure:
        await route({"bot_token": "", "app_token": NEW_APP}, None)
    assert failure.value.detail == "Missing required channel configuration: Bot token"


class Slack:
    """The service: what each call answers, and the sockets it was asked to open."""

    def __init__(self):
        self.auth = self.open = self.dial = self.hang = None
        self.sockets = []

    def web(self, **kwargs):
        async def auth_test():
            if self.auth:
                raise self.auth
            return {"user_id": "U7", "user": "helper"}

        async def apps_connections_open(**kwargs):
            if self.open:
                raise self.open
            return {"url": "wss://example.invalid/socket"}

        return SimpleNamespace(auth_test=auth_test, apps_connections_open=apps_connections_open)

    def socket(self, **kwargs):
        service, token = self, kwargs["app_token"]

        class Socket:
            def __init__(self):
                self.on_close_listeners, self.socket_mode_request_listeners = [], []
                self.message_listeners, self.on_message_listeners = [], []
                self.live, self.token = False, token

            def connect(self):
                if service.hang and self.token != APP:
                    assert service.hang.wait(20)
                if service.dial and self.token != APP:
                    raise service.dial
                self.live = True

            def close(self):
                self.live = False

            def is_connected(self):
                return self.live

            def receive(self, text):
                for listener in self.on_message_listeners:
                    listener(text)
                self.connect_to_new_endpoint(force=True)

        self.sockets.append(Socket())
        return self.sockets[-1]


def _refusal(error):
    # A careless exception: the key is in its words.
    return SlackApiError(f"refused {NEW_BOT} {NEW_APP}", {"ok": False, "error": error})


@pytest.fixture
def slack(monkeypatch):
    stand_in = Slack()
    monkeypatch.setattr("slack_sdk.web.async_client.AsyncWebClient", stand_in.web)
    monkeypatch.setattr("slack_sdk.socket_mode.SocketModeClient", stand_in.socket)
    web = MagicMock()
    web.auth_test.return_value = {"user_id": "U7", "user": "helper"}
    monkeypatch.setattr("slack_sdk.WebClient", lambda **kwargs: web)
    return stand_in


async def _running(monkeypatch, managed):
    service = ChannelService({"slack": {"enabled": True, "bot_token": BOT, "app_token": APP}})
    service.manager.start = AsyncMock()
    service.manager.stop = AsyncMock()
    if managed:
        service.catalog_apps = frozenset(["slack"])
    monkeypatch.setattr("app.channels.service.get_channel_service", lambda: service)
    await service.start()
    async with asyncio.timeout(5):
        while not service._transport_running("slack"):
            await asyncio.sleep(0.02)
    return service


@pytest.mark.parametrize("managed", [True, False])
@pytest.mark.parametrize(
    ("call", "answer", "status", "code", "fields"),
    [
        ("auth", _refusal("invalid_auth"), 400, "bot-token-refused", ["bot_token"]),
        ("auth", _refusal("account_inactive"), 400, "bot-token-refused", ["bot_token"]),
        ("open", _refusal("invalid_auth"), 400, "app-token-refused", ["app_token"]),
        ("open", _refusal("not_allowed_token_type"), 400, "app-token-refused", ["app_token"]),
        ("open", _refusal("missing_scope"), 400, "app-token-scope", ["app_token"]),
        ("open", _refusal("something_undocumented"), 400, "no-connection", []),
        ("open", TimeoutError(), 400, "no-connection", []),
        ("dial", RuntimeError("socket refused"), 400, "no-connection", []),
        ("open", _refusal("token_revoked"), 400, None, []),
        ("auth", TimeoutError(), 424, None, []),
        ("auth", OSError(f"cannot send {NEW_BOT}"), 424, None, []),
        ("open", _refusal("internal_error"), 424, None, []),
        ("open", OSError(f"cannot send {NEW_APP}"), 424, None, []),
    ],
)
async def test_a_refusal_says_why_and_the_old_keys_go_on(monkeypatch, caplog, slack, managed, call, answer, status, code, fields):
    caplog.set_level(logging.DEBUG)
    service = await _running(monkeypatch, managed)
    monkeypatch.setattr(router, "_commit_runtime_channel_config", persist := AsyncMock())
    original = service.get_channel("slack")
    dialled = len(slack.sockets)
    setattr(slack, call, answer)
    try:
        with pytest.raises(HTTPException) as failure:
            await router._change_runtime_channel(SimpleNamespace(), "slack", dict(service._config["slack"], bot_token=NEW_BOT, app_token=NEW_APP))
        assert failure.value.status_code == status
        detail = failure.value.detail
        if code:
            assert detail["code"] == code and detail["params"] == {"fields": fields}
        else:
            assert isinstance(detail, str)
        persist.assert_not_called()
        assert (service._config["slack"]["bot_token"], service._config["slack"]["app_token"]) == (BOT, APP)
        if call != "dial":
            # Both calls came before the answer, and no second socket was opened.
            assert service.get_channel("slack") is original and original.is_running
            assert len(slack.sockets) == dialled
        async with asyncio.timeout(10):
            while not service._transport_running("slack"):
                await asyncio.sleep(0.02)
        assert slack.sockets[-1].token == APP
        assert sum(socket.live for socket in slack.sockets) == 1
        said = caplog.text + str(detail)
        assert not any(secret in said for secret in SECRETS)
    finally:
        await service.stop()


def _save(service, **changes):
    return router._change_runtime_channel(SimpleNamespace(), "slack", dict(service._config["slack"], bot_token=NEW_BOT, app_token=NEW_APP, **changes))


async def _until_back(service):
    async with asyncio.timeout(10):
        while not service._transport_running("slack"):
            await asyncio.sleep(0.02)
    assert (service._config["slack"]["bot_token"], service._config["slack"]["app_token"]) == (BOT, APP)


async def test_without_a_catalog_a_failed_sign_in_at_start_brings_the_old_keys_back(monkeypatch, slack):
    service = await _running(monkeypatch, False)
    monkeypatch.setattr(router, "_commit_runtime_channel_config", persist := AsyncMock())
    web = MagicMock()
    web.auth_test.side_effect = lambda: (_ for _ in ()).throw(OSError("no answer")) if service._config["slack"]["bot_token"] == NEW_BOT else {"user_id": "U7", "user": "helper"}
    monkeypatch.setattr("slack_sdk.WebClient", lambda **kwargs: web)
    try:
        with pytest.raises(HTTPException) as failure:
            await _save(service)
        assert failure.value.status_code == 400
        persist.assert_not_called()
        await _until_back(service)
        assert slack.sockets[-1].token == APP
    finally:
        await service.stop()


async def test_without_a_catalog_a_hanging_dial_brings_the_old_keys_back(monkeypatch, slack):
    service = await _running(monkeypatch, False)
    monkeypatch.setattr(router, "_commit_runtime_channel_config", AsyncMock())
    monkeypatch.setattr("app.channels.slack.SLACK_START_TIMEOUT_SECONDS", 0.1, raising=False)
    monkeypatch.setattr("app.channels.slack.SLACK_STOP_TIMEOUT_SECONDS", 0.1)
    release = threading.Event()
    slack.hang = release
    try:
        with pytest.raises(HTTPException) as failure:
            async with asyncio.timeout(10):
                await _save(service)
        assert failure.value.detail["code"] == "no-connection"
        # The abandoned dial is still running, so nothing may replace it yet.
        await asyncio.sleep(0.5)
        assert not service._transport_running("slack")
        release.set()
        await _until_back(service)
        assert sum(socket.live for socket in slack.sockets) == 1
    finally:
        release.set()
        await service.stop()


async def test_a_refused_key_ends_the_link_disabled_reason(monkeypatch, slack):
    service = await _running(monkeypatch, True)
    try:
        slack.open = _refusal("token_revoked")
        service.get_channel("slack")._socket_client.receive('{"type":"disconnect","reason":"link_disabled"}')
        async with asyncio.timeout(10):
            while "slack" not in service._refused_apps:
                await asyncio.sleep(0.02)
        assert service.not_running_reason("slack") is None
    finally:
        await service.stop()


@pytest.mark.parametrize("change", ["remove", "new keys"])
async def test_removal_and_new_keys_end_the_link_disabled_reason(monkeypatch, slack, change):
    service = await _running(monkeypatch, False)
    try:
        channel = service.get_channel("slack")
        channel.link_disabled = True
        if change == "remove":
            assert await service.remove_channel("slack")
        else:
            # Switched off: saving starts nothing that would end the reason by running.
            monkeypatch.setattr(service, "_paused", lambda name: True)
            service._link_disabled.add("slack")
            assert await service.configure_channel("slack", dict(service._config["slack"], bot_token=NEW_BOT))
        assert service.not_running_reason("slack") is None
        assert "slack" not in service._link_disabled
    finally:
        await service.stop()


@pytest.mark.parametrize("body", ["Bad gateway", '{"ok": fal'])
async def test_an_answer_that_is_not_an_object_is_no_answer(monkeypatch, slack, body):
    from slack_sdk.web.async_slack_response import AsyncSlackResponse

    service = await _running(monkeypatch, True)
    response = AsyncSlackResponse(client=None, http_verb="POST", api_url="", req_args={}, data=body, headers={}, status_code=502)
    slack.auth = SlackApiError("bad gateway", response)
    try:
        with pytest.raises(HTTPException) as failure:
            await _save(service)
        assert failure.value.status_code == 424
    finally:
        await service.stop()


@pytest.mark.parametrize("managed", [True, False])
async def test_an_unlisted_refusal_is_the_released_sentence_and_is_tried_again(monkeypatch, slack, managed):
    service = await _running(monkeypatch, managed)
    original = service.get_channel("slack")
    slack.auth = _refusal("org_login_required")
    try:
        with pytest.raises(HTTPException) as failure:
            await _save(service)
        assert failure.value.status_code == 400
        assert failure.value.detail == "Failed to start Slack channel. Check the values and try again."
        assert service.get_channel("slack") is original and original.is_running
        if managed:
            original._socket_client.live = False
            await asyncio.sleep(2.5)
            assert "slack" not in service._refused_apps
            slack.auth = None
            await _until_back(service)
    finally:
        await service.stop()


async def test_an_earlier_dial_does_not_answer_for_a_later_save(monkeypatch, slack):
    service = await _running(monkeypatch, False)
    service._no_connection.add("slack")
    monkeypatch.setattr(service, "_may_start", AsyncMock(return_value=False))
    try:
        with pytest.raises(HTTPException) as failure:
            await _save(service)
        assert isinstance(failure.value.detail, str)
    finally:
        await service.stop()


async def test_the_mask_is_known_with_a_line_break_after_it(route):
    assert await route({"bot_token": NEW_BOT, "app_token": "********\n"}) == "saved"
    assert route.applied.await_args.args[3]["app_token"] == APP


async def test_an_unchanged_field_that_is_no_secret_is_not_judged(monkeypatch, route):
    definition = CHANNEL_DEFINITIONS["slack"]
    fields = tuple(replace(field, secret=field.name == "bot_token") for field in definition.credential_fields)
    monkeypatch.setitem(CHANNEL_DEFINITIONS, "slack", replace(definition, credential_fields=fields))
    monkeypatch.setattr(router, "_get_channels_config", AsyncMock(return_value={"slack": {"enabled": True, "bot_token": BOT, "app_token": "older-shape"}}))
    assert await route({"bot_token": NEW_BOT, "app_token": "older-shape"}) == "saved"


@pytest.mark.parametrize("values", [{"bot_token": [NEW_BOT]}, NEW_BOT])
async def test_a_malformed_body_is_not_echoed(values):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(router.router)
    reply = TestClient(app).post("/api/channels/slack/runtime-config", json={"values": values})
    assert reply.status_code == 422
    assert NEW_BOT not in reply.text


@pytest.mark.parametrize("managed", [True, False])
async def test_link_disabled_is_said_to_the_administrator_until_it_runs_again(monkeypatch, tmp_path, slack, managed):
    service = await _running(monkeypatch, managed)
    config = _config(tmp_path, GUIDE if managed else None)
    admin = AsyncMock(return_value=True)
    monkeypatch.setattr(router, "_get_channel_connections_config", AsyncMock(return_value=config))
    monkeypatch.setattr(router, "_get_channels_config", AsyncMock(return_value=service._config))
    monkeypatch.setattr(router, "_get_repository", lambda *args: None)
    monkeypatch.setattr(router, "_saved_apps", AsyncMock(return_value={"slack"}))
    monkeypatch.setattr(router, "_ensure_runtime_channel_ready_if_available", AsyncMock())
    monkeypatch.setattr(router, "is_admin_user", admin)

    gateway = SimpleNamespace(state=SimpleNamespace(channel_runtime_config_store=ChannelRuntimeConfigStore(tmp_path / "channels.json")))

    async def row():
        reply = await router.get_channel_providers(SimpleNamespace(app=gateway, state=SimpleNamespace(user=SimpleNamespace(id="u"))))
        return next(item for item in reply.providers if item.provider == "slack").model_dump(exclude_unset=True)

    async def until(running):
        async with asyncio.timeout(10):
            while service._transport_running("slack") is not running:
                await asyncio.sleep(0.02)

    try:
        assert "reason" not in await row()
        socket = slack.sockets[-1]
        if not managed:
            # The released transport reconnects by itself; the stand-in does so by hand.
            socket.connect_to_new_endpoint = lambda force=False: setattr(socket, "live", False)
        slack.open = _refusal("something_undocumented")
        socket.receive('{"type":"disconnect","reason":"link_disabled"}')
        await until(False)
        for _ in range(2):
            shown = await row()
            assert shown["reason"] == "link-disabled" and not shown["running"]
            await asyncio.sleep(1.2)  # A further attempt fails; the reason stays.
        admin.return_value = False
        person = await row()
        assert "reason" not in person and not person["running"]
        admin.return_value = True
        slack.open = None
        if not managed:
            socket.live = True
            socket.message_listeners[-1](socket, {"type": "hello"})
        await until(True)
        assert "reason" not in await row()
    finally:
        await service.stop()


async def test_another_disconnect_has_no_reason(monkeypatch, slack):
    service = await _running(monkeypatch, True)
    try:
        channel = service.get_channel("slack")
        slack.open = TimeoutError()
        for text in ('{"type":"disconnect","reason":"refresh_requested"}', "link_disabled", '{"text":"link_disabled"}'):
            channel._socket_client.receive(text)
        assert service.not_running_reason("slack") is None
    finally:
        await service.stop()
