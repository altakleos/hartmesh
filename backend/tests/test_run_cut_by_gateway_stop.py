"""The Gateway stops while a chat app waits for a run: what the sender reads, and what the same message does later.

The Gateway is a real process that gets SIGTERM. Slack's and Discord's messages
come in and go out through their own adapters, as the platforms' libraries call them.
A start of the Gateway takes seconds, so every app is tried on the same one.
"""

import asyncio
import socket
import time
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from support.stopping_gateway import ANSWER, BEGINNING, StoppingGateway

from app.channels import brand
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
BROKEN_OFF = "The answer broke off here and may be incomplete."
NO_ANSWER = "(No response from agent)"
PRODUCT = "Example Desk"
RESTARTING = {locale: text.format(product=PRODUCT) for locale, text in manager_module._RESTARTING_TEMPLATES.items()}
CUT = {locale: text.format(product=PRODUCT) for locale, text in manager_module._CUT_BY_RESTART_TEMPLATES.items()}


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

    async def write(self, text, number=1):
        event = {"type": "message", "channel_type": "im", "user": "U1", "channel": "D1", "ts": f"171000000{number}.000100", "text": text}
        request = SimpleNamespace(envelope_id="E1", type="events_api", payload={"team_id": "T1", "event_id": f"Ev{number}", "event": event})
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

    async def write(self, text, number=1):
        author = SimpleNamespace(id=123, bot=False, display_name="toni")
        await self.channel._on_message(SimpleNamespace(id=110 + number, content=text, author=author, guild=SimpleNamespace(id=321), channel=self.place))


class _Streams:
    """An app that shows an answer while it is written. The manager treats all of these alike."""

    def __init__(self, bus, said):
        async def hear(message):
            if message.is_final:
                said.append(message.text)
            else:
                self.shows = message.text

        self.shows = ""
        self.bus, self.channel = bus, SimpleNamespace(_on_outbound=hear)

    async def write(self, text, number=1):
        await self.bus.publish_inbound(InboundMessage(channel_name="feishu", chat_id="C1", user_id="U1", text=text, workspace_id="W1", metadata={"message_id": f"M{number}"}))


APPS = {"slack": _Slack, "discord": _Discord, "streams": _Streams}


class _Chats:
    """The chat side of one app. ``begin`` again is a restart: what it remembered of messages is gone, whose thread is whose is not."""

    def __init__(self, gateway, folder, name, locale="en-US"):
        self.gateway, self.folder, self.name, self.locale = gateway, folder, name, locale
        self.manager = None
        self.said: list[str] = []

    async def begin(self):
        await self.end()
        self.bus = MessageBus()
        self.manager = ChannelManager(
            bus=self.bus,
            store=JsonChannelStore(path=self.folder / f"{self.name}.json"),
            langgraph_url=self.gateway.url + "/api",
            gateway_url=self.gateway.url,
            inbound_dedupe_store=MemoryInboundDedupeStore(),
            shutdown_grace_period_seconds=0,
            reply_locale=ReplyLocaleResolver(default_locale=self.locale),
        )
        self.app = APPS[self.name](self.bus, self.said)
        self.write = self.app.write
        self.bus.subscribe_outbound(self.app.channel._on_outbound)
        await self.manager.start()

    async def end(self):
        if self.manager is not None:
            await self.manager.stop()

    async def handled(self):
        await asyncio.wait_for(self.bus.join_inbound(), 60)

    async def says(self, count):
        """The last sentence, when *count* were said in all."""
        await _until(lambda: len(self.said) >= count, f"{self.name} got an answer")
        assert len(self.said) == count, self.said
        return self.said[-1]


@pytest_asyncio.fixture
async def gateway(tmp_path, monkeypatch):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    process = StoppingGateway(tmp_path / "home", port, internal_auth._INTERNAL_AUTH_TOKEN)
    monkeypatch.setenv("DEER_FLOW_HOME", str(process.home))
    monkeypatch.setattr(brand, "channel_product", lambda: PRODUCT)
    yield process
    await process.stop(kill=True)


@pytest_asyncio.fixture
async def apps(gateway, tmp_path):
    sides = [_Chats(gateway, tmp_path, "slack"), _Chats(gateway, tmp_path, "discord", "zh-CN"), _Chats(gateway, tmp_path, "streams")]
    yield sides
    for side in sides:
        await side.end()


async def _everybody_asks(gateway, apps):
    for side in apps:
        await side.begin()
        await side.write("Begin slowly.")


async def _begun(gateway, count) -> set[str]:
    await _until(lambda: [status for _, status in gateway.runs()] == ["running"] * count, "every run began")
    return {run for run, _ in gateway.runs()}


async def test_a_run_cut_off_by_a_stop_is_named_as_such_and_never_begun_twice(gateway, apps):
    streams = apps[2]
    await gateway.start()
    await _everybody_asks(gateway, apps)
    runs = await _begun(gateway, 3)
    await _until(lambda: BEGINNING in streams.app.shows, "a part of the answer is shown")
    await gateway.stop()
    for side in apps:
        await side.handled()
    # Only an open stream has text to show by then, and it does not say why it ended.
    assert [side.said for side in apps] == [[RESTARTING["en-US"]], [RESTARTING["zh-CN"]], [f"{BEGINNING}\n\n{BROKEN_OFF}"]]
    assert set(gateway.runs()) == {(run, "interrupted") for run in runs}

    # Delivered again while the Gateway is still away: known, so nothing is said or asked.
    for side in apps:
        await side.write("Begin slowly.")
        await side.handled()
        assert len(side.said) == 1

    # And after a restart, when nobody remembers the message but the Gateway's database.
    await gateway.start()
    await _everybody_asks(gateway, apps)
    assert [await side.says(2) for side in apps] == [CUT["en-US"], CUT["zh-CN"], CUT["en-US"]]
    assert set(gateway.runs()) == {(run, "interrupted") for run in runs}


async def test_a_run_that_still_ends_well_during_the_stop_is_never_called_interrupted(gateway, apps):
    """The wait is cut before the run's end is known, and the same message gets the answer later."""
    slack, discord, _streams = apps
    await gateway.start()
    for side in (slack, discord):
        await side.begin()
        await side.write("Answer patiently.")
    runs = await _begun(gateway, 2)
    waits = gateway.home / "waits"
    await _until(lambda: waits.exists() and waits.read_text() == "xx", "the model has both messages")
    stopping = asyncio.create_task(gateway.stop())
    assert [await side.says(1) for side in (slack, discord)] == [RESTARTING["en-US"], RESTARTING["zh-CN"]]
    assert "may have been interrupted" in slack.said[0] and "可能" in discord.said[0]
    (gateway.home / "may answer").touch()
    await stopping
    assert set(gateway.runs()) == {(run, "success") for run in runs}

    await gateway.start()
    for side in (slack, discord):
        await side.begin()
        await side.write("Answer patiently.")
        assert await side.says(2) == ANSWER
    assert set(gateway.runs()) == {(run, "success") for run in runs}


async def test_a_run_whose_end_was_not_saved_in_time_is_ended_by_the_next_start(gateway, apps):
    await gateway.start(lose_ends=True)
    await _everybody_asks(gateway, apps)
    runs = await _begun(gateway, 3)
    await gateway.stop()
    for side in apps:
        await side.handled()
    assert set(gateway.runs()) == {(run, "running") for run in runs}

    await gateway.start()
    assert set(gateway.runs()) == {(run, "error") for run in runs}
    await _everybody_asks(gateway, apps)
    assert [await side.says(2) for side in apps] == [CUT["en-US"], CUT["zh-CN"], CUT["en-US"]]
    assert set(gateway.runs()) == {(run, "error") for run in runs}


async def test_the_reason_is_told_after_a_crash_too(gateway, apps):
    await gateway.start()
    await _everybody_asks(gateway, apps)
    runs = await _begun(gateway, 3)
    await gateway.stop(kill=True)
    for side in apps:
        await side.handled()

    await gateway.start()
    await _everybody_asks(gateway, apps)
    assert [await side.says(2) for side in apps] == [CUT["en-US"], CUT["zh-CN"], CUT["en-US"]]
    assert set(gateway.runs()) == {(run, "error") for run in runs}


async def test_what_no_restart_cut_off_is_answered_as_ever(gateway, apps):
    """A message cut off before its run can be delivered again, and a run that somebody stopped has no answer."""
    slack, discord, streams = apps
    await gateway.start(hold=True)
    for side in (slack, discord):
        gateway.held.unlink(missing_ok=True)
        await side.begin()
        await side.write("Good morning.")
        await _until(gateway.held.exists, "the start of the run is held")
    await gateway.stop()
    assert [await side.says(1) for side in (slack, discord)] == [FAILED] * 2
    assert gateway.runs() == []

    await gateway.start()
    for side in (slack, discord):
        await side.write("Good morning.")
        assert await side.says(2) == ANSWER
    await streams.begin()
    await streams.write("Good morning.")
    assert await streams.says(1) == ANSWER
    assert [status for _, status in gateway.runs()] == ["success"] * 3

    for side in (discord, streams):
        await side.begin()
        side.said.clear()
        known = len(gateway.runs())
        await side.write("Tell me slowly.", number=2)
        await _until(lambda: "running" in dict(gateway.runs()).values(), "the run began")
        [run] = [run for run, status in gateway.runs() if status == "running"]
        async with _signed_in(gateway) as client:
            (await client.post(f"/api/threads/{gateway.thread_of(run)}/runs/{run}/cancel", params={"wait": "true"})).raise_for_status()
        assert await side.says(1) == NO_ANSWER

        await side.begin()
        await side.write("Tell me slowly.", number=2)
        assert await side.says(2) == NO_ANSWER
        assert len(gateway.runs()) == known + 1


def _signed_in(gateway):
    headers = internal_auth.create_internal_auth_headers() | {CSRF_HEADER_NAME: "made-up"}
    return httpx.AsyncClient(base_url=gateway.url, headers=headers, cookies={CSRF_COOKIE_NAME: "made-up"}, trust_env=False, timeout=60)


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
        runs = await _begun(gateway, 2)
        await gateway.stop()
        answers = await asyncio.gather(*waiting)
    details = [answer.json()["detail"] for answer in answers]
    assert [(answer.status_code, detail["code"]) for answer, detail in zip(answers, details)] == [(503, GATEWAY_STOPPING)] * 2
    assert details[0]["thread_id"] == thread
    assert {detail["run_id"] for detail in details} == runs
    assert [answer.headers["Content-Location"] for answer in answers] == [f"/api/threads/{detail['thread_id']}/runs/{detail['run_id']}" for detail in details]
    assert all(answer.headers["X-Trace-Id"] for answer in answers)


async def test_both_routes_describe_that_answer():
    from app.gateway.app import create_app

    paths = create_app().openapi()["paths"]
    for path in ("/api/threads/{thread_id}/runs/wait", "/api/runs/wait"):
        described = paths[path]["post"]["responses"]["503"]["description"]
        assert GATEWAY_STOPPING in described and "Idempotency-Key" in described
