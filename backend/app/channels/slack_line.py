"""The line on which the provider's sign-in service hands on what Slack sends.

It has the shape of Slack's Socket Mode, so the SDK's client reads it. A line is
dialled once and thrown away: ``SlackChannel`` decides when to dial the next.
The SDK writes addresses, events and refusals into its log, so it gets a logger
that writes nothing. What matters is logged here, without content.
"""

from __future__ import annotations

import asyncio
import json
import logging
import selectors
import socket
import ssl
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from app.channels.base import ChannelUnavailable
from deerflow.mcp.service_credentials import installation_refused, tell_operator
from deerflow.mcp.service_http import SIGN_IN_ANSWER_BYTES, ServiceTransportError, post_service_json

logger = logging.getLogger(__name__)

# Between two dials, doubling from the first to the last.
FIRST_PAUSE_SECONDS = 1.0
LAST_PAUSE_SECONDS = 60.0
# After a line that lasted this long the pauses begin again with the first.
HELD_SECONDS = 60.0
# A line that is away for less is nobody's concern.
DOWN_SECONDS = 60.0
# The service gives an event up after 2.5 s. Until this long after its arrival
# the sender may be told that work begins; then the message is queued anyway.
TAKE_IN_SECONDS = 2.2
# Whose message it is may take longer, for a later try finds the work under way.
# After this long it begins anew, before Slack's try of a minute later.
LOOK_UP_SECONDS = 30.0
# How long a stop lets messages under way, and replies to codes, come to an end.
STOP_SECONDS = 1.0
# A line's run that did not end when it was cancelled is cancelled again after this long.
CANCEL_AGAIN_SECONDS = 0.5
_ANSWER_SECONDS = 10
_CHECK_SECONDS = 1.0
# How long the SDK's threads may take to end.
_END_SECONDS = 3.0

# Slack says so of a token once its app has left the workspace. Other refusals
# may pass, and what follows from these cannot be taken back.
_APP_IS_GONE = frozenset({"token_revoked", "account_inactive"})

# Attached to no other logger and above every level.
SILENT = logging.Logger("slack-line", level=logging.CRITICAL + 1)


class NoWorkspace(Exception):
    """The service hands on nothing for this installation: its app is in no workspace."""


class InstallationRefused(Exception):
    """The service does not accept this installation's ID and secret."""


class TokenUnknown(ChannelUnavailable):
    """Slack does not know the token. That may be the app's removal or a fault, and does not say which."""


_trouble: str | None = None


def tell_trouble(kind: str | None) -> None:
    """One line for the operator on why there is no line, until that changes. ``None``: there is one."""
    global _trouble
    if kind and kind != _trouble:
        logger.warning("slack: the provider's app has no line of the sign-in service, so no message arrives: %s", kind)
    _trouble = kind


@dataclass(frozen=True)
class LineService:
    address: str
    client_id: str = field(repr=False)
    client_secret: str = field(repr=False)

    @classmethod
    def of(cls, connections: Any) -> LineService | None:
        """From the Gateway's connection service; ``None`` while one of the three is missing."""
        catalog, settings = getattr(connections, "catalog", None), getattr(connections, "sign_in_settings", None)
        given = (getattr(catalog, "sign_in_address", None), getattr(settings, "client_id", None), getattr(settings, "client_secret", None))
        return cls(*given) if all(given) else None

    async def new_address(self) -> str:
        """Where to dial. It works once, for half a minute, and is as good as a key."""
        try:
            status, answer = await post_service_json(f"{self.address}/slack/connections", auth=(self.client_id, self.client_secret), timeout=_ANSWER_SECONDS, limit=SIGN_IN_ANSWER_BYTES)
        except ServiceTransportError:
            raise ChannelUnavailable("no answer") from None
        no_workspace = status == 409 and answer.get("error") == "no_workspace"
        if installation_refused("line", status, answer, accepted=status == 200 or no_workspace):
            raise InstallationRefused
        if no_workspace:
            raise NoWorkspace
        if status != 200 or answer.get("ok") is not True:
            raise ChannelUnavailable(f"no address ({status})")
        usable = self._usable(answer.get("url"))
        tell_operator("line address", not usable, "slack: the sign-in service named an address for its line that is not its own; it is not used", "slack: the address of the sign-in service's line is its own again")
        if not usable:
            raise ChannelUnavailable
        return answer["url"]

    def _usable(self, url: Any) -> bool:
        """Only the service itself, and encrypted: the SDK speaks in the clear on any port but 443."""
        if not isinstance(url, str) or not url.isascii() or not url.isprintable() or " " in url:
            return False
        try:
            given, own = urlsplit(url), urlsplit(self.address)
            return given.scheme == "wss" and given.hostname == own.hostname and given.port in (None, 443) and "@" not in given.netloc
        except ValueError:
            return False


async def ask_slack(token: str) -> dict[str, Any] | None:
    """Whose token it is, or ``None`` if its app has left the workspace. Opens nothing.

    ``TokenUnknown`` if that cannot be told from the answer.
    """
    from slack_sdk.errors import SlackApiError
    from slack_sdk.web.async_client import AsyncWebClient

    try:
        async with asyncio.timeout(_ANSWER_SECONDS):
            answer = await AsyncWebClient(token=token, timeout=_ANSWER_SECONDS, retry_handlers=[], logger=SILENT).auth_test()
            return {name: answer.get(name) for name in ("user_id", "user")}
    except SlackApiError as exc:
        said = None
        with suppress(Exception):  # A body that is no object, as a proxy's error page.
            said = exc.response.get("error")
        if said in _APP_IS_GONE:
            return None
        if said == "invalid_auth":
            raise TokenUnknown from None
        raise ChannelUnavailable from None
    except Exception:
        raise ChannelUnavailable from None


class _Ending:
    """A TLS socket for a thread that reads and others that write, whose end is an error.

    Python's own is not made for two threads: a read that a write falls into may
    see an end where there is none. So each step has the socket alone, and
    nobody has it while waiting.

    The SDK takes the end for "nothing yet" and reads again without a pause,
    until its own pings show after twenty seconds that nobody is there.
    """

    def __init__(self, sock: ssl.SSLSocket) -> None:
        self._sock = sock
        self._timeout = sock.gettimeout()
        self._alone = threading.Lock()
        sock.settimeout(0)

    def recv(self, size: int) -> bytes:
        data = self._step(lambda: self._sock.recv(size), self._until())
        if not data:
            raise ConnectionResetError("the line has ended")
        return data

    def send(self, data: bytes) -> int:
        """All of it, for the SDK does not look at how much was sent."""
        until, rest = self._until(), memoryview(data)
        while rest:
            rest = rest[self._step(lambda: self._sock.send(rest), until) :]
        return len(data)

    def _until(self) -> float | None:
        return None if self._timeout is None else time.monotonic() + self._timeout

    def _step(self, act: Callable[[], Any], until: float | None) -> Any:
        while True:
            try:
                with self._alone:
                    return act()
            except ssl.SSLWantReadError:
                awaited = selectors.EVENT_READ
            except ssl.SSLWantWriteError:
                awaited = selectors.EVENT_WRITE
            left = None if until is None else until - time.monotonic()
            with selectors.DefaultSelector() as selector:
                try:
                    selector.register(self._sock, awaited)
                except ValueError:  # Closed meanwhile.
                    raise ConnectionResetError("the line has ended") from None
                if (left is not None and left <= 0) or not selector.select(left):
                    raise TimeoutError

    def __getattr__(self, name: str) -> Any:
        return getattr(self._sock, name)


class _State:
    """What tells the SDK's reader to end. Once told, it stays so.

    The SDK's own begins every reading with ``terminated = False``, also when
    the end was asked for a moment before.
    """

    def __init__(self) -> None:
        self._terminated = False

    @property
    def terminated(self) -> bool:
        return self._terminated

    @terminated.setter
    def terminated(self, value: bool) -> None:
        self._terminated = self._terminated or value


def _client_of(state: _State, **options: Any) -> Any:
    from slack_sdk.socket_mode import SocketModeClient

    class Client(SocketModeClient):
        # One session, so one state from its first moment. The SDK swaps it after
        # connecting, and a reader that began before never hears of the end.
        current_session_state = property(lambda client: state if client.current_session is not None else None, lambda client, given: None)

        @property
        def current_session(self) -> Any:
            return self._session

        @current_session.setter
        def current_session(self, session: Any) -> None:
            # Before any thread of the SDK sees the session, and so its socket.
            if session is not None and session.sock is not None:
                session.sock = _Ending(session.sock)
            self._session = session

    return Client(**options)


class SlackLine:
    """One connection, from its dial to its end. ``open``, ``close`` and ``confirm`` block: call them off the loop."""

    def __init__(self, address: str, web_client: Any, *, hear: Callable[[SlackLine, dict[str, Any]], None]) -> None:
        self._address = address
        self._web_client = web_client
        self._hear = hear
        self._loop = asyncio.get_running_loop()
        self._changed = asyncio.Event()
        self._greeted = False
        self._closing = threading.Lock()
        self._client: Any = None
        self._state = _State()
        # Why it did not come up, for the operator: a kind, never an address.
        self.trouble: str | None = None
        self._sock: socket.socket | None = None
        self._down_since: float | None = None
        # The service asked for a new line; this one still works until it ends.
        self.replace = False

    @property
    def down_since(self) -> float | None:
        # The SDK drops a line that has gone quiet without telling anybody.
        if self._down_since is None and not (self._client is not None and self._client.is_connected()):
            self._down_since = time.monotonic()
        return self._down_since

    def open(self) -> bool:
        client = self._client = _client_of(self._state, app_token="", logger=SILENT, web_client=self._web_client, auto_reconnect_enabled=False, receive_buffer_size=65536)
        client.on_message_listeners.append(self._on_text)
        client.on_close_listeners.append(lambda code, reason=None: self._on_end())
        client.on_error_listeners.append(lambda error: self._on_end(type(error).__name__))
        # The SDK dials by itself on a ``disconnect``, with reconnecting off too.
        client.connect_to_new_endpoint = lambda force=False: None
        client.wss_uri = self._address
        client.connect()
        session = client.current_session
        with session.sock_send_lock:  # Held by the SDK while it drops the socket.
            if session.sock is None:
                self.trouble = self.trouble or "the service refused it"
                return False
            self._sock = session.sock._sock
        return True

    def close(self) -> None:
        with self._closing:
            client, self._client = self._client, None
            if client is None:
                return
            # Not the SDK's ``close()``: it leaves the reader's thread behind, and
            # fails half-way if that thread drops the socket at the same moment.
            client.closed = self._state.terminated = True
            runners = (client.current_session_runner, client.message_processor, client.current_app_monitor)
            for runner in runners:
                runner.event.set()
            for step in (
                lambda: client.enqueue_message(None),  # Its thread waits up to a second for a message.
                lambda: self._sock and socket.socket.shutdown(self._sock, socket.SHUT_RDWR),  # And the reader's up to three.
                lambda: client.message_workers.shutdown(wait=False),
            ):
                with suppress(Exception):
                    step()
            until = time.monotonic() + _END_SECONDS
            for runner in runners:
                if runner.is_alive():
                    runner.thread.join(max(0.0, until - time.monotonic()))
            if self._sock is not None:  # Nobody reads it any more.
                self._sock.close()

    def confirm(self, envelope_id: Any) -> None:
        """Say that an event was taken in. If the line is gone, Slack sends the event again."""
        client = self._client
        if client is not None and envelope_id:
            with suppress(Exception):
                client.send_socket_mode_response({"envelope_id": envelope_id})

    async def greeted(self) -> bool:
        """Whether the service has greeted: only then does it hand anything on."""
        with suppress(TimeoutError):
            async with asyncio.timeout(_ANSWER_SECONDS):
                await self._until(lambda: self._greeted)
        return self._greeted and self._down_since is None

    async def over(self) -> None:
        """Until the line has ended, or a new one is asked for."""
        await self._until(lambda: self.replace)

    async def _until(self, reached: Callable[[], bool]) -> None:
        while not reached() and self.down_since is None:
            self._changed.clear()
            with suppress(TimeoutError):
                await asyncio.wait_for(self._changed.wait(), _CHECK_SECONDS)

    # Called by the SDK's threads.

    def _on_text(self, text: str) -> None:
        try:
            envelope = json.loads(text)
        except (ValueError, RecursionError):
            return
        if not isinstance(envelope, dict):
            return
        if envelope.get("type") == "hello":
            self._greeted = True
        elif envelope.get("type") == "disconnect":
            if envelope.get("reason") != "refresh_requested":
                self._on_end()
                return
            self.replace = True
        self._tell()
        self._hear(self, envelope)

    def _on_end(self, trouble: str = "it ended at once") -> None:
        self.trouble = self.trouble or trouble
        if self._down_since is None:
            self._down_since = time.monotonic()
        self._tell()

    def _tell(self) -> None:
        with suppress(RuntimeError):  # The loop has ended.
            self._loop.call_soon_threadsafe(self._changed.set)
