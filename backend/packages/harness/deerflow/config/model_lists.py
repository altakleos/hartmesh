"""Resolve the installation model order before environment expansion."""

from __future__ import annotations

import hashlib
import re
import typing
from datetime import date
from pathlib import Path

import yaml

from deerflow.config.model_choices import HEADINGS
from deerflow.config.model_config import invalid_request_option
from deerflow.config.model_provider_catalog import load_providers
from deerflow.mcp.service_pack import _localized, _PackReader, _Problem

_WAITS = {"at_limit": (10, 60), "refused": (60, 60), "not_answering": (2, 15), "gone": (60, 60)}
_FIELDS = {"format", "models", "default", "web_search", "try_again", "included"}


class ListFault(ValueError):
    """Locations and fixed rules only."""


def provider_stamp(provider):
    return hashlib.sha256(provider.model_dump_json().encode()).hexdigest()


def _name(v):
    return isinstance(v, str) and v.strip() == v and v.isprintable() and bool(v) and not v.startswith("$")


def _literal(value):
    if isinstance(value, dict):
        return all(isinstance(k, str) and _literal(v) for k, v in value.items())
    if isinstance(value, list):
        return all(_literal(v) for v in value)
    return not isinstance(value, str) or not value.startswith("$")


# Only associate an omitted endpoint with a known SDK default. In
# particular, a replacement descriptor may point the same class elsewhere.
_SDK_ADDRESSES = {
    "langchain_anthropic:ChatAnthropic": "https://api.anthropic.com",
    "langchain_openai:ChatOpenAI": "https://api.openai.com/v1",
    "deerflow.models.patched_deepseek:PatchedChatDeepSeek": "https://api.deepseek.com",
    "langchain_google_genai:ChatGoogleGenerativeAI": "https://generativelanguage.googleapis.com/v1beta",
}
_ADDRESS_FIELDS = {"api_base", "base_url", "openai_api_base"}
# Earlier names a row may give its key under, by client class. A versioned
# list takes them as ``api_key``, the one field every installed class reads.
_KEY_ALIASES = {"langchain_google_genai:ChatGoogleGenerativeAI": ("gemini_api_key", "google_api_key")}
# What a row says of thinking is one statement: where it gives any of these,
# none is taken from its model provider's entry.
THINKING = frozenset({"supports_thinking", "supports_reasoning_effort", "reasoning", "when_thinking_enabled", "when_thinking_disabled", "thinking"})
_TEMPLATES = ("when_thinking_enabled", "when_thinking_disabled")


def _aliases(use):
    return _KEY_ALIASES.get(use, ()) if isinstance(use, str) else ()


# Client settings that can send a request, or the key it carries, somewhere
# other than the model provider's address: another endpoint or proxy, client
# options, or Google's Vertex mode with its project, location and credentials
# (where Google's client also reads its key from the process environment).
_ADDRESSING = re.compile(r"url|endpoint|host|api_base|client_options|client_args|http_client|proxy|vertex|credential|project|location|region", re.I)


def _subclass(use, base):
    """Whether class *use* derives from *base*; None when *use* cannot be loaded."""
    from deerflow.reflection import resolve_class

    try:
        found = resolve_class(use)
    except Exception:  # noqa: BLE001 - any failure to load means it is not installed
        return None
    try:
        return issubclass(found, resolve_class(base))
    except Exception:  # noqa: BLE001 - a provider class that cannot be loaded admits nothing
        return False


def _client_fields(use):
    """The names and aliases of a client class's fields: what LangChain lifts out of ``model_kwargs``."""
    from langchain_core.utils.utils import get_pydantic_field_names

    from deerflow.reflection import resolve_class

    try:
        return frozenset(get_pydantic_field_names(resolve_class(use)))
    except Exception:  # noqa: BLE001 - checked for loading already; nothing is lifted from a class that will not build
        return frozenset()


def _key_fields(use):
    """The names and aliases of a client class's fields that hold a key (typed ``SecretStr``)."""
    from pydantic import SecretStr

    from deerflow.reflection import resolve_class

    def holds(annotation):
        return annotation is SecretStr or any(holds(a) for a in typing.get_args(annotation) if not isinstance(a, list))

    try:
        fields = resolve_class(use).model_fields.items()
    except Exception:  # noqa: BLE001 - checked for loading already
        return frozenset()
    return frozenset(n for name, info in fields if holds(info.annotation) for n in (name, info.alias) if n)


def _reaching(values, lifted):
    """Yield ``(place, field)`` for each key of a row that reaches the client's constructor.

    The row's own fields other than the schema's; each thinking template's,
    which the factory merges into the settings; the key the effort path of
    ``reasoning`` writes the requested effort at; and, from ``model_kwargs``
    at any of these, the keys the client takes as its own fields (*lifted*).
    """
    declared = _vocabulary() - PASS_THROUGH
    yield from (("", k) for k in values if isinstance(k, str) and k not in declared)
    groups = [("", values)] + [(f"{t}.", values[t]) for t in _TEMPLATES if isinstance(values.get(t), dict)]
    for prefix, group in groups:
        if prefix:
            yield from ((prefix, k) for k in group if isinstance(k, str))
        kwargs = group.get("model_kwargs")
        if isinstance(kwargs, dict):
            yield from ((f"{prefix}model_kwargs.", k) for k in kwargs if isinstance(k, str) and k in lifted)
    reasoning = values.get("reasoning")
    effort = reasoning.get("effort") if isinstance(reasoning, dict) else None
    path = effort.get("path") if isinstance(effort, dict) else None
    if isinstance(path, str):
        head, _, rest = path.partition(".")
        yield "reasoning.effort.path.", head
        inner = rest.partition(".")[0]
        if head == "model_kwargs" and inner in lifted:
            yield "reasoning.effort.path.model_kwargs.", inner


def _vocabulary():
    """Field names a fault may print: the schema's own, and DeerFlow's pass-through settings."""
    from deerflow.config.model_config import ModelConfig

    return frozenset(ModelConfig.model_fields) | PASS_THROUGH


PASS_THROUGH = frozenset(
    {
        *("api_key", "gemini_api_key", "google_api_key", "extra_body", "model_kwargs", "default_headers", "default_query"),
        *("base_url", "api_base", "openai_api_base", "openai_proxy", "anthropic_api_url", "client_options", "client_args"),
        *("vertexai", "project", "location", "credentials"),
    }
)


def _infer(row, providers):
    fields = row.keys() & _ADDRESS_FIELDS
    use = row.get("use")
    if not isinstance(use, str) or len(fields) > 1:
        return None
    field = next(iter(fields), None)
    address = row[field] if field else _SDK_ADDRESSES.get(use)
    matches = [p for p in providers.values() if p.use == use and p.address == address and (field is None or field == p.address_field)]
    return matches[0] if len(matches) == 1 else None


def _pack(root):
    if not root:
        return None
    try:
        data, _, _ = _PackReader(Path(root), False).read("models/models.yaml", 1024 * 1024, "too large")
        value = yaml.safe_load(data.decode("utf-8"))
    except _Problem as exc:
        if exc.rule == "missing":
            return None
        raise ListFault("pack models.yaml: cannot read list") from None
    except (yaml.YAMLError, ValueError, RecursionError, OSError, RuntimeError):
        raise ListFault("pack models.yaml: cannot read list") from None
    if not isinstance(value, dict):
        raise ListFault("pack models.yaml: expected a mapping")
    return value


def _marks(raw):
    """Take what is said about a model off its row: ``(row, marks)``.

    The marks go into ``model_policy``. On the row they could be sent to a
    model provider, and a change of them would undo every approval of a skill.
    """
    if not isinstance(raw, dict):
        raise ListFault("expected a model")
    values = dict(raw)
    marks = {}
    if "starts_off" in values:
        starts_off = values.pop("starts_off")
        if type(starts_off) is not bool:
            raise ListFault("starts_off: expected true or false")
        if starts_off:
            marks["starts_off"] = True
    if "good_for" in values:
        good_for = values.pop("good_for")
        if not isinstance(good_for, str) or good_for not in HEADINGS:
            raise ListFault(f"good_for: expected {' or '.join(HEADINGS)}")
        marks["good_for"] = good_for
    pricing = values.get("pricing")
    if isinstance(pricing, dict) and "listed" in pricing:
        values["pricing"] = {**pricing, "listed": _day(pricing["listed"])}
    return values, marks


def _day(value):
    """A day as text; YAML reads one written without quotes as a date."""
    if type(value) is date:
        return value.isoformat()
    try:
        if isinstance(value, str) and date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise ListFault("pricing.listed: expected a day, YYYY-MM-DD")


def _included(value):
    try:
        text, ignored = _localized(value, 200, "included")
    except _Problem as exc:
        raise ListFault(exc.rule) from None
    if ignored:
        raise ListFault("expected en and zh alone")
    return {"en": text.en, "zh": text.zh}


def _entry(raw, providers):
    values = dict(raw)
    ref = values.pop("api_key", None)
    for field in ("name", "model", "display_name"):
        if (field in values or field != "display_name") and not _name(values.get(field)):
            raise ListFault(f"{field}: expected a name without surrounding spaces or a leading $")
    if "model_provider" in values and "display_name" not in values:
        raise ListFault("display_name: required beside model_provider")
    pid = values.get("model_provider")
    if "model_provider" in values and not isinstance(pid, str):
        raise ListFault("model_provider: expected the id of a model provider")
    provider = providers.get(pid) if pid is not None else _infer(values, providers)
    if provider is None:
        raise ListFault("model_provider: no such model provider" if pid is not None else "model_provider: no model provider has this class and address")
    for alias in _aliases(values.get("use", provider.use)):
        if alias in values:
            if ref is not None:
                raise ListFault(f"{alias}: a second key field")
            ref = values.pop(alias)
    if not isinstance(ref, str) or not ref.startswith("$") or ref[1:] not in provider.key.settings:
        raise ListFault("api_key: setting not permitted")
    values["model_provider"] = provider.id
    # The key goes wherever the row's class sends it. A class of the row's
    # own must send to the model provider's address: a subclass of its class
    # that reads the same address field, and never in place of a class that
    # knows its address itself. Any other field that can move a client
    # elsewhere is refused unless it is the provider's own address.
    use = values.get("use", provider.use)
    if use != provider.use:
        family = _subclass(use, provider.use)
        if family is None:
            raise ListFault("use: not an installed client class")
        if provider.address_field is None or not family:
            raise ListFault("use: this class would not send to the model provider's address")
    # The row's key is the setting in its own ``api_key``, taken out above;
    # a key field anywhere else would replace it, or blank it so the client
    # reads one from the process environment.
    lifted, keys = _client_fields(use), _key_fields(use)
    for place, field in sorted(_reaching(values, lifted)):
        named = field if field in _vocabulary() or field in lifted else "(key)"
        if field in keys:
            raise ListFault(f"{place}{named}: a key is given only as the row's api_key")
        if field not in _ADDRESS_FIELDS and not _ADDRESSING.search(field):
            continue
        if not place and field == provider.address_field and values[field] == provider.address:
            continue
        raise ListFault(f"{place}{named}: could send the request away from the model provider's address")
    for field, value in values.items():
        if not isinstance(field, str):
            raise ListFault("(key): expected a field name")
        if not _literal(value):
            # Name only a field of the schema: any other key is operator-typed.
            raise ListFault(f"{field if field in _vocabulary() else '(key)'}: a setting may be named only in api_key")
    row = provider.settings(values["model"], ref)
    if values.keys() & THINKING:
        for field in THINKING:
            row.pop(field, None)
    row.update(values)
    if field := invalid_request_option(row, use):
        raise ListFault(f"{field}: unsupported adapter option")
    return row, ref[1:]


def unread_fallbacks(name):
    """The one line an operator reads for a list row that still names ``fallbacks``: a note, not a fault."""
    return f"{name}: its fallbacks are ignored; the Gateway picks who stands in for it (keys it has besides the first, the default model, the rest in list order)"


def read_lists(root, customer):
    legacy = customer is not None and "format" not in customer
    shared = None if legacy else _pack(root)
    providers = load_providers(root).providers
    return customer, shared, providers


def resolve_lists(inputs, fragments, environ, validate):
    """Return active rows and a credential-free startup report for the CLI."""
    customer, shared, providers = inputs
    legacy = customer is not None and "format" not in customer
    policy = {
        "mode": "earlier form" if legacy else "bundle" if shared is None and customer is None else "layered",
        "customer": customer is not None,
        "company_keys": {"allowed": not legacy, "first": False},
        "web_search": {},
        "rows": [],
        "try_again": {s: dict(first=a, longest=b) for s, (a, b) in _WAITS.items()},
        "sources": {s: dict(first="built-in", longest="built-in") for s in _WAITS},
        "providers": [dict(id=p.id, limit=bool(p.signs.get("limit_reached")), stamp=provider_stamp(p)) for p in providers.values()],
    }
    # (model fields, setting, origin, overlay action)
    records = {}
    # What a versioned list says of a model besides how to call it, by name.
    marks = {}
    default = None
    faults = []
    if legacy:
        for i, raw in enumerate(customer["models"]):
            row = dict(raw)
            p = _infer(row, providers)
            if p and "model_provider" not in row:
                row["model_provider"] = p.id
            ref = next((row[k] for k in ("api_key", *_aliases(row.get("use"))) if k in row), None)
            setting = ref[1:] if isinstance(ref, str) and re.fullmatch(r"\$[A-Za-z_][A-Za-z0-9_]*", ref) else None
            records[i] = (row, setting, "customer", "")
    elif shared is None and customer is None:
        for fragment in fragments:
            for raw in fragment.models:
                records[len(records)] = (dict(raw), fragment.env, "bundle", "")
    else:
        # A missing ``models`` lays nothing over the other list; with no list
        # under it the installation would start without a single model.
        # ``models: []`` remains the way to ask for none.
        if customer is not None and not any("models" in doc for doc in (shared, customer) if isinstance(doc, dict)):
            faults.append("customer models.yaml: models: neither this file nor the pack's list has models")
        for level, doc in (("pack", shared), ("customer", customer)):
            if doc is None:
                continue
            local = level == "customer"

            def fault(where, why, source=level):
                faults.append(f"{source} models.yaml: {where}: {why}")

            if type(doc.get("format")) is not int or doc["format"] != 2:
                fault("format", "expected version 2")
            if doc.keys() - _FIELDS - ({"company_keys", "leave_out"} if local else set()):
                fault("root", "unexpected field")
            rows = doc.get("models", [])
            seen = set()
            if not isinstance(rows, list):
                fault("models", "expected a list")
            else:
                for i, raw in enumerate(rows):
                    try:
                        bare, said = _marks(raw)
                        row, setting = _entry(bare, providers)
                        validate(row)
                        name = row["name"]
                        if name in seen:
                            raise ListFault("name: an earlier row of this file has the same name")
                        seen.add(name)
                        action = ("replaces" if name in records else "new") if local else ""
                        records[name] = (row, setting, level, action)
                        # A row that replaces another replaces what is said about it, too.
                        marks[name] = said
                    except ListFault as exc:
                        fault(f"models[{i}]", str(exc))
                    except (ValueError, TypeError, RecursionError):
                        fault(f"models[{i}]", "invalid model")
            if local:
                omitted = doc.get("leave_out", [])
                if not isinstance(omitted, list):
                    fault("leave_out", "expected a list")
                else:
                    for i, name in enumerate(omitted):
                        if not _name(name) or name not in records:
                            fault(f"leave_out[{i}]", "unknown model")
                        else:
                            del records[name]
                keys = doc.get("company_keys", {})
                if not isinstance(keys, dict) or keys.keys() - {"allowed", "first"} or any(type(v) is not bool for v in keys.values()):
                    fault("company_keys", "invalid switches")
                else:
                    policy["company_keys"].update(keys)
            if "default" in doc:
                default = doc["default"]
            if ("default" in doc or default is not None) and (not _name(default) or default not in records):
                fault("default", "model is absent")
            elif "default" in doc and records[default][2] == level and "starts_off" in marks[default]:
                # Only within one file: a default from the other list simply overrides the mark.
                fault("default", "this file says that the model starts switched off")
            if "included" in doc:
                try:
                    policy["included"] = _included(doc["included"])
                except ListFault as exc:
                    fault("included", str(exc))
            search = doc.get("web_search", {})
            if not isinstance(search, dict) or search.keys() - {"default"} or ("default" in search and not _name(search["default"])):
                fault("web_search", "invalid default")
            else:
                policy["web_search"].update(search)
            times = doc.get("try_again", {})
            if not isinstance(times, dict) or times.keys() - _WAITS.keys():
                fault("try_again", "unknown state")
            else:
                for state, pair in times.items():
                    if not isinstance(pair, dict) or pair.keys() - {"first", "longest"} or any(type(v) is not int or not 1 <= v <= 1440 for v in pair.values()):
                        fault(f"try_again.{state}", "expected whole minutes from 1 to 1440")
                        continue
                    waits = policy["try_again"][state]
                    waits.update(pair)
                    policy["sources"][state].update(dict.fromkeys(pair, level))
                    if waits["first"] > waits["longest"]:
                        fault(f"try_again.{state}", "longest is below first")
    if faults:
        raise ListFault("\n".join(faults))
    active = []
    for row, setting, source, action in records.values():
        present = not setting or bool(environ.get(setting, "").strip())
        if present or legacy:
            active.append(row)
        provider_id = row.get("model_provider")
        if legacy:
            matched = _infer(row, providers)
            provider_id = matched.id if matched else None
        policy["rows"].append(dict(name=row["name"], provider=provider_id, setting=setting, available=present, source=source, action=action, **marks.get(row["name"], {})))
        if "fallbacks" in row and source != "bundle":
            # The Gateway builds every row's line; a list's own field changes nothing, and the operator is told.
            policy.setdefault("unread_fallbacks", []).append(row["name"])
    if policy["mode"] == "layered":
        enabled = {row["name"] for row in active}
        for row, _, level, _ in records.values():
            if "fallbacks" in row:
                if any(v.strip() not in records for v in row["fallbacks"]):
                    raise ListFault(f"{level} models.yaml: models.fallbacks: unknown model")
                row["fallbacks"] = [v for v in row["fallbacks"] if v.strip() in enabled]
    if any("good_for" in said for said in marks.values()) or any(model.good_for for p in providers.values() for model in p.models):
        # Under a heading a model stands where the list has it; the default goes first below.
        policy["order"] = [line["name"] for line in policy["rows"]]
    if default:
        active.sort(key=lambda row: row["name"] != default)
        policy["rows"].sort(key=lambda row: row["name"] != default)
    policy["requested_default"] = default
    policy["default"] = active[0]["name"] if active else None
    return active, policy
