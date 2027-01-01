"""Pure fixed-text rendering. The outbox owns acknowledgements and callback authority."""

from collections.abc import Mapping
from html import escape
from string import Formatter
from typing import Any

from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.task_name import task_name

from .texts import FIRST_KEYS, catalog, forms, words

FIRST_LINE_MAX = 60
FIRST_LINE_NAME_MAX = 30
OBJECTIVE_TITLE_MAX = 60

_REFERENCES = frozenset({"disk-too-small", "storage-missing", "storage-unreadable", "server-not-ready", "server-check-failed", "server-moved", "files-unchecked"})
_WITH_ENDINGS = frozenset({"file.own_unchecked", "file.own_unavailable", "unavailable.moved", "unavailable.files_unchecked", "unavailable.fix", "add.unavailable"})


def _clip(text: str, limit: int, *, at_word: bool = False) -> str:
    if len(text) <= limit:
        return text
    if limit <= 0:
        return ""
    prefix = text[: limit - 1]
    if at_word and " " in prefix:
        prefix = prefix.rsplit(" ", 1)[0]
    return prefix.rstrip() + "…"


def _format(template: str, values: Mapping[str, Any], *, html: bool) -> str:
    # Escape inserted values once, without interpreting their braces as templates.
    return template.format_map({key: escape(str(value), quote=True) if html else str(value) for key, value in values.items()})


def _first_line(template: str, values: dict[str, Any]) -> dict[str, Any]:
    first_values = values.copy()
    for key in ("person", "name"):
        if key in first_values:
            first_values[key] = _clip(str(first_values[key]), FIRST_LINE_NAME_MAX)
    # Objectives shrink first; brand names are also navigation text, so a long
    # deployment brand cannot make a product-owned notification line overflow.
    names = [name for _, name, _, _ in Formatter().parse(template) if name]
    for name in dict.fromkeys(["objective", *names]):
        if name not in first_values:
            continue
        while len(_format(template, first_values, html=False)) > FIRST_LINE_MAX and len(str(first_values[name])) > 1:
            excess = len(_format(template, first_values, html=False)) - FIRST_LINE_MAX
            first_values[name] = _clip(str(first_values[name]), max(1, len(str(first_values[name])) - excess), at_word=name in {"objective", "task"})
    return first_values


def _who_reads(locale: str, values: Mapping[str, Any]) -> str:
    """Who reads a conversation with a synth, and what the synth remembers of it.

    Chosen from whether the synth is private or shared, which never changes, and
    never from how many people it is shared with or what its brief says.
    """
    texts, variants = catalog(locale), forms(locale)
    if values["sharing"] == "private":
        return variants["privacy.synth"]["private"]
    memory = variants["privacy.memory"]
    notice = memory["owner"] if values["reader_is_manager"] is True else texts["privacy.memory"] if values["owner"] else memory["ownerless"]
    return texts["privacy.synth"] + "\n\n" + notice


def _render(
    key: str,
    locale: str,
    *,
    html: bool,
    reader_is_administrator: bool,
    topics_hint: bool,
    values: dict[str, Any],
) -> str:
    if key == "agents.presentation":
        from app.telegram_bots.agent_lists import render_lines

        return render_lines(values["lines"], locale, html=html)
    texts = catalog(locale)
    template = texts[key]  # Missing keys are always an error, including gated lines.
    variants = forms(locale).get(key, {})
    if key == "scheduled.failed" and not values.get("time"):
        template = variants["no_time"]
    if key in {"refused.files_full", "file.files_full"} and values.get("reader_is_manager") is not True:
        template, variants = texts[key + "_ask"], forms(locale)[key + "_ask"]
    vocabulary = words(locale)
    if key in {"net.ask_instance", "net.ask_plain", "net.chose_allow", "label.allow_site"}:
        # Minute arguments are also used by earlier saved button labels.
        if "seconds" in values:
            values["duration"] = vocabulary["site_seconds"].format(n=values["seconds"])
        else:
            minutes = values["minutes"]
            values["duration"] = vocabulary["site_minute" if minutes == 1 else "site_minutes"].format(n=minutes)
    if reader_is_administrator:
        template = variants.get("administrator", template)
    # A message queued before the owner had this name carries it as the supervisor.
    if "owner" not in values and "supervisor" in values:
        values["owner"] = values["supervisor"]
    if key == "net.blocked_ask" and not values.get("host"):
        template = variants["no_host"]
        variants = {"ownerless": variants["no_host.ownerless"]}
    if values.get("reader_is_manager") is True:
        template = variants.get("owner", template)
    elif values.get("owner", True) is None:
        template = variants.get("ownerless", template)
        if "{owner}" in template:
            values["owner"] = vocabulary["administrator"]
    if topics_hint:
        template += variants.get("topics_hint", "")

    values["provider"] = values.get("provider") or vocabulary["provider"]
    values["support"] = values["provider"] if reader_is_administrator else vocabulary["administrator"]
    if values.get("person", True) is None:
        colleague = vocabulary["colleague"]
        values["person"] = colleague[0].upper() + colleague[1:] if template.lstrip().startswith("{person}") else colleague
    if "objective" in values:
        objective = str(values["objective"])
        values["objective"] = (task_name(objective) if timed_tasks.SYNTH_TASKS_READY else None) or _clip(objective, OBJECTIVE_TITLE_MAX, at_word=True)

    if key == "unavailable.next" and not reader_is_administrator:
        template = texts["unavailable.ask_admin"]
    if key == "unavailable.reference" and not reader_is_administrator:
        return ""
    if key == "file.own_unchecked":
        values["code"] = "files-unchecked"
    if reader_is_administrator and (key in _WITH_ENDINGS or key == "unavailable.reference") and values.get("code") is not None and values["code"] not in _REFERENCES:
        raise ValueError("code must be a public support reference word")
    if key in _WITH_ENDINGS:
        template += " " + texts["unavailable.next" if reader_is_administrator else "unavailable.ask_admin"]
        if reader_is_administrator and values.get("code"):
            template += "\n" + texts["unavailable.reference"]

    if key == "start.ws_failed" and values.get("start_failed_again") is True:
        template += "\n" + texts["start.ws_failed_again"]
    if key == "stop.answer":
        if values.get("written") is False:
            template = variants["unwritten"]
        if values.get("waiting"):
            template += variants["waiting"]  # Chinese sentences take no space between them.
    if key == "hello.synth":
        first, rest = template.split("\n\n", 1)
        template = first + "\n\n" + _who_reads(locale, values) + "\n\n" + rest
    if key == "privacy.full":
        if "sharing" in values:
            template += "\n\n" + _who_reads(locale, values)
        if values.get("protected"):
            template += "\n\n" + texts["privacy.protected"]
        if values.get("transcriber") is not None:
            template += "\n\n" + texts["privacy.voice"]
    if values.get("voice_enabled") is False:
        template = variants.get("no_voice", template)

    # A role may be absent. Only product-owned punctuation and its empty line go.
    if values.get("role", True) in (None, ""):
        template = template.replace(", {role}", "").replace("，{role}", "").replace(" ({role})", "").replace(": {role}", "").replace("（{role}）", "").replace("：{role}", "")
        values["role"] = ""
    if values.get("role_description", True) in (None, ""):
        template = template.replace("{role_description}\n", "").replace("\n{role_description}", "")
        values["role_description"] = ""
    # An assignment may have no finish line; its whole line goes, heading and all.
    if values.get("success_criteria", True) == "":
        template = "\n".join(line for line in template.split("\n") if "{success_criteria}" not in line)

    if key in FIRST_KEYS:
        # This service notice is both a reply and a proactive text. Its catalog
        # keeps the exact two sentences; layout gives each sentence its own line
        # so neither is clipped merely to satisfy the notification's first line.
        if key == "delivery.failed":
            for boundary in (". ", "。"):
                before, found, after = template.partition(boundary)
                if found:
                    template = before + found.rstrip() + "\n" + after
                    break
        first, separator, rest = template.partition("\n")
        first = _format(first, _first_line(first, values), html=html)
        return first + (separator + _format(rest, values, html=html) if separator else "")
    return _format(template, values, html=html)


def render(
    key: str,
    locale: str,
    *,
    reader_is_administrator: bool = False,
    topics_hint: bool = False,
    **values: Any,
) -> str:
    """Render a complete product template, escaping every inserted HTML value."""
    return _render(key, locale, html=True, reader_is_administrator=reader_is_administrator, topics_hint=topics_hint, values=values)


def render_plain(
    key: str,
    locale: str,
    *,
    reader_is_administrator: bool = False,
    topics_hint: bool = False,
    **values: Any,
) -> str:
    """Apply the same forms and title limits, preserving literal value characters."""
    return _render(key, locale, html=False, reader_is_administrator=reader_is_administrator, topics_hint=topics_hint, values=values)
