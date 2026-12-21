"""Session-only model key administration. Never bind credentials to request schemas."""

import asyncio
import json
from time import time as _clock

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import MutableHeaders

from app.gateway.deps import require_admin_user
from app.gateway.provider_keys import company
from app.gateway.provider_keys.discovery import MESSAGES, Destination, ProbeError, address, identifier
from app.gateway.provider_keys.service import KEY_MAX_LENGTH
from app.gateway.routers.auth import require_session_source
from deerflow.config.app_config import get_app_config
from deerflow.config.model_provider_catalog import canonical, load_providers
from deerflow.persistence.engine import get_session_factory

TEST_WINDOW = 90
PREFIX = "/api/company-model-keys"
# Every route whose answers are kept out of caches: these, "Check again" (``model_states``) and the choices of models (``ai_models``).
PRIVATE_PREFIXES = (PREFIX, "/api/model-states", "/api/ai-models")
ERRORS = {
    **MESSAGES,
    "invalid": "Check the key and model selection.",
    "duplicate": "This key is already here.",
    "managed": "Your provider manages the keys here.",
    "secret": company.secret_problem(None),
    "unreadable": "Replace or remove the unreadable key.",
    "missing": "This key is not here.",
    "changed": "This key has changed. Refresh and try again.",
    "busy": "Too many checks. Try again in a minute.",
    "unavailable": "The key store is unavailable.",
    # A change that would take the default model away (``model_choices.keep_default``).
    "default": "The default model answers only through this. Make another model the default first.",
    "last_model": "After this every model would be off, so it needs your confirmation.",
}


class PrivateResponses:
    """Also cover early authentication and CSRF refusals."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith(PRIVATE_PREFIXES):
            return await self.app(scope, receive, send)

        async def private(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, private)


def refuse(code, status=422):
    raise HTTPException(status, detail={"code": code, "message": ERRORS[code]})


async def _admin(request: Request):
    user = await require_admin_user(request, detail="Only administrators can manage model keys.")
    try:
        yield company.Actor(str(user.id), getattr(user, "display_name", None) or getattr(user, "email", None) or str(user.id))
    except company.Conflict as exc:
        refuse(str(exc), 429 if str(exc) == "busy" else 409)
    except ProbeError as exc:
        refuse(exc.code)
    except SQLAlchemyError:
        refuse("unavailable", 503)


router = APIRouter(prefix=PREFIX, tags=["company-model-keys"], dependencies=[Depends(require_session_source), Depends(_admin)])


def _sessions():
    sessions = get_session_factory()
    if sessions is None:
        refuse("unavailable", 503)
    return sessions


async def _body(request, fields):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 128 * 1024:
            refuse("invalid")
        raw.extend(chunk)
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        refuse("invalid")
    if not isinstance(data, dict) or data.keys() - fields:
        refuse("invalid")
    return data


def _key(data):
    key = data.get("key")
    if not isinstance(key, str) or not key.isascii() or not key.isprintable() or " " in key or not 1 <= len(key) <= KEY_MAX_LENGTH:
        refuse("invalid")
    return key


def _models(data):
    models = data.get("models")
    if not isinstance(models, list) or len(models) > 100 or not all(identifier(m) for m in models) or len(set(models)) != len(models):
        refuse("invalid")
    return models


async def _policy():
    policy = getattr(await asyncio.to_thread(get_app_config), "model_policy", {})
    keys = policy.get("company_keys", {})
    return policy.get("mode") == "earlier form" or not keys.get("allowed", True), keys.get("first", False)


async def _allow_add():
    managed, first = await _policy()
    if managed:
        refuse("managed", 409)
    if not company.cipher():
        refuse("secret", 409)
    return first


async def _destination(request, data):
    if ("provider" in data) == ("address" in data):
        refuse("invalid")
    if "provider" in data:
        catalog = getattr(getattr(request.app.state, "connection_service", None), "model_providers", None)
        if catalog is None:
            catalog = await asyncio.to_thread(load_providers, None)
        name = data["provider"]
        if not isinstance(name, str) or name not in catalog.providers:
            refuse("invalid")
        provider = catalog.providers[name]
        return Destination(provider, address(provider.address), catalog.providers)
    if not isinstance(data["address"], str) or len(data["address"]) > 2048 or not data["address"].isprintable():
        refuse("address")
    return Destination(None, address(data["address"]))


async def _existing(request, row):
    dest = await _destination(request, {"provider": row.provider} if row.provider else {"address": row.address})
    if row.address != dest.base:
        refuse("address")
    return dest


async def _row(key_id):
    for row in await company.keys(_sessions()):
        if row.id == key_id:
            return row
    refuse("missing", 404)


def _open(row):
    value = company.read_key(row, company.cipher())
    if not value:
        refuse("unreadable", 409)
    return value.key


def _choices(dest, ids):
    provider = dest.provider
    known = {m.id: m for m in provider.models} if provider else {}
    # What the provider offers is the lists' rows, before any company key is merged in.
    config = get_app_config()
    active = {canonical(dest.catalog, getattr(m, "model_provider", None), m.model) for m in config.listed_models()}
    # Off only when each row with that identity is off.
    rows: dict[object, list[bool]] = {}
    for info in config.row_infos():
        rows.setdefault(canonical(dest.catalog, info.model_provider, info.model_id), []).append(info.off is not None)
    result = []
    targets = {p.id: {m.id: m for m in p.models} for p in dest.catalog.values()}
    for name in ids:
        alias = provider.same_as.get(name) if provider else None
        identity = canonical(dest.catalog, provider.id if provider else None, name)
        offered = bool(provider and identity in active)
        owner = provider
        model = known.get(name)
        if alias and not model:
            owner = dest.catalog.get(identity[0])
            model = targets.get(identity[0], {}).get(identity[1])
        fields = {**owner.entry, **model.entry} if model else {}
        capabilities = {k: v for k, v in fields.items() if k.startswith("supports_") or k in {"reasoning", "context_window", "max_tokens"}}
        off = rows.get(identity, [])
        result.append(dict(id=name, name=model.name if model else None, capabilities=capabilities, same_as=alias, offered=offered, off=bool(off) and all(off)))
    return {"models": result}


async def _test(dest, key, names):
    results = []
    try:
        async with asyncio.timeout(TEST_WINDOW):
            for name in names:
                try:
                    await dest.test(key, name)
                    results.append({"id": name, "ok": True})
                except ProbeError as exc:
                    results.append({"id": name, "ok": False, "code": exc.code, "message": str(exc)})
    except TimeoutError:
        results.extend({"id": name, "ok": False, "code": "timeout", "message": MESSAGES["timeout"]} for name in names[len(results) :])
    return results


@router.get("")
async def list_keys():
    wrapper = company.cipher()
    return {"keys": [company.describe(row, wrapper) for row in await company.keys(_sessions())], "provider_managed": (await _policy())[0], "problem": company.secret_problem(wrapper)}


@router.get("/events")
async def list_changes():
    return {"events": await company.events(_sessions())}


@router.post("/check")
async def check_key(request: Request):
    data = await _body(request, {"provider", "address", "key"})
    dest = await _destination(request, data)
    key = _key(data)
    await company.reserve_check(_sessions(), _clock())
    return await asyncio.to_thread(_choices, dest, await dest.discover(key))


@router.post("/{key_id}/discover")
async def discover(key_id: str, request: Request):
    row = await _row(key_id)
    dest = await _existing(request, row)
    await company.reserve_check(_sessions(), _clock())
    return await asyncio.to_thread(_choices, dest, await dest.discover(_open(row)))


async def _candidate(dest, key):
    wrapper = company.cipher()
    for row in await company.keys(_sessions()):
        if row.provider == (dest.provider.id if dest.provider else None) and (row.provider or row.address == dest.base):
            opened = company.read_key(row, wrapper)
            if opened and opened.key == key:
                refuse("duplicate", 409)


async def _select(dest, key, names, existing):
    # Several entries can share a model id (models an earlier release saved
    # under their own names); selecting the id keeps every one of them.
    carried = {m["id"] for m in existing}
    new = [name for name in names if name not in carried]
    if new:
        await company.reserve_check(_sessions(), _clock())
    available = set(await dest.discover(key)) if new else set()
    if not set(new) <= available:
        refuse("invalid")
    results = await _test(dest, key, new)
    ok = {r["id"] for r in results if r["ok"]}
    models = []
    for name in names:
        if name in carried:
            models.extend(m for m in existing if m["id"] == name)
        elif name in ok:
            models.append({"id": name})
    return models, results


@router.post("")
async def add(request: Request, actor=Depends(_admin)):
    first = await _allow_add()
    data = await _body(request, {"provider", "address", "key", "models"})
    dest = await _destination(request, data)
    key = _key(data)
    names = _models(data)
    if not names:
        refuse("invalid")
    await _candidate(dest, key)
    models, results = await _select(dest, key, names, [])
    if not models:
        return {"id": None, "results": results}
    row = company.new_key(data.get("provider"), dest.base, actor, first)
    return {"id": await company.change(_sessions(), row, actor, "added", key=key, models=models), "results": results}


@router.put("/{key_id}")
async def replace(key_id: str, request: Request, actor=Depends(_admin)):
    await _allow_add()
    key = _key(await _body(request, {"key"}))
    row = await _row(key_id)
    dest = await _existing(request, row)
    await _candidate(dest, key)
    await company.reserve_check(_sessions(), _clock())
    await dest.discover(key)
    results = await _test(dest, key, [m["id"] for m in row.models])
    if results and not any(r["ok"] for r in results):
        return {"id": row.id, "replaced": False, "results": results}
    await company.change(_sessions(), row, actor, "replaced", key=key)
    return {"id": row.id, "replaced": True, "results": results}


@router.put("/{key_id}/models")
async def select_models(key_id: str, request: Request, actor=Depends(_admin)):
    data = await _body(request, {"models", "last_model"})
    names = _models(data)
    # True: the administrator accepts that every model will be off afterwards.
    last_model = data.get("last_model", False)
    if type(last_model) is not bool:
        refuse("invalid")
    row = await _row(key_id)
    if (await _policy())[0] and not set(names) <= {m["id"] for m in row.models}:
        refuse("managed", 409)
    models, results = await _select(await _existing(request, row), _open(row), names, row.models)
    await company.change(_sessions(), row, actor, "selection", models=models, last_model=last_model)
    return {"id": row.id, "results": results}


@router.put("/{key_id}/first")
async def priority(key_id: str, request: Request, actor=Depends(_admin)):
    first = (await _body(request, {"first"})).get("first")
    if type(first) is not bool:
        refuse("invalid")
    await company.change(_sessions(), await _row(key_id), actor, "first" if first else "backup", first=first)
    return {"id": key_id, "first": first}


@router.delete("/{key_id}")
async def remove(key_id: str, request: Request, actor=Depends(_admin)):
    # ``?last_model=1``: the administrator accepts that every model will be off afterwards.
    last_model = request.query_params.get("last_model")
    if last_model not in (None, "0", "1"):
        refuse("invalid")
    await company.change(_sessions(), await _row(key_id), actor, "removed", last_model=last_model == "1")
    return {"id": key_id}
