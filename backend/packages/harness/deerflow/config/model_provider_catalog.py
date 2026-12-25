"""Read local provider descriptions without importing operator-selected code."""

from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import regex
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator, model_validator

from deerflow.config.model_choices import Heading
from deerflow.config.model_config import ReasoningCapabilities, invalid_request_option
from deerflow.config.recipient_catalog import Recipient, load_recipients
from deerflow.mcp.service_catalog import Identifier, ServicePicture
from deerflow.mcp.service_pack import _PackReader, _picture_dimensions, _Problem

ENTRY_FIELDS = frozenset(
    "supports_vision supports_thinking supports_reasoning_effort reasoning when_thinking_enabled when_thinking_disabled use_responses_api output_version context_window max_tokens temperature leaves_out tool_call_ids".split()
)
_SWITCH = {"reasoning_effort", "thinking", "temperature", "extra_body"}
_ADAPTERS = {
    "deerflow.models.patched_mimo:PatchedChatMiMo",
    "langchain_openai:ChatOpenAI",
    "langchain_anthropic:ChatAnthropic",
    "langchain_google_genai:ChatGoogleGenerativeAI",
    "deerflow.models.patched_openai:PatchedChatOpenAI",
    "deerflow.models.patched_deepseek:PatchedChatDeepSeek",
    "deerflow.models.patched_stepfun:PatchedChatStepFun",
    "deerflow.models.patched_minimax:PatchedChatMiniMax",
}
_FOLDER = "models/providers"
_MAKERS = "models/makers"
_Text = Annotated[str, Field(min_length=1, pattern=r"^[^\p{C}\p{Zl}\p{Zp}]+$")]
_Path = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*$")]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, populate_by_name=False)


def _https(value):
    url = urlsplit(value)
    if not value.startswith("https://") or not url.hostname or url.username is not None or url.fragment or url.query or "\\" in value or any(c.isspace() for c in value) or url.port == 0:
        raise ValueError("invalid HTTPS URL")
    return value


class _Help(_Record):
    en: _Text
    zh: _Text


class _Key(_Record):
    settings: list[Annotated[str, Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")]]
    starts_with: list[_Text]
    found: _Help | None = None
    page: _Text | None = None

    @field_validator("page")
    @classmethod
    def check_page(cls, v):
        return _https(v) if v is not None else v


class _Listing(_Record):
    path: Annotated[str, Field(pattern=r"^/[A-Za-z0-9_-][A-Za-z0-9_.-]*(/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*$")]
    key_in: Literal["bearer", "x-api-key", "x-goog-api-key"]
    ids: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]+\[\]\.[a-zA-Z0-9_-]+$")]


class _Sign(_Record):
    status: int = Field(ge=100, le=599)
    where: _Path | None = None
    values: list[_Text | int] | None = Field(None, alias="is", min_length=1)
    message_has: list[_Text] | None = Field(None, min_length=1)
    of: Literal["key", "model"] = "key"

    @model_validator(mode="after")
    def paired(self):
        if any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("null condition")
        if (self.where is None) != (self.values is None):
            raise ValueError("missing condition")
        return self

    def matches(self, status, body, message):
        if self.status != status:
            return False
        if self.where:
            for key in self.where.split("."):
                if not isinstance(body, dict) or key not in body:
                    return False
                body = body[key]
            if isinstance(body, bool) or body not in self.values:
                return False
        return not self.message_has or any(word in message for word in self.message_has)


def _check_options(value):
    if isinstance(value, dict):
        for k, v in value.items():
            if not re.fullmatch(r"[\w.-]+", k) or re.search(r"(?:key|header|token$|secret|password|address|url|endpoint|host|auth|class|client|proxy|api_base|^use$)", k, re.I):
                raise ValueError("reserved field")
            _check_options(v)
    elif isinstance(value, list):
        for item in value:
            _check_options(item)
    elif isinstance(value, str) and not re.fullmatch(r"[\w./-]+", value):
        raise ValueError("invalid option")


class _Options(_Record):
    entry: dict[str, Any]

    @field_validator("entry")
    @classmethod
    def validate_options(cls, v):
        if v.keys() - ENTRY_FIELDS:
            raise ValueError("unknown field")
        for k, val in v.items():
            if k in {"leaves_out", "tool_call_ids"}:
                continue
            if k.startswith("when_thinking_"):
                if not isinstance(val, dict) or val.keys() - _SWITCH:
                    raise ValueError("invalid switch")
                for option, item in val.items():
                    if option == "temperature" and type(item) not in (float, int):
                        raise ValueError("invalid temperature")
                    if option == "reasoning_effort" and not isinstance(item, str):
                        raise ValueError("invalid effort")
                    if option in {"thinking", "extra_body"} and not isinstance(item, dict):
                        raise ValueError("invalid template")
            elif k == "reasoning":
                if isinstance(val, dict):
                    contract = ReasoningCapabilities.model_validate(val)
                    if contract.effort and contract.effort.path not in {"effort", "thinking_level", "reasoning_effort", "thinking.effort", "extra_body.thinking.effort", "extra_body.reasoning_effort", "extra_body.reasoning.effort"}:
                        raise ValueError("invalid effort destination")
                elif not isinstance(val, (bool, str)):
                    raise ValueError("invalid reasoning")
            elif k in ("max_tokens", "context_window"):
                if type(val) is not int or val <= 0:
                    raise ValueError("invalid size")
            elif k == "temperature":
                if type(val) not in (int, float):
                    raise ValueError("invalid temperature")
            elif k == "output_version":
                if not isinstance(val, str):
                    raise ValueError("invalid output version")
            elif not isinstance(val, bool):
                raise ValueError("invalid flag")
        _check_options(v)
        return v


class _Model(_Options):
    id: _Text
    name: _Text
    # The heading people find it under where no list says one.
    good_for: Heading | None = None


class Provider(_Options):
    format: int
    id: Identifier
    name: _Text
    picture: _Text | None = None
    verified: _Text | None
    use: _Text
    address: _Text
    address_field: Literal["base_url", "api_base"] | None
    # Every installed adapter reads its key from ``api_key``. Google's client
    # takes it as an alias of its own field and ignores ``gemini_api_key``,
    # falling back to the process environment, so that name is never valid.
    key_field: Literal["api_key"]
    key: _Key
    listing: _Listing = Field(alias="list")
    passes_on: bool
    models: list[_Model]
    signs: dict[Literal["limit_reached", "key_refused", "model_gone"], list[_Sign]]
    same_as: dict[_Text, _Text]

    @field_validator("format")
    @classmethod
    def version(cls, v):
        if v != 1:
            raise ValueError("bad format")
        return v

    @field_validator("address")
    @classmethod
    def check_address(cls, v):
        return _https(v)

    @field_validator("verified")
    @classmethod
    def day(cls, v):
        if v is not None and date.fromisoformat(v).isoformat() != v:
            raise ValueError("bad date")
        return v

    @field_validator("use")
    @classmethod
    def adapter(cls, v):
        if v not in _ADAPTERS:
            raise ValueError("unknown adapter")
        return v

    @field_validator("models")
    @classmethod
    def distinct(cls, v):
        if len({m.id for m in v}) != len(v):
            raise ValueError("duplicate model")
        return v

    def settings(self, model, key):
        values = next((m.entry for m in self.models if m.id == model), {})
        args = {"use": self.use, self.key_field: key, **self.entry, **values}
        if self.address_field:
            args[self.address_field] = self.address
        return deepcopy(args)


def canonical(providers: dict[str, Provider], provider_id: str | None, model_id: str) -> tuple[str | None, str]:
    """The model an identifier at a model provider is: what its ``same_as`` names, or itself."""
    resolved = providers.get(provider_id) if provider_id is not None else None
    alias = resolved.same_as.get(model_id) if resolved else None
    return tuple(alias.split(":", 1)) if alias else (provider_id, model_id)


def classify(provider: Provider | None, status: int, body: Any, message: str, *, on_model=True):
    """Return ``(state, of)`` for a failed call, or None to leave it to the client's own errors.

    An entry's signs decide for the kinds it writes. For a kind it writes none
    of, the general rule holds: HTTP 401 refuses the key and HTTP 404 on a
    model says the model is gone. Nothing general stands for a reached limit,
    and HTTP 403 alone is never a state. A gone model is always of the model.
    """
    signs = provider.signs if provider else {}
    for reason, rules in signs.items():
        if reason == "model_gone" and not on_model:
            continue
        for rule in rules:
            if rule.matches(status, body, message):
                return reason, "model" if reason == "model_gone" else rule.of
    if status == 401 and not signs.get("key_refused"):
        return ("key_refused", "key")
    if status == 404 and on_model and not signs.get("model_gone"):
        return ("model_gone", "model")
    return None


class Maker(_Record):
    format: int = Field(ge=1, le=1)
    id: Identifier
    name: _Text
    picture: _Text | None = None
    models: list[_Text] = Field(min_length=1)


@dataclass
class ProviderCatalog:
    providers: dict[str, Provider]
    pictures: dict[str, ServicePicture] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    makers: dict[str, Maker] = field(default_factory=dict)
    maker_pictures: dict[str, ServicePicture] = field(default_factory=dict)
    # From ``models/companies/``, by id.
    recipients: dict[str, Recipient] = field(default_factory=dict)
    verification: bool = False

    @staticmethod
    def offered(provider: Provider, verification: bool) -> bool:
        return provider.verified is not None or verification

    def label(self, identifier):
        provider = self.providers.get(identifier)
        name = provider.name if provider else identifier
        letter = regex.match(r"\X", name.lstrip() or "?").group().upper()
        return dict(name=name, letter=letter, picture=_picture_url(identifier, self.pictures.get(identifier)))

    def verification_notice(self):
        if self.verification:
            names = ", ".join(sorted(p.name for p in self.providers.values() if not p.verified))
            return f"HARTMESH_MODEL_VERIFY=on: untested providers available for testing: {names or 'none'}"

    def lines(self):
        if notice := self.verification_notice():
            yield notice
        for name, p in sorted(self.providers.items()):
            tested = f"tested {p.verified}" if p.verified else "not tested"
            limit = "limit recognised" if p.signs.get("limit_reached") else "limit not recognised"
            yield f"{p.name}: {tested}, {limit}, {'picture' if name in self.pictures else 'no picture'}"
        for name, maker in sorted(self.makers.items()):
            count = len(maker.models)
            artwork = "picture" if name in self.maker_pictures else "no picture"
            yield f"Maker {maker.name}: {count} {'prefix' if count == 1 else 'prefixes'}, {artwork}"
        for _, recipient in sorted(self.recipients.items()):
            count = len(recipient.runs)
            read = f"facts read {recipient.read}" if recipient.read else "no day the facts were read"
            yield f"Company {recipient.name}: {count} {'model' if count == 1 else 'models'} it runs, {read}"
        yield from self.notes
        yield from self.problems

    def public(self, *, only_offered=False):
        for name, p in sorted(self.providers.items()):
            if not only_offered or self.offered(p, self.verification):
                yield dict(id=name, **self.label(name), untested=p.verified is None, verified=p.verified, passes_on=p.passes_on, key=p.key.model_dump(exclude={"settings"}))


def _picture_url(path: str, image: ServicePicture | None) -> str | None:
    return f"/api/provider-keys/catalog/{path}/picture?v={image.token}" if image else None


def _artwork_sources(catalog: ProviderCatalog, source: str | None, remote_id: str) -> tuple[Maker | None, Provider | None]:
    """Prefer the most specific match, breaking ties by maker ID."""
    provider, model = canonical(catalog.providers, source, remote_id)
    if provider is None:
        return None, None
    qualified = f"{provider}:{model}"
    matches = ((-len(prefix), maker.id) for maker in catalog.makers.values() for prefix in maker.models if qualified.startswith(prefix))
    best = min(matches, default=None)
    return (catalog.makers[best[1]] if best else None), catalog.providers.get(provider)


def maker_of(catalog: ProviderCatalog, provider_id: str | None, model_id: str) -> Maker | None:
    return _artwork_sources(catalog, source=provider_id, remote_id=model_id)[0]


def logo_of(catalog: ProviderCatalog, provider_id: str | None, model_id: str, display_name: str) -> dict[str, str | None]:
    maker, entry = _artwork_sources(catalog, source=provider_id, remote_id=model_id)
    if maker is not None:
        name = maker.name
        picture = _picture_url(f"makers/{maker.id}", catalog.maker_pictures.get(maker.id)) or _picture_url(maker.id, catalog.pictures.get(maker.id))
    else:
        name = entry.name if entry else display_name
        picture = _picture_url(entry.id, catalog.pictures.get(entry.id)) if entry else None
    return {"picture": picture, "letter": name.lstrip()[:1].upper() or "?"}


@lru_cache(maxsize=1)
def _defaults():
    result = {}
    for f in sorted(Path(__file__).with_name("model_providers").glob("*.json")):
        p = Provider.model_validate_json(f.read_bytes())
        if p.id != f.stem:
            raise ValueError("invalid installed provider")
        result[p.id] = p
    return result


def carried() -> dict[str, Provider]:
    """The bundled entries of ``model_providers/``, read once and shared: never change one."""
    return _defaults()


_PORTS = {"https": 443, "http": 80}


def origin(value: str) -> tuple[str, str | None, int | None]:
    """The scheme, host and port an address reaches, its scheme's port written or not.

    Raises ValueError for a port that is not a number.
    """
    url = urlsplit(value)
    return url.scheme, url.hostname, url.port if url.port is not None else _PORTS.get(url.scheme)


def addresses_of(model_id: str) -> frozenset[str]:
    """The addresses of the release's model providers whose entries list *model_id*."""
    return frozenset(p.address for p in carried().values() if any(m.id == model_id for m in p.models))


def _picture(reader, p, folder):
    if p.picture not in {p.id + ext for ext in (".png", ".jpg", ".jpeg")}:
        raise _Problem("picture name must match file", "picture")
    path = f"{folder}/{p.picture}"
    data, file, stats = reader.read(path, 1024 * 1024, "larger than 1 MiB")
    media, dims = _picture_dimensions(data, file.suffix)
    if min(dims) < 64 or max(dims) > 4096:
        raise _Problem("invalid picture dimensions", "picture")
    return ServicePicture(file, media, reader.hashes[path], stats.st_size, stats.st_mtime_ns, stats.st_dev, stats.st_ino)


def _invalid_field(document: dict, location: tuple) -> str:
    """Name a malformed model by its validated id and known field, never the input value."""
    key = location[0] if location else None
    if key == "models" and len(location) >= 3 and location[2] == "entry":
        model = document["models"][location[1]]
        try:
            name = TypeAdapter(_Text).validate_python(model.get("id"), strict=True)
        except ValidationError:
            return "models"
        options = model.get("entry")
        if isinstance(options, dict):
            for field in options.keys() & ENTRY_FIELDS:
                try:
                    _Options.validate_options({field: options[field]})
                except (ValueError, RecursionError):
                    return f"{name}: {field}"
        return f"{name}: entry"
    return key if key in Provider.model_fields or key == "list" else "file"


def _validate_models(provider: Provider) -> None:
    from deerflow.models.factory import build_refusal

    for model in provider.models:
        options = provider.settings(model.id, "catalog-check")
        if field := invalid_request_option(options, provider.use):
            raise _Problem("unsupported option", f"{model.id}: {field}")
        refusal = build_refusal({**options, "name": model.id, "model": model.id}, check_modes=True)
        if refusal:
            # A model-level failure includes conflicts between a template
            # and the reasoning contract. Never include the exception text.
            fields = refusal.partition(": ")[2]
            if not fields or fields == "(model)":
                fields = "reasoning" if "reasoning" in options else "entry"
            raise _Problem("incompatible settings", f"{model.id}: {fields}")
    if field := invalid_request_option(provider.entry, provider.use):
        raise _Problem("unsupported option", field)


def load_providers(root, verification=False):
    defaults = _defaults()
    result = ProviderCatalog(deepcopy(defaults), verification=verification)
    if not root:
        return result
    try:
        reader = _PackReader(Path(root), False)
        if (reader.root / "models/models.yaml").exists():
            result.notes.append("models/models.yaml: shared list present")
        names = reader.files(_FOLDER)
    except (OSError, RuntimeError):
        result.problems.append("models/providers: unreadable")
        return result
    result.problems.extend(reader.problem_lines())
    for name in names:
        file = f"{_FOLDER}/{name}.json"
        location = "file"
        try:
            document = reader.read_json(file)
            p = Provider.model_validate(document)
            if p.id != name:
                raise _Problem("must match file", "id")
            _validate_models(p)
            if p.picture is not None:
                location = "picture"
                result.pictures[name] = _picture(reader, p, _FOLDER)
            result.providers[name] = p
        except ValidationError as exc:
            place = _invalid_field(document, exc.errors(include_input=False, include_context=False)[0]["loc"])
            result.problems.append(f"{file}: {place}: invalid provider field")
        except _Problem as exc:
            result.problems.append(f"{file}: {exc.field or location}: {exc.rule}")
        except (RecursionError, ValueError):
            result.problems.append(f"{file}: {location}: invalid data")

    _resolve_aliases(result, defaults)
    _load_makers(result, reader)
    result.recipients = load_recipients(reader, result.providers, result.makers, result.problems, result.notes)
    return result


def _load_makers(result: ProviderCatalog, reader: _PackReader) -> None:
    previous = len(reader.problems)
    for name in reader.files(_MAKERS):
        file = f"{_MAKERS}/{name}.json"
        location = "file"
        try:
            maker = Maker.model_validate(reader.read_json(file))
            if maker.id != name:
                raise _Problem("must match file", "id")
            for pattern in maker.models:
                provider, separator, _ = pattern.partition(":")
                if not separator or provider not in result.providers:
                    raise _Problem("expected a registered provider ID followed by a colon", "models")
            if maker.picture is not None:
                location = "picture"
                result.maker_pictures[name] = _picture(reader, maker, _MAKERS)
            result.makers[name] = maker
        except ValidationError as exc:
            key = exc.errors(include_input=False, include_context=False)[0]["loc"][0]
            place = key if key in Maker.model_fields else "file"
            result.problems.append(f"{file}: {place}: invalid maker field")
        except _Problem as exc:
            result.problems.append(f"{file}: {exc.field or location}: {exc.rule}")
        except (RecursionError, ValueError):
            result.problems.append(f"{file}: {location}: invalid data")
    result.problems.extend(line for _, line in reader.problems[previous:])


def _resolve_aliases(result, defaults):
    """Reject malformed or chained links before dropping dangling links."""
    identifier = TypeAdapter(Identifier)
    rejected = set()
    for name, provider in result.providers.items():
        for target in provider.same_as.values():
            dest, _, model = target.partition(":")
            try:
                identifier.validate_python(dest)
            except ValidationError:
                rejected.add(name)
                break
            peer = result.providers.get(dest)
            if not model.strip() or dest == name or (peer and model in peer.same_as):
                rejected.add(name)
                break

    for name in sorted(rejected):
        result.problems.append(f"{_FOLDER}/{name}.json: same_as: invalid target")
        result.pictures.pop(name, None)
        del result.providers[name]
        if name in defaults:
            result.providers[name] = deepcopy(defaults[name])

    available = {(name, m.id) for name, provider in result.providers.items() for m in provider.models}
    for name, provider in result.providers.items():
        for source, target in list(provider.same_as.items()):
            if tuple(target.split(":", 1)) not in available:
                result.notes.append(f"{_FOLDER}/{name}.json: same_as: missing {target}")
                del provider.same_as[source]
