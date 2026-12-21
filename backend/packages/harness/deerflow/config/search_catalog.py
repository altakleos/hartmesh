"""Read web search descriptions as data. Never resolve a pack's import paths."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, PositiveInt, ValidationError, field_validator, model_validator

from deerflow.config.model_provider_catalog import _https, _Key, _picture, _Record, _Sign, _Text
from deerflow.mcp.service_catalog import Identifier, ServicePicture
from deerflow.mcp.service_pack import _PackReader, _Problem

_FOLDER = "models/search"
Failure = Literal["limit_reached", "key_refused"]


class SearchCheck(_Record):
    address: _Text
    key_in: Literal["bearer", "x-api-key", "x-subscription-token"]

    @field_validator("address")
    @classmethod
    def secure_address(cls, value):
        return _https(value)


class SearchTool(_Record):
    name: Literal["web_search", "image_search", "web_fetch"]
    use: _Text
    max_results: PositiveInt | None = None
    search_type: _Text | None = None
    contents_max_characters: PositiveInt | None = None
    max_item_bytes: PositiveInt | None = None
    max_total_bytes: PositiveInt | None = None

    @model_validator(mode="after")
    def no_null_options(self):
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("invalid tool option")
        return self


class Search(_Record):
    format: int = Field(ge=1, le=1)
    id: Identifier
    name: _Text
    picture: _Text | None = None
    verified: _Text | None
    key: _Key
    check: SearchCheck
    tools: list[SearchTool] = Field(min_length=1, max_length=3)
    signs: dict[Failure, list[_Sign]]

    @field_validator("verified")
    @classmethod
    def verified_day(cls, value):
        if value is not None and date.fromisoformat(value).isoformat() != value:
            raise ValueError("invalid date")
        return value

    @field_validator("tools")
    @classmethod
    def distinct_tools(cls, value):
        names = {item.name for item in value}
        if "web_search" not in names or len(names) != len(value):
            raise ValueError("expected web search and unique tools")
        return value

    def tool_settings(self, setting: str) -> list[dict[str, Any]]:
        """Render a public tool fragment using only a declared setting reference."""
        if setting not in self.key.settings:
            raise ValueError("unknown search setting")
        return [{**item.model_dump(exclude_none=True), "group": "web", "api_key": f"${setting}"} for item in self.tools]

    def classify(self, status: int, body: Any, message: str) -> Failure | None:
        """Only a rule for this search can change its key state."""
        for kind, signs in self.signs.items():
            if any(sign.matches(status, body, message) for sign in signs):
                return kind
        return None


@lru_cache(maxsize=1)
def _defaults() -> dict[str, Search]:
    result = {}
    for path in sorted(Path(__file__).with_name("searches").glob("*.json")):
        search = Search.model_validate_json(path.read_bytes())
        if search.id != path.stem.partition("-")[2] or search.id in result:
            raise ValueError("invalid bundled search")
        result[search.id] = search
    return result


def carried() -> dict[str, Search]:
    """Deployment fragments in their original selection order."""
    return deepcopy(_defaults())


def _check_adapter(search: Search) -> None:
    # The installed data defines the complete set of native adapters. Match
    # the primary tool first, then allow only its companions and their fields.
    primary = next(tool.use for tool in search.tools if tool.name == "web_search")
    for native in _defaults().values():
        allowed = {item.name: item for item in native.tools}
        if primary == allowed["web_search"].use:
            break
    else:
        raise _Problem("unsupported adapter", "tools")
    for tool in search.tools:
        expected = allowed.get(tool.name)
        if not expected or tool.use != expected.use or not tool.model_fields_set <= expected.model_fields_set:
            raise _Problem("unsupported adapter option", "tools")
    if search.check.key_in != native.check.key_in:
        raise _Problem("unsupported key placement", "check")


@dataclass
class SearchCatalog:
    searches: dict[str, Search]
    pictures: dict[str, ServicePicture] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    verification: bool = False

    def offered(self, search: Search) -> bool:
        return self.verification or search.verified is not None

    def verification_notice(self) -> str | None:
        if not self.verification:
            return None
        names = ", ".join(sorted(item.name for item in self.searches.values() if item.verified is None))
        return f"HARTMESH_MODEL_VERIFY=on: untested searches available for testing: {names or 'none'}"

    def lines(self):
        if notice := self.verification_notice():
            yield notice
        for item in self.searches.values():
            tested = f"tested {item.verified}" if item.verified else "not tested"
            limit = "limit recognised" if item.signs.get("limit_reached") else "limit not recognised"
            picture = "picture" if item.id in self.pictures else "no picture"
            yield f"{item.name}: {tested}, {limit}, {picture}"
        yield from self.problems


def load_searches(root: Path | str | None, verification: bool = False) -> SearchCatalog:
    result = SearchCatalog(carried(), verification=verification)
    if not root:
        return result
    try:
        reader = _PackReader(Path(root), False)
        names = reader.files(_FOLDER)
    except (OSError, RuntimeError):
        result.problems.append(f"{_FOLDER}: unreadable")
        return result
    result.problems.extend(reader.problem_lines())
    for name in names:
        file = f"{_FOLDER}/{name}.json"
        location = "file"
        try:
            search = Search.model_validate(reader.read_json(file))
            if name != search.id or name == "builtin":
                raise _Problem("invalid identifier", "id")
            _check_adapter(search)
            if search.picture is not None:
                location = "picture"
                if search.picture != f"{name}.png":
                    raise _Problem("expected matching PNG")
                result.pictures[name] = _picture(reader, search, _FOLDER)
            result.searches[name] = search
        except ValidationError as exc:
            # The location may itself be an unknown user-supplied field.
            key = next(iter(exc.errors(include_input=False, include_context=False)[0]["loc"]), None)
            place = key if key in Search.model_fields else "file"
            result.problems.append(f"{file}: {place}: invalid search field")
        except _Problem as exc:
            result.problems.append(f"{file}: {exc.field or location}: {exc.rule}")
        except (ValueError, RecursionError):
            result.problems.append(f"{file}: {location}: invalid data")
    return result
