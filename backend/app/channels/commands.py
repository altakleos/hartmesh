"""Shared command definitions used by all channel implementations.

Keeping the authoritative command set in one place ensures that channel
parsers (e.g. Feishu) and the ChannelManager dispatcher stay in sync
automatically — adding or removing a command here is the single edit
required.
"""

from __future__ import annotations

import re

KNOWN_CHANNEL_COMMANDS: frozenset[str] = frozenset(
    {
        "/agent",
        "/bootstrap",
        "/goal",
        "/new",
        "/status",
        "/models",
        "/model",
        "/memory",
        "/help",
    }
)


def _is_leading_mention_token(token: str) -> bool:
    """Return whether *token* looks like a platform bot/user mention.

    Group chats often require ``@bot`` before delivery. Some adapters
    strip the first mention before parsing, while others
    leave them in the text (``@_user_1``, ``@bot``, ``<@id>``). Treat them as
    transport noise only when they lead the message so
    ``@bot /connect <code>`` still binds.
    """
    if not token:
        return False
    # Slack / Discord style: <@U123> or <@!U123> or <@U123|name>
    if token.startswith("<@") and token.endswith(">"):
        return True
    # Feishu / DingTalk / generic: @_user_1, @bot, @nickname
    if token.startswith("@") and len(token) > 1:
        return True
    return False


def strip_leading_mentions(text: str) -> str:
    """Drop leading platform mention tokens (``@bot``, ``<@id>``) so a group-chat
    ``@bot /goal`` reads as ``/goal`` for command classification and dispatch.

    A mention must be flush at the start (no preceding whitespace), mirroring the
    "a control command must be at position 0" rule in :func:`is_known_channel_command`:
    text with a leading space or no leading mention is returned unchanged, so
    ``" /new"`` stays a non-command. Whitespace is otherwise preserved (unlike
    :func:`extract_connect_code`, which is deliberately whitespace-lenient for the
    bind path). Channels that resolve their own bot id (some platforms) strip only
    the bot's mention upstream; this is for adapters that leave the mention in the
    text and cannot tell the bot's mention from another user's (Feishu/DingTalk).
    """
    remainder = text
    while True:
        parts = remainder.split(maxsplit=1)
        if not parts or remainder[0].isspace() or not _is_leading_mention_token(parts[0]):
            break
        remainder = parts[1] if len(parts) > 1 else ""
    return remainder


def extract_connect_code(text: str, *, direct: bool = False) -> str | None:
    """Extract the one-time channel binding code from a connect command.

    Accepts a leading platform mention so group ``@bot /connect <code>``
    messages bind the same way as bare ``/connect <code>`` (some platforms
    already strip mentions before calling this helper).
    """
    parts = text.strip().split()
    index = 0
    while index < len(parts) and _is_leading_mention_token(parts[index]):
        index += 1
    if index + 1 >= len(parts):
        return None
    command = parts[index].lower()
    if direct and command == "connect" and len(parts) == index + 2 and re.fullmatch(r"[A-Za-z0-9_-]{22}", parts[-1]):
        return parts[-1]
    if command == "/connect":
        return parts[index + 1]
    return None


# How many codes of one message are followed; a message has at most a few.
MAX_POSTED_CODES = 8

_CODE_RUN = re.compile(r"[A-Za-z0-9_-]+")
_CODE_LENGTH = 22
_MENTION = re.compile(r"<[^>]*>|@[\w.-]+")
_CONNECT_BEFORE = re.compile(r"(?i)(?<![a-z0-9])connect[^a-z0-9]*$")


def posted_connect_codes(text: str) -> tuple[list[str], bool]:
    """Every word of a code's form in *text*, and whether *text* asks to connect.

    For messages that others can read, so it looks anywhere: around the code may
    stand words, mentions, punctuation or the marks of formatting. Codes that
    follow "connect" come first, and at most ``MAX_POSTED_CODES`` are returned.
    """
    asked: list[str] = []
    others: list[str] = []
    for run in _CODE_RUN.finditer(text):
        word = run.group()
        # "_" and "-" are formatting around a code, or characters of it.
        for start in range(len(word) - _CODE_LENGTH + 1):
            end = start + _CODE_LENGTH
            if word[:start].strip("_-") or word[end:].strip("_-"):
                continue
            before = text[max(0, run.start() + start - 200) : run.start() + start]
            (asked if _CONNECT_BEFORE.search(_MENTION.sub(" ", before)) else others).append(word[start:end])
    codes = list(dict.fromkeys([*asked, *others]))[:MAX_POSTED_CODES]
    # The slash command is a connecting message whatever follows it.
    return codes, bool(asked) or extract_connect_code(text) is not None


def is_known_channel_command(text: str) -> bool:
    """Return whether text starts with a registered channel control command."""
    if not text.startswith("/"):
        return False
    return text.split(maxsplit=1)[0].lower() in KNOWN_CHANNEL_COMMANDS
