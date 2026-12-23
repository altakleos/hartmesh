"""What the technical screens set up, for the operator: hiding a screen undoes nothing behind it.

Usage:
    python -m app.gateway.technical_screens status
    python -m app.gateway.technical_screens subagents-off (--all | NAME ...)

``status`` changes nothing. ``subagents-off`` switches off subagents that were
added here. It deletes nothing, and a running Gateway follows within a second.
``status`` exits 1 when a part cannot be read, and ``subagents-off`` exits 2 when
only some of the work was done.
Each prints one JSON document on one line, with ``command``, ``returncode``
(also the exit status), ``note`` and, after a refusal, ``error``. The Gateway
logs the facts of ``status`` as one line at every start. All of them give names,
never a description, an instruction, a key or a person.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any, NoReturn

from deerflow.config.app_config import AppConfig, get_app_config

logger = logging.getLogger(__name__)


class Refusal(Exception):
    """The command changed nothing; the document says why."""


class StillOn(Exception):
    """A subagent is still used after it was to be switched off."""


class UnreadableFile(Exception):
    """A file of this part cannot be read. The lists of the product leave it out and only log it."""


def _plain(name: str) -> str:
    """A skill's name is whatever its file says, so it must not start a line of its own."""
    text = "".join(char if char.isprintable() else "?" for char in name)
    return text if len(text) <= 64 else f"{text[:63]}…"


def _quoted(name: str) -> str:
    """The name for the start line, in quotes where it could pass for another part of it."""
    plain = name.replace("-", "").replace("_", "").replace(".", "").isalnum() and name != "none"
    return name if plain else json.dumps(name, ensure_ascii=False)


def _subagents(config: AppConfig) -> list[dict[str, Any]]:
    from deerflow.config.paths import get_paths
    from deerflow.persistence.managed_subagents import get_managed_subagent_store
    from deerflow.subagents.builtins import BUILTIN_SUBAGENTS

    taken = {*BUILTIN_SUBAGENTS, *config.subagents.custom_agents}
    items = get_managed_subagent_store(config).list()
    folder = get_paths().managed_subagents_dir
    if config.agent_storage.backend == "file" and folder.exists() and sum(name.endswith(".json") for name in os.listdir(folder)) != len(items):
        raise UnreadableFile
    return [{"name": item.name, "in_use": item.enabled and item.name not in taken, "switched_on": item.enabled} for item in items]


def _shared_packs(*, lark: bool) -> list[str]:
    """Names of the installed skills everybody has, apart from the library: Lark's, or all others."""
    from deerflow.config.paths import get_paths
    from deerflow.integrations.lark_cli import INTEGRATION_ID
    from deerflow.skills.parser import parse_skill_file
    from deerflow.skills.storage.user_scoped_skill_storage import UserScopedSkillStorage
    from deerflow.skills.types import SkillCategory

    names = set()
    for category, root, path in UserScopedSkillStorage._iter_category_files(SkillCategory.INTEGRATION, get_paths().integration_skills_dir()):
        relative = path.parent.relative_to(root)
        if (relative.parts[:1] == (INTEGRATION_ID,)) is lark:
            if (skill := parse_skill_file(path, category=category, relative_path=relative)) is None:
                raise UnreadableFile
            names.add(skill.name)
    return sorted(names)


def _skills(config: AppConfig) -> list[dict[str, Any]]:
    from deerflow.config.extensions_config import ExtensionsConfig
    from deerflow.skills.parser import parse_skill_file
    from deerflow.skills.storage import get_or_new_skill_storage
    from deerflow.skills.types import SkillCategory

    switches = ExtensionsConfig.from_file()
    found = {}
    for category, root, path in get_or_new_skill_storage(app_config=config)._iter_skill_files():
        if (skill := parse_skill_file(path, category=category, relative_path=path.parent.relative_to(root))) is None:
            raise UnreadableFile
        found[skill.name] = category != SkillCategory.PUBLIC
    found.update(dict.fromkeys(_shared_packs(lark=False), True))
    listed = ({"name": _plain(name), "added": added, "switched_on": switches.is_skill_enabled(name, "public")} for name, added in sorted(found.items()))
    return [skill for skill in listed if skill["added"] or not skill["switched_on"]]


def _people(config: AppConfig) -> int:
    from deerflow.persistence.agents import make_agent_store

    store = make_agent_store(config)
    agents = store.list_all()
    if config.agent_storage.backend == "file" and len(store._discover()) != len(agents):
        raise UnreadableFile
    return len({person for person, _ in agents})


def read_state(config: AppConfig) -> dict[str, Any]:
    """Every part by itself: one that cannot be read is null, and ``unread`` says so."""
    state: dict[str, Any] = {"technical_screens": "on" if config.ui.technical_screens else "off", "unread": {}}
    parts = {
        "subagents": _subagents,
        "skills": _skills,
        "lark_skills": lambda _: [_plain(name) for name in _shared_packs(lark=True)],
        "people_with_custom_agents": _people,
    }
    for name, read in parts.items():
        try:
            state[name] = read(config)
        except Exception as exc:  # noqa: BLE001 - the other parts still count
            state[name] = None
            state["unread"][name] = type(exc).__name__
    return state


def start_line(config: AppConfig) -> str:
    state = read_state(config)

    def named(items: list[str] | None) -> str:
        return "could not be read" if items is None else ", ".join(items) or "none"

    def use(item: dict[str, Any]) -> str:
        return "in use" if item["in_use"] else "not used, its name is taken" if item["switched_on"] else "switched off"

    subagents, skills, people = state["subagents"], state["skills"], state["people_with_custom_agents"]
    added = None if skills is None else [_quoted(item["name"]) + ("" if item["switched_on"] else " (switched off)") for item in skills if item["added"]]
    shipped = None if skills is None else [_quoted(item["name"]) for item in skills if not item["added"]]
    helpers = None if subagents is None else [f"{_quoted(item['name'])} ({use(item)})" for item in subagents]
    lark = None if state["lark_skills"] is None else [_quoted(name) for name in state["lark_skills"]]
    return "; ".join(
        (
            f"technical screens: {'on, for administrators' if state['technical_screens'] == 'on' else 'off'}",
            f"subagents added here: {named(helpers)}",
            f"skills added here: {named(added)}",
            f"skills switched off here: {named(shipped)}",
            f"Lark's skills: {named(lark)}",
            f"people with custom agents: {'could not be read' if people is None else people}",
        )
    )


async def log_at_start(config: AppConfig) -> None:
    try:
        logger.info("%s", await asyncio.to_thread(start_line, config))
    except Exception as exc:  # noqa: BLE001 - a line for the operator never stops a start
        logger.warning("technical screens: could not be read (%s)", type(exc).__name__)


def _owner(path: Path) -> int:
    return path.stat().st_uid


def switch_off(config: AppConfig, names: list[str] | None, document: dict[str, Any]) -> None:
    """Switch off the named subagents, or all, and enter in *document* what was done so far."""
    from deerflow.config.paths import get_paths
    from deerflow.persistence.managed_subagents import get_managed_subagent_store
    from deerflow.persistence.managed_subagents.base import normalize_managed_subagent_name

    home = get_paths().base_dir
    if config.agent_storage.backend == "file" and hasattr(os, "geteuid") and os.geteuid() == 0 and _owner(home) != 0:
        raise Refusal("run this as the Gateway's own user, not as root")
    store = get_managed_subagent_store(config)
    added = [item.name for item in store.list()]
    if names is not None:
        try:
            chosen = {normalize_managed_subagent_name(name) for name in names}
        except ValueError:
            raise Refusal("a subagent's name has only letters, digits and hyphens") from None
        if unknown := sorted(chosen.difference(added)):
            raise Refusal(f"no readable subagent was added here as: {', '.join(unknown)}")
        added = sorted(chosen)
    document["switched_off"] = switched = []
    for name in added:
        try:
            current = store.get(name)
            if current.enabled:
                store.update(current.model_copy(update={"enabled": False}))
                switched.append(name)
        except FileNotFoundError:
            continue  # An administrator deleted it meanwhile.
    # Read again: a second file can hold the same subagent, and then it is still used.
    listed = store.list()
    on = {item.name for item in listed if item.enabled}
    document["still_on"] = sorted(on.intersection(added))
    document["can_be_switched_on_again"] = sorted({item.name for item in listed} - on)
    wrote = bool(switched)
    switched[:] = [name for name in switched if name not in on]
    if document["still_on"]:
        document["returncode"] = 2 if wrote else 1
        raise StillOn(f"still on: {', '.join(document['still_on'])}; another file in managed-subagents holds the same name, or an administrator switched it on meanwhile")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:  # noqa: ARG002 - deliberately not echoed
        raise Refusal("usage: status | subagents-off (--all | NAME ...)")


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = _Parser(prog="python -m app.gateway.technical_screens", add_help=False)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", add_help=False)
    off = commands.add_parser("subagents-off", add_help=False)
    off.add_argument("--all", action="store_true")
    off.add_argument("names", nargs="*", metavar="NAME")
    arguments = parser.parse_args(argv)
    if arguments.command == "subagents-off" and arguments.all == bool(arguments.names):
        parser.error("")
    return arguments


def main(argv: list[str] | None = None) -> int:
    document: dict[str, Any] = {"command": None, "returncode": 1}
    # What the reads log can name people; the document is the whole answer.
    logging.disable(logging.CRITICAL)
    try:
        arguments = _arguments(argv)
        document["command"] = arguments.command
        config = get_app_config()
        if arguments.command == "status":
            document.update(read_state(config), note="nothing was changed")
            document["returncode"] = int(bool(document["unread"]))
        else:
            switch_off(config, None if arguments.all else arguments.names, document)
            document.update(returncode=0, note="nothing was deleted; with the technical screens on, an administrator can switch these on again in Settings, Subagents")
    except Refusal as exc:
        document.update(error=str(exc), note="refused; nothing was changed")
    except StillOn as exc:
        document.update(error=str(exc), note="nothing was deleted; the subagents under still_on are still in use")
    except Exception as exc:  # noqa: BLE001 - the document is the answer, whatever failed
        partly = bool(document.get("switched_off"))
        document.update(returncode=1 + partly, error=type(exc).__name__, note="stopped after switched_off; run it again" if partly else "failed; nothing was changed")
    finally:
        logging.disable(logging.NOTSET)
    print(json.dumps(document, sort_keys=True), flush=True)
    return document["returncode"]


if __name__ == "__main__":
    sys.exit(main())
