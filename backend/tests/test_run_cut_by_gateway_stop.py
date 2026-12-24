"""The Gateway stops while a chat app waits for a run: what the sender reads, and what the same message does later.

The Gateway is a real process that gets SIGTERM. Slack's and Discord's messages
come in and go out through their own adapters, as the platforms' libraries call them.
"""

import asyncio
import socket
import time
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from support.stopping_gateway import ANSWER, StoppingGateway

from app.channels import manager as manager_module
from app.channels.dedupe_store import MemoryInboundDedupeStore
from app.channels.discord import DiscordChannel
from app.channels.manager import ChannelManager
from app.channels.message_bus import InboundMessage, MessageBus
from app.channels.reply_locale import ReplyLocaleResolver
from app.channels.slack import SlackChannel
from app.channels.store import JsonChannelStore
from app.gateway import internal_auth
from app.gateway.csrf_middleware import CSRF_COOKIE_NAME, CSRF_HEADER_NAME
from app.gateway.cut_waits import GATEWAY_STOPPING

pytestmark = pytest.mark.asyncio
FAILED = "An internal error occurred. Please try again."
RESTARTING = {locale: text.format(product="HartMesh") for locale, text in manager_module._RESTARTING_TEMPLATES.items()}
CUT = {locale: text.format(product="HartMesh") for locale, text in manager_module._CUT_BY_RESTART_TEMPLATES.items()}


async def _until(condition, what, seconds=60):
    until = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < until, what
        await asyncio.sleep(0.05)


class _Slack:
    def __init__(self, bus, said):
        self.channel = SlackChannel(bus=bus, config={})
        self.channel._loop = asyncio.get_running_loop()
        self.channel._running = True
        self.channel._SocketModeResponse = lambda envelope_id: envelope_id
        self.channel._web_client = SimpleNamespace(chat_postMessage=lambda **post: said.append(post["text"]), reactions_add=lambda **_: None)
        self.channel._send_running_reply = lambda *_: None

    async def write(self, text):
        event = {"type": "message", "channel_type": "im", "user": "U1", "channel": "D1", "ts": "1710000000.000100", "text": text}
        request = SimpleNamespace(envelope_id="E1", type="events_api", payload={"team_id": "T1", "event_id": "Ev1", "event": event})
        await asyncio.to_thread(self.channel._on_socket_event, SimpleNamespace(send_socket_mode_response=lambda _: None), request)


class _Discord:
    def __init__(self, bus, said):
        async def send(text):
            said.append(text)

        async def nothing(*_args, **_options):
            return None

        self.place = SimpleNamespace(id=456, send=send)
        self.channel = DiscordChannel(bus=bus, config={"bot_token": "made-up"})
        self.channel._running = True
        self.channel._main_loop = self.channel._discord_loop = asyncio.get_running_loop()
        self.channel._client = SimpleNamespace(user=SimpleNamespace(id=999, mention="<@999>"), get_channel=lambda _: self.place)
        self.channel._discord_module = SimpleNamespace(Thread=type("Thread", (), {}))
        self.channel._start_typing = self.channel._add_reaction = nothing

    async def write(self, text):
        author = SimpleNamespace(id=123, bot=False, display_name="toni")
        await self.channel._on_message(SimpleNamespace(id=111, content=text, author=author, guild=SimpleNamespace(id=321), channel=self.place))


class _Streams:
    """An app that shows an answer while it is written. The manager treats all of these alike."""

    def __init__(self, bus, said):
        async def hear(message):
            if message.is_final:
                said.append(message.text)

        self.bus, self.channel = bus, SimpleNamespace(_on_outbound=hear)

    async def write(self, text):
        await self.bus.publish_inbound(InboundMessage(channel_name="feishu", chat_id="C1", user_id="U1", text=text, workspace_id="W1", metadata={"message_id": "M1"}))


APPS = {"slack": _Slack, "discord": _Discord, "streams": _Streams}


def _signed_in(gateway):
    headers = internal_auth.create_internal_auth_headers() | {CSRF_HEADER_NAME: "made-up"}
    return httpx.AsyncClient(base_url=gateway.url, headers=headers, cookies={CSRF_COOKIE_NAME: "made-up"}, trust_env=False, timeout=60)


class _Chats:
    """The chat side. ``begin`` again is a restart: what it remembered of messages is gone, whose thread is whose is not."""

    def __init__(self, gateway, folder):
        self.gateway, self.folder = gateway, folder
        self.manager = None
        self.said: list[str] = []

    async def begin(self, app, locale="en-US"):
        await self.end()
        self.bus = MessageBus()
        self.manager = ChannelManager(
            bus=self.bus,
            store=JsonChannelStore(path=self.folder / "store.json"),
            langgraph_url=self.gateway.url + "/api",
            gateway_url=self.gateway.url,
            inbound_dedupe_store=MemoryInboundDedupeStore(),
            shutdown_grace_period_seconds=0,
            reply_locale=ReplyLocaleResolver(default_locale=locale),
        )
        self.app = APPS[app](self.bus, self.said)
        self.bus.subscribe_outbound(self.app.channel._on_outbound)
        await self.manager.start()

    async def end(self):
        if self.manager is not None:
            await self.manager.stop()

    async def handled(self):
        await asyncio.wait_for(self.bus.join_inbound(), 60)


@pytest_asyncio.fixture
async def gateway(tmp_path, monkeypatch):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    process = StoppingGateway(tmp_path / "home", port, internal_auth._INTERNAL_AUTH_TOKEN)
    monkeypatch.setenv("DEER_FLOW_HOME", str(process.home))
    yield process
    await process.stop(kill=True)


@pytest_asyncio.fixture
async def chats(gateway, tmp_path):
    side = _Chats(gateway, tmp_path)
    yield side
    await side.end()


@pytest.mark.parametrize(("app", "locale"), [("slack", "en-US"), ("discord", "zh-CN")])
async def test_a_run_that_was_cut_off_is_named_as_such_and_never_begun_twice(gateway, chats, app, locale):
    await gateway.start()
    await chats.begin(app, locale)
    await chats.app.write("Tell me slowly.")
    await _until(lambda: [status for _, status in gateway.runs()] == ["running"], "the run began")
    [(run, _)] = gateway.runs()
    await gateway.stop()
    await chats.handled()
    assert chats.said == [RESTARTING[locale]]
    assert gateway.runs() == [(run, "interrupted")]

    # Delivered again while the Gateway is still away: known, so nothing is said or asked.
    await chats.app.write("Tell me slowly.")
    await chats.handled()
    assert len(chats.said) == 1

    # And after a restart, when nobody remembers the message but the Gateway's database.
    await gateway.start()
    await chats.begin(app, locale)
    await chats.app.write("Tell me slowly.")
    await _until(lambda: len(chats.said) == 2, "the message was answered from its run")
    assert chats.said[1] == CUT[locale]
    assert gateway.runs() == [(run, "interrupted")]


@pytest.mark.parametrize(("app", "kill"), [("slack", True), ("streams", True), ("streams", False)])
async def test_the_reason_is_told_after_a_crash_and_by_an_app_that_streams(gateway, chats, app, kill):
    await gateway.start()
    await chats.begin(app)
    await chats.app.write("Tell me slowly.")
    await _until(lambda: [status for _, status in gateway.runs()] == ["running"], "the run began")
    [(run, _)] = gateway.runs()
    await gateway.stop(kill=kill)
    await chats.handled()
    chats.said.clear()

    await gateway.start()
    await chats.begin(app)
    await chats.app.write("Tell me slowly.")
    await _until(lambda: chats.said, "the message was answered from its run")
    assert chats.said == [CUT["en-US"]]
    assert gateway.runs() == [(run, "error" if kill else "interrupted")]


@pytest.mark.parametrize("app", ["discord", "streams"])
async def test_a_run_that_somebody_stopped_is_not_blamed_on_a_restart(gateway, chats, app):
    await gateway.start()
    await chats.begin(app)
    await chats.app.write("Tell me slowly.")
    await _until(lambda: [status for _, status in gateway.runs()] == ["running"], "the run began")
    [(run, _)] = gateway.runs()
    async with _signed_in(gateway) as client:
        thread = gateway.thread_of(run)
        (await client.post(f"/api/threads/{thread}/runs/{run}/cancel", params={"wait": "true"})).raise_for_status()
    await chats.handled()
    assert chats.said == ["(No response from agent)"]

    await chats.begin(app)
    await chats.app.write("Tell me slowly.")
    await _until(lambda: len(chats.said) == 2, "the message was answered from its run")
    assert chats.said[1] == "(No response from agent)"
    assert gateway.runs() == [(run, "interrupted")]


@pytest.mark.parametrize("app", ["slack", "discord"])
async def test_a_message_cut_off_before_its_run_can_be_delivered_again(gateway, chats, app):
    await gateway.start(hold=True)
    await chats.begin(app)
    await chats.app.write("Good morning.")
    await _until(gateway.held.exists, "the start of the run is held")
    await gateway.stop()
    await chats.handled()
    assert chats.said == [FAILED]
    assert gateway.runs() == []

    await gateway.start()
    await chats.app.write("Good morning.")
    await _until(lambda: len(chats.said) == 2, "the message was answered")
    assert chats.said[1] == ANSWER
    assert [status for _, status in gateway.runs()] == ["success"]


async def test_the_answer_to_a_cut_wait_names_the_run(gateway):
    """On both routes, whether or not the run ends with its request."""
    await gateway.start()
    async with _signed_in(gateway) as client:
        thread = (await client.post("/api/threads", json={})).raise_for_status().json()["thread_id"]
        body = {"assistant_id": "lead_agent", "input": {"messages": [{"role": "user", "content": "Tell me slowly."}]}}
        waiting = [
            asyncio.create_task(client.post(f"/api/threads/{thread}/runs/wait", json=body | {"on_disconnect": "continue"})),
            asyncio.create_task(client.post("/api/runs/wait", json=body)),
        ]
        await _until(lambda: [status for _, status in gateway.runs()] == ["running"] * 2, "both runs began")
        await gateway.stop()
        answers = await asyncio.gather(*waiting)
    details = [answer.json()["detail"] for answer in answers]
    assert [(answer.status_code, detail["code"]) for answer, detail in zip(answers, details)] == [(503, GATEWAY_STOPPING)] * 2
    assert details[0]["thread_id"] == thread
    assert {detail["run_id"] for detail in details} == {run for run, _ in gateway.runs()}
    assert [answer.headers["Content-Location"] for answer in answers] == [f"/api/threads/{detail['thread_id']}/runs/{detail['run_id']}" for detail in details]
    assert all(answer.headers["X-Trace-Id"] for answer in answers)
