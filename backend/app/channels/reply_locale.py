"""Language and wording of the replies DeerFlow itself writes in IM chats.

Host replies (the ``/connect`` handshake below, ``/goal`` in
``goal_status.py``) use the binding owner's web UI language (the ``locale``
user preference, which the web app keeps in sync), else
``channel_connections.notification_locale``, else en-US: the same order as
scheduled-task notices. A reply with no known owner, such as one to an invalid
or expired code, uses the configured default. Agent output is never translated.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from app.scheduler.notification_text import DEFAULT_NOTIFICATION_LOCALE, NOTIFICATION_LOCALES
from deerflow.persistence.user.preferences import UserPreferencesRepository

logger = logging.getLogger(__name__)


def supported_locale(value: object, default: str = DEFAULT_NOTIFICATION_LOCALE) -> str:
    """``value`` when it is a supported reply language, else ``default``."""
    return value if isinstance(value, str) and value in NOTIFICATION_LOCALES else default


async def resolve_reply_locale(owner_user_id: str | None, *, session_factory: Any | None, default_locale: str = DEFAULT_NOTIFICATION_LOCALE) -> str:
    """The owner's web UI language, else ``default_locale``, else en-US.

    Never raises: without an owner or a database the default applies, and a
    failed read is logged and falls back, so a reply is never lost to it.
    """
    default = supported_locale(default_locale)
    if not owner_user_id or session_factory is None:
        return default
    try:
        locale = (await UserPreferencesRepository(session_factory).get(owner_user_id)).get("locale")
    except Exception:
        logger.warning("Could not read the owner's language preference; replying in %s", default, exc_info=True)
        return default
    return supported_locale(locale, default)


@dataclass(frozen=True)
class ReplyLocaleResolver:
    """``resolve_reply_locale`` bound to the shared database and the configured default.

    ``ChannelService`` builds one for its manager and every channel it starts;
    a manager or channel built without one replies in en-US.
    """

    session_factory: Any | None = None
    default_locale: str = DEFAULT_NOTIFICATION_LOCALE

    async def maker(self, owner_user_id: str | None, *, direct: bool = False) -> str | None:
        if not owner_user_id or self.session_factory is None:
            return None
        from deerflow.persistence.readers import reader_session
        from deerflow.persistence.user.directory import shown_name
        from deerflow.persistence.user.model import UserRow

        try:
            async with reader_session(self.session_factory) as session:
                row = await session.get(UserRow, owner_user_id)
                if not row:
                    return None
                name = shown_name((row.display_name or "").strip(), row.email)
                if not direct and "@" in (name or ""):
                    return None
                return name or (row.email if direct else None)
        except Exception:
            logger.warning("Could not read the connection owner")
            return None

    async def locale_for(self, owner_user_id: str | None) -> str:
        return await resolve_reply_locale(owner_user_id, session_factory=self.session_factory, default_locale=self.default_locale)


# Platform names in replies; zh-CN uses the web UI's Chinese names where it has them.
_PROVIDER_NAMES: dict[str, dict[str, str]] = {
    "en-US": {
        "buzz": "Buzz",
        "dingtalk": "DingTalk",
        "discord": "Discord",
        "feishu": "Feishu",
        "qq": "QQ",
        "slack": "Slack",
        "telegram": "Telegram",
        "wechat": "WeChat",
        "wecom": "WeCom",
    },
    "zh-CN": {"dingtalk": "钉钉", "feishu": "飞书", "wechat": "微信", "wecom": "企业微信"},
}

# What a channel writes itself: replies to ``/connect <code>`` (Telegram: the
# ``/start <code>`` deep link), the refusal of an unconnected sender,
# and the words around an answer. ``{provider}`` is the platform's name.
CONNECT_REPLY_TEXT: dict[str, dict[str, str]] = {
    "en-US": {
        "connected": "This account now writes to {product} as {person}. Is that not you? Tell an administrator.",
        "already_processed": "{provider} connection request was already processed.",
        "invalid_code": "{provider} connection code is invalid or expired.",
        "invalid_link": "{provider} connection link is invalid or expired.",
        "incomplete": "{provider} connection could not be completed from this message.",
        "direct_only": "Nothing is connected. Send this to me as a direct message, not in a channel.",
        "not_connected": "This {provider} account is not connected to {product} yet. In {product}, open Settings, then Channels, then {provider}, and press Connect. Then write to me again.",
        "working": "Working on it...",
        "reply_here": "Reply in this thread to go on. A new message starts a new conversation.",
        "reply_here_channel": "To go on, reply in this thread and mention {bot} again. A new message starts a new conversation.",
    },
    "zh-CN": {
        "connected": "此账号现在以{person}的身份向 {product} 发送消息。不是你？请告诉管理员。",
        "already_processed": "这次 {provider} 绑定请求已处理。",
        "invalid_code": "{provider} 绑定码无效或已过期。",
        "invalid_link": "{provider} 绑定链接无效或已过期。",
        "incomplete": "无法通过这条消息完成 {provider} 绑定。",
        "direct_only": "未连接任何账号。请通过私信发送给我，不要发到频道中。",
        "not_connected": "此 {provider} 账号尚未连接到 {product}。请在 {product} 中依次打开“设置”、“渠道”、“{provider}”，然后按“连接”。完成后再给我发消息。",
        "working": "正在处理…",
        "reply_here": "在此消息列中回复即可继续。新消息会开始新的对话。",
        "reply_here_channel": "要继续，请在此消息列中回复并再次提及 {bot}。新消息会开始新的对话。",
    },
}

_LATIN_NAME = re.compile(r"[A-Za-z0-9]")


def connect_reply_text(key: str, *, provider: str, locale: str, person: str | None = None, product: str | None = None, bot: str | None = None) -> str:
    """The ``key`` reply for ``provider`` (a channel name such as ``feishu``) in ``locale``."""
    locale = supported_locale(locale)
    name = _PROVIDER_NAMES[locale].get(provider) or _PROVIDER_NAMES[DEFAULT_NOTIFICATION_LOCALE].get(provider) or provider
    template = CONNECT_REPLY_TEXT[locale][key]
    if not _LATIN_NAME.match(name):
        # As on the web: a Latin name keeps its spaces ("Slack 已连接"), a Chinese one does not ("飞书已连接").
        template = template.replace(" {provider}", "{provider}").replace("{provider} ", "{provider}")
    from app.channels.brand import channel_product

    fallback = "生成此代码的人" if locale == "zh-CN" else "the person who made the code"
    return template.format(provider=name, product=product or channel_product(), person=person or fallback, bot=bot)
