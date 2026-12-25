"""The choices people keep for their chats, once they are in use. Rules: ``backend/docs/CHAT_MODEL_CHOICE.md``."""

import logging
from collections.abc import Mapping
from typing import Any, NamedTuple

from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED, AUTH_SOURCE_INTERNAL, AUTH_SOURCE_SESSION
from deerflow.config import where_text_goes
from deerflow.config.agents_config import load_agent_config
from deerflow.config.app_config import AppConfig
from deerflow.persistence.thread_model_choices import MAX_MODEL_NAME, MODES, NOTHING, Choice, ThreadModelChoices
from deerflow.utils.file_io import run_file_io

logger = logging.getLogger(__name__)

# The effort of a thinking time, as the page sends it (``frontend-hm/src/core/threads/run-context.ts``).
_EFFORT = {"flash": "minimal", "thinking": "low", "pro": "medium", "ultra": "high"}
# Whoever sends one of these has said which model and thinking time they mean.
_SAID = ("model_name", "model", "mode")
_THINKING = ("thinking_enabled", "reasoning_effort", "is_plan_mode", "subagent_enabled")
# Where the page tells what is to be kept with its message; see ``apply``.
TOLD = "model_choice"


class Keep(NamedTuple):
    """What to keep for the chat, once it is there. *chosen*: the person's own word, over what is kept."""

    choice: Choice
    chosen: bool


def in_use(app: Any) -> ThreadModelChoices | None:
    """The store, once the screens are open and there is a database; else None, and nothing reads or writes a choice.

    A run must not follow a choice that nobody can see or change yet.
    """
    return getattr(app.state, "thread_model_choices", None) if where_text_goes.WHERE_TEXT_GOES_READY else None


def offered(request: Any) -> bool:
    """Whether the page of this caller is to ask here, and no longer in its browser."""
    return in_use(request.app) is not None and getattr(request.state, "auth_source", None) in (AUTH_SOURCE_SESSION, AUTH_SOURCE_AUTH_DISABLED)


def _of_mode(mode: str) -> dict[str, Any]:
    return {
        "mode": mode,
        "thinking_enabled": mode != "flash",
        "is_plan_mode": mode == "ultra",
        "subagent_enabled": mode == "ultra",
        "reasoning_effort": _EFFORT[mode],
        # As from the page: an agent's own setting for these two wins over a thinking time.
        "mode_default_fields": ["thinking_enabled", "reasoning_effort"],
    }


def _read(found: Any) -> Choice | None:
    """The two of a browser's message; None where it doesn't name both, or something else."""
    if not isinstance(found, Mapping) or not {"model_name", "mode"} <= found.keys():
        return None
    name, mode = found["model_name"], found["mode"]
    if name is not None and not (isinstance(name, str) and name.strip() and name.isprintable() and len(name) <= MAX_MODEL_NAME):
        return None
    return Choice(name, mode) if mode is None or mode in MODES else None


def _without_fitting(choice: Choice | None, app_config: AppConfig) -> Choice | None:
    """Drops a "flash" that the page had put in unasked, for a model without thinking times."""
    if choice is None or choice.mode != "flash":
        return choice
    model = (app_config.get_row_config(choice.model_name) if choice.model_name else None) or next(iter(app_config.models), None)
    return choice if model is not None and model.supports_thinking else choice._replace(mode=None)


def _of_an_older_page(said: Mapping[str, Any]) -> Choice | None:
    """What a page from before the upgrade, still open, goes on sending: its own copy. It always sends ``mode``."""
    mode = said.get("mode")
    return _read({"model_name": said.get("model_name"), "mode": None if mode == "pro" else mode}) if mode is not None else None


async def _agent_has_a_model(options: Mapping[str, Any], person: str) -> bool:
    if not isinstance(name := options.get("agent_name"), str) or not name:
        return False
    try:
        agent = await run_file_io(load_agent_config, name, user_id=person)
    except (FileNotFoundError, ValueError):
        return False  # The run says so itself.
    return bool(agent and agent.model)


async def apply(app: Any, config: dict[str, Any], *, app_config: AppConfig, thread_id: str, person: str, auth_source: str | None, origin: Any, channel: Any, told: Any = None) -> Keep | None:
    """Give the run of a person's message what holds for them in the chat, unless the message says so itself.

    Only for a message that somebody wrote: in the browser, or in a chat app
    (*channel*). A chat app's configuration isn't the person's word, so there
    their choice wins. A program's key, an extension, a scheduled task and
    whatever the product starts by itself are as they were.

    The page always sends *told*. It names a model and a thinking time only
    when it knows what holds; else the server uses what it has. Returned is
    what the message leaves for the chat: see ``keep``.
    """
    if (choices := in_use(app)) is None:
        return None
    sections = [section for name in ("configurable", "context") if isinstance(section := config.setdefault(name, {}), dict)]
    said = {name: value for section in sections for name, value in section.items()}
    left = None
    if auth_source == AUTH_SOURCE_INTERNAL and isinstance(channel, str) and channel:
        choice, thinking = await choices.get(thread_id, person), True
    elif auth_source in (AUTH_SOURCE_SESSION, AUTH_SOURCE_AUTH_DISABLED) and origin is None:
        page = isinstance(told, Mapping)
        given = _read(told) if page else _of_an_older_page(said)
        by_hand = page and told.get("chosen") is True
        if not by_hand:
            given = _without_fitting(given, app_config)
        if not said.keys().isdisjoint(_SAID):
            return Keep(given, by_hand) if given is not None else None
        # The page leaves out what it doesn't know, and only that is filled in.
        thinking = page or said.keys().isdisjoint(_THINKING)
        if page:
            choice, begins = await choices.holding(thread_id, person)
            if begins and await _agent_has_a_model(said, person):
                choice = given = NOTHING
            # What a browser could not hand over yet counts where nothing is kept.
            choice = choice if choice is not None else given or NOTHING
            left = Keep(choice, False)
        else:
            choice = await choices.get(thread_id, person)
    else:
        return None
    if choice is None:
        return None
    # The page also sends the usual thinking time, so a message without it gets the same.
    mode = choice.mode or ("pro" if left else None)
    chosen = _of_mode(mode) if mode and thinking else {}
    if left:
        chosen["mode_default_fields"] = [name for name in chosen["mode_default_fields"] if name not in said]
        chosen = {name: value for name, value in chosen.items() if name == "mode_default_fields" or name not in said}
    # Nobody can choose the entry of a single key; a kept name that is one now must not refuse the message.
    if choice.model_name and app_config.row_of(choice.model_name) in (None, choice.model_name):
        chosen["model_name"] = choice.model_name
    for section in sections:
        section.update(chosen)
    return left


async def keep(app: Any, thread_id: str, person: str, left: Keep | None) -> None:
    """Keep what a message left for its chat. It never stops the message."""
    if left is None or (choices := in_use(app)) is None:
        return
    try:
        if left.chosen:
            await choices.keep(thread_id, person, left.choice)
        else:
            await choices.settle(thread_id, person, left.choice)
    except Exception:
        logger.warning("The choice of a model for a chat could not be kept", exc_info=True)
