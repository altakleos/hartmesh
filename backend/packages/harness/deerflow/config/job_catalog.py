"""The jobs a new synth may begin with: what it should do, in words a person reads and may change.

The customer's ``roles.json`` holds them; without it the product pack's
``roles/roles.json``; without that ``ui.roles``. A file whose entries are all
faulty counts as none, an empty list is a list without jobs. ``pack_list.py``
has the rules every such list shares.

An entry has ``id``, the two lines of its row (``title``, ``text``), the
suggested ``name``, ``instructions``, and may have ``icon``, ``needs``,
``requires``, ``first``, ``skills`` and ``work_policy``. The customer's entries
may also be written as ``ui.roles`` takes them.

What the installation offers is asked when the list is shown (``listed``), not
when it is read: a service that is not offered is no fault.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from pydantic import TypeAdapter, ValidationError

from deerflow.mcp.service_catalog import ServiceCatalog

from .hidden_characters import first_unseen_character
from .pack_list import Fault, PackList, Texts, both, read_icon, read_text, read_texts
from .ui_config import MAX_ROLES, RoleConfig, RoleSkills
from .work_policy import WorkPolicy, WorkResponsibility

_ID = re.compile(r"[a-z0-9-]{1,40}")
_PLACEHOLDER = re.compile(r"\{[^}]*\}")
LIMITS = {"title": 60, "text": 120, "name": 60, "instructions": 16_000, "first": 2000}
_LINES = frozenset({"instructions", "first"})
_NEEDED = ("title", "text", "name", "instructions")
_FIELDS = frozenset({"id", *LIMITS, "icon", "needs", "requires", "skills", "work_policy"})
MAX_NEEDS = MAX_REQUIRES = 4
_SKILLS = TypeAdapter(RoleSkills)


def digest_of(document: object) -> str:
    return hashlib.sha256(json.dumps(document, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


@dataclass(frozen=True)
class FileNeed:
    file: Texts
    #: Given with a message, or kept among the synth's own files.
    use: Literal["message", "library"]

    def shown(self) -> dict[str, Any]:
        return {"file": self.file, "for": self.use}


@dataclass(frozen=True)
class ServiceNeed:
    service: str
    #: What it brings, and what happens without it.
    given: Texts
    missing: Texts

    def shown(self) -> dict[str, Any]:
        return {"service": self.service, "with": self.given, "without": self.missing}


@dataclass(frozen=True)
class Job:
    id: str
    title: Texts
    text: Texts
    name: Texts
    instructions: Texts
    icon: str | None = None
    needs: tuple[FileNeed | ServiceNeed, ...] = ()
    requires: tuple[str, ...] = ()
    #: What the person sends first. A space at the end is kept, to write on after.
    first: Texts | None = None
    skills: tuple[str, ...] = ()
    work_policy: WorkPolicy | None = None

    def shown(self) -> dict[str, Any]:
        """What the page that creates a synth reads. Skills and work policy stay on the server."""
        return {
            "id": self.id,
            "icon": self.icon,
            "title": self.title,
            "text": self.text,
            "name": self.name,
            "instructions": self.instructions,
            "needs": [need.shown() for need in self.needs],
            "first": self.first,
        }

    def kept(self) -> dict[str, Any]:
        """What stays with a synth made from it: the columns of ``agent_instance_jobs``."""
        return {
            "job_id": self.id,
            "title": self.title,
            "text": self.text,
            "needs": [need.shown() for need in self.needs],
            "first": self.first,
            "skills": list(self.skills),
            "work_policy": self.work_policy.model_dump(mode="json") if self.work_policy else None,
        }


@dataclass(frozen=True)
class JobList:
    source: Literal["customer", "pack", "release"]
    jobs: tuple[Job, ...]
    problems: tuple[str, ...] = ()

    def listed(self, catalogue: ServiceCatalog) -> tuple[Job, ...]:
        """The jobs this installation can do, each with the needs it can meet."""
        offered = {entry.id for entry in catalogue.entries()}
        return tuple(replace(job, needs=tuple(need for need in job.needs if isinstance(need, FileNeed) or need.service in offered)) for job in self.jobs if offered.issuperset(job.requires))


def _known_services(catalogue: ServiceCatalog) -> frozenset[str] | None:
    """Every service the pack has, usable or not; None where no pack was read and nobody can say."""
    if catalogue.catalogue_state != "ready":
        return None
    return frozenset({entry.id for entry in catalogue.valid_entries()} | set(catalogue.invalid_ids))


def _texts(value: object, name: str, limit: int, *, lines: bool = False, open_end: bool = False) -> Texts:
    return {language: _usable(text, f"{name}.{language}") for language, text in read_texts(value, name, limit, lines=lines, open_end=open_end).items()}


def _usable(text: str, name: str, wished: str = "") -> str:
    """``text`` as ``read_text`` let it through. A job's text is read by a model too: nothing hidden, and no placeholder."""
    if first_unseen_character(text, allow_newlines=True) is not None:
        raise Fault(f"{name}: an invisible character")
    if any(placeholder not in wished for placeholder in _PLACEHOLDER.findall(text)):
        raise Fault(f"{name}: a placeholder")
    return text


def read_job_text(value: object, name: str, limit: int, *, wished: str = "") -> str:
    """One line in one language, by the rules of the list. ``wished``: what a person wrote, whose braces are no placeholder."""
    return _usable(read_text(value, name, limit), name, wished)


class _Reader:
    def __init__(self, services: frozenset[str] | None):
        self.services = services

    def job(self, entry: dict, *, as_list: bool, old_form: bool) -> Job:
        if old_form and ("soul" in entry or (as_list and not entry.keys() & {"title", "instructions"})):
            try:
                return _from_role(RoleConfig.model_validate(entry))
            except ValidationError as error:
                raise Fault(_in_words(error)) from None
        identifier = entry.get("id")
        if not isinstance(identifier, str) or not _ID.fullmatch(identifier):
            raise Fault("id: not a name of a to z, 0 to 9 and - with at most 40 characters")
        if entry.keys() - _FIELDS:
            raise Fault("unknown field")
        for field in _NEEDED:
            if field not in entry:
                raise Fault(f"{field}: missing")
        return Job(
            identifier,
            **{field: _texts(entry[field], field, limit, lines=field in _LINES, open_end=field == "first") for field, limit in LIMITS.items() if field in entry},
            icon=read_icon(entry),
            needs=self._needs(entry.get("needs", [])),
            requires=self._requires(entry.get("requires", [])),
            skills=tuple(_checked("skills", _SKILLS, entry.get("skills", []))),
            work_policy=_checked("work_policy", _WORK_POLICY, entry.get("work_policy")),
        )

    def _service(self, value: object, name: str) -> str:
        if not isinstance(value, str) or not _ID.fullmatch(value) or (self.services is not None and value not in self.services):
            raise Fault(f"{name}: not a service of the pack")
        return value

    def _requires(self, value: object) -> tuple[str, ...]:
        if not isinstance(value, list) or len(value) > MAX_REQUIRES:
            raise Fault(f"requires: not a list of at most {MAX_REQUIRES} services")
        return tuple(self._service(service, f"requires[{position}]") for position, service in enumerate(value, 1))

    def _needs(self, value: object) -> tuple[FileNeed | ServiceNeed, ...]:
        if not isinstance(value, list) or len(value) > MAX_NEEDS:
            raise Fault(f"needs: not a list of at most {MAX_NEEDS}")
        return tuple(self._need(need, f"needs[{position}]") for position, need in enumerate(value, 1))

    def _need(self, need: object, name: str) -> FileNeed | ServiceNeed:
        fields = set(need) if isinstance(need, dict) else set()
        if fields == {"file", "for"}:
            if need["for"] not in ("message", "library"):
                raise Fault(f"{name}.for: neither message nor library")
            return FileNeed(_texts(need["file"], f"{name}.file", 60), need["for"])
        if fields == {"service", "with", "without"}:
            service = self._service(need["service"], f"{name}.service")
            return ServiceNeed(service, *(_texts(need[field], f"{name}.{field}", 160) for field in ("with", "without")))
        raise Fault(f"{name}: neither a file with its use nor a service with its two sentences")


_WORK_POLICY = TypeAdapter(WorkPolicy | None)
_NAMES = RoleConfig.model_fields.keys() | WorkPolicy.model_fields.keys() | WorkResponsibility.model_fields.keys()
#: What a schema's rule is called for somebody who has only the file; ``{}`` is the rule's own limit.
_WORDS = {
    "missing": "missing",
    "extra_forbidden": "unknown field",
    "string_type": "not text",
    "string_unicode": "not text",
    "string_too_short": "empty",
    "string_too_long": "longer than {max_length} characters",
    "string_pattern_mismatch": "not made of a to z, 0 to 9 and - only",
    "list_type": "not a list",
    "too_long": "more than {max_length} entries",
    "model_type": "not a JSON object",
    "model_attributes_type": "not a JSON object",
    "bool_type": "neither true nor false",
    "int_type": "not a whole number",
    "greater_than_equal": "less than {ge}",
    "less_than_equal": "more than {le}",
    "literal_error": "not {expected}",
}


def _in_words(error: ValidationError, field: str = "") -> str:
    """``field: rule`` for each fault, with positions from 1 and never a word of the file."""
    located, whole = [], []
    for item in error.errors(include_input=False, include_url=False):
        place = field
        for part in item["loc"]:
            if isinstance(part, int):
                place += f"[{part + 1}]"
            elif part in _NAMES:
                place += f".{part}" if place else part
        context = item.get("ctx", {})
        rule = item["msg"].removeprefix("Value error, ") if item["type"] == "value_error" else _WORDS.get(item["type"], "not usable").format(**context)
        (located if place else whole).append(f"{place}: {rule}" if place else rule)
    return "; ".join([*located, *whole])


def _checked(field: str, adapter: TypeAdapter, value: object) -> Any:
    try:
        return adapter.validate_python(value)
    except ValidationError as error:
        raise Fault(_in_words(error, field)) from None


def _from_role(role: RoleConfig) -> Job:
    """An entry as ``ui.roles`` writes it: one language, no needs."""
    title, text, instructions = (both(words, words) for words in (role.name, role.description, role.soul))
    return Job(role.id, title, text, title, instructions, skills=tuple(role.skills), work_policy=role.work_policy)


def _list(catalogue: ServiceCatalog) -> PackList[Job]:
    # Eight entries at their longest, however the file writes its letters.
    return PackList("roles", noun="job", most=MAX_ROLES, max_bytes=4 * 1024 * 1024, read_entry=_Reader(_known_services(catalogue)).job, needs_one=True, explains=True)


def load_jobs(pack: str | Path | None, customer: str | Path | None, released: Iterable[RoleConfig], catalogue: ServiceCatalog) -> JobList:
    """The list that counts, with every problem met on the way to it."""
    source, found = _list(catalogue).that_holds(pack, customer)
    return JobList(source or "release", found.entries if source else tuple(map(_from_role, released)), found.problems)


def report_lines(pack: str | Path | None, customer: str | Path | None, catalogue: ServiceCatalog) -> list[str]:
    """For the pack check: what each file that is there gives. Nothing where there is none."""
    return _list(catalogue).report_lines(pack, customer)
