"""One explicitly started SDK Application per managed bot, on the owning loop.

Product plans and worker receipts belong to the outbox. This adapter only sends
the exact claimed part, and never inherits the deployment-wide bot lifecycle.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import secrets
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from html import escape
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import unquote, urlsplit

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Update, User
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, InvalidToken, NetworkError, RetryAfter, TelegramError
from telegram.ext import AIORateLimiter, Application, ApplicationHandlerStop, CallbackQueryHandler, ChatMemberHandler, CommandHandler, Defaults, ExtBot, ManagedBotUpdatedHandler, MessageHandler, TypeHandler, filters

from app.channels.execution import ChannelExecutionContext
from app.channels.inbound_leases import InboundFileLease, saved_file_key
from app.channels.telegram import TelegramChannel
from app.telegram_bots.capped_download import ManagedHTTPXRequest
from app.telegram_bots.open_questions import look, takers
from app.telegram_bots.render import render, render_plain
from app.telegram_bots.settings import silent_now
from app.telegram_bots.skills import slash_skill_outcome
from app.telegram_bots.split import utf16_units
from app.telegram_bots.strangers import BAD_CODE_REPLIES_PER_SENDER_PER_HOUR as BAD_CODE_REPLIES_PER_SENDER_PER_HOUR
from app.telegram_bots.strangers import STRANGER_MAP_MAX as STRANGER_MAP_MAX
from app.telegram_bots.strangers import STRANGER_REPLIES_PER_BOT_PER_HOUR as STRANGER_REPLIES_PER_BOT_PER_HOUR
from app.telegram_bots.strangers import STRANGER_REPLY_EVERY_SECONDS as STRANGER_REPLY_EVERY_SECONDS
from app.telegram_bots.strangers import StrangerLedger as StrangerLedger
from app.telegram_bots.token_pattern import TOKEN_BODY as TOKEN_BODY
from app.telegram_bots.token_pattern import TOKEN_IN_TEXT
from deerflow.agent_instances import timed_tasks
from deerflow.runtime.runs.terminal import failure_chain
from deerflow.utils.file_io import await_drained

if TYPE_CHECKING:
    from app.channels.message_bus import OutboundMessage
    from app.telegram_bots.acts import Acts
    from app.telegram_bots.callbacks import CallbackRepository, Prompts
    from app.telegram_bots.commands import CallbackCommands
    from app.telegram_bots.config import TelegramBotsConfig
    from app.telegram_bots.inbox import InboxRow
    from app.telegram_bots.links import BotLink, BotLinkRepository
    from app.telegram_bots.model_source import ModelSource
    from app.telegram_bots.producer import DeliveryEligibility, Outbox, OutboxItem, SendingPart
    from app.telegram_bots.settings import SettingsRepository

LIMITER_HOLD_MAX_SECONDS = 5
EDIT_HASHES_PER_BOT = 256
MEDIA_UNSUPPORTED_EVERY_SECONDS = 60
AGENT_OFF_EVERY_SECONDS = 3600
LIMITED_AFTER_SECONDS = 600
_SKILL_REPLIES = {"off": "cmd.skill_off", "unavailable": "cmd.skill_unavailable", "failed": "cmd.skill_failed"}
# /assign is the older word for /task. It goes on working, and nothing shows it.
FIXED_COMMANDS = ("work", "task", "assign", "synths", "new", "stop", "settings", "help", "web", "status", "privacy", "agent", "bootstrap", "goal", "models", "memory")
_TOKEN_PASTED = re.compile(TOKEN_IN_TEXT)
logger = logging.getLogger(__name__)


@dataclass
class _Admission:
    link: Any
    update_id: int
    task: asyncio.Task
    acknowledged: bool = False
    error: BaseException | None = None


_ADMISSION: ContextVar[_Admission | None] = ContextVar("telegram_ingress_admission", default=None)


class LongRetryAfter(TelegramError):
    def __init__(self, seconds: float) -> None:
        super().__init__("Server retry deferred")
        self.seconds = seconds


@dataclass(frozen=True)
class LiveRequestFence:
    check: Callable[[], Awaitable[None]]


class ManagedExtBot(ExtBot):
    def _insert_defaults(self, data):
        # The pinned SDK treats the empty string as an empty InputPollOption
        # sequence. Telegram's empty initial draft requires a string on wire.
        empty_draft = "draft_id" in data and data.get("text") == ""
        super()._insert_defaults(data)
        if empty_draft:
            data["text"] = ""


class BoundedRateLimiter(AIORateLimiter):
    """Retain the pinned parent's math/retries with an independent short hold."""

    def __init__(self, *args, monotonic: Callable[[], float] | None = None, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, **kwargs) -> None:
        kwargs.setdefault("max_retries", 2)
        super().__init__(*args, **kwargs)
        self._short_hold_until = 0.0
        self._monotonic, self._sleep = monotonic, sleep

    def _time(self) -> float:
        return self._monotonic() if self._monotonic else asyncio.get_running_loop().time()

    async def process_request(self, callback, args, kwargs, endpoint, data, rate_limit_args):
        fence = rate_limit_args if type(rate_limit_args) is LiveRequestFence else None

        async def guarded(*callback_args, **callback_kwargs):
            while (remaining := self._short_hold_until - self._time()) > 0:
                await self._sleep(remaining)
            if fence is not None:
                await fence.check()
            try:
                return await callback(*callback_args, **callback_kwargs)
            except RetryAfter as error:
                seconds = error._retry_after.total_seconds()
                if seconds > LIMITER_HOLD_MAX_SECONDS:
                    raise LongRetryAfter(seconds) from None
                self._short_hold_until = max(self._short_hold_until, self._time() + seconds + 0.1)
                raise

        return await super().process_request(guarded, args, kwargs, endpoint, data, None if fence is not None else rate_limit_args)


@dataclass(frozen=True)
class SendContext:
    link_id: str
    chat_id: int | None
    binding_generation: int
    token_revision: int
    purpose: str
    expected_policy: str | None = None
    expected_lifecycle: str | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.link_id, str)
            or not self.link_id
            or len(self.link_id) > 32
            or type(self.binding_generation) is not int
            or self.binding_generation < 0
            or type(self.token_revision) is not int
            or self.token_revision < 0
            or self.chat_id is not None
            and (type(self.chat_id) is not int or self.chat_id == 0)
            or self.purpose not in {"bound_message", "stranger", "profile", "group", "callback", "optional"}
            or self.purpose == "bound_message"
            and (self.chat_id is None or self.chat_id <= 0)
            or self.expected_policy is not None
            and (type(self.expected_policy) is not str or self.expected_policy not in {"allowed", "protected", "off"})
        ):
            raise ValueError("invalid-send-context")
        if self.expected_lifecycle is not None and self.expected_lifecycle not in {"access.agent_off", "agent.paused", "agent.deleted"}:
            raise ValueError("invalid-send-context")


@dataclass(frozen=True)
class TokenVerification:
    status: str  # valid, rejected, unverified, retired
    user: User | None = None
    retry_after_seconds: float | None = None


class TransportServices(Protocol):
    config: TelegramBotsConfig
    links: BotLinkRepository
    outbox: Outbox
    settings: SettingsRepository
    tls_context: Any
    strangers: StrangerLedger
    product_name: str
    model_source: ModelSource | None
    callbacks: CallbackRepository | None
    prompts: Prompts | None
    acts: Acts | None
    commands: CallbackCommands | None

    async def prepare_live_owner(self, owner_user_id: str) -> Any: ...

    async def prepare_ingress_values(self, link: BotLink) -> dict: ...

    async def notice_access_off(self, link: BotLink) -> None: ...

    async def protect_notice(self, context: SendContext) -> bool: ...

    async def eligibility(self, link: BotLink, item: OutboxItem, part: dict | None) -> DeliveryEligibility: ...

    def channel(self, link_id: str) -> TelegramBotChannel | None: ...

    def send_allowed(self) -> bool: ...


def _now() -> datetime:
    return datetime.now(UTC)


def _invalid_status(error: InvalidToken) -> int | None:
    """Initialization wraps the description in a token-bearing exception."""
    seen = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, InvalidToken):
            description = str(current).strip().casefold()
            if description == "unauthorized":
                return 401
            if description == "not found":
                return 404
        current = current.__cause__
    return None


class TelegramBotChannel(TelegramChannel):
    def __init__(
        self,
        *,
        link: BotLink,
        token: str,
        supervisor: TransportServices,
        monotonic: Callable[[], float] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        now: Callable[[], datetime] = _now,
    ) -> None:
        # Only the parent's stateless parsing helpers are inherited. Its
        # lifecycle, bus subscription and thread/loop ownership never run.
        self.name, self.link, self._running = "telegram", link, False
        self._transport_revision = link.token_revision
        self._services = supervisor
        self._monotonic, self._sleep, self._now = monotonic, sleep, now
        self._callback_locale: tuple[str, int, str] | None = None
        self._verify_lock, self._lifecycle_lock, self._success_lock = asyncio.Lock(), asyncio.Lock(), asyncio.Lock()
        self._verify_task: asyncio.Task[TokenVerification] | None = None
        self._verify_not_before = 0.0
        self._first_401: float | None = None
        self._close_task: asyncio.Task | None = None
        self._deferred_close: asyncio.Task | None = None
        self._stopping = False
        self._ingress_lock = asyncio.Lock()
        self._ingress_tasks: set[asyncio.Task] = set()
        self._file_tasks: set[asyncio.Task] = set()
        self._edit_hashes: OrderedDict[tuple, bytes] = OrderedDict()
        self._unsupported_at: dict[tuple, float] = {}
        self._agent_gone_at = float("-inf")
        self._needs_success = True
        self._failure_serial = 0
        self._refused_since = None
        factory = getattr(supervisor, "request_factory", ManagedHTTPXRequest)
        self._requests = (
            factory(connection_pool_size=8, httpx_kwargs={"verify": supervisor.tls_context}),
            factory(connection_pool_size=1, httpx_kwargs={"verify": supervisor.tls_context}),
        )
        self._application = (
            Application.builder()
            .bot(
                ManagedExtBot(
                    token=token,
                    request=self._requests[0],
                    get_updates_request=self._requests[1],
                    defaults=Defaults(link_preview_options=LinkPreviewOptions(is_disabled=True), allow_sending_without_reply=True),
                    rate_limiter=BoundedRateLimiter(overall_max_rate=30, overall_time_period=1, max_retries=2, monotonic=monotonic, sleep=sleep),
                )
            )
            .updater(None)
            .job_queue(None)
            .build()
        )
        self._register_handlers()

    @property
    def transport_revision(self) -> int:
        return self._transport_revision

    @property
    def services(self) -> TransportServices:
        return self._services

    @property
    def application(self) -> Application:
        return self._application

    @property
    def bot(self):
        return self._application.bot

    @property
    def supports_streaming(self) -> bool:
        # Qualified previews join the exact persisted run independently.
        return False

    def _time(self) -> float:
        return self._monotonic() if self._monotonic else asyncio.get_running_loop().time()

    async def refresh_link(self) -> BotLink | None:
        current = await self._services.links.update_if_current(self.link.id, token_revision=self.transport_revision)
        if current is not None:
            self.link = current
        return current

    def _failure(self) -> None:
        self._needs_success = True
        self._failure_serial += 1

    async def read_bot_flags(self) -> bool:
        """What only getMe reports, stored for the token that asked."""
        return await self._success(await self.bot.get_me())

    async def record_poll_success(self, *, recovered: bool = False) -> bool:
        if type(recovered) is not bool:
            raise ValueError("invalid-recovery-fact")
        return await self._success(recovered=recovered)

    async def _success(self, user: User | None = None, *, recovered: bool = False) -> bool:
        async with self._success_lock:
            if recovered:
                self._failure()
            serial = self._failure_serial
            current = await self.refresh_link()  # current-token guard even when throttled
            if current is None:
                return False
            if user is not None and user.id != current.bot_id:
                raise NetworkError("Bot identity mismatch")
            facts = {}
            if user is not None:
                facts.update(can_manage_bots=bool(user.can_manage_bots), topics_enabled=bool(user.has_topics_enabled and not user.allows_users_to_create_topics))
            now = self._now()
            last_ok = current.last_ok_at
            record_success = self._needs_success or last_ok is None or (now - last_ok).total_seconds() >= 60
            if record_success:
                facts.update(last_ok_at=now, last_error=None, last_error_at=None)
            if facts:
                current = await self._services.links.update_if_current(current.id, token_revision=self.transport_revision, **facts)
                if current is None:
                    return False
                self.link = current
            if record_success:
                self._needs_success = self._failure_serial != serial
            if user is not None:
                self._first_401 = None
            return True

    async def _learn_locale(self) -> None:
        """A press's alert cannot wait for a read, so it uses this. A process starts with no text sent yet."""
        link = self.link
        settings = await await_drained(self._services.settings.get(link.owner_user_id))
        if settings is not None:
            self._callback_locale = (link.owner_user_id, link.binding_generation, settings.locale)

    async def _after_any_success(self) -> None:
        from sqlalchemy.exc import SQLAlchemyError

        try:
            await self._success()
        except SQLAlchemyError:
            # The SDK has already returned its acknowledgement. Auxiliary
            # connectivity bookkeeping cannot turn that known send into retry.
            self._failure()

    async def _after_send_success(self, *, counts: bool = True) -> None:
        """An accepted message, file or keyboard change ends a run of refusals."""
        from sqlalchemy.exc import SQLAlchemyError

        await self._after_any_success()
        if not counts:
            return
        self._refused_since = None
        if self.link.limited_since is not None:
            try:
                await self._write_limited(None)
            except (SQLAlchemyError, ValueError):
                pass  # The next accepted send clears it.

    async def _send_refused_by_limit(self) -> None:
        """A durable send gave up on a 429. Ten minutes of that reaches the bot's row."""
        from sqlalchemy.exc import SQLAlchemyError

        now = self._now()
        if self._refused_since is None:
            self._refused_since = now
        elif self.link.limited_since is None and (now - self._refused_since).total_seconds() >= LIMITED_AFTER_SECONDS:
            try:
                await self._write_limited(self._refused_since)
            except (SQLAlchemyError, ValueError):
                self._refused_since = None  # The next refusal starts the wait again.

    async def _write_limited(self, since) -> None:
        await self._services.links.update(self.link.id, limited_since=since)
        self.link = replace(self.link, limited_since=since)

    def _chat_message_sent(self, chat_id, topic):
        turns = getattr(self._services, "turns", None)
        if turns is not None:
            turns.message_sent(self, chat_id=chat_id, topic=topic)

    async def _shutdown_resources(self) -> None:
        try:
            if self.application.running:
                await self.application.stop()
            await self.application.shutdown()
        finally:
            # Application.shutdown is a no-op after failed initialize, although
            # Bot.initialize may already have initialized both request clients.
            try:
                await self.bot.shutdown()
            finally:
                # SDK initialization can fail before its requests-initialized
                # flag is set. Close both exact clients, not only the Bot flag.
                results = await asyncio.gather(*(request.shutdown() for request in self._requests), return_exceptions=True)
                self._running = False
                for result in results:
                    if isinstance(result, BaseException):
                        raise result

    async def _close(self) -> None:
        if self._close_task is None or self._close_task.done():
            self._close_task = asyncio.create_task(self._shutdown_resources())
        await asyncio.shield(self._close_task)

    async def _close_after_verification(self) -> None:
        if self._verify_task is not None:
            await asyncio.gather(self._verify_task, return_exceptions=True)
        async with self._lifecycle_lock:
            if not self.application.running:
                await self._close()

    async def start(self) -> None:
        if self._deferred_close is not None:
            await asyncio.shield(self._deferred_close)
        async with self._lifecycle_lock:
            if self.application.running:
                return
            self._stopping = False
            try:
                verdict = await self.wait_token_verification()
                if verdict is not None and verdict.status in {"retired", "rejected"}:
                    raise NetworkError("Transport unavailable")
                if await self.refresh_link() is None:
                    raise NetworkError("Transport retired")
                await self._learn_locale()
                await self.application.initialize()
                if not await self._success(self.bot.bot):
                    raise NetworkError("Transport retired")
                await self.application.start()
                self._running = True
            except InvalidToken as error:
                self._failure()
                try:
                    await self.verify_token(error, from_get_me=True)
                except asyncio.CancelledError:
                    self._deferred_close = asyncio.create_task(self._close_after_verification())
                    raise
                finally:
                    if self._verify_task is None or self._verify_task.done():
                        await self._close()
                raise NetworkError("Telegram initialization incomplete") from None
            except BaseException:
                self._failure()
                await self._close()
                raise

    async def stop(self) -> None:
        self._stopping = True
        for task in tuple(self._file_tasks):
            task.cancel()
        await await_drained(self._drain_file_reads())
        turns = getattr(self._services, "turns", None)
        if turns is not None:
            await turns.retire(self)
        for task in tuple(self._ingress_tasks):
            task.cancel()
        await await_drained(self._drain_ingress())
        if self._verify_task is not None:
            if not self._verify_task.done():
                self._verify_task.cancel()
            await asyncio.gather(self._verify_task, return_exceptions=True)
        if self._deferred_close is not None:
            await asyncio.shield(self._deferred_close)
        async with self._lifecycle_lock:
            await self._close()

    async def verify_token(self, error: InvalidToken | None = None, *, from_get_me: bool = False) -> TokenVerification:
        async with self._verify_lock:
            if self._stopping:
                return TokenVerification("retired")
            if error is not None:
                self._failure()
            remaining = self._verify_not_before - self._time()
            if remaining > 0:
                return TokenVerification("unverified", retry_after_seconds=remaining)
            if self._verify_task is None or self._verify_task.done():
                if self._verify_task is not None and not self._verify_task.cancelled():
                    self._verify_task.exception()
                self._verify_task = asyncio.create_task(self._verify_token(error, from_get_me=from_get_me))
            check = self._verify_task
        return await asyncio.shield(check)

    async def wait_token_verification(self) -> TokenVerification | None:
        latest = None
        while True:
            async with self._verify_lock:
                if self._stopping:
                    return TokenVerification("retired")
                check = self._verify_task
                if check is None or check.done():
                    if check is not None and not check.cancelled():
                        check.exception()
                    if self._verify_not_before <= self._time():
                        return latest
                    check = self._verify_task = asyncio.create_task(self._wait_verification_retry())
            latest = await asyncio.shield(check)
            if latest.retry_after_seconds is None or self._verify_not_before <= self._time():
                return latest

    async def _wait_verification_retry(self) -> TokenVerification:
        while (remaining := self._verify_not_before - self._time()) > 0:
            await self._sleep(remaining)
        if self._stopping or await self.refresh_link() is None:
            return TokenVerification("retired")
        # A failed start closed its clients. Full Application.initialize, not a
        # bare getMe on those closed clients, owns the next startup attempt.
        if not self.application.running:
            return TokenVerification("unverified")
        return await self._verify_token(None, from_get_me=False)

    def _verification_retry(self, error: LongRetryAfter | RetryAfter) -> TokenVerification:
        seconds = error.seconds if isinstance(error, LongRetryAfter) else error._retry_after.total_seconds()
        self._failure()
        self._verify_not_before = max(self._verify_not_before, self._time() + seconds)
        self._log_failure("getMe", error)
        return TokenVerification("unverified", retry_after_seconds=max(0, self._verify_not_before - self._time()))

    async def _verify_token(self, error: InvalidToken | None, *, from_get_me: bool) -> TokenVerification:
        from app.telegram_bots.polling import TOKEN_RECHECK_SECONDS

        if await self.refresh_link() is None:
            return TokenVerification("retired")
        if self.link.health == "token_rejected":
            return TokenVerification("rejected")
        status = _invalid_status(error) if from_get_me and error is not None else None
        if not from_get_me:
            try:
                user = await self.bot.get_me()
            except (LongRetryAfter, RetryAfter) as failure:
                verdict = self._verification_retry(failure)  # retain before SQL can fail
                if await self.refresh_link() is None:
                    return TokenVerification("retired")
                return verdict
            except InvalidToken as failure:
                self._failure()
                status = _invalid_status(failure)
            except TelegramError as failure:
                self._failure()
                self._log_failure("getMe", failure)
                return TokenVerification("unverified" if await self.refresh_link() is not None else "retired")
            else:
                return TokenVerification("valid", user) if await self._success(user) else TokenVerification("retired")
        if await self.refresh_link() is None:
            return TokenVerification("retired")
        if status == 404:
            self._first_401 = None
            return TokenVerification("valid")
        if status != 401:
            return TokenVerification("unverified")
        if self._first_401 is None:
            self._first_401 = self._time()
        elif self._time() - self._first_401 >= TOKEN_RECHECK_SECONDS:
            current = await self._services.links.set_health(self.link.id, "token_rejected", holds=True, expected_token_revision=self.transport_revision)
            if current is None:
                return TokenVerification("retired")
            self.link = current
            return TokenVerification("rejected")
        deadline = self._first_401 + TOKEN_RECHECK_SECONDS
        while (remaining := deadline - self._time()) > 0:
            await self._sleep(remaining)
        if self._stopping or await self.refresh_link() is None:
            return TokenVerification("retired")
        return await self._verify_token(None, from_get_me=False)

    async def handle_update(self, update: Update) -> bool:
        async with self._ingress_lock:
            if not self.application.running or self._stopping or not self._send_allowed() or self._services.channel(self.link.id) is not self:
                return False
            current = await await_drained(self.refresh_link())
            if current is None:
                return False
            admission = _Admission(current, update.update_id, asyncio.current_task())
            marker = _ADMISSION.set(admission)
            try:
                await self.application.process_update(update)
                if admission.error is not None:
                    raise admission.error
                return admission.acknowledged
            finally:
                _ADMISSION.reset(marker)

    async def refuse_update(self, update: Update, error: BaseException) -> None:
        """Let go of an update that failed every attempt, or it stops this bot for good."""
        logger.warning("telegram_bots update_skipped link=%s bot=%s update=%s cause=%s", self.link.id, self.link.bot_id, update.update_id, failure_chain(error))
        message, link = update.message, self.link
        if message is not None and message.chat.type == "private":
            # Before a person is bound, their `/start` is the one thing that can get here.
            purpose = "bound_message" if message.chat_id == link.chat_id else "stranger"
            key = "stop.failed" if timed_tasks.SYNTH_TASKS_READY and self._command(message)[0] == "stop" else "update.refused"
            self._spawn_ingress(self._ingress_notice(key, self._context(link, message.chat_id, purpose), reply_to=message.message_id))

    def answer_unheard_press(self, update: Update) -> None:
        """Answer a press that is let go without knowing whether it is old or new."""
        query, link = update.callback_query, self.link
        key = "tap.failed" if query.from_user.id == link.telegram_user_id else "stale.other_person"
        chat = query.message.chat.id if query.message is not None else None
        self._spawn_ingress(self.answer_press(query.id, key, context=self._context(link, chat, "callback")))

    def _register_handlers(self) -> None:
        self.application.add_handler(TypeHandler(Update, self._gate), group=-1)
        new = filters.UpdateType.MESSAGE
        handlers = (
            ChatMemberHandler(self._on_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER),
            ManagedBotUpdatedHandler(self._on_managed_bot),
            CallbackQueryHandler(self._on_callback, pattern=r"^h1:[0-9a-f]{32}$"),
            CallbackQueryHandler(self._on_unknown_callback),
            MessageHandler(filters.UpdateType.EDITED_MESSAGE, self._on_edited),
            MessageHandler(new & filters.StatusUpdate.ALL, self._on_service),
            MessageHandler(new & (filters.Regex(_TOKEN_PASTED) | filters.CaptionRegex(_TOKEN_PASTED)), self._on_token_pasted),
            CommandHandler("start", self._cmd_start, filters=new),
            CommandHandler(FIXED_COMMANDS, self._on_command, filters=new),
            MessageHandler(new & filters.TEXT & filters.COMMAND, self._on_text),
            MessageHandler(new & filters.TEXT & ~filters.COMMAND, self._on_text),
            MessageHandler(new & (filters.PHOTO | filters.Document.ALL), self._on_text),
            MessageHandler(new & filters.VOICE, self._on_voice),
            MessageHandler(new & filters.ALL, self._on_unsupported),
        )
        for handler in handlers:
            self.application.add_handler(handler, group=0)
        self.application.add_error_handler(self._on_error, block=True)

    def _admission(self, update) -> _Admission:
        admission = _ADMISSION.get()
        if admission is None or admission.task is not asyncio.current_task() or admission.update_id != update.update_id:
            raise RuntimeError("unowned-ingress-update")
        return admission

    def _classified(self, update, *, remember=False) -> None:
        admission = self._admission(update)
        admission.acknowledged = True
        message = update.message
        if remember and message is not None and (message.text is not None or message.caption is not None):
            value = message.text if message.text is not None else message.caption
            key = (admission.link.binding_generation, message.chat_id, message.message_id)
            self._edit_hashes[key] = hashlib.sha256(value.encode("utf-8")).digest()
            self._edit_hashes.move_to_end(key)
            while len(self._edit_hashes) > EDIT_HASHES_PER_BOT:
                self._edit_hashes.popitem(last=False)

    @staticmethod
    def _same_scope(left, right) -> bool:
        fields = ("id", "owner_user_id", "agent_kind", "agent_ref", "bot_id", "token_revision", "binding_generation", "connection_id", "telegram_user_id", "chat_id")
        return right is not None and all(getattr(left, field) == getattr(right, field) for field in fields)

    def command_text(self, message) -> str:
        """The message without the `@bot` Telegram adds to a command, which is the words the person meant."""
        admission = _ADMISSION.get()
        captured = admission.link if admission is not None and admission.task is asyncio.current_task() else self.link
        return self._strip_bot_username_from_leading_command((message.text or "").lstrip(), captured.bot_username)

    def _command(self, message) -> tuple[str, list[str]]:
        from app.telegram_bots.turns import forward_origin

        if forward_origin(message)[0]:
            return "", []  # Someone else's words are material, not the person's command.
        words = self.command_text(message).split()
        return (words[0][1:].lower(), words[1:]) if words and words[0].startswith("/") else ("", [])

    def _context(self, link, chat_id, purpose) -> SendContext:
        return SendContext(link.id, chat_id, link.binding_generation, self.transport_revision, purpose)

    async def _ingress_current(self, context: SendContext) -> bool:
        if not await self._notice_context_current(context):
            return False
        return self.link.health in {"ok", "agent_unavailable"} and self.link.state != "held" and self._send_allowed()

    async def _input_current(self, captured) -> bool:
        current = await await_drained(self.refresh_link())
        return self._same_scope(captured, current) and self.application.running and not self._stopping and self._services.channel(captured.id) is self and self._send_allowed() and current.health in {"ok", "agent_unavailable"}

    def _callback_current(self, captured) -> bool:
        return bool(self._same_scope(captured, self.link) and self.transport_revision == captured.token_revision and self.application.running and not self._stopping and self._services.channel(captured.id) is self and self._send_allowed())

    def _spawn_ingress(self, coroutine) -> bool:
        if self._stopping or not self.application.running or not self._send_allowed() or self._services.channel(self.link.id) is not self:
            coroutine.close()
            return False
        marker = _ADMISSION.set(None)
        try:
            task = self.application.create_task(coroutine, update=None, name="telegram-disposable-ingress")
        finally:
            _ADMISSION.reset(marker)
        self._ingress_tasks.add(task)
        task.add_done_callback(self._ingress_tasks.discard)
        return True

    async def _drain_ingress(self) -> None:
        await asyncio.gather(*tuple(self._ingress_tasks), return_exceptions=True)

    async def _on_error(self, update, context) -> None:
        logger.warning("telegram_bots handler_failed link=%s bot=%s cause=%s", self.link.id, self.link.bot_id, failure_chain(context.error))
        admission = _ADMISSION.get()
        if admission is not None and admission.task is asyncio.current_task() and update is not None and admission.update_id == update.update_id:
            admission.error = context.error
            raise ApplicationHandlerStop

    async def _gate(self, update, context) -> None:
        admission = self._admission(update)
        link = admission.link
        if not self._send_allowed() or self._stopping or self._services.channel(link.id) is not self or link.health not in {"ok", "agent_unavailable"}:
            raise ApplicationHandlerStop
        user, chat = update.effective_user, update.effective_chat
        if update.api_kwargs.get("stopped_message_generation") is not None:
            turns = getattr(self._services, "turns", None)
            if turns is not None and link.state == "connected":
                await turns.native_stop(self, update)
            self._classified(update)
            raise ApplicationHandlerStop
        if update.managed_bot is not None:
            return
        if chat is not None and chat.type != "private":
            member = update.my_chat_member
            if member is not None and member.new_chat_member.user.id == link.bot_id and member.old_chat_member.status in {"left", "kicked"} and member.new_chat_member.status in {"member", "administrator"}:
                self._spawn_ingress(self.leave_group(self._context(link, chat.id, "group")))
            self._classified(update)
            raise ApplicationHandlerStop
        if update.my_chat_member is not None:
            return
        message = update.message
        pins = getattr(self._services, "work_status_pins", None)
        if pins is not None and message is not None and message.pinned_message is not None and user is not None and user.is_bot and user.id == link.bot_id and chat is not None and chat.id == link.chat_id and link.state == "connected":
            await pins.delete_service(self, link, message)
            self._classified(update)
            raise ApplicationHandlerStop
        word, arguments = self._command(message) if message is not None else ("", [])
        if link.state == "waiting_connect" and word == "start" and arguments and link.bind_mode == "code" and user is not None and not user.is_bot:
            return
        if user is None or user.is_bot or user.id != link.telegram_user_id:
            if update.callback_query is not None:
                self._spawn_ingress(self.answer_press(update.callback_query.id, "stale.other_person", context=self._context(link, chat.id if chat else None, "callback")))
            elif message is not None and user is not None and not user.is_bot and user.id > 0 and self._services.strangers.seen(link.bot_id, user.id, self._time()):
                self._spawn_ingress(self._ingress_notice("stranger.waiting" if link.state == "waiting_connect" else "stranger", self._context(link, message.chat_id, "stranger")))
            self._classified(update)
            raise ApplicationHandlerStop
        if link.state == "held":
            self._spawn_ingress(self._services.notice_access_off(link))
            self._classified(update)
            raise ApplicationHandlerStop
        if chat is None or chat.id != user.id or chat.id != link.chat_id:
            if update.callback_query is not None:
                self._spawn_ingress(self.answer_press(update.callback_query.id, "stale.other_person", context=self._context(link, chat.id if chat else None, "callback")))
            self._classified(update)
            raise ApplicationHandlerStop
        if message is not None and link.state == "blocked":
            checker = await self._services.prepare_live_owner(link.owner_user_id)
            if not await self._input_current(link):
                raise ApplicationHandlerStop
            await await_drained(self._services.links.mark_unblocked_if_current(link, check_live_owner=checker))
            current = await await_drained(self.refresh_link())
            if not self._same_scope(link, current) or current.state != "connected":
                raise ApplicationHandlerStop
            admission.link = current
        if message is not None and link.agent_kind == "instance" and self._only_the_agent_can_answer(message, word):
            key, _identity = await self._services.authority.instance_lifecycle(link)
            if key is not None:
                self._spawn_ingress(self._services.notice_instance_unavailable(link, file_input=bool(message.photo or message.document)))
                self._classified(update)
                raise ApplicationHandlerStop
        if message is not None and link.health == "agent_unavailable" and link.agent_kind == "custom_agent" and self._only_the_agent_can_answer(message, word):
            # Nothing past here can answer, and the sender holds every ordinary reply on this health.
            now = self._time()
            if now - self._agent_gone_at >= AGENT_OFF_EVERY_SECONDS:
                self._agent_gone_at = now
                self._spawn_ingress(self._tell_agent_gone(link))
            self._classified(update)
            raise ApplicationHandlerStop
        if message is not None or update.callback_query is not None:
            await self._note_person_active(admission.link)

    async def _note_person_active(self, link) -> None:
        """Quiet hours and the web's row read this. Once a minute is enough, and a failed write must not cost the message."""
        now = self._now()
        if link.last_update_at is not None and (now - link.last_update_at).total_seconds() < 60:
            return
        try:
            current = await await_drained(self._services.links.update_if_current(link.id, token_revision=self.transport_revision, last_update_at=now))
        except Exception:
            return
        if current is not None:
            self.link = current

    def _only_the_agent_can_answer(self, message, word) -> bool:
        """A pasted token still has to go, and a running turn can still be stopped."""
        if any(_TOKEN_PASTED.search(value or "") for value in (message.text, message.caption)):
            return False
        turns = getattr(self._services, "turns", None)
        return not (word == "stop" and turns is not None and turns.has_turn(self, topic=message.message_thread_id))

    async def _tell_agent_gone(self, link) -> None:
        context = self._context(link, link.chat_id, "bound_message")
        if await self._ingress_notice("custom_agent.deleted", context, agent=link.bot_name or link.agent_ref, product=self._services.product_name) is None:
            self._agent_gone_at = float("-inf")  # Not sent, so the next message tries again.

    async def _on_my_chat_member(self, update, context) -> None:
        link, member = self._admission(update).link, update.my_chat_member
        if member.chat.type == "private" and member.chat.id == link.chat_id and member.new_chat_member.user.id == link.bot_id:
            if member.new_chat_member.status == "kicked":
                await await_drained(self._services.links.mark_blocked_if_current(link_id=link.id, chat_id=member.chat.id, binding_generation=link.binding_generation, token_revision=self.transport_revision))
            elif member.new_chat_member.status == "member" and link.state == "blocked":
                checker = await self._services.prepare_live_owner(link.owner_user_id)
                if not await self._input_current(link):
                    return
                await await_drained(self._services.links.mark_unblocked_if_current(link, check_live_owner=checker))
        self._classified(update)

    async def _on_managed_bot(self, update, context) -> None:
        logger.info("telegram_bots managed_update_ignored link=%s bot=%s", self.link.id, self.link.bot_id)
        self._classified(update)

    async def _on_callback(self, update, context) -> None:
        from app.telegram_bots.callbacks import CallbackHandler

        repository = getattr(self._services, "callbacks", None)
        if repository is None or getattr(self._services, "commands", None) is None:
            await self._on_unknown_callback(update, context)
            return
        captured = self._admission(update).link
        query = update.callback_query

        async def execute(channel, row):
            turns = getattr(self._services, "turns", None)
            flush = getattr(turns, "flush_inputs", None)
            try:
                if flush is not None:
                    await flush(channel, topic=row.message_thread_id)
                await channel.execute_callback(row, query_id=query.id, update_id=update.update_id)
            except Exception as error:
                await channel._tell_press_failed(row, error, link=captured, update_id=update.update_id)

        async def refusal(link, row):
            # Everyone with access may give an assignment or start work, and the owner answers questions, so each
            # press of these buttons says when access is what is missing.
            from app.telegram_bots.press_permissions import ACCESS_PRESSES

            if row.kind not in ACCESS_PRESSES or link.agent_kind != "instance":
                return None
            state, _identity = await self._services.authority.instance_lifecycle(link)
            return state if state == "access.agent_off" else None

        handler = CallbackHandler(repository, execute=execute, refusal=refusal)
        self._spawn_ingress(handler.press(self, query, captured_link=captured))
        self._classified(update)

    async def _tell_press_failed(self, row, error, *, link, update_id) -> None:
        """The acknowledgement has gone, so what stopped a press goes out as a reply.

        A spent button and a keyless refusal stay silent: that press lost to one that worked or is working.
        """
        from app.telegram_bots.callbacks import CallbackRefused

        refused = isinstance(error, CallbackRefused)
        if not refused:
            logger.warning("telegram_bots press_failed link=%s bot=%s kind=%s cause=%s", link.id, link.bot_id, row.kind, failure_chain(error))
        saved = await self._services.callbacks.get(row.id)
        if refused and error.key is None or saved is None or saved.consumed_at is not None or not self._callback_current(link):
            return
        # A saved answer has already left its keyboard, so there is no button to tap again.
        key = error.key if refused else "error.generic" if "publication_owner" in saved.payload else "tap.failed"
        source_id = f"press:{row.id}:{update_id}"
        if key == "agent.paused":
            # Any other reply waits until the synth is resumed, and then it is no longer true.
            _state, synth = await self._services.authority.instance_lifecycle(link)
            part = {"kind": "text", "source_ref": {"key": key, "values": {"name": synth.name}}}
            await self._services.outbox.plan_status_notice(link, source_id=source_id, parts=[part], message_thread_id=row.message_thread_id)
            return
        await self.send_text(key, source_id=source_id, reply_to=row.message_id, thread=row.message_thread_id, _captured_link=link)

    async def execute_callback(self, row, *, query_id=None, update_id=None):
        """Perform a press. What the account's own permissions refuse is said so, whichever step finds it out."""
        from app.telegram_bots.authority import CeilingRefused
        from app.telegram_bots.callbacks import CallbackRefused
        from app.telegram_bots.press_permissions import REPLACEABLE, permission_denial

        link = deepcopy(self.link)
        denial = await permission_denial(self._services, link, row)
        if denial is not None:
            raise CallbackRefused(denial)
        try:
            return await self._perform_callback(row, query_id=query_id, update_id=update_id)
        except CallbackRefused as refused:
            # A press already refused for another reason keeps that reason, unless the permission is what refused it.
            if refused.key not in REPLACEABLE or (denial := await permission_denial(self._services, link, row)) is None:
                raise
            raise CallbackRefused(denial) from None
        except Exception as error:
            denial = await permission_denial(self._services, link, row)
            if denial is None and isinstance(error, CeilingRefused):
                denial = "denied.permission"
            if denial is None:
                raise
            raise CallbackRefused(denial) from None

    async def _perform_callback(self, row, *, query_id=None, update_id=None):
        summaries = getattr(self._services, "summary_preferences", None)
        if summaries is not None and await summaries.execute_callback(self, row):
            return
        settings_prompts = getattr(self._services, "settings_prompts", None)
        if settings_prompts is not None and await settings_prompts.execute_callback(self, row, query_id=query_id, update_id=update_id):
            return
        task_changes = getattr(self._services, "task_changes", None)
        if task_changes is not None and await task_changes.execute_callback(self, row, query_id=query_id, update_id=update_id):
            return
        work_chat = getattr(self._services, "work_chat", None)
        if work_chat is not None and await work_chat.execute_callback(self, row, update_id=update_id, query_id=query_id):
            return
        work_callbacks = getattr(self._services, "work_callbacks", None)
        if work_callbacks is not None and await work_callbacks.execute_callback(self, row, update_id=update_id, query_id=query_id):
            return
        if self.link.agent_kind == "instance" and row.kind == "file_retry" and row.target_kind == "act":
            return await self.retry_instance_file(deepcopy(self.link), row)
        human_inputs = getattr(self._services, "human_inputs", None)
        if human_inputs is not None and (
            row.kind in {"clarify_option", "clarify_other", "form_option", "form_next", "form_skip", "form_send", "form_change", "form_field", "network", "prompt_reopen", "prompt_send_new", "prompt_discard"}
            or row.kind == "back"
            and "form_id" in row.payload
        ):
            return await human_inputs.execute_callback(self, row, update_id=update_id, query_id=query_id)
        turns = getattr(self._services, "turns", None)
        if turns is not None and row.kind in {"retry_message", "file_retry", "cancel_wait", "stop_answer"}:
            return await turns.execute_callback(self, row, update_id=update_id, query_id=query_id)
        voice_notes = getattr(self._services, "voice_notes", None)
        if voice_notes is not None and row.kind in {"voice_ok", "voice_no"}:
            return await voice_notes.execute_callback(self, row)
        await self._services.commands.execute(self, row, query_id=query_id)

    async def _on_unknown_callback(self, update, context) -> None:
        link, query = self._admission(update).link, update.callback_query
        chat = query.message.chat.id if query.message is not None else None
        self._spawn_ingress(self.answer_press(query.id, "stale.not_waiting" if chat == link.chat_id else "stale.other_person", context=self._context(link, chat, "callback")))
        self._classified(update)

    async def _on_service(self, update, context) -> None:
        self._classified(update)

    async def _on_token_pasted(self, update, context) -> None:
        link = self._admission(update).link
        message = update.message or update.edited_message
        # Only safe numeric identity crosses the task boundary, never Update.
        purpose = "bound_message" if message.chat_id == link.chat_id else "stranger"
        self._spawn_ingress(self._delete_token(self._context(link, message.chat_id, "optional"), self._context(link, message.chat_id, purpose), message.message_id))
        self._classified(update)

    async def leave_group(self, context: SendContext) -> None:
        if context.purpose != "group" or context.chat_id is None or context.chat_id >= 0:
            raise ValueError("invalid-group-context")
        if not await self._ingress_current(context):
            return
        try:
            await self.bot.leave_chat(context.chat_id)
        except InvalidToken as error:
            self._log_failure("leaveChat", error)
            await self.verify_token(error)
        except TelegramError as error:
            self._log_failure("leaveChat", error)

    async def _ingress_notice(self, key, context, **values):
        if await self._ingress_current(context):
            return await self.send_notice(key, context=context, _ingress=True, **values)
        return None

    async def _delete_token(self, deletion: SendContext, notice: SendContext, message_id: int) -> None:
        if (
            deletion.purpose != "optional"
            or deletion.chat_id is None
            or deletion.chat_id <= 0
            or notice.purpose not in {"bound_message", "stranger"}
            or any(getattr(deletion, key) != getattr(notice, key) for key in ("link_id", "chat_id", "binding_generation", "token_revision"))
            or type(message_id) is not int
            or message_id <= 0
        ):
            raise ValueError("invalid-token-refusal-context")
        if not await self._ingress_current(deletion):
            return
        deleted = False
        try:
            await self.bot.delete_message(chat_id=deletion.chat_id, message_id=message_id)
            deleted = True
        except InvalidToken as error:
            self._log_failure("deleteMessage", error)
            await self.verify_token(error)
        except TelegramError as error:
            self._log_failure("deleteMessage", error)
        await self._ingress_notice("token.pasted" if deleted else "token.pasted_kept", notice, product=self._services.product_name)

    async def _on_edited(self, update, context) -> None:
        link, message = self._admission(update).link, update.edited_message
        if any(_TOKEN_PASTED.search(value or "") for value in (message.text, message.caption)):
            await self._on_token_pasted(update, context)
            return
        value = message.text if message.text is not None else message.caption or ""
        key = (link.binding_generation, message.chat_id, message.message_id)
        digest = hashlib.sha256(value.encode("utf-8")).digest()
        if key in self._edit_hashes and self._edit_hashes[key] != digest:
            if not await self._input_current(link):
                return
            await await_drained(self.send_text("edit.ignored", source_id=self._source(update, "edit"), reply_to=message.message_id, _captured_link=link))
            self._edit_hashes[key] = digest
            self._edit_hashes.move_to_end(key)
        self._classified(update)

    def _source(self, update, kind):
        link = self._admission(update).link
        return hashlib.sha256(f"{link.id}:{link.binding_generation}:{link.chat_id}:{update.update_id}:{kind}".encode()).hexdigest()

    async def _cmd_start(self, update, context) -> None:
        word, arguments = self._command(update.message)
        if word != "start":
            await self._on_text(update, context)
            return
        link, message = self._admission(update).link, update.message
        if link.state == "connected":
            await self._fixed_reply(update, "hello.again", "start")
            return
        if link.state != "waiting_connect" or link.bind_mode != "code" or message.from_user is None or message.from_user.is_bot or message.from_user.id != message.chat_id:
            self._classified(update)
            return
        checker = await self._services.prepare_live_owner(link.owner_user_id)
        values = await self._services.prepare_ingress_values(link)
        if link.agent_kind == "instance":
            from app.telegram_bots.presentation import instance_values

            values = await instance_values(self._services.authority, link, product=values["product"])
        if not await self._input_current(link):
            return
        hello = {"instance": "hello.synth", "lead_agent": "hello.chat"}.get(link.agent_kind, "hello.custom_agent")
        try:
            saved = await await_drained(
                self._services.links.bind(
                    link,
                    telegram_user_id=message.from_user.id,
                    chat_id=message.chat_id,
                    first_name=message.from_user.first_name,
                    username=message.from_user.username,
                    start_identity={"update_id": update.update_id, "message_id": message.message_id, "chat_id": message.chat_id, "message_thread_id": message.message_thread_id},
                    hello_parts=[{"source_ref": {"key": hello, "values": {**values, "email": checker.email}}}, {"source_ref": {"key": "hello.privacy", "values": {}}, "silent": True}],
                    code=arguments[0] if len(arguments) == 1 else None,
                    check_live_owner=checker,
                )
            )
        except ValueError as error:
            key = {"expired": "hello.link_expired", "other-bot": "hello.refused", "account-taken": "hello.account_taken"}.get(str(error))
            if key is None:
                raise
            if self._send_allowed() and self._services.strangers.bad_code(link.bot_id, message.from_user.id, self._time()):
                self._spawn_ingress(self._ingress_notice(key, self._context(link, message.chat_id, "stranger")))
            self._classified(update)
            return
        self.link = saved
        self._admission(update).link = saved
        if saved.health == "agent_unavailable" and saved.agent_kind == "custom_agent":
            self._agent_gone_at = self._time()  # The sender holds the hello on this health.
            self._spawn_ingress(self._tell_agent_gone(saved))
        self._classified(update, remember=True)

    async def _fixed_reply(self, update, key, word):
        link, message = self._admission(update).link, update.message
        await self._services.prepare_live_owner(link.owner_user_id)
        if not await self._input_current(link):
            return
        row, created = await await_drained(self._services.outbox.inbox.accept(link, update, sanitized_input={"command": word}))
        if row.binding_generation != link.binding_generation:
            self._classified(update)
            return
        if row.route_complete:
            self._classified(update, remember=True)
            return
        if row.route_kind is None:
            values = await self._services.prepare_ingress_values(link)
            if not await self._input_current(link):
                return
            source_values = (
                {"command": word}
                if key == "cmd.unknown"
                else {"skill": word}
                if key.startswith("cmd.skill_")
                else {"name": values["name"]}
                if key == "cmd.agent"
                else {"name": values["name"], "product": values["product"]}
                if key == "web.memory"
                else {}
            )
            button = {"page": "web.memory", "url": values["memory_url"]} if key == "web.memory" and values.get("memory_url") else None
            # A word that is no command can be anything a person pasted, so it travels in the values alone.
            target = "unknown" if key == "cmd.unknown" else word or "unknown"
            row = await await_drained(self._services.outbox.inbox.route(row, kind="command", target_id=target, basis={"key": key, "values": source_values, "url_button": button}, operation_ids=[]))
        basis = row.route_basis
        if not await self._input_current(link):
            return
        prompts = getattr(self._services, "prompts", None)
        if prompts is not None and basis.get("human_input_ui") != {"command_closed": word}:
            if not self._callback_current(link):
                return
            await prompts.close(link, row.chat_id, row.message_thread_id, reason="command", shown_only=True)
            if not self._callback_current(link):
                return
        await await_drained(self.send_text(basis["key"], source_id=self._source(update, "command"), reply_to=message.message_id, inbox_rows=[row], finish_route=True, url_button=basis["url_button"], _captured_link=link, **basis["values"]))
        self._classified(update, remember=True)

    async def _on_command(self, update, context) -> None:
        word, arguments = self._command(update.message)
        if word not in FIXED_COMMANDS or self._may_name_a_skill(update, word):
            # Telegram ends a command at a hyphen, so /web-design arrives here.
            await self._on_text(update, context)
            return
        turns = getattr(self._services, "turns", None)
        flush = getattr(turns, "flush_inputs", None)
        if word != "stop" and flush is not None:
            await flush(self, topic=update.message.message_thread_id)
        human_inputs = getattr(self._services, "human_inputs", None)
        if human_inputs is not None and word == "new":  # /stop does this itself. Any other command is only a look around.
            await human_inputs.command(self, update, word, captured_link=self._admission(update).link)
        if word == "stop" and turns is not None:
            await turns.stop_chat(self, update)
        elif word == "synths" and self._admission(update).link.agent_kind == "lead_agent" and getattr(self._services, "commands", None) is not None:
            await self._services.commands.handle_list(self, update, word)
            self._classified(update, remember=True)
        elif getattr(self._services, "work_chat", None) is not None and await self._services.work_chat.handle_command(self, update, word):
            pass
        elif word in {"work", "task", "assign", "status"} and self._admission(update).link.agent_kind == "lead_agent":
            await self._fixed_reply(update, "cmd.other_chat", word)
        elif word == "agent":
            await self._fixed_reply(update, "cmd.agent", word)
        elif word == "memory" and self.link.agent_kind == "lead_agent":
            await self._fixed_reply(update, "web.memory", word)
        elif word in {"new", "help", "privacy", "settings", "web"} and getattr(self._services, "commands", None) is not None:
            await self._services.commands.handle(self, update, word)
            self._classified(update, remember=True)
        else:
            await self._fixed_reply(update, "cmd.unknown", word)

    def _may_name_a_skill(self, update, word) -> bool:
        """Tasks are given to synths. In any other chat /task is first the person's own skill of that name."""
        return word == "task" and self._admission(update).link.agent_kind != "instance"

    async def _on_other_slash(self, update, context) -> bool:
        """True for a skill's word, which goes on as a chat message, without any @bot on the word."""
        word, arguments = self._command(update.message)
        if word == "start":
            await self._cmd_start(update, context)
        elif word in FIXED_COMMANDS and not self._may_name_a_skill(update, word):
            await self._on_command(update, context)
        elif self._admission(update).link.agent_kind == "instance":
            await self._fixed_reply(update, "cmd.unknown", word)
        else:
            outcome = await await_drained(asyncio.to_thread(slash_skill_outcome, self._admission(update).link, self.command_text(update.message)))
            if outcome == "run":
                return True
            other = "cmd.other_chat" if word == "task" and self._admission(update).link.agent_kind == "lead_agent" else "cmd.unknown"
            await self._fixed_reply(update, _SKILL_REPLIES.get(outcome, other), word)
        return False

    async def _on_text(self, update, context) -> None:
        skill = False
        if self._command(update.message)[0]:
            skill = await self._on_other_slash(update, context)
            if not skill:
                return
        seen = None if skill else await look(self._services, self, update, captured_link=self._admission(update).link)
        question = {} if seen is None else {"question": seen.question}
        ask = () if skill else takers(self._services, seen)
        settings_prompts = getattr(self._services, "settings_prompts", None)
        if "settings_prompts" in ask and settings_prompts is not None and await settings_prompts.handle_text(self, update, captured_link=self._admission(update).link, **question):
            self._classified(update)
            return
        if "task_changes" in ask and await self._task_changes(update, **question):
            return
        work_inputs = getattr(self._services, "work_text_inputs", None)
        if not skill and work_inputs is not None and await work_inputs.files.handle(self, update, captured_link=self._admission(update).link):
            self._classified(update)
            return
        work_chat = getattr(self._services, "work_chat", None)
        if "work_chat" in ask and work_chat is not None and await work_chat.handle_text(self, update, captured_link=self._admission(update).link, **question):
            return
        if "work_text_inputs" in ask and work_inputs is not None and await work_inputs.handle_text(self, update, captured_link=self._admission(update).link, **question):
            self._classified(update)
            return
        turns = getattr(self._services, "turns", None)
        if turns is not None:
            media = bool(update.message.photo or update.message.document)
            if not media and (type(update.message.text) is not str or not update.message.text.strip()):
                await self._on_unsupported(update, context)
                return
            ordinary = seen is not None and seen.ordinary
            human_inputs = getattr(self._services, "human_inputs", None)
            if not media and "human_inputs" in ask and human_inputs is not None and await human_inputs.handle_text(self, update, captured_link=self._admission(update).link, **question):
                self._classified(update)
                return
            if not media and not skill and not ordinary and work_inputs is not None and await work_inputs.handle_untied(self, update, captured_link=self._admission(update).link):
                self._classified(update)
                return
            link = self._admission(update).link
            typing_allowed = getattr(turns, "typing_allowed", None)
            topic = update.message.message_thread_id

            def current():
                return self._callback_current(link) and (typing_allowed is None or typing_allowed(self, topic=topic))

            if current():
                self._spawn_ingress(self.live_request(link, "send_chat_action", is_current=current, action="typing", message_thread_id=topic))
            await turns.accept(self, update, separate=skill)

    async def _task_changes(self, update, **question) -> bool:
        """Whether this message answers the open question of what should change in a task's result."""
        task_changes = getattr(self._services, "task_changes", None)
        if task_changes is None or not await task_changes.handle(self, update, captured_link=self._admission(update).link, **question):
            return False
        self._classified(update)
        return True

    async def _on_voice(self, update, context) -> None:
        if await self._task_changes(update):
            return
        voice_notes = getattr(self._services, "voice_notes", None)
        if voice_notes is not None:
            await voice_notes.accept(self, update)
        elif getattr(self._services, "turns", None) is not None:
            await self._on_unsupported(update, context)

    async def _on_unsupported(self, update, context) -> None:
        if await self._task_changes(update):
            return
        link, message = self._admission(update).link, update.message
        key = (link.binding_generation, message.chat_id)
        now = self._time()
        if now - self._unsupported_at.get(key, float("-inf")) >= MEDIA_UNSUPPORTED_EVERY_SECONDS:
            if not await self._input_current(link):
                return
            voice_notes = getattr(self._services, "voice_notes", None)
            voice = {} if voice_notes is None else {"voice_enabled": await voice_notes.transcriber() is not None}
            await await_drained(self.send_text("media.unsupported", source_id=self._source(update, "unsupported"), reply_to=message.message_id, _captured_link=link, **voice))
            self._unsupported_at = {key: now}
        self._classified(update)

    async def _run_on_telegram_loop(self, coroutine):
        return await coroutine

    async def live_request(self, link, method, *, is_current, protected=None, on_refused=None, **kwargs):
        """Disposable presentation call with a fence inside limiter retries."""
        from app.telegram_bots.authority import require
        from app.telegram_bots.producer import DeliveryClaimRetired

        context = self._context(link, link.chat_id, "bound_message")

        async def check():
            if is_current() is not True or not await self._input_current(link):
                raise DeliveryClaimRetired()
            await self._services.prepare_live_owner(link.owner_user_id)
            await require(link.owner_user_id, "threads:read", "runs:read")
            if is_current() is not True or not await self._input_current(link):
                raise DeliveryClaimRetired()
            policy = await self._services.protect_notice(context)
            if policy and method == "send_message_draft":
                raise DeliveryClaimRetired()
            if type(policy) is not bool or protected is not None and policy != protected or is_current() is not True:
                raise DeliveryClaimRetired()
            if is_current() is not True or not self._callback_current(link):
                raise DeliveryClaimRetired()

        try:
            await check()
            result = await await_drained(getattr(self.bot, method)(chat_id=link.chat_id, rate_limit_args=LiveRequestFence(check), **kwargs))
        except DeliveryClaimRetired:
            return None
        except Forbidden as error:
            self._failure()
            self._log_failure(method, error)
            await self._forbidden(context)
            return None
        except InvalidToken as error:
            self._failure()
            self._log_failure(method, error)
            await self.verify_token(error)
            return None
        except TelegramError as error:
            self._failure()
            self._log_failure(method, error)
            if on_refused is not None:
                on_refused(error)
            return None
        await self._after_any_success()
        return result

    async def react_waiting(self, link, row):
        from telegram import ReactionTypeEmoji

        return await self.live_request(link, "set_message_reaction", is_current=lambda: self._callback_current(link), message_id=row.message_id, reaction=[ReactionTypeEmoji("👀")])

    async def _page_buttons(self, link, keys):
        from app.telegram_bots.pages import page_buttons
        from app.telegram_bots.presentation import page_permissions

        access = await page_permissions(self._services.authority, link) if link.agent_kind == "instance" else {}
        return await await_drained(asyncio.to_thread(page_buttons, keys, link, **access))

    async def _get_download_bot(self):
        return self.bot

    async def _drain_file_reads(self):
        await asyncio.gather(*tuple(self._file_tasks), return_exceptions=True)

    async def put_instance_file(self, link, origin, file, *, current=None, origins=None):
        return await self._own_instance_file(link, origin, file, current=current, origins=(origin,) if origins is None else origins)

    async def retry_instance_file(self, link, callback):
        from types import SimpleNamespace

        from app.telegram_bots.file_outcomes import FileOutcomes

        reader = await self._services.file_puts.receipt_reader(link, authority=self._services.authority, current=lambda: self._callback_current(link))
        captured = await reader.act(callback.target_id)
        file = dict(captured.continuation["file"])
        origin = SimpleNamespace(message_thread_id=captured.continuation.get("input", {}).get("topic", callback.message_thread_id))
        result = await self._own_instance_file(link, origin, file, callback=callback)
        if result.continuation["version"] == 4 and result.state == "done":
            work_inputs = getattr(self._services, "work_text_inputs", None)
            if work_inputs is None:
                raise ValueError("work-file-recovery-unavailable")
            return await work_inputs.files.after_retry(self, link, result)
        return await FileOutcomes(self._services).plan(self, link, None, file, callback=callback)

    async def _own_instance_file(self, link, origin, file, *, current=None, origins=None, callback=None):
        """Own the SDK download, journal and native write through retirement."""
        from app.telegram_bots.file_progress import FileProgress
        from app.telegram_bots.producer import DeliveryClaimRetired

        def live():
            return self._callback_current(link) and (current is None or current() is True)

        if link.agent_kind != "instance" or not live():
            raise DeliveryClaimRetired()

        async def perform():
            progress = FileProgress(self, link, origin, file, live)
            try:
                if callback is not None:
                    try:
                        return await self._services.file_puts.retry(
                            link,
                            callback.target_id,
                            callback_id=callback.id,
                            chat_id=callback.chat_id,
                            message_id=callback.message_id,
                            message_thread_id=callback.message_thread_id,
                            authority=self._services.authority,
                            current=live,
                            download=lambda descriptor, check: self._download(link, descriptor, check),
                            progress=progress.show,
                        )
                    except Exception as error:
                        self._log_failure("file_retry", error)
                        try:
                            return await self._services.file_puts.settle_failed_retry(link, callback.target_id, callback_id=callback.id, authority=self._services.authority, current=live)
                        except Exception:
                            raise error
                try:
                    return await self._services.file_puts.put(
                        link,
                        origin,
                        file,
                        authority=self._services.authority,
                        current=live,
                        download=lambda descriptor, check: self._download(link, descriptor, check),
                        progress=progress.show,
                        origins=origins,
                    )
                except Exception as error:
                    self._log_failure("file_put", error)
                    try:
                        return await self._services.file_puts.settle_failed_put(link, file, authority=self._services.authority, current=live)
                    except Exception:
                        raise error
            finally:
                # Presentation cleanup cannot undo a committed file receipt.
                try:
                    await await_drained(progress.close())
                except Exception as error:
                    self._log_failure("file_progress_cleanup", error)

        task = self.application.create_task(perform(), name="telegram-instance-file-put")
        self._file_tasks.add(task)
        try:
            return await asyncio.shield(task)
        finally:
            try:
                if not task.done():
                    task.cancel()
                await await_drained(self._join_file_read(task))
            finally:
                self._file_tasks.discard(task)

    async def read_inbound_file(self, file, *, execution_context=None):
        """Own the whole getFile/stream operation through adapter retirement."""
        if self._stopping or not self.application.running or type(execution_context) is not ChannelExecutionContext:
            return None
        task = self.application.create_task(self._read_inbound_file(file, execution_context), name="telegram-file-read")
        self._file_tasks.add(task)
        delivered = False
        try:
            result = await asyncio.shield(task)
            if isinstance(result, InboundFileLease):
                fresh = await self._services.turns.file_context(self, file, execution_context=execution_context)
                if fresh is None or not self._file_current(execution_context, fresh):
                    await await_drained(result.aclose())
                    result = None
            delivered = True
            return result
        finally:
            try:
                if not delivered:
                    task.cancel()
                    await await_drained(self._join_file_read(task))
            finally:
                self._file_tasks.discard(task)

    @staticmethod
    async def _join_file_read(task):
        results = await asyncio.gather(task, return_exceptions=True)
        if isinstance(results[0], InboundFileLease):
            await results[0].aclose()

    async def _file_values(self, link, file, *, features=None):
        from app.telegram_bots.authority import is_administrator
        from app.telegram_bots.errors import STORAGE_REFERENCE_WORDS

        administrator = await is_administrator(link.owner_user_id)
        values = {"file": file["filename"], "product": self._services.product_name, "reader_is_administrator": administrator}
        storage = (features or {}).get("storage_spaces")
        reason = storage.get("reason") if type(storage) is dict else None
        if type(reason) is str and reason in STORAGE_REFERENCE_WORDS:
            values["code"] = STORAGE_REFERENCE_WORDS[reason]
        return values

    async def _file_preflight(self, link, file, check):
        if type(file.get("size")) is int and file["size"] > self._services.config.files.max_inbound_bytes:
            return "file.too_large_in", None
        try:
            features = await self._services.thread_client.get_features(link.owner_user_id, before_dispatch=check)
        except Exception:
            await check()
            return "file.own_unavailable", None
        await check()
        storage = features.get("storage_spaces")
        if type(storage) is not dict or storage.get("state") not in {"off", "ready", "incomplete", "unavailable"} or storage.get("own") not in {"ready", "not-assigned", "no-seat", "unverified", "fault"}:
            return "file.own_unavailable", features
        if storage["state"] == "unavailable":
            return "file.own_unavailable", features
        key = {"not-assigned": "file.own_preparing", "no-seat": "file.own_no_seat", "unverified": "file.own_unchecked", "fault": "file.own_unavailable"}.get(storage["own"])
        return key, features

    async def _file_button(self, link, *, thread_id):
        from app.telegram_bots.pages import page_address

        address = await await_drained(asyncio.to_thread(page_address, "web.conversation", link, thread_id=thread_id))
        return {"page": "web.conversation", "url": address} if address else None

    async def admit_file(self, link, row, file):
        """Preflight a real captionless row without creating a conversation."""
        from app.telegram_bots.producer import DeliveryClaimRetired

        if link.agent_kind == "instance":
            reader = await self._services.file_puts.receipt_reader(link, authority=self._services.authority, current=lambda: self._callback_current(link))
            saved = await reader.outcome(file)
            if saved.state not in {"done", "refused", "uncertain"}:
                raise ValueError("file-outcome-unsettled") from None
            return saved.state == "done"

        async def check():
            if not await self._input_current(link):
                raise DeliveryClaimRetired()

        try:
            await check()
            key, features = await self._file_preflight(link, file, check)
        except DeliveryClaimRetired:
            raise
        except Exception:
            key, features = "file.own_unavailable", None
        if key is None:
            return True
        values = await self._file_values(link, file, features=features)
        button = None
        if key == "file.too_large_in":
            repository = self._services.channel_service.manager.connection_repo
            topic = str(row.message_thread_id) if row.message_thread_id not in (None, 1) else None
            thread_id = await await_drained(repository.get_thread_id(link.connection_id, str(row.chat_id), topic))
            button = await self._file_button(link, thread_id=thread_id)
        await check()
        await self.send_text(
            key,
            source_id=f"file-admission:{link.binding_generation}:{row.chat_id}:{row.message_id}",
            reply_to=file["message_id"],
            thread=row.message_thread_id,
            inbox_rows=[row],
            _captured_link=link,
            url_button=button,
            **values,
        )
        return False

    async def _file_notice(self, file, key, *, context=None, features=None, execution_context=None):
        turns = getattr(self._services, "turns", None)
        context = context or (await turns.file_context(self, file, execution_context=execution_context) if turns is not None else None)
        if context is None:
            return
        values = await self._file_values(context.link, file, features=features)
        button = await self._file_button(context.link, thread_id=context.record.scope.thread_id) if key == "file.too_large_in" else None
        planned = await turns.file_notice(self, context, key=key, values=values, url_button=button, retry=key == "file.not_saved", execution_context=execution_context)
        if planned is not None and type(execution_context) is ChannelExecutionContext:
            execution_context.saved_files[saved_file_key(file)] = None  # The notice stands for every later attempt of this message.

    def _file_current(self, execution_context, context):
        if type(execution_context) is not ChannelExecutionContext:
            return False
        try:
            scope = context.record.scope
            instance_id = scope.agent_ref if scope.agent_kind == "instance" else None
            expected = (context.record.publication_id, scope.owner_user_id, scope.connection_id, str(scope.chat_id), scope.thread_id, scope.endpoint_id, scope.assistant_id, scope.agent_name, instance_id)
            actual = execution_context.scope
            return (
                (actual.publication_id, actual.owner_user_id, actual.connection_id, actual.chat_id, actual.thread_id, actual.endpoint_id, actual.assistant_id, actual.agent_name, actual.instance_id) == expected
                and context.current() is True
                and self._callback_current(context.link)
                and execution_context.admission.current("run_create") is True
            )
        except Exception:
            return False

    async def _file_write_notice(self, file, key, execution_context):
        if type(execution_context) is not ChannelExecutionContext:
            return
        context = await self._services.turns.file_context(self, file, execution_context=execution_context)
        if context is None or not self._file_current(execution_context, context):
            return
        await execution_context.admission.authorize("run_create")
        if self._file_current(execution_context, context):
            await self._file_notice(file, key, context=context, execution_context=execution_context)

    async def file_not_saved(self, file, *, execution_context=None):
        await self._file_write_notice(file, "file.not_saved", execution_context)

    async def file_own_full(self, file, *, execution_context=None):
        await self._file_write_notice(file, "file.own_full", execution_context)

    async def file_own_unavailable(self, file, *, execution_context=None):
        await self._file_write_notice(file, "file.own_unavailable", execution_context)

    async def file_too_large(self, file):
        await self._file_notice(file, "file.too_large_in")

    async def preflight_inbound_file(self, file, *, publication_id, execution_context):
        from app.telegram_bots.producer import DeliveryClaimRetired

        context = await self._services.turns.file_context(self, file, execution_context=execution_context)
        if context is None or context.record.publication_id != publication_id or not self._file_current(execution_context, context):
            raise DeliveryClaimRetired()
        decided = saved_file_key(file)
        if decided in execution_context.saved_files:
            return execution_context.saved_files[decided] is not None

        async def check():
            await execution_context.admission.authorize("run_create")
            if not await self._input_current(context.link):
                raise DeliveryClaimRetired()
            fresh = await self._services.turns.file_context(self, file, execution_context=execution_context)
            if fresh is None or fresh.record.publication_id != publication_id or not self._file_current(execution_context, fresh):
                raise DeliveryClaimRetired()

        if context.link.agent_kind == "instance":
            await check()
            reader = await self._services.file_puts.receipt_reader(context.link, authority=self._services.authority, current=lambda: self._file_current(execution_context, context))
            saved = await reader.outcome(file)
            if saved.state not in {"done", "refused", "uncertain"}:
                raise ValueError("file-outcome-unsettled") from None
            return saved.state == "done"
        key, features = await self._file_preflight(context.link, file, check)
        if key is not None:
            await self._file_notice(file, key, context=context, features=features, execution_context=execution_context)
            return False
        return True

    def _file_url(self, value):
        """Only a current SDK getFile result below this bot's file endpoint."""
        base = urlsplit(self.bot.base_file_url)
        parsed = urlsplit(value) if type(value) is str else None
        if (
            parsed is None
            or parsed.scheme != "https"
            or (parsed.scheme, parsed.netloc) != (base.scheme, base.netloc)
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or not parsed.path.startswith(base.path.rstrip("/") + "/")
            or any(not part or unquote(part) in {".", ".."} or any(c in unquote(part) for c in "/\\") or any(ord(c) <= 32 or ord(c) == 127 for c in unquote(part)) for part in parsed.path[len(base.path.rstrip("/")) + 1 :].split("/"))
        ):
            raise ValueError("invalid-file-location")
        return value

    async def _read_inbound_file(self, file, execution_context):
        from app.telegram_bots.authority import require
        from app.telegram_bots.producer import DeliveryClaimRetired

        turns = getattr(self._services, "turns", None)
        context = await turns.file_context(self, file, execution_context=execution_context) if turns is not None else None
        if context is None or not self._file_current(execution_context, context):
            return None
        link = context.link

        async def check():
            if not self._file_current(execution_context, context):
                raise DeliveryClaimRetired()
            await execution_context.admission.authorize("run_create")
            await require(link.owner_user_id, "threads:read", "threads:write")
            if not await self._input_current(link):
                raise DeliveryClaimRetired()
            fresh = await turns.file_context(self, file, execution_context=execution_context)
            if fresh is None or not self._file_current(execution_context, fresh):
                raise DeliveryClaimRetired()

        try:
            await check()
            key, features = await self._file_preflight(link, file, check)
            if key is not None:
                await self._file_notice(file, key, context=context, features=features, execution_context=execution_context)
                return None
            result = await self._download(link, file, check)
            if isinstance(result, InboundFileLease):
                return result
            await self._file_notice(file, result, context=context, execution_context=execution_context)
            return None
        except DeliveryClaimRetired:
            return None
        except Exception as error:
            logger.warning("telegram_bots file_read_failed link=%s error=%s", link.id, type(error).__name__)
            await self._file_notice(file, "file.not_saved", context=context, execution_context=execution_context)
            return None

    async def _download(self, link, file, check):
        """getFile and the capped stream: a lease, or the fixed key that failed it."""
        from app.telegram_bots.capped_download import CappedDownloadError
        from app.telegram_bots.producer import DeliveryClaimRetired

        reservation = release = data = None
        transferred = False
        request = self._requests[0]
        try:
            maximum = self._services.config.files.max_inbound_bytes
            size = file.get("size")
            ceiling = size if type(size) is int and size >= 0 else maximum
            reservation = await self._services.file_bytes_budget.reserve_batch([ceiling], timeout=self._services.config.files.retry_max_seconds)
            release = reservation.aclose
            await check()
            received = await self.bot.get_file(file["file_id"], rate_limit_args=LiveRequestFence(check))
            await check()
            if received.file_id != file["file_id"] or file.get("file_unique_id") is not None and received.file_unique_id != file["file_unique_id"]:
                raise ValueError("invalid-file-identity")
            if received.file_size is not None and received.file_size > maximum:
                raise CappedDownloadError("too_large")
            if received.file_size is not None and received.file_size > ceiling:
                raise CappedDownloadError("overrun")
            url = self._file_url(received.file_path)
            data = await request.read_file_capped(url, ceiling=ceiling, max_bytes=maximum, before_dispatch=check, on_failed_close=release)
            await check()
            if not isinstance(data, bytes) or len(data) > ceiling:
                raise ValueError("invalid-file-buffer")
            await reservation.shrink(0, len(data))
            await check()
            lease = InboundFileLease(data, release)
            data = None
            transferred = True
            return lease
        except DeliveryClaimRetired:
            raise
        except CappedDownloadError as error:
            if error.status in {401, 404}:
                await self.verify_token(InvalidToken("Unauthorized" if error.status == 401 else "Not Found"))
            return "file.too_large_in" if error.reason == "too_large" else "file.not_saved"
        except InvalidToken as error:
            await self.verify_token(error)
            return "file.not_saved"
        except BadRequest as error:
            return "file.too_large_in" if "file is too big" in str(error).casefold() else "file.not_saved"
        except Exception as error:
            logger.warning("telegram_bots file_read_failed link=%s error=%s", link.id, type(error).__name__)
            return "file.not_saved"
        finally:
            data = None
            if reservation is not None and not transferred and not (hasattr(request, "retains_failed_close") and request.retains_failed_close(release)):
                await await_drained(reservation.aclose())

    async def read_voice_audio(self, link, voice, *, check):
        """The recording in memory. It is never saved, uploaded or given to a model."""
        return await self._download(link, voice, check)

    async def show_voice_writing(self, link, topic):
        """A disposable draft; delivering the transcript or a failure replaces it."""
        turns = self._services.turns

        def current():
            return self._callback_current(link) and turns.typing_allowed(self, topic=topic)

        if current():
            text = await self._render_source(link, {"key": "voice.writing", "values": {}})
            await self.live_request(link, "send_message_draft", is_current=current, draft_id=secrets.randbelow((1 << 63) - 1) + 1, text=text, parse_mode=ParseMode.HTML, message_thread_id=topic)

    async def send(self, msg: OutboundMessage, _max_retries: int = 3) -> int | None:
        from app.telegram_bots.producer import PermanentDeliveryError

        turns = getattr(self._services, "turns", None)
        if turns is not None:
            return await turns.outbound(self, msg)
        raise PermanentDeliveryError("unsupported-source")

    async def send_text(
        self, key: str, *, source_id: str, reply_to: int | None = None, buttons=None, url_button=None, finish_route=False, silent: bool = False, thread: int | None = None, inbox_rows: Sequence[InboxRow] = (), _captured_link=None, **values
    ) -> str:
        if buttons is not None:
            raise ValueError("unimplemented-callback-authority")
        part = {"kind": "text", "source_ref": {"key": key, "values": values}, "silent": silent}
        if url_button is not None:
            from app.telegram_bots.producer import validate_url_button

            part["url_button"] = validate_url_button(url_button)
        if reply_to is not None:
            part["reply_to_message_id"] = reply_to
        return await self._services.outbox.plan_product(_captured_link or self.link, source_id=source_id, parts=[part], inbox_rows=inbox_rows, finish_route=finish_route, message_thread_id=thread)

    async def _render_source(self, link: BotLink, source: dict, *, plain: bool = False) -> str:
        from app.telegram_bots import task_time_notices
        from app.telegram_bots.presentation import PRIVACY_KEYS, privacy_values
        from app.telegram_bots.producer import PermanentDeliveryError

        if set(source) != {"key", "values"} or not isinstance(source["key"], str) or not isinstance(source["values"], dict):
            raise PermanentDeliveryError("unsupported-source")
        if source["key"] == task_time_notices.KEY:
            return await task_time_notices.render_time(self._services, link, source, now=self._now(), plain=plain)
        from app.telegram_bots.publication import PRESS_REPLIES, uses_provider_copy

        settings = await await_drained(self._services.settings.get(link.owner_user_id))
        if settings is None:
            raise PermanentDeliveryError("missing-settings")
        key = source["key"]
        if key in {"error.no_model", "error.model_unanswered"}:
            from app.channels.model_sentences import reader_key

            key = await reader_key(key, link.owner_user_id)
            source = {"key": key, "values": {}}
        if uses_provider_copy(link, key) or (link.agent_kind == "instance" and key in PRESS_REPLIES | {"file.out_busy"}):
            from app.telegram_bots.publication import fixed_source

            current = await fixed_source(self._services, link, source["key"])
            values = {**current["values"], **source["values"]}
            if uses_provider_copy(link, key):
                # A queued reply cannot retain a former administrator's copy.
                for field in ("reader_is_administrator", "provider"):
                    values[field] = current["values"].get(field)
            source = {"key": source["key"], "values": values}
        if link.agent_kind == "instance" and source["key"] in PRIVACY_KEYS:
            # A synth can change owner after the message was queued.
            source = {"key": source["key"], "values": {**source["values"], **await privacy_values(self._services.authority, link)}}
        self._callback_locale = (link.owner_user_id, link.binding_generation, settings.locale)
        renderer = render_plain if plain else render
        try:
            values = source["values"]
            if source["key"] == "scheduled.failed":
                from app.telegram_bots.scheduled_notices import scheduled_notice_values

                values = await await_drained(asyncio.to_thread(scheduled_notice_values, values, settings, now=self._now()))
            text = renderer(source["key"], settings.locale, **{"product": self._services.product_name, **values})
        except (KeyError, TypeError, ValueError):
            raise PermanentDeliveryError("invalid-product-source") from None

        from app.telegram_bots.presentation import connection_disclosure

        disclosure = await connection_disclosure(self._services, link, source["key"], settings.locale, renderer)
        return text + "\n\n" + disclosure if disclosure else text

    async def _forbidden(self, context: SendContext) -> None:
        if context.purpose == "bound_message" and context.chat_id is not None:
            await self._services.links.mark_blocked_if_current(link_id=context.link_id, chat_id=context.chat_id, binding_generation=context.binding_generation, token_revision=context.token_revision)

    def _log_failure(self, method: str, error: BaseException) -> None:
        from app.telegram_bots.api_logging import log_call_failure

        log_call_failure(link_id=self.link.id, bot_id=self.link.bot_id, method=method, error=error, retry_after_seconds=error.seconds if isinstance(error, LongRetryAfter) else None)

    @staticmethod
    def _log_part_failure(method: str, error: BaseException, captured: SendingPart, *, failed_reason: str | None = None) -> None:
        from app.telegram_bots.api_logging import log_call_failure

        log_call_failure(
            link_id=captured.link.id,
            bot_id=captured.link.bot_id,
            method=method,
            error=error,
            attempts=captured.item.attempts + 1,
            outbox_id=captured.item.id,
            part_id=captured.part["part_id"],
            class_=captured.item.class_,
            claim_owner=captured.claim_owner,
            claim_id=captured.claim_id,
            failed_reason=failed_reason,
            retry_after_seconds=error.seconds if isinstance(error, LongRetryAfter) else None,
        )

    async def send_notice(self, key: str, *, context: SendContext, reply_to: int | None = None, silent: bool = False, thread: int | None = None, _ingress=False, button: tuple[str, str] | None = None, **values) -> int | None:
        """`button` is a (label key, address) pair. Losing it to a refused address is better than losing the notice."""
        from app.telegram_bots.producer import DeliveryClaimRetired

        if context.chat_id is None:
            raise ValueError("notice-destination-required")
        if not self.application.running:
            return None
        if not await self._notice_context_current(context):
            return None
        if _ingress and (self.link.health not in {"ok", "agent_unavailable"} or self.link.state == "held"):
            return None
        text = await self._render_source(self.link, {"key": key, "values": values})
        protect = await self._services.protect_notice(context)
        if type(protect) is not bool:
            raise ValueError("invalid-notice-policy")
        markup = None
        if button is not None:
            settings = await await_drained(self._services.settings.get(self.link.owner_user_id))
            markup = InlineKeyboardMarkup([[InlineKeyboardButton(render_plain(button[0], settings.locale, **values), url=button[1])]])
        if not await self._notice_context_current(context):
            return None
        if _ingress and (self.link.health not in {"ok", "agent_unavailable"} or self.link.state == "held"):
            return None

        async def check():
            if not await self._notice_context_current(context):
                raise DeliveryClaimRetired()
            current_protection = await self._services.protect_notice(context)
            if type(current_protection) is not bool or current_protection and not protect or not self._notice_context_matches(context, self.link):
                raise DeliveryClaimRetired()
            if _ingress and (self.link.health not in {"ok", "agent_unavailable"} or self.link.state == "held"):
                raise DeliveryClaimRetired()

        async def send(buttons):
            await check()
            return await self.bot.send_message(
                chat_id=context.chat_id,
                text=text,
                parse_mode=ParseMode.HTML,
                reply_to_message_id=reply_to,
                disable_notification=silent,
                message_thread_id=thread,
                protect_content=protect,
                reply_markup=buttons,
                rate_limit_args=LiveRequestFence(check),
            )

        try:
            try:
                message = await send(markup)
            except BadRequest as error:
                if markup is None or "url" not in str(error).lower():
                    raise
                message = await send(None)
        except DeliveryClaimRetired:
            return None
        except Forbidden as error:
            self._failure()
            self._log_failure("sendMessage", error)
            await self._forbidden(context)
            return None
        except InvalidToken as error:
            self._failure()
            self._log_failure("sendMessage", error)
            await self.verify_token(error)
            return None
        except TelegramError as error:
            self._failure()
            self._log_failure("sendMessage", error)
            return None
        self._chat_message_sent(context.chat_id, thread)
        await self._after_send_success()
        return message.message_id

    def _send_allowed(self) -> bool:
        return self._services.send_allowed() is True

    async def _notice_context_current(self, context: SendContext) -> bool:
        # A disposable transition has separate authorization from ordinary
        # queued delivery (access.off may follow disablement), but never gains
        # the destination or ownership of a later binding/adapter.
        if context.link_id != self.link.id or context.token_revision != self.transport_revision:
            return False
        current = await await_drained(self.refresh_link())
        return self._notice_context_matches(context, current)

    def _notice_context_matches(self, context: SendContext, current) -> bool:
        return (
            current is not None
            and context.link_id == current.id
            and context.token_revision == self.transport_revision
            and current.binding_generation == context.binding_generation
            and (context.purpose not in {"bound_message", "optional"} or current.chat_id == context.chat_id or context.purpose == "optional" and current.chat_id is None)
            and self.application.running
            and not self._stopping
            and self._services.channel(context.link_id) is self
            and self._send_allowed()
        )

    async def answer_callback_ack(self, query_id: str, key: str | None, *, captured_link: BotLink, deadline: float) -> None:
        """Acknowledge the original press without granting action authority.

        The cached locale is presentation only and cannot cross owner/generation.
        Later actions still need their own current SQL custody/owner guard.
        """
        await self.answer_press(query_id, key, _captured_link=captured_link, _deadline=deadline, product=self._services.product_name)

    async def answer_press(self, query_id: str, key: str | None = None, *, context: SendContext | None = None, _captured_link: BotLink | None = None, _deadline: float | None = None, **values) -> None:
        if not self.application.running or not self._send_allowed():
            return
        logged = False
        try:
            deadline = asyncio.get_running_loop().time() + 2
            if _deadline is not None:
                deadline = min(deadline, _deadline)
            async with asyncio.timeout_at(deadline):
                if _captured_link is not None:
                    if not self._callback_current(_captured_link):
                        return
                    remembered = self._callback_locale
                    locale = remembered[2] if remembered is not None and remembered[:2] == (_captured_link.owner_user_id, _captured_link.binding_generation) else "en-US"
                    text = render_plain(key, locale, **values) if key else None
                else:
                    if context is not None and not await self._ingress_current(context) or context is None and await self.refresh_link() is None:
                        return
                    text = await self._render_source(self.link, {"key": key, "values": values}, plain=True) if key else None
                    if context is not None and not await self._ingress_current(context):
                        return
                if not self._send_allowed() or self._services.channel(self.link.id) is not self:
                    return
                try:
                    await self.bot.answer_callback_query(query_id, text=text, show_alert=True if key else None)
                except InvalidToken as error:
                    self._failure()
                    self._log_failure("answerCallbackQuery", error)
                    logged = True
                    # The acknowledgement's own deadline cancels this waiter;
                    # the channel-owned shared checker remains shielded.
                    await self.verify_token(error)
                except BadRequest as error:
                    if "query is too old" in str(error).lower():
                        return
                    raise
        except (TimeoutError, TelegramError) as error:
            if not logged:
                self._log_failure("answerCallbackQuery", error)

    async def _defer_invalid_token(self, captured: SendingPart, verdict: TokenVerification, *, http_status: int | None) -> None:
        from app.telegram_bots.producer import DeliveryClaimRetired, TransientDeliveryError

        if not await self._services.outbox.defer_token_verification(captured, retry_after_seconds=verdict.retry_after_seconds, http_status=http_status):
            raise DeliveryClaimRetired()
        if verdict.retry_after_seconds is None:
            raise TransientDeliveryError("Token verification unavailable")
        raise DeliveryClaimRetired()

    async def _resume_invalid_token(self, captured: SendingPart, pending: dict) -> None:
        from app.telegram_bots.producer import DeliveryClaimRetired, PermanentDeliveryError

        # A completed check after the deferred failure is reusable. A rebuilt
        # adapter has no such cohort and proves the token through a fresh getMe.
        verdict = None
        check = self._verify_task
        if check is not None and check.done() and not check.cancelled():
            try:
                result = check.result()
            except Exception:
                result = None
            if result is not None and result.status == "valid":
                verdict = result
        if verdict is None:
            verdict = await self.verify_token()
        if verdict.status == "valid":
            fault = PermanentDeliveryError("invalid-payload")
            fault._hartmesh_telegram_failure_logged = pending["failure_logged"]
            raise fault
        if verdict.status == "unverified":
            await self._defer_invalid_token(captured, verdict, http_status=pending["http_status"])
        raise DeliveryClaimRetired()

    async def send_part(self, *, outbox_id: str, part_id: str, claim_owner: str, claim_id: str) -> list[int]:
        from app.telegram_bots.producer import DeliveryClaimRetired, DeliveryEligibility, DeliveryRetry, PermanentDeliveryError, PreviewExpired, SourceUnavailable, uses_model_source

        if not self.application.running or self._stopping or self._services.channel(self.link.id) is not self or not self._send_allowed():
            raise DeliveryClaimRetired()
        capture = dict(link_id=self.link.id, outbox_id=outbox_id, part_id=part_id, claim_owner=claim_owner, claim_id=claim_id, token_revision=self.transport_revision)
        saved = await self._services.outbox.capture_sending_part(**capture)
        turns = getattr(self._services, "turns", None)
        if saved.item.dedupe_key.startswith(("notice:chat-stream:", "notice:preparation-capacity:", "notice:chat-wait:")) and (turns is None or turns.preview_allowed(self, saved.item) is not True):
            raise PreviewExpired()
        part = saved.part
        if "work_status_pin" in saved.item.payload or part["kind"] == "pin":
            pins = getattr(self._services, "work_status_pins", None)
            if pins is None or "work_status_pin" not in saved.item.payload or part["kind"] != "pin":
                raise PermanentDeliveryError("unsupported-status-pin")
            return await pins.send(self, saved)
        source_key = part.get("source_ref", {}).get("key", "")
        work_part = None
        work_sources = getattr(self._services, "work_request_sources", None)
        if "work_retry_denial" in saved.item.payload or saved.item.dedupe_key.startswith("notice:work-retry-denial:"):
            work_sources = getattr(self._services, "work_retry_denials", None)
            if work_sources is None:
                raise PermanentDeliveryError("unsupported-retry-denial-source")
            work_part = await work_sources.read_part(saved)
        elif "work_callback_denial" in saved.item.payload:
            work_sources = getattr(self._services, "work_callback_denials", None)
            if work_sources is None:
                raise PermanentDeliveryError("unsupported-callback-denial-source")
            work_part = await work_sources.read_part(saved)
        elif "work_saved_refusal" in saved.item.payload:
            work_sources = getattr(self._services, "work_saved_refusals", None)
            if work_sources is None:
                raise PermanentDeliveryError("unsupported-saved-refusal-source")
            work_part = await work_sources.read_part(saved)
        elif "summary_stop_basis" in saved.item.payload:
            work_sources = getattr(self._services, "summary_preferences", None)
            if work_sources is None:
                raise PermanentDeliveryError("unsupported-summary-preference-source")
            work_part = await work_sources.read_part(saved)
        elif "summary_view_basis" in saved.item.payload:
            work_sources = getattr(self._services, "summary_view_sources", None)
            if work_sources is None or any(
                key in saved.item.payload
                for key in ("summary_basis", "work_digest_view_basis", "work_digest_basis", "work_status_update", "work_question_update", "work_news_basis", "result_notice_basis", "work_request_basis", "work_outcome_basis")
            ):
                raise PermanentDeliveryError("unsupported-summary-view-source")
            work_part = await work_sources.read_part(saved)
        elif "summary_basis" in saved.item.payload:
            work_sources = getattr(self._services, "summary_sources", None)
            if work_sources is None or any(
                key in saved.item.payload for key in ("work_digest_view_basis", "work_digest_basis", "work_status_update", "work_question_update", "work_news_basis", "result_notice_basis", "work_request_basis", "work_outcome_basis")
            ):
                raise PermanentDeliveryError("unsupported-summary-source")
            work_part = await work_sources.read_part(saved)
        elif "work_digest_view_basis" in saved.item.payload:
            work_sources = getattr(self._services, "work_digest_view_sources", None)
            if work_sources is None or any(key in saved.item.payload for key in ("work_digest_basis", "work_status_update", "work_question_update", "work_news_basis", "result_notice_basis", "work_request_basis", "work_outcome_basis")):
                raise PermanentDeliveryError("unsupported-digest-view")
            work_part = await work_sources.read_part(saved)
        elif saved.item.class_ == "digest" or "work_digest_basis" in saved.item.payload:
            work_sources = getattr(self._services, "work_digest_sources", None)
            if work_sources is None or any(key in saved.item.payload for key in ("work_status_update", "work_question_update", "work_news_basis", "result_notice_basis", "work_request_basis", "work_outcome_basis")):
                raise PermanentDeliveryError("unsupported-digest-source")
            work_part = await work_sources.read_part(saved)
        elif "work_status_update" in saved.item.payload:
            work_sources = getattr(self._services, "work_status_update_sources", None)
            if work_sources is None or any(key in saved.item.payload for key in ("work_question_update", "work_news_basis", "result_notice_basis", "work_request_basis", "work_outcome_basis")):
                raise PermanentDeliveryError("unsupported-work-status-update")
            work_part = await work_sources.read_part(saved)
        elif "work_question_update" in saved.item.payload:
            work_sources = getattr(self._services, "work_question_edit_sources", None)
            if work_sources is None or any(key in saved.item.payload for key in ("work_news_basis", "result_notice_basis", "work_request_basis", "work_outcome_basis")):
                raise PermanentDeliveryError("unsupported-work-question-update")
            work_part = await work_sources.read_part(saved)
        elif "work_news_basis" in saved.item.payload:
            from app.telegram_bots.work_news import news_owner

            owner = news_owner(saved.item.payload)
            if owner is None:
                raise PermanentDeliveryError("invalid-work-news-source")
            work_sources = getattr(self._services, owner, None)
            if work_sources is None or any(key in saved.item.payload for key in ("result_notice_basis", "work_request_basis", "work_outcome_basis")):
                raise PermanentDeliveryError("unsupported-work-news-source")
            work_part = await work_sources.read_part(saved)
        elif "result_notice_basis" in saved.item.payload:
            work_sources = getattr(self._services, "result_notice_sources", None)
            if work_sources is None or "work_request_basis" in saved.item.payload or "work_outcome_basis" in saved.item.payload:
                raise PermanentDeliveryError("unsupported-result-notice-source")
            work_part = await work_sources.read_part(saved)
        elif "work_outcome_basis" in saved.item.payload:
            work_sources = getattr(self._services, "work_outcome_sources", None)
            if work_sources is None or "work_request_basis" in saved.item.payload:
                raise PermanentDeliveryError("unsupported-work-outcome-source")
            work_part = await work_sources.read_part(saved)
        elif source_key.startswith("work.action."):
            raise PermanentDeliveryError("unsupported-work-outcome-source")
        elif "work_request_basis" in saved.item.payload:
            if "result_files" in saved.item.payload["work_request_basis"]:
                work_sources = getattr(self._services, "work_result_sources", None)
            if work_sources is None:
                raise PermanentDeliveryError("unsupported-work-request-source")
            work_part = await work_sources.read_part(saved)
        elif source_key in {"ask.is_this_answer", "voice.confirm_answer"}:
            controller = getattr(self._services, "work_callbacks", None)
            work_sources = getattr(getattr(controller, "untied", None), "notice", None)
            if work_sources is None:
                raise PermanentDeliveryError("unsupported-work-request-source")
            work_part = await work_sources.read_part(saved)
        elif source_key.startswith(
            ("ask.", "review.", "decide.", "work.", "request.route", "request.unrouted", "request.answered", "result.", "decision.recorded", "attempt.", "interrupted", "remind.", "status.", "digest.", "summary.", "concealed.digest")
        ) or source_key in {
            "concealed.question",
            "concealed.decision",
            "concealed.review",
            "concealed.result",
            "concealed.info",
            "concealed.place_free",
            "concealed.proposed",
            "concealed.no_result",
            "concealed.interrupted",
            "concealed.not_started",
            "concealed.progress",
            "concealed.summary",
            "voice.confirm_answer",
            "request.assessed",
            "request.withdrawn",
        }:
            # This source family remains dormant regardless of a caller's
            # class label. A reply classification is not source authority.
            raise PermanentDeliveryError("unsupported-work-request-source")
        from app.telegram_bots.rejected_notices import owns as rejected_notice
        from app.telegram_bots.scheduled_notices import SCHEDULED_NOTICE_KEYS, valid_scheduled_notice

        scheduled_notice = "scheduled_task" in saved.item.payload or source_key in SCHEDULED_NOTICE_KEYS
        if scheduled_notice and not valid_scheduled_notice(saved.item, part, saved.link, config=self._services.config):
            raise PermanentDeliveryError("unsupported-notification-source")
        from app.telegram_bots import task_time_notices

        time_notice = task_time_notices.owns(saved.item)
        if time_notice and not task_time_notices.valid_time_notice(saved.item, part, saved.link):
            raise PermanentDeliveryError("unsupported-notification-source")

        if (
            saved.item.class_ != "reply"
            and work_part is None
            and not rejected_notice(saved.item)
            and not scheduled_notice
            and not time_notice
            and (
                set(saved.item.payload) - {"presentation_version", "notification_reserved_at"}
                or set(part.get("source_ref", {})) != {"key", "values"}
                or part.get("source_ref", {}).get("key")
                in {
                    "ask.info",
                    "ask.decision",
                    "ask.comment_line",
                    "review.ready",
                    "work.request.presentation",
                    "agents.presentation",
                    "net.blocked_ask",
                    "hello.synth",
                    "help.agent",
                    "refused.files_full",
                    "refused.interrupted_recovery",
                    "file.files_full",
                    "file.too_large_in",
                }
                or part.get("url_button")
                or part.get("stored_keyboard")
                or part.get("callback_group_id")
                or part["kind"] not in {"text", "edit"}
            )
        ):
            # Work previews and controls need a source-specific final snapshot
            # alongside preferences; the dormant notification foundation only
            # admits fixed text plans until that integration is available.
            raise PermanentDeliveryError("unsupported-notification-source")
        list_presentation = "agent_list_basis" in saved.item.payload or part.get("source_ref", {}).get("key") == "agents.presentation"
        if list_presentation:
            from app.telegram_bots.agent_list_authority import authorize_list

            await authorize_list(self._services, saved)
        pending = part.get("invalid_token_verification_pending")
        if pending is not None:
            if (
                not isinstance(pending, dict)
                or not {"token_revision", "http_status", "failure_logged"}.issubset(pending)
                or type(pending.get("token_revision")) is not int
                or pending["token_revision"] < 0
                or type(pending.get("failure_logged")) is not bool
                or pending.get("http_status") is not None
                and (type(pending["http_status"]) is not int or pending["http_status"] not in {401, 404})
            ):
                raise PermanentDeliveryError("invalid-verification-continuation")
            if pending["token_revision"] == self.transport_revision:
                await self._resume_invalid_token(saved, pending)
        if part["kind"] in {"document", "photo", "album"} and uses_model_source(saved.item):
            from app.telegram_bots.outbound import send_file_part

            return await send_file_part(self, saved, capture)
        if part["kind"] in {"document", "photo", "album"} and ("result_notice_basis" in saved.item.payload or "result_files" in saved.item.payload.get("work_request_basis", {})):
            from app.telegram_bots.work_result_upload import send_result_file

            return await send_result_file(self, saved, capture)
        model_part = None
        if uses_model_source(saved.item):
            # Validate model primaries before any legacy callback/media
            # disposition can turn an unknown source into a fixed failure.
            reader = self._services.model_source
            if reader is None:
                raise DeliveryClaimRetired()
            model_part = await reader.read_part(saved)
        stored_keyboard = None
        if "summary_stop_basis" in saved.item.payload:
            stored_keyboard = await work_sources.keyboard(saved)
        elif part.get("stored_keyboard"):
            if model_part is not None and not (model_part.human_input or model_part.assignment_proposal) or getattr(self._services, "callbacks", None) is None:
                raise DeliveryClaimRetired()
            stored_keyboard = await self._services.callbacks.read_keyboard(saved)
        elif part.get("callback_group_id"):
            raise PermanentDeliveryError("unsupported-callback-authority")
        if part["kind"] in {"document", "photo", "album"}:
            name = PurePosixPath(str(part["source_ref"].get("path", "file"))).name or "file"
            raise SourceUnavailable(source_ref={"key": "file.out_failed", "values": {"file": name}})
        if part["kind"] not in {"text", "edit", "card"}:
            raise PermanentDeliveryError("unsupported-source")
        button = part.get("url_button")
        if button is not None:
            from app.telegram_bots.producer import url_button_label, validate_url_button

            if part["kind"] != "text":
                raise PermanentDeliveryError("invalid-url-button")
            button = validate_url_button(button)
            button_label = url_button_label(part["source_ref"], button)
        from app.telegram_bots.presentation import CONNECTION_DISCLOSURE_KEYS
        from app.telegram_bots.publication import uses_provider_copy

        notice_manager = None
        rendered_disclosure = None
        support_source = None
        if model_part is not None and model_part.network_denial_host is not None:
            from app.telegram_bots.publication import fixed_source

            source = await fixed_source(self._services, saved.link, "net.blocked_ask")
            notice_manager = source["values"]["reader_is_manager"]
            source["key"] = "net.blocked" if notice_manager else "net.blocked_ask"
            source["values"]["host"] = model_part.network_denial_host
            support_source = source
            text = await self._render_source(saved.link, source, plain=part.get("plain_fallback", False))
        elif work_part is not None and "result_file_warning" in part:
            warning = part["result_file_warning"]
            source = {"key": warning["key"], "values": {"file": warning["file"]["filename"]}}
            if uses_provider_copy(saved.link, warning["key"]):
                support_source = source
            text = await self._render_source(saved.link, source, plain=part.get("plain_fallback", False))
        elif work_part is not None:
            text = work_part[1] if part.get("plain_fallback", False) else work_part[0]
        elif model_part is None:
            source = part["source_ref"]
            if source_key == "error.generic" and saved.link.agent_kind == "instance" and "turn_outcome_basis" in saved.item.payload:
                from app.telegram_bots.producer import validate_publication_outcome

                # Keep the stored key and controls readable by earlier clients.
                outcome = await await_drained(asyncio.to_thread(validate_publication_outcome, saved.item))
                if outcome.source_ref != source:
                    raise PermanentDeliveryError("invalid-product-source")
                if outcome.command_uncertain:
                    source = {"key": "error.command_uncertain", "values": {}}
            text = await self._render_source(saved.link, source, plain=part.get("plain_fallback", False))
            if source_key == "refused.interrupted" and saved.link.agent_kind == "instance" and "turn_outcome_basis" in saved.item.payload:
                from app.telegram_bots.producer import validate_publication_outcome

                outcome = await await_drained(asyncio.to_thread(validate_publication_outcome, saved.item))
                proof = saved.item.payload["turn_outcome_basis"]["proof"]
                if outcome.source_ref == part["source_ref"] and proof.get("row", {}).get("stop_reason") == "network-allow-unapplied":
                    text += "\n" + await self._render_source(saved.link, {"key": "net.unapplied", "values": {}}, plain=part.get("plain_fallback", False))
            if uses_provider_copy(saved.link, source_key) or time_notice:
                # Its words are read from the database, and read again before it goes out.
                support_source = part["source_ref"]
            if saved.link.agent_kind == "instance" and source_key in CONNECTION_DISCLOSURE_KEYS:
                rendered_disclosure = text
        else:
            text = model_part.plain_text if part.get("plain_fallback", False) else model_part.html
        settings = await self._services.settings.get(saved.link.owner_user_id)
        if settings is None:
            raise PermanentDeliveryError("missing-settings")
        website_labels = ()
        if model_part is not None and model_part.website_request is not None:
            from app.telegram_bots.network import website_presentation

            text, website_labels = await website_presentation(self._services.callbacks, saved, model_part.website_request, settings.locale)
        rendered_body = text
        markup = None
        stored_urls = tuple(button.url for line in stored_keyboard or () for button in line if button.url is not None)
        if stored_keyboard is not None:
            try:
                rendered_rows = [
                    [
                        InlineKeyboardButton(
                            website_labels[i][j] if website_labels else render_plain(button.label, settings.locale, **{**part["source_ref"].get("values", {}), **dict(button.label_values or {})}),
                            callback_data=button.callback_data,
                            url=button.url,
                        )
                        for j, button in enumerate(line)
                        if not (part.get("url_button_fallback") and button.url is not None)
                    ]
                    for i, line in enumerate(stored_keyboard)
                ]
                rows = [line for line in rendered_rows if line]
                # The SDK drops empty sequences from TelegramObject.to_dict().
                # Preserve the Bot API's explicit keyboard-clear representation.
                markup = InlineKeyboardMarkup(rows) if rows else {"inline_keyboard": []}
            except (KeyError, TypeError, ValueError):
                raise PermanentDeliveryError("invalid-product-source") from None
            if part.get("url_button_fallback"):
                text += "".join("\n" + (address if part.get("plain_fallback") else escape(address)) for address in stored_urls)
        pages = await self._page_buttons(saved.link, model_part.page_keys) if model_part is not None and model_part.page_keys else []
        if part.get("url_button_fallback") or part.get("force_reply"):
            # Refused, or beside ForceReply, which cannot carry a link button:
            # the address is the message's last line, when one message can hold it.
            lines = "".join("\n" + address for _label, address in pages)
            if lines and utf16_units(model_part.plain_text + lines) <= 4096:
                text += lines if part.get("plain_fallback") else escape(lines)
        elif pages:
            shown = list(markup.inline_keyboard) if isinstance(markup, InlineKeyboardMarkup) else []
            markup = InlineKeyboardMarkup([*shown, *([InlineKeyboardButton(render_plain(label, settings.locale, product=self._services.product_name), url=address)] for label, address in pages)])
        if button is not None:
            if part.get("url_button_fallback"):
                text += "\n" + (button["url"] if part.get("plain_fallback") else escape(button["url"]))
            else:
                shown = list(markup.inline_keyboard) if isinstance(markup, InlineKeyboardMarkup) else []
                markup = InlineKeyboardMarkup([[InlineKeyboardButton(render_plain(button_label, settings.locale, product=self._services.product_name), url=button["url"])], *shown])
        if part.get("force_reply"):
            from telegram import ForceReply

            settings_prompt = "settings_prompt_basis" in saved.item.payload
            if settings_prompt:
                from app.telegram_bots.settings_prompts import authorize_prompt

                await authorize_prompt(self._services, saved)
            if (model_part is None or not model_part.human_input) and work_part is None and not settings_prompt or stored_keyboard is not None or button is not None or part["kind"] != "text":
                raise PermanentDeliveryError("invalid-human-input-markup")
            markup = ForceReply(selective=True)
        elif (model_part is not None and model_part.human_input or work_part is not None) and part["kind"] == "edit" and markup is None:
            markup = {"inline_keyboard": []}
        silent = saved.item.silent or bool(part.get("silent", False)) or await asyncio.to_thread(silent_now, saved.link, settings, self._services.config, self._now())
        current = await self._services.outbox.capture_sending_part(**capture)
        if current.part != part or current.item.message_thread_id != saved.item.message_thread_id:
            raise DeliveryClaimRetired()
        decision = await self._services.eligibility(current.link, current.item, current.part)
        if not isinstance(decision, DeliveryEligibility) or decision.decision not in {"allow", "wait", "skip"} or type(decision.protect_content) is not bool:
            raise ValueError("invalid-delivery-eligibility")
        if decision.decision != "allow" or decision.protect_content and not part.get("protect_content", False):
            # A new worker must persist stronger protection before any request;
            # never silently send under a different receipt requirement.
            raise DeliveryClaimRetired()
        latest = await self._services.outbox.capture_sending_part(**capture)
        basis = ("id", "owner_user_id", "agent_kind", "agent_ref", "bot_id", "connection_id", "binding_generation", "telegram_user_id", "chat_id", "token_revision")
        if (
            latest.part != current.part
            or latest.item != current.item
            or any(getattr(latest.link, name) != getattr(current.link, name) for name in basis)
            or not self.application.running
            or self._stopping
            or self._services.channel(self.link.id) is not self
            or not self._send_allowed()
        ):
            raise DeliveryClaimRetired()
        if stored_keyboard is not None:
            # Group consumption can change during rendering without changing the
            # outbox part. Never dispatch the earlier buffered controls afterward.
            latest_keyboard = await work_sources.keyboard(latest) if "summary_stop_basis" in latest.item.payload else await self._services.callbacks.read_keyboard(latest)
            if latest_keyboard != stored_keyboard or not self._callback_current(latest.link):
                raise DeliveryClaimRetired()
        current = latest
        if current.item.dedupe_key.startswith(("notice:chat-stream:", "notice:preparation-capacity:", "notice:chat-wait:")) and (turns is None or turns.preview_allowed(self, current.item) is not True):
            raise PreviewExpired()
        self.link = current.link
        context = SendContext(current.link.id, current.item.chat_id, current.link.binding_generation, self.transport_revision, "bound_message")
        method = "sendMessage" if part["kind"] != "edit" else "editMessageReplyMarkup" if part.get("remove_keyboard") else "editMessageText"
        preview_fence = None
        preview = current.item.dedupe_key.startswith(("notice:chat-stream:", "notice:preparation-capacity:", "notice:chat-wait:"))
        if preview:

            async def check_preview():
                if turns.preview_allowed(self, current.item) is not True:
                    raise PreviewExpired()
                latest_preview = await self._services.outbox.capture_sending_part(**capture)
                decision = await self._services.eligibility(latest_preview.link, latest_preview.item, latest_preview.part)
                if not isinstance(decision, DeliveryEligibility) or decision.decision != "allow" or decision.protect_content and not part.get("protect_content"):
                    raise DeliveryClaimRetired()
                if turns.preview_allowed(self, latest_preview.item) is not True:
                    raise PreviewExpired()
                if not await self._input_current(current.link):
                    raise DeliveryClaimRetired()
                if stored_keyboard is not None and await self._services.callbacks.read_keyboard(latest_preview) != stored_keyboard:
                    raise DeliveryClaimRetired()
                if turns.preview_allowed(self, latest_preview.item) is not True:
                    raise PreviewExpired()
                if not self._callback_current(current.link):
                    raise DeliveryClaimRetired()

            preview_fence = LiveRequestFence(check_preview)
        elif model_part is not None and (model_part.human_input or model_part.assignment_proposal):

            async def check_human_input():
                if not self._callback_current(current.link):
                    raise DeliveryClaimRetired()
                latest_input = await self._services.outbox.capture_sending_part(**capture)
                if latest_input.part != part:
                    raise DeliveryClaimRetired()
                verdict = await self._services.eligibility(latest_input.link, latest_input.item, latest_input.part)
                if verdict.decision != "allow" or verdict.protect_content and not part.get("protect_content"):
                    raise DeliveryClaimRetired()
                refreshed = await self._services.model_source.read_part(latest_input)
                if refreshed != model_part or stored_keyboard is not None and await self._services.callbacks.read_keyboard(latest_input) != stored_keyboard:
                    raise DeliveryClaimRetired()
                if model_part.website_request is not None and await website_presentation(self._services.callbacks, latest_input, model_part.website_request, settings.locale) != (rendered_body, website_labels):
                    raise DeliveryClaimRetired()
                if model_part.assignment_proposal:
                    step_current = True
                elif latest_input.item.payload.get("reply_basis", {}).get("version") == 7:
                    step_current = await self._services.human_inputs.step_current(latest_input.item, part=latest_input.part)
                else:
                    step_current = await self._services.human_inputs.step_current(latest_input.item)
                if not step_current or not self._callback_current(current.link):
                    raise DeliveryClaimRetired()

            preview_fence = LiveRequestFence(check_human_input)
        if list_presentation:

            async def check_list_part():
                if not self._callback_current(current.link):
                    raise DeliveryClaimRetired()
                await authorize_list(self._services, current)
                if not self._callback_current(current.link):
                    raise DeliveryClaimRetired()

            preview_fence = LiveRequestFence(check_list_part)
        if current.link.agent_kind == "instance":
            presentation_fence = preview_fence

            async def check_instance_part():
                # Preserve specialized preview/HITL checks, then make current
                # target and policy the last awaited authorization decision.
                if presentation_fence is not None:
                    await presentation_fence.check()
                latest_part = await self._services.outbox.capture_sending_part(**capture)
                if latest_part.part != part or latest_part.item != current.item or any(getattr(latest_part.link, name) != getattr(current.link, name) for name in basis):
                    raise DeliveryClaimRetired()
                # The rate limiter can outlive a connection grant. Retire stale wording before SDK dispatch.
                if rendered_disclosure is not None and await self._render_source(latest_part.link, latest_part.part["source_ref"], plain=part.get("plain_fallback", False)) != rendered_disclosure:
                    raise DeliveryClaimRetired()
                verdict = await self._services.eligibility(latest_part.link, latest_part.item, latest_part.part)
                if not isinstance(verdict, DeliveryEligibility) or verdict.decision != "allow" or verdict.protect_content and not part.get("protect_content") or not self._callback_current(current.link):
                    raise DeliveryClaimRetired()
                from app.telegram_bots.network import authorize_network_card, is_network_card

                if is_network_card(latest_part.item, latest_part.part):
                    await authorize_network_card(self._services, latest_part)
                    if not self._callback_current(current.link):
                        raise DeliveryClaimRetired()
                if notice_manager is not None:
                    from app.telegram_bots.network import authorize_network_notice

                    await authorize_network_notice(self._services, latest_part, manager=notice_manager)
                    if not self._callback_current(current.link):
                        raise DeliveryClaimRetired()
                # Waiting/preview custody can end during the final SQL read.
                # Keep this local check synchronous with the raw SDK callback.
                if preview and turns.preview_allowed(self, latest_part.item) is not True:
                    raise PreviewExpired()

            preview_fence = LiveRequestFence(check_instance_part)
        if current.item.class_ != "reply" or work_part is not None:
            content_fence = preview_fence

            async def check_notification_part():
                if content_fence is not None:
                    await content_fence.check()
                latest_notification = await self._services.outbox.capture_sending_part(**capture)
                if latest_notification.part != part or not self._callback_current(current.link):
                    raise DeliveryClaimRetired()
                verdict = await self._services.eligibility(latest_notification.link, latest_notification.item, latest_notification.part)
                if verdict.decision != "allow" or verdict.protect_content and not part.get("protect_content") or not self._callback_current(current.link):
                    raise DeliveryClaimRetired()
                from app.telegram_bots.notification_authority import authorize_notification

                if work_part is not None:
                    if latest_notification.item.dedupe_key.startswith("notice:work-retry-denial:") or {"work_callback_denial", "work_saved_refusal", "work_retry_denial"}.intersection(latest_notification.item.payload):
                        await work_sources.authorize(latest_notification, silent=silent, now=self._now(), rendered=work_part)
                    else:
                        await work_sources.authorize(latest_notification, silent=silent, now=self._now())
                else:
                    await authorize_notification(self._services, latest_notification, silent=silent, now=self._now())
                if not self._callback_current(current.link) or not self._send_allowed():
                    raise DeliveryClaimRetired()

            preview_fence = LiveRequestFence(check_notification_part)
        if "settings_prompt_basis" in current.item.payload:
            previous_fence = preview_fence

            async def check_settings_prompt():
                from app.telegram_bots.settings_prompts import authorize_prompt

                if previous_fence is not None:
                    await previous_fence.check()
                await authorize_prompt(self._services, current)
                if not self._callback_current(current.link) or not self._send_allowed():
                    raise DeliveryClaimRetired()

            preview_fence = LiveRequestFence(check_settings_prompt)
        if support_source is not None:
            access_fence = preview_fence

            async def check_support_copy():
                # A rate-limit wait can outlast the owner's administrator role.
                latest = await self._render_source(current.link, support_source, plain=part.get("plain_fallback", False))
                if latest != rendered_body:
                    raise DeliveryClaimRetired()
                # Keep the original policy decision last, after all copy reads.
                if access_fence is not None:
                    await access_fence.check()
                else:
                    # Ordinary account replies have no instance or notification fence.
                    final = await self._services.outbox.capture_sending_part(**capture)
                    if final.part != part or final.item != current.item or any(getattr(final.link, name) != getattr(current.link, name) for name in basis):
                        raise DeliveryClaimRetired()
                    policy = await self._services.eligibility(final.link, final.item, final.part)
                    if not isinstance(policy, DeliveryEligibility) or policy.decision != "allow" or policy.protect_content and not part.get("protect_content"):
                        raise DeliveryClaimRetired()
                if not self._callback_current(current.link) or not self._send_allowed():
                    raise DeliveryClaimRetired()

            preview_fence = LiveRequestFence(check_support_copy)
        try:
            if part["kind"] == "edit":
                target = part.get("target_message_id")
                if type(target) is not int or target <= 0:
                    raise PermanentDeliveryError("missing-edit-anchor")
                if part.get("remove_keyboard"):
                    clear_markup = {"inline_keyboard": []} if model_part is not None and model_part.human_input else None
                    message = await self.bot.edit_message_reply_markup(chat_id=context.chat_id, message_id=target, reply_markup=clear_markup, rate_limit_args=preview_fence)
                else:
                    request = self.bot.edit_message_text(chat_id=context.chat_id, message_id=target, text=text, parse_mode=None if part.get("plain_fallback") else ParseMode.HTML, reply_markup=markup, rate_limit_args=preview_fence)
                    message = await await_drained(request) if {"summary_view_basis", "work_digest_view_basis"}.intersection(current.item.payload) else await request
            else:
                request = self.bot.send_message(
                    chat_id=context.chat_id,
                    text=text,
                    parse_mode=None if part.get("plain_fallback") else ParseMode.HTML,
                    reply_to_message_id=part.get("reply_to_message_id"),
                    disable_notification=silent,
                    message_thread_id=current.item.message_thread_id,
                    protect_content=bool(part.get("protect_content", False)),
                    reply_markup=markup,
                    rate_limit_args=preview_fence,
                )
                message = await await_drained(request) if {"summary_stop_basis", "summary_basis", "summary_view_basis", "work_digest_basis", "work_digest_view_basis"}.intersection(current.item.payload) else await request
        except (LongRetryAfter, RetryAfter) as error:
            self._failure()
            seconds = error.seconds if isinstance(error, LongRetryAfter) else error._retry_after.total_seconds()
            self._log_part_failure(method, error, current)
            if not preview:
                await self._send_refused_by_limit()
            raise DeliveryRetry(seconds) from None
        except Forbidden as error:
            self._failure()
            self._log_part_failure(method, error, current)
            await self._forbidden(context)
            raise
        except InvalidToken as error:
            self._failure()
            verdict = await self.verify_token(error)
            if verdict.status == "valid":
                self._log_part_failure(method, error, current, failed_reason="invalid-payload")
                mapped = PermanentDeliveryError("invalid-payload")
                mapped._hartmesh_telegram_failure_logged = True
                raise mapped from None
            self._log_part_failure(method, error, current)
            if verdict.status == "unverified":
                await self._defer_invalid_token(current, verdict, http_status=_invalid_status(error))
            raise DeliveryClaimRetired() from None
        except BadRequest as error:
            description = str(error).lower()
            if "message is not modified" in description and part["kind"] == "edit":
                await self._after_send_success(counts=not preview)
                return [part["target_message_id"]]
            self._failure()
            structural = (
                "can't parse entities" in description
                and not part.get("plain_fallback")
                or (button is not None or stored_urls or pages)
                and not part.get("url_button_fallback")
                and "url" in description
                and "invalid" in description
                or any(value in description for value in ("message to edit not found", "message can't be edited", "message cannot be edited", "message thread not found"))
            )
            self._log_part_failure(method, error, current, failed_reason=None if structural else "invalid-payload")
            if "can't parse entities" in description and not part.get("plain_fallback"):
                await self._services.outbox.fallback_to_plain(current)
                raise DeliveryClaimRetired() from None
            if (button is not None or stored_urls or pages) and not part.get("url_button_fallback") and "url" in description and "invalid" in description:
                await self._services.outbox.fallback_url_button(current, pages=bool(pages))
                raise DeliveryClaimRetired() from None
            raise
        except NetworkError as error:
            self._failure()
            self._log_part_failure(method, error, current)
            raise
        if method == "sendMessage":
            self._chat_message_sent(context.chat_id, current.item.message_thread_id)
        await self._after_send_success(counts=not preview)
        return [part["target_message_id"] if message is True else message.message_id]
