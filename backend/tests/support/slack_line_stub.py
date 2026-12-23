"""The line of a sign-in service, with Slack behind it, on loopback.

``LineStub`` is a real WebSocket server with TLS that keeps to what an
installation may expect: an address works once and for 30 seconds, a newer line
replaces an older one, and an event that nobody confirms in time is refused, so
that Slack sends it again at once, after a minute and after five. Slack's time
and the back-off run ``PACE`` times as fast as in life.

``Slack`` is Slack's own side: whose the token is, and what was written.
"""

from __future__ import annotations

import asyncio
import datetime
import ipaddress
import json
import ssl
import threading
import time
from functools import cache
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from slack_sdk.errors import SlackApiError
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from support.local_sockets import wait_until
from support.service_endpoint_stub import Reply
from support.sign_in_service_stub import _basic, refusal

HOST = "sign-in.example.test"
PUBLIC_IP = "8.8.8.8"  # What the name resolves to; the test routes it to loopback.
PACE = 0.005
TRIES = (0, 0, 60, 300)  # Slack's seconds before each
SERVICE_WAITS = 2.5


@cache
def _certificate(host) -> tuple[bytes, bytes]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    now = datetime.datetime.now(datetime.UTC)
    names = x509.SubjectAlternativeName([x509.DNSName(host), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))])
    builder = x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
    built = builder.not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=2)).add_extension(names, critical=False).sign(key, hashes.SHA256())
    pem = serialization.Encoding.PEM
    return built.public_bytes(pem), key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


class LineStub:
    def __init__(self, installations, folder, host=HOST):
        self.host = host
        self.installations = installations  # ID -> secret
        self.folder = folder
        self.away = False  # The service is down: no address and no line.
        self.no_workspace = False
        self.waits = SERVICE_WAITS  # A test in which nothing will be confirmed may wait for less.
        self.hands_out = None  # A URL to give in place of a good one.
        self.silent = False  # It takes a line and does not greet.
        self.cut = None  # The next event's line breaks ``before``, ``during`` or ``after`` it is confirmed.
        self.given: list[str] = []  # Every address, for "it is nowhere" checks.
        self.dials: list[str] = []  # Every one that was dialled.
        self.lines = []  # Every line that was opened, in order.
        self.line = None  # The one in use.
        self.sent = 0  # Events put on a line.
        self.tries = 0  # Of Slack's, also those that found no line.
        self._good: dict[str, float] = {}
        self._waiting: dict[str, asyncio.Future] = {}
        self._lock = threading.Lock()

    async def __aenter__(self):
        certificate, key = _certificate(self.host)
        files = self.folder / f"{self.host}.pem", self.folder / f"{self.host}-key.pem"
        self.certificate = files[0]
        for path, content in zip(files, (certificate, key), strict=True):
            path.write_bytes(content)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*files)
        self.trust = ssl.create_default_context(cadata=certificate.decode())
        self._server = await serve(self._talk, "127.0.0.1", 0, ssl=context, process_request=self._admit, ping_interval=None, close_timeout=0.2)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc_info):
        for line in self.lines:
            line.transport.abort()
        self._server.close()
        await self._server.wait_closed()

    # What the service does

    def connections(self, authorization) -> Reply:
        """The answer of ``POST /slack/connections``; called on the HTTP stub's threads."""
        given = _basic(authorization)
        if self.away:
            return refusal(503, "temporarily_unavailable")
        if len(given) != 2 or self.installations.get(given[0]) != given[1]:
            return refusal(401, "invalid_client")
        if self.no_workspace:
            return refusal(409, "no_workspace")
        path = f"/line?ticket=ticket-{uuid4().hex}"
        with self._lock:
            self._good[path] = time.monotonic()
        url = self.hands_out or f"wss://{self.host}{path}"
        self.given.append(url)
        return Reply(200, {"ok": True, "url": url})

    def _admit(self, connection, request):
        self.dials.append(request.path)
        with self._lock:
            made = self._good.pop(request.path, None)
        if self.away or made is None or time.monotonic() - made > 30:
            return connection.respond(403, "This address does not work.\n")
        return None

    async def _talk(self, line):
        self.lines.append(line)
        earlier, self.line = self.line, line
        if earlier is not None:
            await earlier.close()
        try:
            if not self.silent:
                await line.send(json.dumps({"type": "hello", "connection_info": {"app_id": "A1"}, "num_connections": 1}))
            async for text in line:
                waiting = self._waiting.pop(json.loads(text)["envelope_id"], None)
                if waiting is not None and not waiting.done():
                    waiting.set_result(True)
        except ConnectionClosed:
            pass
        finally:
            if self.line is line:
                self.line = None

    def drop(self):
        """The line breaks without a word."""
        if self.line is not None:
            self.line.transport.abort()
            self.line = None

    def go(self):
        self.away = True
        self.drop()

    async def ask_to_dial_again(self, reason="refresh_requested"):
        await self.line.send(json.dumps({"type": "disconnect", "reason": reason}))

    async def deliver(self, payload, waits=None) -> bool:
        """One try of Slack's: whether it was answered 200."""
        self.tries += 1
        line, cut = self.line, self.cut
        if line is None or self.away:
            return False
        self.cut = None
        envelope = uuid4().hex
        waiting = self._waiting[envelope] = asyncio.get_running_loop().create_future()
        if cut == "before":
            self.drop()
            return False
        try:
            await line.send(json.dumps({"type": "events_api", "envelope_id": envelope, "accepts_response_payload": False, "payload": payload}))
            self.sent += 1
            if cut == "during":
                self.drop()
                return False
            async with asyncio.timeout(waits or self.waits):
                await waiting
            if cut == "after":  # Confirmed, and Slack did not hear of it.
                self.drop()
                return False
            return True
        except (TimeoutError, ConnectionClosed):
            return False

    async def slack_sends(self, payload, pace=PACE, *, comes_back=False) -> int | None:
        """The number of the try that was answered, or None if Slack gave up.

        With ``comes_back`` the last try finds a line: five minutes are enough
        for a new one, but the 1.5 s that they are here may not be on a busy machine.
        """
        for number, pause in enumerate(TRIES, 1):
            await asyncio.sleep(pause * pace)
            if comes_back and number == len(TRIES):
                await wait_until(lambda: self.line, timeout=30)
            if await self.deliver(payload):
                return number
        return None


class Slack:
    """The Web API, as the fakes of both SDK clients."""

    def __init__(self, trust=None):
        self.ssl = trust
        self.refuses = None  # What it says of the token, such as ``account_inactive``.
        self.away = False
        self.slow = 0.0
        self.posts: list[dict] = []
        self.reactions: list[tuple[str, str]] = []
        self.asked = 0
        self.dialled_by_sdk = 0

    def apps_connections_open(self, **_):
        self.dialled_by_sdk += 1
        raise SlackApiError("refused", {"ok": False, "error": "not_allowed_token_type"})

    def web(self, **_):
        return self

    asynchronous = web

    async def auth_test(self):
        self.asked += 1
        if self.away:
            raise TimeoutError
        if self.refuses:
            raise SlackApiError("refused", {"ok": False, "error": self.refuses})
        return {"ok": True, "user_id": "UBOT", "user": "station", "team_id": "T1"}

    def chat_postMessage(self, **said):  # noqa: N802 - the SDK's name
        time.sleep(self.slow)
        self.posts.append(said)
        return {"ok": True}

    def reactions_add(self, *, channel, timestamp, name):
        time.sleep(self.slow)
        self.reactions.append((timestamp, name))

    def users_info(self, **_):
        return {"user": {"name": "ana"}}

    def team_info(self, **_):
        return {"team": {"name": "Example"}}

    def texts(self):
        return [post["text"] for post in self.posts]


def message(text, *, ts, user="U1", channel="D1", team="T1", kind="message", **more):
    event = {"type": kind, "channel": channel, "user": user, "text": text, "ts": ts, **more}
    if channel.startswith("D"):
        event["channel_type"] = "im"
    return {"team_id": team, "event_id": f"Ev{uuid4().hex}", "type": "event_callback", "event": event}
