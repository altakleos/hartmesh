"""Session-only model key administration. Never bind credentials to request schemas."""

import asyncio
import json
import logging
from time import time as _clock

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import MutableHeaders

from app.gateway.auth import people_page
from app.gateway.deps import require_admin_user
from app.gateway.provider_keys import company, new_companies
from app.gateway.provider_keys.discovery import MESSAGES, Destination, ProbeError, address, identifier
from app.gateway.provider_keys.service import KEY_MAX_LENGTH
from app.gateway.routers import people
from app.gateway.routers.auth import require_session_source
from deerflow.config import where_text_goes
from deerflow.config.app_config import get_app_config
from deerflow.config.model_provider_catalog import ProviderCatalog, canonical, load_providers, logo_of
from deerflow.persistence.engine import get_session_factory
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)

# Leave time for the response before the proxy times out.
TEST_WINDOW = 300
# Concurrent probes per batch.
AT_ONCE = 5
# Not compressed by the bundle's proxy, which would hold the lines back.
LINES = "application/x-ndjson"
# The tests and saves under way, each apart from the request that started it.
_RUNNING: set[asyncio.Task] = set()
PREFIX = "/api/company-model-keys"
# Every route whose answers are kept out of caches: these, "Check again" (``model_states``) and the choices of models (``ai_models``); with the page "People" while it is open (``_private``).
PRIVATE_PREFIXES = (PREFIX, "/api/model-states", "/api/ai-models")
WHERE_TEXT_GOES = "/api/where-text-goes"
WHO_CAN_SEE = "/api/who-can-see"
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
    "new_companies": new_companies.REFUSED,
    "address_changed": "The address of this model provider has changed. Enter the key again.",
    "not_administrator": "Only administrators can manage model keys.",
}


class PrivateResponses:
    """Also cover early authentication and CSRF refusals."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not _private(scope["path"]):
            return await self.app(scope, receive, send)

        async def private(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, private)


def _private(path):
    # While a page is closed, its paths answer exactly as one that doesn't exist.
    if people_page.PEOPLE_PAGE_READY and (path.startswith(people.PREFIX) or path in (people.ADDING, people.RETURNED, people.OWN_NAME)):
        return True
    return path.startswith(PRIVATE_PREFIXES) or where_text_goes.WHERE_TEXT_GOES_READY and path in (WHERE_TEXT_GOES, WHO_CAN_SEE)


def refuse(code, status=422, facts=None):
    raise HTTPException(status, detail={"code": code, "message": ERRORS[code], **jsonable_encoder(facts or {})})


async def _admin(request: Request):
    user = await require_admin_user(request, detail="Only administrators can manage model keys.")
    try:
        yield company.Actor.of(user)
    except company.Conflict as exc:
        refuse(str(exc), exc.status, exc.facts)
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


async def _shown(request, data):
    """The companies the page named, to check the act by; None while the page names none yet."""
    if not where_text_goes.WHERE_TEXT_GOES_READY:
        if "companies" in data:
            refuse("invalid")
        return None
    if (shown := new_companies.ids(data.get("companies", []))) is None:
        refuse("invalid")
    return await new_companies.asked(request, shown)


async def _offered(request, provider, catalog, address, ids):
    """The models a key can have, with where the text of each would go once the page shows it."""
    found = await asyncio.to_thread(_choices, provider, catalog, ids)
    if not where_text_goes.WHERE_TEXT_GOES_READY:
        return found
    asked = await new_companies.asked(request)
    return {**found, **await asyncio.to_thread(asked.of_a_key, provider.id if provider else None, address, found["models"])}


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


async def _catalogue():
    """The model providers the store reads too, so the routes and the chats agree on each key's address."""
    return await asyncio.to_thread(company.catalogue)


async def _destination(data, providers=None):
    if ("provider" in data) == ("address" in data):
        refuse("invalid")
    if "provider" in data:
        enrolling = providers is None
        providers = providers if providers is not None else await _catalogue()
        name = data["provider"]
        if not isinstance(name, str) or name not in providers:
            refuse("invalid")
        provider = providers[name]
        if enrolling and not ProviderCatalog.offered(provider, (await asyncio.to_thread(get_app_config)).product_pack.model_verification):
            refuse("invalid")
        return Destination(provider, address(provider.address), providers)
    if not isinstance(data["address"], str) or len(data["address"]) > 2048 or not data["address"].isprintable():
        refuse("address")
    return Destination(None, address(data["address"]))


async def _existing(row, *, replacing=False):
    """Only a fresh credential can be tested at a relocated provider."""
    providers = await _catalogue()
    if not replacing and company.address_changed(row, providers):
        refuse("address_changed", 409)
    dest = await _destination({"provider": row.provider} if row.provider else {"address": row.address}, providers)
    if row.address != dest.base and not (replacing and row.provider):
        refuse("address")
    return dest


async def _row(key_id, data=None):
    if data and "version" in data:
        if type(data["version"]) is not int:
            refuse("invalid")
        row = await company.check_revision(_sessions(), key_id, data["version"])
        if not row:
            refuse("missing", 404)
        return row
    for row in await company.keys(_sessions()):
        if row.id == key_id:
            return row
    refuse("missing", 404)


def _open(row):
    value = company.read_key(row, company.cipher())
    if not value:
        refuse("unreadable", 409)
    return value.key


def _choices(provider, catalog, ids):
    known = {m.id: m for m in provider.models} if provider else {}
    # What the provider offers is the lists' rows, before any company key is merged in.
    config = get_app_config()
    active = {canonical(catalog, getattr(m, "model_provider", None), m.model) for m in config.listed_models()}
    # Off only when each row with that identity is off.
    rows: dict[object, list[bool]] = {}
    for info in config.row_infos():
        rows.setdefault(canonical(catalog, info.model_provider, info.model_id), []).append(not info.on)
    result = []
    artwork = load_providers(config.product_pack.path)
    targets = {p.id: {m.id: m for m in p.models} for p in catalog.values()}
    for name in ids:
        alias = provider.same_as.get(name) if provider else None
        identity = canonical(catalog, provider.id if provider else None, name)
        offered = bool(provider and identity in active)
        owner = provider
        model = known.get(name)
        if alias and not model:
            owner = catalog.get(identity[0])
            model = targets.get(identity[0], {}).get(identity[1])
        fields = {**owner.entry, **model.entry} if model else {}
        capabilities = {k: v for k, v in fields.items() if k.startswith("supports_") or k in {"reasoning", "context_window", "max_tokens"}}
        off = rows.get(identity, [])
        label = model.name if model else None
        logo = logo_of(artwork, provider.id if provider else None, name, label or name)
        result.append(dict(id=name, name=label, logo=logo, capabilities=capabilities, same_as=alias, offered=offered, off=bool(off) and all(off)))
    return {"models": result}


def _failed(name, code):
    return {"id": name, "ok": False, "code": code, "message": MESSAGES[code]}


async def _test(dest, key, names, send, *, listed=None):
    """Test each of *names*, ``AT_ONCE`` at a time, and give *send* each result as its test ends.

    Individual probes use ``discovery.CALL_SECONDS``. The batch ends
    within ``TEST_WINDOW``, and a model still waiting then took too long.
    Returns the results in the order of *names*.
    """
    gate = asyncio.Semaphore(AT_ONCE)
    # A saved key can have several named rows for the same model ID.
    found = [None] * len(names)

    async def one(index, name):
        async with gate:
            try:
                await dest.test(key, name)
                result = {"id": name, "ok": True}
            except ProbeError as exc:
                result = _failed(name, exc.code)
            except Exception as exc:  # noqa: BLE001 - a fault of one test is that model's, never another's
                logger.warning("company keys: a model's test failed (%s)", type(exc).__name__)
                result = _failed(name, "no_answer")
        found[index] = result
        send(result)

    tests = []
    for index, name in enumerate(names):
        # A missing ID is definitive even if the probes exhaust the batch deadline.
        if listed is not None and name not in listed:
            found[index] = _failed(name, "model")
            send(found[index])
        else:
            tests.append(asyncio.create_task(one(index, name)))
    try:
        if tests:
            await asyncio.wait(tests, timeout=TEST_WINDOW)
    finally:
        for test in tests:
            test.cancel()
        await asyncio.gather(*tests, return_exceptions=True)
    for index, name in enumerate(names):
        if found[index] is None:
            found[index] = _failed(name, "timeout")
            send(found[index])
    return found


def _lines(work):
    """Answer with one JSON line per model tested, as each ends, and a last line with the whole answer.

    *work* gets the function each model's line goes to and returns the last
    line. The job outlives the HTTP connection so a disconnect cannot
    interrupt testing or saving. Gateway shutdown
    cancels it (``running``), and nothing is saved.
    """
    queue = asyncio.Queue()
    job = asyncio.create_task(_finish(work, queue.put_nowait))
    _RUNNING.add(job)
    job.add_done_callback(_RUNNING.discard)

    async def body():
        while (line := await queue.get()) is not None:
            yield json.dumps(line) + "\n"

    return StreamingResponse(body(), media_type=LINES)


async def _finish(work, send):
    try:
        send(await work(send))
    except Exception as exc:  # noqa: BLE001 - its text could quote a key; the answer ends without a last line
        logger.error("company keys: the tests or the save failed (%s)", type(exc).__name__)
    finally:
        send(None)


async def _stored(answer, store):
    """*answer* with what *store* adds once it has saved, or with the refusal it met: the answer has begun already."""
    try:
        return {**answer, **await store()}
    except company.Conflict as exc:
        code = str(exc)
        if "replaced" in answer:
            if code == "default":
                return {**answer, "reason": "default"}
            if code == "lost":
                return {**answer, **exc.facts}
        answer = {**answer, **jsonable_encoder(exc.facts or {})}
    except SQLAlchemyError:
        code = "unavailable"
    return {**answer, "code": code, "message": ERRORS[code]}


def running():
    """The tests and saves under way, for the Gateway to cancel as it stops: what has not been saved is not."""
    return tuple(_RUNNING)


@router.get("")
async def list_keys():
    wrapper = company.cipher()
    providers = await _catalogue()
    keys = [company.describe(row, wrapper, providers) for row in await company.keys(_sessions())]
    return {"keys": keys, "provider_managed": (await _policy())[0], "problem": company.secret_problem(wrapper)}


@router.get("/events")
async def list_changes():
    return {"events": await company.events(_sessions())}


@router.post("/check")
async def check_key(request: Request):
    data = await _body(request, {"provider", "address", "key"})
    dest = await _destination(data)
    key = _key(data)
    await company.reserve_check(_sessions(), _clock())
    choices = await _offered(request, dest.provider, dest.catalog, dest.base, await dest.discover(key))
    _, first = await _policy()
    return {**choices, "first": first}


@router.post("/{key_id}/discover")
async def discover(key_id: str, request: Request):
    row = await _row(key_id)
    dest = await _existing(row)
    await company.reserve_check(_sessions(), _clock())
    ids = await dest.discover(_open(row))
    choices = await _offered(request, dest.provider, dest.catalog, dest.base, ids)
    return {**choices, **await company.save_inventory(_sessions(), row, ids)}


@router.get("/{key_id}/choices")
async def choices(key_id: str, request: Request):
    row = await _row(key_id)
    # A cached listing belongs to the saved endpoint. Never attribute a
    # replacement endpoint's capabilities to those IDs.
    catalog = await _catalogue()
    provider = None if company.address_changed(row, catalog) else catalog.get(row.provider)
    ids = row.reached if row.reached is not None else list(dict.fromkeys(m["id"] for m in row.models))
    return await _offered(request, provider, catalog, row.address, ids)


async def _candidate(dest, key, *, replacing=None):
    wrapper = company.cipher()
    for row in await company.keys(_sessions()):
        if row.id == replacing:
            continue
        if row.provider == (dest.provider.id if dest.provider else None) and (row.provider or row.address == dest.base):
            opened = company.read_key(row, wrapper)
            if opened and opened.key == key:
                refuse("duplicate", 409)


async def _new(dest, key, names, existing):
    """The models of *names* to test: those *existing* does not carry, each in the key's listing.

    Testing any counts as one check, however many there are.
    """
    carried = {m["id"] for m in existing}
    new = [name for name in names if name not in carried]
    listed = None
    if new:
        await company.reserve_check(_sessions(), _clock())
        listed = await dest.discover(key)
        if not set(new) <= set(listed):
            refuse("invalid")
    return new, listed


def _chosen(names, existing, results):
    # Several entries can share a model id (models an earlier release saved
    # under their own names); selecting the id keeps every one of them.
    carried = {m["id"] for m in existing}
    ok = {r["id"] for r in results if r["ok"]}
    models = []
    for name in names:
        if name in carried:
            models.extend(m for m in existing if m["id"] == name)
        elif name in ok:
            models.append({"id": name})
    return models


# Adding a key, replacing it and choosing its models check everything they can before
# the answer begins. A refusal still has an HTTP status. Later failures appear
# in the answer's lines.


@router.post("")
async def add(request: Request, actor=Depends(_admin)):
    first = await _allow_add()
    data = await _body(request, {"provider", "address", "key", "models", "companies"})
    asked = await _shown(request, data)
    dest = await _destination(data)
    key = _key(data)
    names = _models(data)
    if not names:
        refuse("invalid")
    await _candidate(dest, key)
    _, listed = await _new(dest, key, names, [])

    async def work(send):
        results = await _test(dest, key, names, send)
        answer = {"id": None, "results": results}
        models = _chosen(names, [], results)
        if not models:
            return answer

        async def store():
            row = company.new_key(data.get("provider"), dest.base, actor, first)
            changed = await company.change(_sessions(), row, actor, "added", key=key, models=models, reached=listed, asked=asked)
            return {"id": changed, **(asked.told if asked else {})}

        return await _stored(answer, store)

    return _lines(work)


@router.put("/{key_id}")
async def replace(key_id: str, request: Request, actor=Depends(_admin)):
    await _allow_add()
    data = await _body(request, {"key", "models", "version", "companies"})
    # The provider's address can have changed since: the same key would then go to another company.
    asked = await _shown(request, data)
    key = _key(data)
    row = await _row(key_id, data)
    names = [m["id"] for m in row.models]
    keep = None
    if "models" in data:
        keep = set(_models(data))
        if not keep or not keep < set(names):
            refuse("invalid")
        names = [name for name in names if name in keep]
    dest = await _existing(row, replacing=True)
    await _candidate(dest, key, replacing=row.id)
    listed = None
    if keep is None:
        await company.reserve_check(_sessions(), _clock())
        listed = await dest.discover(key)

    async def work(send):
        if keep is None:
            inventory = listed
        else:
            # A confirmation rechecks only retained models, using the submitted
            # credential again. Complete this step even after a disconnect.
            try:
                inventory = await dest.discover(key)
            except ProbeError as exc:
                if exc.code not in ("timeout", "limit", "not_now", "no_answer"):
                    return {"id": row.id, "replaced": False, "results": [], "code": exc.code, "message": MESSAGES[exc.code]}
                inventory = None
        results = await _test(dest, key, names, send, listed=set(inventory) if inventory is not None else None)
        answer = {"id": row.id, "replaced": False, "results": results}
        passed = {r["id"] for r in results if r["ok"]}
        if keep is None and results and not passed:
            return {**answer, "reason": "none"}
        lost = list(dict.fromkeys(r["id"] for r in results if r.get("code") in {"refused", "model", "address"}))
        failed = set(names) - passed if keep is None else set(lost)

        async def store():
            await company.change(_sessions(), row, actor, "replaced", key=key, checked_address=dest.base, reached=inventory, keep_ids=keep, failed=failed, lost=lost, asked=asked)
            return {"replaced": True, **(asked.told if asked else {})}

        return await _stored(answer, store)

    return _lines(work)


@router.put("/{key_id}/models")
async def select_models(key_id: str, request: Request, actor=Depends(_admin)):
    data = await _body(request, {"models", "last_model", "version", "companies"})
    asked = await _shown(request, data)
    names = _models(data)
    # True: the administrator accepts that every model will be off afterwards.
    last_model = data.get("last_model", False)
    if type(last_model) is not bool:
        refuse("invalid")
    row = await _row(key_id, data)
    if (await _policy())[0] and not set(names) <= {m["id"] for m in row.models}:
        refuse("managed", 409)
    dest = await _existing(row)
    key = _open(row)
    new, _ = await _new(dest, key, names, row.models)

    if not new:
        # No probes precede this edit. A rejected removal can still return
        # its HTTP conflict before the single success line is sent.
        await await_drained(company.change(_sessions(), row, actor, "selection", models=_chosen(names, row.models, []), last_model=last_model, asked=asked))
        return Response(json.dumps({"id": row.id, "results": [], **(asked.told if asked else {})}) + "\n", media_type=LINES)

    async def work(send):
        results = await _test(dest, key, new, send)

        async def store():
            await company.change(_sessions(), row, actor, "selection", models=_chosen(names, row.models, results), last_model=last_model, asked=asked)
            return dict(asked.told) if asked else {}

        return await _stored({"id": row.id, "results": results}, store)

    return _lines(work)


@router.put("/{key_id}/first")
async def priority(key_id: str, request: Request, actor=Depends(_admin)):
    data = await _body(request, {"first", "version"})
    first = data.get("first")
    if type(first) is not bool:
        refuse("invalid")
    await company.change(_sessions(), await _row(key_id, data), actor, "first" if first else "backup", first=first)
    return {"id": key_id, "first": first}


@router.delete("/{key_id}")
async def remove(key_id: str, request: Request, actor=Depends(_admin)):
    # ``?last_model=1``: the administrator accepts that every model will be off afterwards.
    last_model = request.query_params.get("last_model")
    if last_model not in (None, "0", "1"):
        refuse("invalid")
    data = {}
    if "version" in request.query_params:
        raw = request.query_params["version"]
        if not raw.isascii() or not raw.isdigit() or len(raw) > 20:
            refuse("invalid")
        data["version"] = int(raw)
    await company.change(_sessions(), await _row(key_id, data), actor, "removed", last_model=last_model == "1")
    return {"id": key_id}
