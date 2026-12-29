"""Slack channel — connects via Socket Mode (no public IP needed)."""

from __future__ import annotations

import asyncio
import html
import json
import logging
import math
import random
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit

import httpx
from markdown_to_mrkdwn import SlackMarkdownConverter

from app.channels import slack_line
from app.channels.allowed_users import parse_allowed_users, parse_string_or_int_user_id
from app.channels.base import Channel, ChannelNoConnection, ChannelRefused, ChannelStartRefused, ChannelStopTimeout, ChannelUnavailable
from app.channels.commands import is_known_channel_command
from app.channels.connection_identity import attach_connection_identity
from app.channels.message_bus import (
    CHANNEL_ANSWER_METADATA_KEY,
    INBOUND_FILE_CONTENT_KEY,
    InboundMessage,
    InboundMessageType,
    InboundReservation,
    MessageBus,
    OutboundMessage,
    ResolvedAttachment,
)
from app.channels.slack_app import SlackApp
from app.channels.slack_intake import NotTakenIn
from app.channels.slack_line import SILENT, InstallationRefused, NoWorkspace, SlackLine, TokenUnknown, ask_slack, tell_trouble
from deerflow.uploads.manager import is_upload_staging_file, normalize_filename
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)
SLACK_STOP_TIMEOUT_SECONDS = 5.0
SLACK_START_TIMEOUT_SECONDS = 30.0
SLACK_OUTBOUND_MAX_ATTEMPTS = 3
# Outbound sends run inline on the shared inbound workers, so a long wait would
# hold a worker that other providers also need. A 429 Retry-After up to this
# budget is waited out; a longer one abandons the reply (logged) instead of
# sleeping, and never retries before Slack allows it.
SLACK_MAX_OUTBOUND_RETRY_DELAY_SECONDS = 15.0
# ``chat.postMessage`` cuts a longer text off.
SLACK_MAX_TEXT_CHARS = 40_000
# Messages remembered so that one delivered as two events is refused once.
_REFUSED_POSTS_KEPT = 256
# Match the manager's URL download ceiling. Slack workspace limits may be higher;
# this keeps a single upload from exhausting Gateway memory.
SLACK_MAX_INBOUND_FILE_BYTES = 50 * 1024 * 1024
# Cap total in-memory bytes for one file_share message (N files × per-file max).
SLACK_MAX_INBOUND_MESSAGE_BYTES = SLACK_MAX_INBOUND_FILE_BYTES
# Private download URLs are Slack-hosted; gate Bearer fetches to this suffix.
SLACK_ALLOWED_FILE_HOST_SUFFIXES = frozenset({"files.slack.com"})
# User-authored subtypes we still want to turn into chat turns. Everything else
# (edits, deletes, joins, bot_message, thread_broadcast, …) stays ignored so we
# do not double-fire or treat platform noise as a user message.
_SLACK_ACCEPTED_MESSAGE_SUBTYPES = frozenset({"file_share"})

_slack_md_converter = SlackMarkdownConverter()


def _slack_rate_limit_response(exc: Exception) -> Any | None:
    # The SDK uses urllib directly for the byte transfer between Web API calls.
    if isinstance(exc, HTTPError):
        return exc if exc.code == 429 else None
    response = getattr(exc, "response", None)
    return response if getattr(response, "status_code", None) == 429 else None


def _escape_slack_text(text: str) -> str:
    """Escape Slack's reserved characters (``&``, ``<``, ``>``) in raw message text,
    except a ``>`` at the very start of a line -- Slack's own blockquote marker.

    Slack requires callers to replace these with their HTML entity equivalents
    (``&amp;``, ``&lt;``, ``&gt;``) before sending message text -- an unescaped
    ``<...>`` triggers Slack's own mention/link syntax (e.g. ``<@USERID>``,
    ``<http://url|label>``). See:
    https://api.slack.com/reference/surfaces/formatting#escaping

    This MUST run before ``_slack_md_converter.convert()``, not after: the
    converter emits its own mrkdwn link syntax (``<url|label>``) for real
    markdown links, and that generated syntax must reach Slack unescaped.
    Escaping the raw input first -- and leaving the converter's own output
    alone -- satisfies both requirements. ``html.escape(..., quote=False)``
    replaces ``&`` before ``<``/``>``, so the entities it introduces are never
    re-escaped.

    Only ``&`` and ``<`` neutralize Slack's ``<...>`` mention/link syntax; a
    ``>`` is special to Slack only at the start of a line, where the mrkdwn
    converter passes it through unchanged as a blockquote marker. Escaping
    every ``>`` would turn a quoted line into visible ``&gt;`` text instead of
    a rendered blockquote, so a line-leading ``>`` is restored to a literal
    ``>`` after escaping; a ``>`` anywhere else in the text still escapes.
    """
    escaped = html.escape(text, quote=False)
    return re.sub(r"(?m)^&gt;", ">", escaped)


def _parse_allowed_users(allowed_users: Any) -> frozenset[str] | None:
    """Parse Slack user IDs with the shared fail-closed allowlist semantics."""
    return parse_allowed_users(
        allowed_users,
        parse_user_id=parse_string_or_int_user_id,
        logger=logger,
        channel_name="Slack",
        expected_id="a Slack user ID such as U123456",
        warn_on_scalar_separators=True,
    )


def _strip_leading_slack_bot_mention(text: str, bot_user_id: str | None) -> str:
    if not bot_user_id:
        return text
    if not text.startswith("<@"):
        return text
    end = text.find(">")
    if end <= 2:
        return text
    mentioned_user_id = text[2:end].split("|", 1)[0].lstrip("!")
    if mentioned_user_id != bot_user_id:
        return text
    return text[end + 1 :].lstrip()


def _unescape_slack_text(text: str) -> str:
    """Decode the three entities Slack escapes in message text.

    Slack sends a user-typed ``&``, ``<`` and ``>`` as ``&amp;``, ``&lt;`` and
    ``&gt;`` so that raw ``<...>`` always marks a control sequence (mention,
    link). ``&amp;`` is decoded last so an escaped entity is decoded only once.
    """
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


class _SignIn(tuple):
    """``(bot user, bot name, socket address)``, and the workspace beside them."""

    team_id: str | None = None


_SLACK_KEY_ERRORS = frozenset({"invalid_auth", "token_revoked", "not_authed", "token_expired", "account_inactive", "not_allowed_token_type", "missing_scope", "invalid_app_token"})
# What ``apps.connections.open`` says of the app token.
_SLACK_APP_TOKEN_REASONS = {"invalid_auth": "app-token-refused", "not_allowed_token_type": "app-token-refused", "missing_scope": "app-token-scope"}
_SLACK_PASSING_ERRORS = frozenset({"ratelimited", "internal_error", "fatal_error", "service_unavailable", "request_timeout"})


async def check_sign_in(config: dict[str, Any]) -> tuple[str, str | None, str]:
    """Check both tokens before replacing a working socket. Never log the response.

    Both are Web API calls: no socket is opened here, so a running one keeps
    receiving every event.
    """
    from slack_sdk.errors import SlackApiError
    from slack_sdk.web.async_client import AsyncWebClient

    bot_token_accepted = False
    try:
        async with asyncio.timeout(10):
            client = AsyncWebClient(token=config["bot_token"], timeout=10, retry_handlers=[])
            auth = await client.auth_test()
            bot_token_accepted = True
            endpoint = await client.apps_connections_open(app_token=config["app_token"])
            if not endpoint.get("url"):
                raise ChannelNoConnection
            if not auth.get("user_id"):
                raise ChannelUnavailable
            login = _SignIn((auth["user_id"], auth.get("user"), endpoint["url"]))
            login.team_id = auth.get("team_id")
            return login
    except SlackApiError as exc:
        try:
            error = exc.response.get("error")
        except Exception:  # A body that is no object, as a proxy's error page.
            error = None
        if not isinstance(error, str) or error in _SLACK_PASSING_ERRORS:
            raise ChannelUnavailable from None
        if error in _SLACK_KEY_ERRORS:
            raise ChannelRefused(_SLACK_APP_TOKEN_REASONS.get(error) if bot_token_accepted else "bot-token-refused") from None
        raise (ChannelNoConnection if bot_token_accepted else ChannelStartRefused) from None
    except ChannelNoConnection:
        raise
    except TimeoutError:
        raise (ChannelNoConnection if bot_token_accepted else ChannelUnavailable) from None
    except Exception:
        raise ChannelUnavailable from None


class SlackChannel(Channel):
    """Slack IM channel using Socket Mode (WebSocket, no public IP).

    With the provider's app (``app: provider``) the line comes from its sign-in
    service instead. The channel then keeps it up by itself and goes on sending
    answers while it is down, and it confirms an event only once taken in.

    Configuration keys (in ``config.yaml`` under ``channels.slack``):
        - ``bot_token``: Slack Bot User OAuth Token (xoxb-...).
        - ``app_token``: Slack App-Level Token (xapp-...) for Socket Mode.
        - ``allowed_users``: (optional) List of allowed Slack user IDs, or a
          single Slack user ID as shorthand. Unset, empty or blank = allow
          all. A non-empty value without a valid ID denies everyone.
    """

    def __init__(self, bus: MessageBus, config: dict[str, Any]) -> None:
        super().__init__(name="slack", bus=bus, config=config)
        self._socket_client = None
        self._socket_lost = threading.Event()
        self._socket_connect_future: asyncio.Future[None] | None = None
        self._socket_close_task: asyncio.Task[None] | None = None
        self._web_client = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._allowed_users = _parse_allowed_users(config.get("allowed_users"))
        self._web_client_factory = config.get("web_client_factory")
        self._connection_web_clients: dict[str, tuple[str, Any]] = {}
        self._refused_posts: OrderedDict[tuple[str, str], None] = OrderedDict()
        configured_bot_user_id = config.get("bot_user_id")
        self._bot_user_id = str(configured_bot_user_id).lstrip("@") if configured_bot_user_id else None
        # Of the provider's app only.
        self._line_task: asyncio.Task[None] | None = None
        self._lines: list[SlackLine] = []  # The last is the one in use; an older one is being replaced.
        self._line_wanted_since = 0.0
        self._works: set[asyncio.Task[None]] = set()  # Messages that this channel is taking in.

    # Slack or the service said that the provider's app is in no workspace, and that is stored.
    app_removed = False

    bot_name: str | None = None
    team_id: str | None = None
    app_id: str | None = None

    @property
    def link_values(self) -> dict[str, str | None]:
        """What a link that opens this bot needs, as far as Slack has said it."""
        return {"team": self.team_id, "bot_user": self._bot_user_id, "app_id": self.app_id}

    def _on_socket_message(self, client, message: dict, raw: str | None = None) -> None:
        if message.get("type") != "hello":
            return
        self.link_disabled = False
        info = message.get("connection_info")
        if isinstance(info, dict) and isinstance(info.get("app_id"), str):
            self.app_id = info["app_id"]

    # The service closed the connection because the app's setting for it is off.
    link_disabled = False

    def _on_socket_text(self, message: str) -> None:
        # The SDK acts on a ``disconnect`` envelope itself and hands its reason
        # only to listeners of the raw text.
        if "link_disabled" not in message:
            return
        try:
            envelope = json.loads(message)
        except ValueError:
            return
        if isinstance(envelope, dict) and envelope.get("type") == "disconnect" and envelope.get("reason") == "link_disabled":
            self.link_disabled = True

    @property
    def dialled(self) -> bool:
        """Whether this start got as far as asking for a socket."""
        return self._socket_connect_future is not None

    @property
    def is_running(self) -> bool:
        if self._line_task is not None:
            # It can answer, whether or not anything arrives: see ``line_down_since``.
            return self._running and not self.app_removed and not self._line_task.done()
        client = self._socket_client
        return bool(self._running and client and not self._socket_lost.is_set() and client.is_connected())

    async def wait_for_start(self):
        if self._socket_connect_future is not None:
            await asyncio.wait_for(asyncio.shield(self._socket_connect_future), timeout=SLACK_START_TIMEOUT_SECONDS)

    async def start(self) -> None:
        if self._running:
            return
        if self._socket_client is not None or self._socket_close_task is not None:
            # A timed-out or cancelled stop still owns its SDK work. Reuse its
            # bounded wait rather than replacing a client that can still dial.
            await self.stop()
        if SlackApp.of(self.config).origin == "provider":
            await self._start_with_line()
            return

        try:
            from slack_sdk import WebClient
            from slack_sdk.socket_mode import SocketModeClient
            from slack_sdk.socket_mode.response import SocketModeResponse
        except ImportError:
            logger.error("slack-sdk is not installed. Install it with: uv add slack-sdk")
            return

        self._SocketModeResponse = SocketModeResponse
        if self._web_client_factory is None:
            self._web_client_factory = WebClient

        bot_token = self.config.get("bot_token", "")
        app_token = self.config.get("app_token", "")

        if self.config.get("event_delivery") == "http":
            logger.error("Slack HTTP Events mode is not supported by this channel adapter; use Socket Mode with app_token")
            return

        if not bot_token or not app_token:
            logger.error("Slack channel requires bot_token and app_token")
            return

        endpoint = None
        if self.config.get("catalog_login"):
            try:
                login = self.config.pop("checked_login", None) or await check_sign_in(self.config)
                self._bot_user_id, self.bot_name, endpoint = login
                self.team_id = getattr(login, "team_id", None)
            except ChannelRefused:
                self.credentials_refused = True
                return
            except ChannelUnavailable:
                return
            self._web_client = self._web_client_factory(token=bot_token)
        elif not await self._initialize_operator_web_client(str(bot_token)):
            return
        lost = self._socket_lost = threading.Event()
        self._socket_client = SocketModeClient(
            app_token=app_token,
            web_client=self._web_client,
            **({"auto_reconnect_enabled": False} if endpoint else {}),
        )
        if endpoint:
            self._socket_client.wss_uri = endpoint
            # The SDK forces a new endpoint on a disconnect envelope even
            # with auto-reconnect off. Only the service may dial again.
            # Signal this attempt only, including callbacks after shutdown.
            self._socket_client.on_close_listeners.append(lambda code, reason=None: lost.set())
            self._socket_client.connect_to_new_endpoint = lambda force=False: lost.set()
        self._loop = asyncio.get_event_loop()

        self._socket_client.socket_mode_request_listeners.append(self._on_socket_event)
        if hasattr(self._socket_client, "message_listeners"):
            self._socket_client.message_listeners.append(self._on_socket_message)
        if hasattr(self._socket_client, "on_message_listeners"):
            self._socket_client.on_message_listeners.append(self._on_socket_text)

        self._open_threadsafe_future_intake()
        self._running = True
        self.bus.subscribe_outbound(self._on_outbound)

        # Start socket mode in a background thread.
        # ``_connect_socket_mode`` logs startup failures. Retain the future so
        # stop() can wait for an in-flight dial before closing its socket.
        socket_client = self._socket_client
        self._socket_connect_future = asyncio.get_event_loop().run_in_executor(None, self._connect_socket_mode, socket_client)
        logger.info("Slack socket connection requested")

    def _connect_socket_mode(self, socket_client: Any) -> None:
        """Connect one start attempt's Socket Mode client if it is still current.

        Mirrors the Telegram and Discord channels, whose background threads log
        their errors instead of letting them vanish with the thread.
        """
        if not self._running or socket_client is not self._socket_client:
            return
        try:
            socket_client.connect()
        except Exception:
            logger.exception("[Slack] Socket Mode connection failed; the channel will not receive events")

    async def stop(self) -> None:
        self._running = False
        self.bus.unsubscribe_outbound(self._on_outbound)
        await self._close_and_drain_threadsafe_futures()
        await self._end_works()
        # The SDK can publish a session after close() if connect() is already
        # waiting for its URL. One owned task drains that connect and then
        # closes off-loop. A timeout or cancellation keeps it available for
        # retry; cancelling an executor future would not stop its thread.
        if self._socket_close_task is None and self._socket_client is not None:
            self._socket_close_task = asyncio.create_task(self._close_socket_client(self._socket_client, self._socket_connect_future))
        elif self._socket_close_task is None and self._line_task is not None:
            self._socket_close_task = asyncio.create_task(self._end_line(self._line_task))
        close_task = self._socket_close_task
        if close_task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(close_task), timeout=SLACK_STOP_TIMEOUT_SECONDS)
            except TimeoutError as exc:
                if close_task.done():
                    close_task.result()
                else:
                    raise ChannelStopTimeout("Slack Socket Mode cleanup is still running") from exc
            finally:
                if close_task.done() and self._socket_close_task is close_task:
                    self._socket_close_task = None
        logger.info("Slack channel stopped")

    async def _close_socket_client(self, socket_client: Any, connect_future: asyncio.Future[None] | None) -> None:
        if connect_future is not None:
            await asyncio.shield(connect_future)
        # The SDK's ``close()`` leaves its reader's thread behind. With both told, it ends by itself.
        reader, session = (getattr(socket_client, name, None) for name in ("current_session_runner", "current_session_state"))
        if reader is not None and session is not None:
            reader.event.set()
            session.terminated = True
        await asyncio.to_thread(socket_client.close)
        if self._socket_client is socket_client:
            self._socket_client = None
        if self._socket_connect_future is connect_future:
            self._socket_connect_future = None

    # -- the provider's app: keeping its line -------------------------------

    async def _start_with_line(self) -> None:
        token, service = self.config.get("bot_token"), self.config.get("line_service")
        if service is None or not SlackApp.of(self.config).set_up:
            logger.info("[Slack] the provider's app cannot be used now")
            return
        if not token:  # Slack has taken it out of the workspace, and it was not added again.
            self.credentials_refused = True
            return
        try:
            bot = await ask_slack(token)
        except TokenUnknown:
            tell_trouble("Slack does not know the token of the app")
            # That alone does not say that the app has left. The service knows.
            try:
                await service.new_address()
                return
            except NoWorkspace:
                bot = None
            except (ChannelUnavailable, InstallationRefused):
                return
        except ChannelUnavailable:
            return
        if bot is None:
            # Not stored: it is started again and asks again.
            self.credentials_refused = await self._store_removal()
            return
        self.team_id = str(self.config["team_id"])
        self._bot_user_id = bot["user_id"] or self._bot_user_id
        self.bot_name = bot["user"]
        if self._web_client_factory is None:
            from slack_sdk import WebClient

            self._web_client_factory = WebClient
        self._web_client = self._web_client_factory(token=token, logger=SILENT)
        self._loop = asyncio.get_running_loop()
        self._open_threadsafe_future_intake()
        self._running = True
        self.bus.subscribe_outbound(self._on_outbound)
        self._line_wanted_since = time.monotonic()
        self._line_task = asyncio.create_task(self._keep_line(service), name="slack-line")

    @property
    def line_down_since(self) -> float | None:
        """Since when (``time.monotonic``) nothing arrives though it should; ``None`` while the line is up."""
        if self._line_task is None:
            return None
        # A line is tried before it is in use, and only counts once it is.
        return self._lines[0].down_since if self._lines else self._line_wanted_since

    async def _keep_line(self, service: slack_line.LineService) -> None:
        pause = slack_line.FIRST_PAUSE_SECONDS
        try:
            while True:
                try:
                    line = await self._dial(service)
                    if line is not None:
                        opened = time.monotonic()
                        logger.info("[Slack] the line of the sign-in service is up")
                        await line.over()
                        held = time.monotonic() - opened
                        if held >= slack_line.HELD_SECONDS:
                            pause = slack_line.FIRST_PAUSE_SECONDS
                        if not line.replace:
                            logger.warning("[Slack] the line of the sign-in service is down")
                            self._line_wanted_since = line.down_since or time.monotonic()
                            await self._close_line(line)
                        elif held >= slack_line.FIRST_PAUSE_SECONDS:
                            continue
                except NoWorkspace:
                    if await self._store_removal():
                        self.app_removed = True
                        return
                except InstallationRefused:
                    pause = slack_line.LAST_PAUSE_SECONDS
                except Exception as exc:
                    logger.error("[Slack] the line of the sign-in service failed: %s", type(exc).__name__)
                await self._pause(min(slack_line.LAST_PAUSE_SECONDS, pause * random.uniform(1, 1.25)))
                pause = min(slack_line.LAST_PAUSE_SECONDS, pause * 2)
        finally:
            for line in list(self._lines):
                await self._close_line(line)

    async def _pause(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    async def _dial(self, service: slack_line.LineService) -> SlackLine | None:
        """A new line in use, in place of any earlier one, or ``None`` if none came up."""
        if not self._running or not self.config.get("may_dial", lambda: True)():
            return None
        try:
            address = await service.new_address()
        except ChannelUnavailable as exc:
            tell_trouble(str(exc))
            return None
        line = SlackLine(address, self._web_client, hear=self._on_line)
        up = False
        try:
            up = await await_drained(asyncio.to_thread(line.open)) and await line.greeted()
            tell_trouble(None if up else line.trouble or "no greeting")
        finally:
            if up:
                earlier, self._lines = self._lines, [line]
            else:
                earlier = [line]
            # Also after a cancellation: no thread or socket stays behind.
            for old in earlier:
                await await_drained(asyncio.to_thread(old.close))
        return line if up else None

    async def _close_line(self, line: SlackLine) -> None:
        try:
            await await_drained(asyncio.to_thread(line.close))
        finally:
            if line in self._lines:
                self._lines.remove(line)

    async def _end_line(self, task: asyncio.Task[None]) -> None:
        # Once is not enough: the HTTP client ends its own attempts to connect by
        # cancelling, and one that comes in that moment is lost. The line would
        # come up, and nobody would end it. Closing goes on when cancelled again.
        while not task.done():
            task.cancel()
            await asyncio.wait({task}, timeout=slack_line.CANCEL_AGAIN_SECONDS)
        self._line_task = None

    async def _store_removal(self) -> bool:
        """Store that Slack has taken this adding of the app out of its workspace."""
        try:
            await self.config["app_removed"](str(self.config.get("added") or ""))
            return True
        except Exception as exc:
            logger.error("[Slack] could not store that the app was removed: %s", type(exc).__name__)
            return False

    # -- the provider's app: taking in what arrives --------------------------

    def _on_line(self, line: SlackLine, envelope: dict[str, Any]) -> None:
        """Called by the line's own thread, which must go on reading."""
        if envelope.get("type") == "hello":
            self._on_socket_message(None, envelope)
        elif envelope.get("envelope_id"):
            self._submit_threadsafe_coroutine(self._receive(line, envelope), self._loop, name="take_in", msg_id=None)

    async def _receive(self, line: SlackLine, envelope: dict[str, Any]) -> None:
        async def confirm() -> None:
            await asyncio.to_thread(line.confirm, envelope["envelope_id"])

        payload = envelope.get("payload")
        event = payload.get("event") if isinstance(payload, dict) else None
        try:
            if envelope.get("type") != "events_api" or not isinstance(event, dict):
                await confirm()
            elif payload.get("team_id") != self.team_id:
                logger.warning("[Slack] an event of another workspace was dropped")
                await confirm()
            elif event.get("type") == "app_uninstalled":
                # A late one must not remove an app that was added again since.
                try:
                    gone = await ask_slack(self.config["bot_token"]) is None
                except TokenUnknown:
                    gone = True
                if gone:
                    if not await self._store_removal():
                        return
                    self.app_removed = True
                await confirm()
            elif event.get("type") in ("message", "app_mention"):
                await self._take_in(event, confirm)
            else:
                await confirm()
        except Exception as exc:
            # Its own text may carry what somebody wrote.
            logger.error("[Slack] could not finish an event: %s", type(exc).__name__)

    async def _take_in(self, event: dict[str, Any], confirm: Callable[[], Awaitable[None]]) -> None:
        """Take a message in once, however often it is sent, and then ``confirm``.

        The claim comes before anything the sender can see. ``SlackIntake`` keeps
        what must outlast a try, and this channel.
        """
        began, taken_in = time.monotonic(), time.time()
        if self._retired or not self._running:
            return
        if not self.accepts_message(event.get("ts")) or event.get("bot_id"):
            await confirm()
            return
        if event.get("subtype") == "message_changed":
            edited = event.get("message") or {}
            if not edited.get("bot_id") and not self._is_direct(event):
                codes, _ = self._posted_codes(_unescape_slack_text(edited.get("text") or ""))
                await self._tie_posted_codes(codes, account=str(edited.get("user") or ""), workspace_id=self.team_id)
            await confirm()
            return

        text, files = self._event_text(event), self._extract_inbound_files(event)
        connecting, code = False, None
        if not self._is_direct(event):
            # Tying a code twice changes nothing, so this needs no claim.
            codes, connecting = self._posted_codes(text)
            await self._tie_posted_codes(codes, account=str(event.get("user") or ""), workspace_id=self.team_id)
        if not connecting:
            subtype = event.get("subtype")
            code = self._pending_connect_code(text, direct=self._is_direct(event))
            refused = self._allowed_users is not None and not code and event.get("user", "") not in self._allowed_users
            if (subtype and subtype not in _SLACK_ACCEPTED_MESSAGE_SUBTYPES) or not (text or files) or refused:
                # Not claimed: the same message may come as another event that counts.
                await confirm()
                return

        inbound = self._message_of(event, team_id=self.team_id, text=text, files=files, taken_in=taken_in)

        async def take_in(taken: Callable[[], None]) -> None:
            if connecting:
                taken()
                await self._refuse_posted_code(event, team_id=self.team_id)
            elif code:
                await self._bind_connection_from_connect_code(event=event, team_id=self.team_id, code=code, bound=taken)
            else:
                await self._publish_from_line(inbound, began=began)

        key = (self.team_id, str(event.get("channel") or ""), str(event.get("ts") or ""))
        work = self.config["intake"].take(key, inbound, self.bus, take_in)
        self._works.add(work.task)
        work.task.add_done_callback(self._works.discard)
        if await asyncio.shield(work.settled):
            await confirm()

    async def _publish_from_line(self, inbound: InboundMessage, *, began: float) -> None:
        reservation = self._reserve_inbound(inbound) if self._running else None
        if reservation is None:
            raise NotTakenIn
        try:
            async with asyncio.timeout(slack_line.LOOK_UP_SECONDS):
                inbound = await self._attach_connection_identity(inbound, team_id=self.team_id)
                serves = self._serves(inbound)
                locale = await self._reply_locale.locale_for(inbound.owner_user_id) if serves and self._reply_locale else None
            late = threading.Event()

            def tell_sender() -> None:
                self._add_reaction(inbound.chat_id, inbound.metadata["message_id"], "eyes")
                if serves and not late.is_set():
                    self._send_running_reply(inbound.chat_id, inbound.thread_ts, locale)

            # Before the queue, so that no answer precedes it, but not at any price.
            try:
                await asyncio.wait_for(asyncio.to_thread(tell_sender), began + slack_line.TAKE_IN_SECONDS - time.monotonic())
            except TimeoutError:
                late.set()
            # Once a stop has begun, nothing would send the answer from here.
            if not self._running or not self._commit_reserved_inbound(reservation, inbound):
                raise NotTakenIn
        finally:
            reservation.release()

    async def _end_works(self) -> None:
        """Let messages under way and their replies come to an end, but not for long.

        What has not ended by then goes on without this channel, and gives its claim back.
        """
        if self._works:
            await asyncio.wait(set(self._works), timeout=slack_line.STOP_SECONDS)
            for task in self._works:
                task.cancel()
            if self._works:
                await asyncio.wait(set(self._works), timeout=slack_line.STOP_SECONDS / 2)

    async def send(self, msg: OutboundMessage, *, _max_retries: int = SLACK_OUTBOUND_MAX_ATTEMPTS) -> None:
        web_client = await self._get_web_client_for_message(msg)
        if not web_client:
            return

        kwargs: dict[str, Any] = {
            "channel": msg.chat_id,
            "text": _slack_md_converter.convert(_escape_slack_text(msg.text)),
        }
        if msg.thread_ts:
            kwargs["thread_ts"] = msg.thread_ts

        said = await self._claim_thread_hint(msg, len(kwargs["text"]))
        delivered = False
        if said:
            # After the conversion: the mention of the bot is markup, on purpose.
            kwargs["text"] = f"{kwargs['text']}\n\n{said}"

        async def post_message() -> None:
            nonlocal delivered
            await asyncio.to_thread(web_client.chat_postMessage, **kwargs)
            delivered = True
            # Add a completion reaction to the thread root
            if msg.thread_ts and not self._retired:
                await asyncio.to_thread(
                    self._add_reaction_with_client,
                    web_client,
                    msg.chat_id,
                    msg.thread_ts,
                    "white_check_mark",
                )

        try:
            try:
                await self._send_with_retry(
                    post_message,
                    max_retries=_max_retries,
                    log_prefix="[Slack]",
                )
            except Exception:
                # Add failure reaction on error
                if msg.thread_ts and not self._retired:
                    try:
                        await asyncio.to_thread(
                            self._add_reaction_with_client,
                            web_client,
                            msg.chat_id,
                            msg.thread_ts,
                            "x",
                        )
                    except Exception:
                        pass
                raise
        finally:
            # A failure or a cancellation: the next answer says it instead.
            if said and not delivered:
                await asyncio.shield(self._release_thread_hint(msg.connection_id))

    async def _release_thread_hint(self, connection_id: str) -> None:
        try:
            await self._connection_repo.release_thread_hint(connection_id)
        except Exception:
            logger.warning("[Slack] could not give back the reply hint")

    async def _claim_thread_hint(self, msg: OutboundMessage, answer_length: int) -> str | None:
        """How to go on, under the first answer a connected account gets."""
        if not (msg.metadata.get(CHANNEL_ANSWER_METADATA_KEY) and msg.connection_id and msg.thread_ts and self._connection_repo is not None):
            return None
        direct = msg.chat_id.startswith("D")
        bot = f"<@{self._bot_user_id}>" if self._bot_user_id else f"@{self.bot_name or self.config.get('product_name') or 'bot'}"
        text = await self._connect_reply_text("reply_here" if direct else "reply_here_channel", owner_user_id=msg.owner_user_id, bot=bot)
        if answer_length + 2 + len(text) > SLACK_MAX_TEXT_CHARS:
            return None  # It would be cut off: left to a later answer.
        try:
            return text if await self._connection_repo.claim_thread_hint(msg.connection_id) else None
        except Exception:
            logger.warning("[Slack] could not record the reply hint")
            return None

    def _outbound_retry_delay(self, attempt: int, exc: Exception) -> float:
        """Wait out a Slack HTTP 429 before the next outbound attempt.

        ``WebClient`` keeps the SDK's default handlers, which retry connection
        errors only, so the channel handles rate limits. The header is seconds.
        A missing or unusable hint keeps ``2**attempt``, and a shorter hint
        does not shrink it. A hint above ``SLACK_MAX_OUTBOUND_RETRY_DELAY_SECONDS``
        re-raises the 429 to stop retries: sleeping that long
        would occupy a shared inbound worker, and retrying sooner would be
        rejected again.
        """
        delay = super()._outbound_retry_delay(attempt, exc)
        hint = self._slack_retry_after_seconds(exc)
        if hint is None:
            return delay
        if hint > SLACK_MAX_OUTBOUND_RETRY_DELAY_SECONDS:
            logger.warning(
                "[Slack] Retry-After %ss exceeds the inline wait budget of %ss; abandoning the send",
                hint,
                SLACK_MAX_OUTBOUND_RETRY_DELAY_SECONDS,
            )
            raise exc
        return max(delay, hint)

    @staticmethod
    def _slack_retry_after_seconds(exc: Exception) -> float | None:
        response = _slack_rate_limit_response(exc)
        headers = getattr(response, "headers", None)
        items = getattr(headers, "items", None)
        if not callable(items):
            return None
        raw = None
        for key, value in items():
            if str(key).lower() == "retry-after":
                raw = value
                break
        if isinstance(raw, (list, tuple)):
            raw = raw[0] if raw else None
        if raw is None or isinstance(raw, bool):
            return None
        try:
            hint = float(raw)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(hint):
            return None
        return hint

    async def send_file(self, msg: OutboundMessage, attachment: ResolvedAttachment) -> bool:
        web_client = await self._get_web_client_for_message(msg)
        if not web_client:
            return False

        try:
            kwargs: dict[str, Any] = {
                "channel": msg.chat_id,
                # Reuse these bytes if the sandbox replaces the file during backoff.
                "file": await asyncio.to_thread(attachment.actual_path.read_bytes),
                "filename": attachment.filename,
                "title": attachment.filename,
            }
            if msg.thread_ts:
                kwargs["thread_ts"] = msg.thread_ts

            for attempt in range(SLACK_OUTBOUND_MAX_ATTEMPTS):
                if self._retired:
                    return False
                try:
                    await asyncio.to_thread(web_client.files_upload_v2, **kwargs)
                    break
                except Exception as exc:
                    # A lost response from completeUploadExternal can follow a
                    # successful share. Only replay a confirmed rate-limit rejection.
                    if attempt + 1 == SLACK_OUTBOUND_MAX_ATTEMPTS or _slack_rate_limit_response(exc) is None:
                        raise
                    delay = self._outbound_retry_delay(attempt, exc)
                    logger.warning("[Slack] File upload rate limited, retrying in %ss", delay)
                    await asyncio.sleep(delay)
            logger.info("[Slack] file uploaded: %s to channel=%s", attachment.filename, msg.chat_id)
            return True
        except Exception:
            logger.exception("[Slack] failed to upload file: %s", attachment.filename)
            return False

    # -- internal ----------------------------------------------------------

    async def _initialize_operator_web_client(self, bot_token: str) -> bool:
        self._web_client = self._web_client_factory(token=bot_token)
        if self._bot_user_id is not None and not self.config.get("verify_sign_in"):
            return True
        try:
            auth_info = await asyncio.to_thread(self._web_client.auth_test)
            user_id = auth_info.get("user_id") if isinstance(auth_info, dict) else None
            if user_id is None:
                auth_get = getattr(auth_info, "get", None)
                user_id = auth_get("user_id") if callable(auth_get) else None
            if isinstance(user_id, str) and user_id:
                self._bot_user_id = user_id
                name = auth_info.get("user")
                self.bot_name = name if isinstance(name, str) else None
                return True
        except Exception:
            logger.warning("[Slack] sign-in failed")
        return False

    async def _web_client_for_connection(self, connection_id: str | None):
        """Resolve a WebClient for *connection_id*, falling back to the operator client.

        WebClient keeps its own HTTP session and rate-limit state, so reuse one
        per connection until its token changes. Shared by outbound sends and
        inbound private-file downloads so the cache cannot drift.
        """
        if connection_id and self._connection_repo is not None:
            credentials = await self._connection_repo.get_credentials(connection_id)
            access_token = credentials.get("access_token") if credentials else None
            if not access_token:
                return self._web_client
            cached = self._connection_web_clients.get(connection_id)
            if cached is not None and cached[0] == access_token:
                return cached[1]
            if self._web_client_factory is None:
                from slack_sdk import WebClient

                self._web_client_factory = WebClient
            web_client = self._web_client_factory(token=access_token)
            self._connection_web_clients[connection_id] = (access_token, web_client)
            return web_client
        return self._web_client

    async def _get_web_client_for_message(self, msg: OutboundMessage):
        return await self._web_client_for_connection(msg.connection_id)

    @staticmethod
    def _add_reaction_with_client(web_client, channel_id: str, timestamp: str, emoji: str) -> None:
        try:
            web_client.reactions_add(
                channel=channel_id,
                timestamp=timestamp,
                name=emoji,
            )
        except Exception as exc:
            if "already_reacted" not in str(exc):
                logger.warning("[Slack] failed to add reaction %s: %s", emoji, exc)

    def _add_reaction(self, channel_id: str, timestamp: str, emoji: str) -> None:
        """Add an emoji reaction to a message (best-effort, non-blocking)."""
        if not self._web_client:
            return
        self._add_reaction_with_client(self._web_client, channel_id, timestamp, emoji)

    def _send_running_reply(self, channel_id: str, thread_ts: str, locale: str | None = None) -> None:
        """Send a 'Working on it......' reply in the thread (called from SDK thread)."""
        if not self._web_client:
            return
        from app.channels.reply_locale import connect_reply_text

        locale = locale or getattr(self._reply_locale, "default_locale", "en-US")
        try:
            self._web_client.chat_postMessage(
                channel=channel_id,
                text=f":hourglass_flowing_sand: {connect_reply_text('working', provider=self.name, locale=locale)}",
                thread_ts=thread_ts,
            )
            logger.info("[Slack] 'Working on it...' reply sent in channel=%s, thread_ts=%s", channel_id, thread_ts)
        except Exception:
            logger.exception("[Slack] failed to send running reply in channel=%s", channel_id)

    def _on_socket_event(self, client, req) -> None:
        """Called by slack-sdk for each Socket Mode event."""
        if not self._running:
            return
        try:
            # Acknowledge the event
            response = self._SocketModeResponse(envelope_id=req.envelope_id)
            client.send_socket_mode_response(response)

            event_type = req.type
            if event_type != "events_api":
                return

            if self._bot_user_id is None:
                authorization = next((item for item in req.payload.get("authorizations", []) if isinstance(item, dict)), None)
                user_id = authorization.get("user_id") if authorization else None
                if isinstance(user_id, str) and user_id:
                    self._bot_user_id = user_id

            event = req.payload.get("event", {})
            etype = event.get("type", "")

            # Handle message events (DM or @mention)
            if etype in ("message", "app_mention"):
                self._handle_message_event(
                    event,
                    team_id=req.payload.get("team_id") or req.payload.get("team") or event.get("team"),
                )

        except Exception:
            logger.exception("Error processing Slack event")

    def _handle_message_event(self, event: dict, *, team_id: str | None = None) -> None:
        taken_in = time.time()
        if not self.accepts_message(event.get("ts")):
            return
        if event.get("bot_id"):
            return
        if event.get("subtype") == "message_changed":
            # An edit can put a code where others read it: tie it, answer nothing.
            edited = event.get("message") or {}
            if not edited.get("bot_id") and not self._is_direct(event):
                codes, _ = self._posted_codes(_unescape_slack_text(edited.get("text") or ""))
                if codes and self._loop and self._loop.is_running():
                    tie = self._tie_posted_codes(codes, account=str(edited.get("user") or ""), workspace_id=team_id)
                    self._submit_threadsafe_coroutine(tie, self._loop, name="tie_edited_codes", msg_id=event.get("ts"))
            return

        text = self._event_text(event)

        # Before any filter: whatever becomes of the message, others can read it.
        if not self._is_direct(event):
            codes, connecting = self._posted_codes(text)
            if codes or connecting:
                if not (self._loop and self._loop.is_running()) or not self._submit_threadsafe_coroutine(
                    self._handle_posted_codes(event, team_id=team_id, text=text, codes=codes, connecting=connecting, taken_in=taken_in),
                    self._loop,
                    name="posted_connect_codes",
                    msg_id=event.get("ts"),
                ):
                    logger.info("[Slack] main loop stopped before a posted connection code could be tied")
                return

        self._continue_message_event(event, team_id=team_id, text=text, taken_in=taken_in)

    def _event_text(self, event: dict) -> str:
        text = event.get("text", "").strip()
        if event.get("type") == "app_mention":
            text = _strip_leading_slack_bot_mention(text, self._bot_user_id)
        # Decode after mention stripping: a real mention is a raw <@...>, while
        # a user-typed "<@...>" arrives as &lt;@...&gt; and must stay text.
        return _unescape_slack_text(text)

    @staticmethod
    def _is_direct(event: dict) -> bool:
        """Whether only the bot and the sender read it. Direct channel IDs begin with D."""
        return event.get("channel_type") == "im" or str(event.get("channel") or "").startswith("D")

    async def _handle_posted_codes(self, event: dict, *, team_id: str | None, text: str, codes: list[str], connecting: bool, taken_in: float) -> None:
        account = str(event.get("user") or "")
        await self._tie_posted_codes(codes, account=account, workspace_id=team_id)
        if not connecting:
            # Ordinary chat: it goes on, off the loop as on the SDK's thread.
            if not self._retired:
                await asyncio.to_thread(self._continue_message_event, event, team_id=team_id, text=text, taken_in=taken_in)
            return
        await self._refuse_posted_code(event, team_id=team_id)

    async def _refuse_posted_code(self, event: dict, *, team_id: str | None) -> None:
        account = str(event.get("user") or "")
        reply = await self._posted_code_refusal(account=account, workspace_id=team_id)
        channel_id = str(event.get("channel") or "")
        key = (channel_id, str(event.get("ts") or ""))
        if key in self._refused_posts or self._retired:
            return
        self._refused_posts[key] = None
        while len(self._refused_posts) > _REFUSED_POSTS_KEPT:
            self._refused_posts.popitem(last=False)
        await self._post_connection_reply(channel_id, reply, str(event.get("thread_ts") or event.get("ts") or ""))

    def _continue_message_event(self, event: dict, *, team_id: str | None, text: str, taken_in: float) -> None:
        # Ignore platform subtypes we do not handle as chat.
        # file_share is a user upload (optional caption + files[]) and must not
        # be dropped just because Slack sets subtype.
        subtype = event.get("subtype")
        if subtype and subtype not in _SLACK_ACCEPTED_MESSAGE_SUBTYPES:
            return

        user_id = event.get("user", "")
        files = self._extract_inbound_files(event)
        if not text and not files:
            return

        connect_code = self._pending_connect_code(text, direct=self._is_direct(event))
        if connect_code:
            if self._loop and self._loop.is_running():
                scheduled = self._submit_threadsafe_coroutine(
                    self._bind_connection_from_connect_code(
                        event=event,
                        team_id=team_id,
                        code=connect_code,
                    ),
                    self._loop,
                    name="bind_connection",
                    msg_id=event.get("ts"),
                )
                if not scheduled:
                    logger.info("[Slack] main loop stopped before channel connection bind could be scheduled")
            return

        # Check allowed users after connect-code handling so browser-initiated
        # binding can bootstrap a new external identity.
        if self._allowed_users is not None and user_id not in self._allowed_users:
            logger.debug("Ignoring message from non-allowed user: %s", user_id)
            return

        inbound = self._message_of(event, team_id=team_id, text=text, files=files, taken_in=taken_in)
        channel_id, thread_ts = inbound.chat_id, inbound.thread_ts

        if self._loop and self._loop.is_running():
            reservation = self._reserve_inbound(inbound)
            if reservation is None:
                return
            # Acknowledge with an eyes reaction
            self._add_reaction(channel_id, event.get("ts", thread_ts), "eyes")
            try:
                if self._connection_repo is None:
                    # Nobody to look up: the "running" reply goes out from here.
                    if self._serves(inbound):
                        self._send_running_reply(channel_id, thread_ts)
                    # Reservation bounds callbacks scheduled from the SDK
                    # thread; no coroutine/Future waits for queue capacity.
                    self._loop.call_soon_threadsafe(self._commit_reserved_inbound, reservation, inbound)
                else:
                    scheduled = self._submit_threadsafe_coroutine(
                        self._publish_inbound_with_connection(inbound, reservation=reservation, team_id=team_id),
                        self._loop,
                        name="publish_inbound",
                        msg_id=event.get("ts", thread_ts),
                        reservation=reservation,
                    )
                    if not scheduled:
                        logger.info("[Slack] main loop stopped before reserved inbound could be scheduled")
            except RuntimeError:
                reservation.release()
                logger.info("[Slack] main loop stopped before reserved inbound could be scheduled")

    def _message_of(self, event: dict, *, team_id: str | None, text: str, files: list[dict[str, Any]], taken_in: float) -> InboundMessage:
        thread_ts = event.get("thread_ts") or event.get("ts", "")
        if is_known_channel_command(text):
            msg_type = InboundMessageType.COMMAND
        else:
            msg_type = InboundMessageType.CHAT

        # topic_id: use thread_ts as the topic identifier.
        # For threaded messages, thread_ts is the root message ts (shared topic).
        # For non-threaded messages, thread_ts is the message's own ts (new topic).
        inbound = self._make_inbound(
            chat_id=event.get("channel", ""),
            user_id=event.get("user", ""),
            text=text,
            msg_type=msg_type,
            thread_ts=thread_ts,
            files=files,
            metadata={
                # team_id is already resolved (payload team_id/team, else event team) by the caller.
                "team_id": team_id,
                "message_id": event.get("ts"),
                "client_msg_id": event.get("client_msg_id"),
            },
            sent=event.get("ts"),
            taken_in=taken_in,
        )
        inbound.topic_id = thread_ts
        return inbound

    async def receive_file(self, msg: InboundMessage, thread_id: str, *, user_id: str | None = None) -> InboundMessage:
        """Download inbound Slack file_share attachments for the shared upload pipeline.

        Slack private download URLs require the bot token in an Authorization
        header, so this adapter never hands those URLs to the generic HTTP
        reader. Bytes cross to ``ChannelManager`` through
        ``INBOUND_FILE_CONTENT_KEY`` (same shape as Telegram).
        """
        del thread_id, user_id
        if not msg.files:
            return msg

        web_client = await self._get_web_client_for_inbound(msg)
        token = getattr(web_client, "token", None) if web_client is not None else None
        if not isinstance(token, str) or not token:
            notice = "[Slack attachment unavailable: bot token missing]"
            msg.text = f"{msg.text}\n\n{notice}" if msg.text else notice
            msg.files = []
            return msg

        materialized: list[dict[str, Any]] = []
        unavailable: list[str] = []
        materialized_bytes = 0

        for file_info in msg.files:
            if not isinstance(file_info, dict):
                continue

            filename = self._safe_inbound_filename(file_info.get("filename"), "attachment")
            declared_size = self._file_size(file_info.get("size"))
            if declared_size is not None and declared_size > SLACK_MAX_INBOUND_FILE_BYTES:
                logger.warning("[Slack] inbound file exceeds download limit, skipping: %s", filename)
                unavailable.append(f"{filename} (exceeds the download limit)")
                continue
            if declared_size is not None and materialized_bytes + declared_size > SLACK_MAX_INBOUND_MESSAGE_BYTES:
                logger.warning("[Slack] inbound message exceeds aggregate download limit, skipping: %s", filename)
                unavailable.append(f"{filename} (exceeds the message download limit)")
                continue

            url = file_info.get("url_private_download")
            if not isinstance(url, str) or not url.strip():
                logger.error("[Slack] cannot download inbound file without url_private_download: %s", filename)
                unavailable.append(f"{filename} (download unavailable)")
                continue

            url = url.strip()
            if not self._is_allowed_private_file_url(url):
                logger.warning("[Slack] inbound file URL host is not allowlisted, skipping: %s", filename)
                unavailable.append(f"{filename} (download unavailable)")
                continue

            remaining_budget = SLACK_MAX_INBOUND_MESSAGE_BYTES - materialized_bytes
            per_file_cap = min(SLACK_MAX_INBOUND_FILE_BYTES, remaining_budget)
            if per_file_cap <= 0:
                logger.warning("[Slack] inbound message aggregate download budget exhausted, skipping: %s", filename)
                unavailable.append(f"{filename} (exceeds the message download limit)")
                continue

            try:
                content = await self._download_private_file(url, token, max_bytes=per_file_cap)
            except Exception as exc:
                logger.error(
                    "[Slack] failed to download inbound file %s: %s",
                    filename,
                    type(exc).__name__,
                )
                unavailable.append(f"{filename} (download failed)")
                continue

            if content is None:
                # Stream aborted for size; encoding refusals raise above.
                unavailable.append(f"{filename} (exceeds the download limit)")
                continue

            if len(content) > SLACK_MAX_INBOUND_FILE_BYTES:
                logger.warning("[Slack] downloaded inbound file exceeds limit, skipping: %s", filename)
                unavailable.append(f"{filename} (exceeds the download limit)")
                continue
            if materialized_bytes + len(content) > SLACK_MAX_INBOUND_MESSAGE_BYTES:
                logger.warning("[Slack] downloaded inbound file exceeds aggregate message limit, skipping: %s", filename)
                unavailable.append(f"{filename} (exceeds the message download limit)")
                continue

            materialized.append(
                {
                    "type": "image" if file_info.get("type") == "image" else "file",
                    "filename": filename,
                    "mime_type": file_info.get("mime_type") if isinstance(file_info.get("mime_type"), str) else "application/octet-stream",
                    "size": len(content),
                    INBOUND_FILE_CONTENT_KEY: content,
                }
            )
            materialized_bytes += len(content)

        msg.files = materialized
        if unavailable:
            notice = f"[Slack attachment unavailable: {', '.join(unavailable)}]"
            msg.text = f"{msg.text}\n\n{notice}" if msg.text else notice
        return msg

    async def _get_web_client_for_inbound(self, msg: InboundMessage):
        """Resolve the WebClient whose token can fetch private Slack files."""
        return await self._web_client_for_connection(msg.connection_id)

    @classmethod
    def _is_allowed_private_file_url(cls, url: str) -> bool:
        """Gate Bearer downloads to https://*.files.slack.com (and the bare host)."""
        try:
            parsed = urlsplit(url)
        except ValueError:
            return False
        if parsed.scheme != "https":
            return False
        host = (parsed.hostname or "").lower()
        if not host:
            return False
        return any(host == suffix or host.endswith(f".{suffix}") for suffix in SLACK_ALLOWED_FILE_HOST_SUFFIXES)

    async def _download_private_file(self, url: str, token: str, *, max_bytes: int = SLACK_MAX_INBOUND_FILE_BYTES) -> bytes | None:
        """Stream a Slack private file URL with Bearer auth; never log the URL.

        Returns ``None`` only when the streamed body exceeds *max_bytes*.
        A non-identity ``Content-Encoding`` raises so callers can report
        ``(download failed)`` instead of a misleading size-limit notice.
        """
        chunks: list[bytes] = []
        total = 0
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0)) as client:
            async with client.stream(
                "GET",
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept-Encoding": "identity",
                },
            ) as response:
                response.raise_for_status()
                encoding = (response.headers.get("content-encoding") or "").strip().lower()
                if encoding and encoding != "identity":
                    logger.warning(
                        "[Slack] inbound file response uses Content-Encoding %r, dropping before decode",
                        encoding,
                    )
                    raise RuntimeError(f"unsupported content-encoding: {encoding}")
                async for chunk in response.aiter_raw():
                    total += len(chunk)
                    if total > max_bytes:
                        logger.warning(
                            "[Slack] inbound file exceeds %d bytes download limit, dropping",
                            max_bytes,
                        )
                        return None
                    chunks.append(chunk)
        return b"".join(chunks)

    @classmethod
    def _extract_inbound_files(cls, event: dict) -> list[dict[str, Any]]:
        """Build token-free file descriptors from a Slack message event."""
        raw_files = event.get("files")
        if not isinstance(raw_files, list):
            return []

        files: list[dict[str, Any]] = []
        for index, raw in enumerate(raw_files):
            if not isinstance(raw, dict):
                continue
            download_url = raw.get("url_private_download") or raw.get("url_private")
            if not isinstance(download_url, str) or not download_url.strip():
                continue
            file_id = raw.get("id")
            mime_type = raw.get("mimetype")
            if not isinstance(mime_type, str) or not mime_type:
                mime_type = "application/octet-stream"
            fallback = f"slack-file-{file_id if isinstance(file_id, str) and file_id else index}.bin"
            filename = cls._safe_inbound_filename(raw.get("name") or raw.get("title"), fallback)
            is_image = mime_type.startswith("image/") or str(raw.get("filetype") or "").lower() in {
                "png",
                "jpg",
                "jpeg",
                "gif",
                "webp",
                "bmp",
            }
            files.append(
                {
                    "type": "image" if is_image else "file",
                    "file_id": file_id if isinstance(file_id, str) else None,
                    "filename": filename,
                    "mime_type": mime_type,
                    "size": cls._file_size(raw.get("size")),
                    # Private URL only — Authorization is attached in receive_file.
                    "url_private_download": download_url.strip(),
                }
            )
        return files

    @staticmethod
    def _safe_inbound_filename(value: Any, fallback: str) -> str:
        if not isinstance(value, str):
            return fallback
        try:
            candidate = normalize_filename(value.strip())
        except (UnicodeError, ValueError):
            return fallback
        if is_upload_staging_file(candidate) or any(ord(char) < 32 for char in candidate):
            return fallback
        return candidate

    @staticmethod
    def _file_size(value: Any) -> int | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value if value >= 0 else None
        if isinstance(value, float) and value.is_integer() and value >= 0:
            return int(value)
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
        return None

    async def _publish_inbound_with_connection(
        self,
        inbound,
        *,
        reservation: InboundReservation,
        team_id: str | None = None,
    ) -> None:
        try:
            inbound = await self._attach_connection_identity(inbound, team_id=team_id)
            if self._serves(inbound) and not self._retired:
                # Before the commit, so that no answer can precede it.
                locale = await self._reply_locale.locale_for(inbound.owner_user_id) if self._reply_locale else None
                await asyncio.to_thread(self._send_running_reply, inbound.chat_id, inbound.thread_ts, locale)
            self._commit_reserved_inbound(reservation, inbound)
        finally:
            reservation.release()

    async def _attach_connection_identity(self, inbound, *, team_id: str | None = None):
        workspace_id = str(team_id or inbound.metadata.get("team_id") or "")
        return await attach_connection_identity(
            inbound,
            repo=self._connection_repo,
            provider="slack",
            workspace_id=workspace_id,
        )

    async def _bind_connection_from_connect_code(self, *, event: dict, team_id: str | None, code: str, bound: Callable[[], None] | None = None) -> bool:
        """``bound`` is called once the code is dealt with, before the slow look at the names."""
        if self._connection_repo is None or not code:
            return False

        channel_id = event.get("channel")
        if not isinstance(channel_id, str) or not channel_id:
            return True
        user_id = event.get("user")
        message_ts = event.get("ts")
        thread_ts = str(event.get("thread_ts") or message_ts or "")
        if not isinstance(user_id, str) or not user_id or not isinstance(team_id, str) or not team_id:
            await self._post_connection_reply(channel_id, await self._connect_reply_text("incomplete"), thread_ts)
            return True

        async def display(method, field, **kwargs):
            try:
                response = await asyncio.wait_for(asyncio.to_thread(getattr(self._web_client, method), **kwargs), timeout=3)
                info = response.get(field) or {}
                value = (info.get("profile") or {}).get("display_name") or info.get("real_name") or info.get("name")
                return value[:200] if isinstance(value, str) else None
            except Exception:
                return None

        # Confirm before optional lookups so a slow directory cannot expire a valid code.
        # Slack message timestamps are unique within their channel.
        confirmation = await self._connection_repo.confirm_binding(
            state=code,
            provider="slack",
            external_account_id=user_id,
            workspace_id=team_id,
            platform_event_id=f"{channel_id}:{message_ts}" if isinstance(message_ts, str) and message_ts else None,
            metadata={"team_id": team_id, "channel_id": channel_id},
        )
        if bound is not None:
            bound()
        if confirmation and not confirmation.replayed and hasattr(self._connection_repo, "save_names"):
            person, workspace = await asyncio.gather(display("users_info", "user", user=user_id), display("team_info", "team", team=team_id))
            if person or workspace:
                try:
                    await self._connection_repo.save_names(confirmation.connection_id, confirmation.owner_user_id, person, workspace)
                except Exception:
                    logger.warning("Could not save Slack display names")
        if confirmation is None:
            text = await self._connect_reply_text("invalid_code")
        else:
            text = await self._connect_reply_text("already_processed" if confirmation.replayed else "connected", owner_user_id=confirmation.owner_user_id, direct=self._is_direct(event))
        await self._post_connection_reply(channel_id, text, thread_ts)
        return True

    async def _post_connection_reply(self, channel_id: str, text: str, thread_ts: str | None = None) -> None:
        if not self._web_client or not channel_id:
            return
        kwargs: dict[str, Any] = {"channel": channel_id, "text": text}
        if thread_ts:
            kwargs["thread_ts"] = thread_ts
        try:
            await asyncio.to_thread(self._web_client.chat_postMessage, **kwargs)
        except Exception:
            logger.exception("[Slack] failed to send connection reply in channel=%s", channel_id)
