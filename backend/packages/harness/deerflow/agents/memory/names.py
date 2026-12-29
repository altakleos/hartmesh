"""One text for each memory, for a backend that keeps a memory under a single id.

Part of the backend contract in ``manager.py``.
"""

from __future__ import annotations

import re

from deerflow.agents.memory.manager import InstanceMemoryName, MemoryName, PersonInstanceMemoryName, PersonMemoryName

# No part can hold a dot, so a text splits into its parts in one way only.
_ACCOUNT = re.compile(r"[A-Za-z0-9_-]+")
_AGENT = re.compile(r"[A-Za-z0-9-]+")
_INSTANCE = re.compile(r"[0-9a-f]{32}")
# The other spelling of the main chat.
_MAIN_CHAT = "__default__"


def memory_text(name: MemoryName) -> str:
    """Return the text for ``name``; two different memories never get the same one.

    ================================ =================================
    Main chat, first name            ``<account>``
    Main chat, number n >= 1         ``<account>.main.<n>``
    Custom agent, number n >= 0      ``<account>.agent.<agent>.<n>``
    Persistent instance, epoch n     ``<instance>.bot.<n>``
    Person with an instance, n >= 0  ``<account>.with.<instance>.<n>``
    ================================ =================================

    The main chat's first name (number ``None`` or 0) is the account's id. A custom
    agent's name is put in lower case, and its first number is 0, as is that of a
    person's memory with an instance; an instance's own is 1.

    Only these parts are allowed: an account id of ``A-Z a-z 0-9 _ -``, an agent
    name of ``A-Z a-z 0-9 -`` (``__default__`` is the main chat), an instance id
    of 32 characters ``0-9 a-f``, and a plain whole number. Anything else raises
    ``ValueError``.
    """
    if isinstance(name, InstanceMemoryName):
        return f"{_part(_INSTANCE, name.instance_id, 'instance id')}.bot.{_number(name.number, first=1)}"
    if not isinstance(name, PersonMemoryName | PersonInstanceMemoryName):
        raise ValueError("A memory is named by PersonMemoryName, InstanceMemoryName or PersonInstanceMemoryName")
    account = _part(_ACCOUNT, name.user_id, "account id")
    number = _number(name.number, first=0)
    if isinstance(name, PersonInstanceMemoryName):
        return f"{account}.with.{_part(_INSTANCE, name.instance_id, 'instance id')}.{number}"
    agent = _plain(name.agent_name)
    if agent is None or agent == _MAIN_CHAT:
        return f"{account}.main.{number}" if number else account
    return f"{account}.agent.{_part(_AGENT, agent, 'agent name').lower()}.{number}"


def _plain(value: object) -> object:
    # A subclass of str can format, compare or lower itself as something else.
    return str.__str__(value) if isinstance(value, str) else value


def _part(allowed: re.Pattern[str], value: object, what: str) -> str:
    text = _plain(value)
    if not isinstance(text, str) or not allowed.fullmatch(text):
        raise ValueError(f"Not a usable {what} in a memory's name")
    return text


def _number(number: object, *, first: int) -> int:
    if number is None:
        return first
    # Not isinstance: True is an int too.
    if type(number) is not int or number < first:
        raise ValueError(f"A memory's number is a whole number from {first}")
    return number
