"""Read the provider's learning instructions independently of every other pack area."""

import hashlib
import json
import logging
import os
import stat
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from .hidden_characters import _unseen, can_be_seen, first_hidden_character
from .identity_pack import _reject_constant
from .product_identity import _read, _unique
from .ui_config import first_control_or_reordering_character

logger = logging.getLogger(__name__)
_FILE = "prompts.json"
_LIMIT = 64 * 1024
_FALLBACK = "prompts: fallback is the built-in text unless prompts_dir selects legacy learning"


@dataclass
class PromptFile:
    text: str = field(default="", repr=False)
    digest: str = ""
    problems: tuple[str, ...] = ()
    _reported: bool = field(default=False, init=False, repr=False)

    @property
    def invalid(self) -> bool:
        return bool(self.problems and not self.text)

    def lines(self) -> list[str]:
        status = "invalid" if self.invalid else "absent"
        if self.text:
            status = f"valid format 1, sha256 {self.digest}"
        return [f"prompts/prompts.json: {status}", *self.problems, _FALLBACK]

    def startup(self, legacy: bool) -> None:
        if self._reported:
            return
        self._reported = True
        for problem in self.problems:
            logger.warning("%s", problem)
        if self.text:
            logger.info("Synth memory: selected pack instructions, sha256 %s", self.digest)
        elif legacy:
            logger.warning("Synth memory: selected legacy prompts_dir learning. Work facts await migration to a valid prompts/prompts.json")
        else:
            logger.info("Synth memory: selected bundled instructions")


def _read_file(root) -> bytes:
    if not {os.open, os.stat} <= os.supports_dir_fd or os.stat not in os.supports_follow_symlinks:
        raise NotImplementedError
    area = os.open(Path(root) / "prompts", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        # Also refuse unreadable entries when an operator runs checks as root.
        mode = os.fstat(area).st_mode
        if not mode & 0o444 or not mode & 0o111 or not os.stat(_FILE, dir_fd=area, follow_symlinks=False).st_mode & 0o444:
            raise PermissionError
        return _read(area, _FILE, _LIMIT)
    finally:
        os.close(area)


def _unsupported(root) -> PromptFile:
    """Check only for absence. Never open the file with weaker link protections."""
    try:
        area = Path(root) / "prompts"
        info = area.lstat()
        if stat.S_ISDIR(info.st_mode) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            (area / _FILE).lstat()
    except FileNotFoundError:
        return PromptFile()
    except (OSError, ValueError, AttributeError, NotImplementedError, TypeError):
        pass
    return PromptFile(problems=("prompts/prompts.json: safe access without following links is unavailable",))


def _valid(text: object) -> bool:
    # As for multiline job instructions, but never trim or repair provider text.
    if not isinstance(text, str):
        return False
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return (
        any(map(can_be_seen, text))
        and first_control_or_reordering_character(text, allow_newlines=True) is None
        and first_hidden_character(text) is None
        # Refuse the first position without logging a repair or caching rejected text.
        and next(_unseen(text, allow_newlines=True), None) is None
    )


def read_prompts(root) -> PromptFile:
    if not root:
        return PromptFile()
    try:
        raw = _read_file(root)
    except FileNotFoundError:
        return PromptFile()
    except (AttributeError, NotImplementedError, TypeError):
        return _unsupported(root)
    except (OSError, ValueError):
        return PromptFile(problems=("prompts/prompts.json: expected an accessible folder and regular file within 64 KiB without links",))
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return PromptFile(problems=("prompts/prompts.json: expected UTF-8 JSON with unique fields",))
    if not isinstance(document, dict) or type(document.get("format")) is not int or document["format"] != 1:
        return PromptFile(problems=("prompts/prompts.json: expected format 1",))
    problems = ("prompts/prompts.json: unknown field ignored",) if document.keys() - {"format", "synth_memory_update"} else ()
    text = document.get("synth_memory_update")
    if not _valid(text):
        return PromptFile(problems=(*problems, "prompts/prompts.json: synth_memory_update must be visible UTF-8 text without hidden characters, controls or reordering"))
    return PromptFile(text, hashlib.sha256(raw).hexdigest(), problems)


@cache
def installed(path: str | None) -> PromptFile:
    """Pin even a missing or invalid file until restart."""
    return read_prompts(path)


def _snapshot(config) -> PromptFile:
    path = getattr(getattr(config, "product_pack", None), "path", None)
    return installed(str(path) if path else None)


def startup(config) -> None:
    """Recognize both configured import forms without importing a backend during config load."""
    memory = getattr(config, "memory", None)
    manager = getattr(memory, "manager_class", "")
    if isinstance(manager, str) and manager.replace(":", ".") in {
        "deermem",
        "deerflow.agents.memory.backends.deermem.MANAGER_CLASS",
        "deerflow.agents.memory.backends.deermem.DeerMem",
        "deerflow.agents.memory.backends.deermem.deer_mem.DeerMem",
    }:
        _snapshot(config).startup(memory.backend_config.get("prompts_dir") is not None)


def select_synth_prompt(config, *, legacy: bool) -> str | None:
    """Literal provider text, empty for DeerMem's default, None for the old path."""
    return _snapshot(config).text or (None if legacy else "")
