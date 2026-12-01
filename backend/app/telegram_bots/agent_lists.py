"""Bounded ordinary-chat discovery and presentation; snapshots confer no authority."""

import re
from dataclasses import dataclass

from app.channels.execution import ChannelExecutionProtocolError
from app.telegram_bots.callbacks import canonical_keyboard
from app.telegram_bots.pages import page_address
from app.telegram_bots.render import render, render_plain
from deerflow.agent_instances import agent_access
from deerflow.spaces.contract import validate_name

AGENT_LIST_LINES = 20
AGENT_LIST_FETCH_LIMIT = 500


@dataclass(frozen=True)
class AgentListEntry:
    id: str
    name: str
    own: bool


@dataclass(frozen=True)
class AgentList:
    owner_user_id: str
    entries: tuple[AgentListEntry, ...]
    more: bool


@dataclass(frozen=True)
class AgentListDetails:
    role: str | None
    working: int
    waiting: int

    def __post_init__(self):
        if self.role is not None and (type(self.role) is not str or len(self.role) > 256) or any(type(n) is not int or n < 0 for n in (self.working, self.waiting)):
            raise ChannelExecutionProtocolError()


@dataclass(frozen=True)
class AgentListPresentation:
    text: str
    keyboard: list[list[dict]]
    lines: tuple[dict, ...]


def select_agents(body, *, owner_user_id: str) -> AgentList:
    """The synths a person has access to, their own first; no unneeded discovery fields."""
    if type(owner_user_id) is not str or not owner_user_id or type(body) is not dict:
        raise ChannelExecutionProtocolError()
    rows = body.get("instances")
    if type(rows) is not list or len(rows) > AGENT_LIST_FETCH_LIMIT:
        raise ChannelExecutionProtocolError()
    entries, seen = [], set()
    for row in rows:
        if type(row) is not dict or type(row.get("id")) is not str or not row["id"] or row["id"] in seen:
            raise ChannelExecutionProtocolError()
        seen.add(row["id"])
        held = row.get("access")
        if not agent_access.meets(held):
            raise ChannelExecutionProtocolError()
        if row.get("status") in {"provisioning", "deleted"}:
            continue
        try:
            validate_name(row.get("name"))
        except ValueError:
            raise ChannelExecutionProtocolError() from None
        entries.append(AgentListEntry(row["id"], row["name"], agent_access.manages(held)))
    entries.sort(key=lambda entry: not entry.own)
    return AgentList(owner_user_id, tuple(entries[:AGENT_LIST_LINES]), len(entries) > AGENT_LIST_LINES or len(rows) == AGENT_LIST_FETCH_LIMIT)


def present_list(snapshot: AgentList, *, link, bots, details: dict[str, AgentListDetails], locale: str, product: str) -> AgentListPresentation:
    """Render a qualified read; the sender must requalify every retained target."""
    if link.agent_kind != "lead_agent" or link.agent_ref != "lead_agent" or snapshot.owner_user_id != link.owner_user_id:
        raise ChannelExecutionProtocolError()
    own, shared, keyboard = [], [], []
    owned_bots = {bot.agent_ref: bot for bot in bots if bot.owner_user_id == snapshot.owner_user_id and bot.agent_kind == "instance"}
    for entry in snapshot.entries:
        info = details.get(entry.id)
        key = "agents.line_plain" if info is None else "agents.line_work" if info.working or info.waiting else "agents.line_idle"
        line = {"key": key, "values": {"name": entry.name, "role": info.role if info else None, "working": info.working if info else 0, "waiting": info.waiting if info else 0}}
        (own if entry.own else shared).append(line)
        bot = owned_bots.get(entry.id)
        username = getattr(bot, "bot_username", None)
        if type(username) is str and re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
            address, label = "https://t.me/" + username, "label.open_agent"
        else:
            address = page_address("web.telegram", link, target=("instance", entry.id))
            label = "label.connect_agent"
        if address is None:
            raise ChannelExecutionProtocolError()
        keyboard.append([{"label": label, "label_values": {"name": entry.name}, "url": address}])
    display = []
    for key, section in (("synths.list", own), ("synths.shared", shared)):
        if section:
            display.extend([{"key": key, "values": {"lines": ""}}, *section])
    if not display:
        display.append({"key": "synths.none", "values": {"product": product}})
    if snapshot.more:
        display.append({"key": "agents.more", "values": {"product": product}})
    address = page_address("web.addSynth", link)
    if address is None:
        raise ChannelExecutionProtocolError()
    keyboard.append([{"label": "label.add_synth", "url": address}])
    return AgentListPresentation(render_lines(display, locale), canonical_keyboard(keyboard), tuple(display))


_LINE_KEYS = frozenset({"synths.list", "synths.shared", "synths.none", "agents.line_plain", "agents.line_work", "agents.line_idle", "agents.more"})


def render_lines(lines, locale, *, html=True):
    """Render saved semantic lines in the recipient's current language."""
    if not isinstance(lines, (list, tuple)) or not 1 <= len(lines) <= AGENT_LIST_LINES + 3:
        raise ChannelExecutionProtocolError()
    result = []
    for line in lines:
        if type(line) is not dict or set(line) != {"key", "values"} or line["key"] not in _LINE_KEYS or type(line["values"]) is not dict:
            raise ChannelExecutionProtocolError()
        result.append((render if html else render_plain)(line["key"], locale, **line["values"]).rstrip("\n"))
    return "\n".join(result)


def list_parts(presentation: AgentListPresentation) -> list[dict]:
    """Keep line boundaries and fit both supported locales before publication."""
    from app.telegram_bots.split import utf16_units

    chunks, current = [], []
    for line in presentation.lines:
        candidate = [*current, line]
        if any(utf16_units(render_lines(candidate, locale, html=False)) > 4096 for locale in ("en", "zh-CN")):
            if not current:
                raise ChannelExecutionProtocolError()
            chunks.append(current)
            current = [line]
        else:
            current = candidate
    if current:
        chunks.append(current)
    return [{"kind": "text", "source_ref": {"key": "agents.presentation", "values": {"lines": chunk}}} for chunk in chunks]
