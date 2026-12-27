"""A message to a synth on the real path, from the update to the run's request at the Gateway.

Real: the channel, every handler of typed text, the inbox, ChatTurns, thread preparation, the Gateway's own
thread routes, the run's permission checks, the publication, the bus, the manager's worker and SQL.

Scripted: the Bot API and the Gateway's run routes. The live preview is a stand-in. What the Gateway asks the
database to admit the run is therefore not on this path.
"""

import asyncio
import functools
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
from _telegram_bot_test_support import update_payload
from _telegram_turn_stack import Gateway, coordinator_for
from sqlalchemy import event
from telegram import Update
from test_telegram_chat_turns import ControlledView
from test_telegram_work_chat_runtime import installed_work_runtime


class SynthGateway(Gateway):
    def __init__(self, link, app):
        super().__init__(link.owner_user_id)
        self.link, self.routes, self.admitted = link, httpx.ASGITransport(app=app), asyncio.Event()

    async def handle_async_request(self, request):
        return await (self if "/runs" in request.url.path else self.routes.handle_async_request)(request)

    def start(self, publication_id, thread_id):
        super().start(publication_id, thread_id)
        row, scope = self.runs[publication_id]["row"], next(iter(self.turns._turns.values())).record.scope
        row["run_id"] = "run-" + publication_id
        row["assistant_id"] = scope.assistant_id
        row["kwargs"]["channel_execution"].update(assistant_id=scope.assistant_id, agent_name=scope.agent_name)
        self.admitted.set()


class _Transport(httpx.AsyncBaseTransport):
    def __init__(self, gateway):
        self.handle_async_request = gateway.handle_async_request


@asynccontextmanager
async def synth_path(e, monkeypatch, tmp_path):
    from app.channels.manager import ChannelManager
    from app.channels.message_bus import MessageBus
    from app.channels.store import JsonChannelStore
    from app.telegram_bots.files import PendingFiles
    from app.telegram_bots.forms import Forms
    from app.telegram_bots.gateway_client import GatewayClientOwner
    from app.telegram_bots.human_input import HumanInputs
    from app.telegram_bots.publication_authority import PublicationAttemptAuthority
    from app.telegram_bots.supervisor import TelegramSupervisor
    from app.telegram_bots.threads import ThreadCoordinator
    from app.telegram_bots.turns import ChatTurns

    owner = await installed_work_runtime(e)
    host, manual = owner.host, e.clock.now
    e.clock.now = lambda: max(manual(), datetime.now(UTC))  # Links and accounts carry the real time.
    for clocked in (host.outbox, host.callbacks):
        clocked.clock = e.clock.now
    e.channel._now = e.clock.now
    for name, value in {"_cause": None, "_send_ready": True, "_stopping": False, "_app_config": e.live.config}.items():
        if not hasattr(host, name):
            setattr(host, name, value)
    host.authority = e.live.authority
    host.protect_notice = functools.partial(TelegramSupervisor.protect_notice, host)
    host.prepare_ingress_values = functools.partial(TelegramSupervisor.prepare_ingress_values, host)
    gateway = SynthGateway(e.link, e.http_app)
    base = "http://gateway.example"
    http = GatewayClientOwner(gateway_url=base, langgraph_url=base + "/api", transport=_Transport(gateway))
    host.thread_client = http
    host.threads = ThreadCoordinator(links=e.db.links, authority=e.live.authority, client=http, channel=host.channel, send_allowed=host.send_allowed, outbox=host.outbox, product_name="HartMesh")
    host.publication_authority = PublicationAttemptAuthority(links=e.db.links, authority=e.live.authority, client=http, channel=host.channel, create_allowed=host.send_allowed, read_allowed=lambda: True)
    bus = MessageBus(inbound_queue_maxsize=16)
    host.publications = coordinator_for(host, bus, http)
    host.forms = Forms(host.callbacks)
    host.human_inputs = HumanInputs(host)
    host.pending_files = PendingFiles(host.callbacks, host.outbox.inbox, guard_factory=lambda link: host.commands._guard(e.channel, link), config=e.db.config, clock=host.outbox.clock, instance_receipts=None)
    turns = host.turns = gateway.turns = ChatTurns(host)
    monkeypatch.setattr("app.telegram_bots.streaming.LivePresentation", ControlledView)
    manager = ChannelManager(bus, JsonChannelStore(tmp_path / "store.json"), langgraph_url=base + "/api", gateway_url=base)
    manager._running = True
    worker = asyncio.create_task(manager._worker_loop(0))
    path = SimpleNamespace(e=e, host=host, turns=turns, gateway=gateway, request=e.channel.bot.request)

    async def say(identity, text, *, reply=None, admitted=True):
        """One message, up to its run at the Gateway unless it is an answer."""
        path.request.enqueue("sendChatAction", result=True)
        gateway.admitted.clear()
        payload = update_payload(identity, account=e.link.chat_id, text=text)
        if reply is not None:
            payload["message"]["reply_to_message"] = {"message_id": reply, "date": payload["message"]["date"], "chat": payload["message"]["chat"], "from": {"id": e.link.bot_id, "is_bot": True, "first_name": "Fixture"}, "text": "Asked"}
        update = Update.de_json(payload, e.channel.bot)
        assert await e.channel.handle_update(update)
        if admitted:
            async with asyncio.timeout(20):
                await gateway.admitted.wait()
        await e.channel._drain_ingress()
        return update

    async def finish():
        """End every run without an answer, as for a run that failed."""
        async with asyncio.timeout(20):
            while turns._turns:
                for turn in tuple(turns._turns.values()):
                    if turn.record is not None and turn.record.publication_id in gateway.runs:
                        gateway.finish(turn.record.publication_id, status="error")
                    turn.wake.set()
                await asyncio.sleep(0.01)

    path.say, path.finish = say, finish
    try:
        yield path
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        await turns.stop()
        await host.publications.stop()
        await host.threads.stop()
        await http.stop()
        await owner.stop()


@asynccontextmanager
async def counted(engine):
    """The statements of the block, as written."""
    seen = []

    def note(_connection, _cursor, statement, *_):
        seen.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", note)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", note)
