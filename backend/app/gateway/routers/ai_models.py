"""Session-only administration of the models people pick from: switch a row off or on, choose the default.

Row names can hold ``/``, ``:`` and ``@``, so they travel in the body, never
in the path; and nothing here is under ``/api/models/``, whose
``{model_name:path}`` route answers every GET below it. An act based on a
state that has since changed is refused as ``changed``, carrying the current
facts.
Answers are kept out of caches (``company_model_keys.PrivateResponses``).
"""

import asyncio
import json
import threading
from time import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.exc import SQLAlchemyError

from app.gateway.deps import require_admin_user
from app.gateway.provider_keys import company, model_choices, model_overview, new_companies
from app.gateway.routers import model_states, web_search
from app.gateway.routers.auth import require_session_source
from deerflow.config import where_text_goes
from deerflow.persistence.engine import get_session_factory
from deerflow.utils.file_io import await_drained

PREFIX = "/api/ai-models"
ERRORS = {
    "invalid": "Check the model and what to do with it.",
    "absent": "There is no such model here.",
    "off": "This model is switched off. Switch it on first.",
    "company_pays": "Confirm that this default uses a company key first.",
    "default": "This model is the default. Make another model the default first.",
    "only_model": "This is the only model switched on, so it stays on.",
    "changed": "Someone changed this a moment ago. Refresh to see it.",
    "new_companies": new_companies.REFUSED,
    "unavailable": "The model settings are unavailable.",
    "busy": "Too many checks. Try again in a minute.",
    "missing": "This notice is no longer active.",
    "unchecked": "There are no active models to check.",
    "not_administrator": "Only administrators can manage AI models.",
}


def refuse(code, status=422, facts=None):
    raise HTTPException(status, detail={"code": code, "message": ERRORS[code], **(facts or {})})


async def _admin(request: Request):
    user = await require_admin_user(request, detail="Only administrators can manage AI models.")
    try:
        yield company.Actor.of(user)
    except company.Conflict as exc:
        refuse(str(exc), exc.status, exc.facts)
    except SQLAlchemyError:
        refuse("unavailable", 503)


router = APIRouter(prefix=PREFIX, tags=["ai-models"], dependencies=[Depends(require_session_source), Depends(_admin)])


def _sessions():
    sessions = get_session_factory()
    if sessions is None:
        refuse("unavailable", 503)
    return sessions


async def _body(request, fields, required):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 16 * 1024:
            refuse("invalid")
        raw.extend(chunk)
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        refuse("invalid")
    if not isinstance(data, dict) or data.keys() - fields or required - data.keys():
        refuse("invalid")
    return data


def _name(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 255 or not value.isprintable():
        refuse("invalid")
    return value


@router.put("/switch")
async def switch(request: Request, actor=Depends(_admin)):
    ready = where_text_goes.WHERE_TEXT_GOES_READY
    # ``companies``: those the page named as getting everybody's chats from now on; none when it leaves them out.
    data = await _body(request, {"name", "on", "companies"} if ready else {"name", "on"}, {"name", "on"})
    if type(data["on"]) is not bool or (shown := new_companies.ids(data.get("companies", []))) is None:
        refuse("invalid")
    asked = await new_companies.asked(request, shown) if ready else None
    facts = await model_choices.switch(_sessions(), _name(data["name"]), data["on"], actor, asked=asked)
    return {**facts, **asked.told} if asked else facts


@router.put("/default")
async def choose_default(request: Request, actor=Depends(_admin)):
    # ``from``: the default as displayed when the administrator acted; when absent, no staleness check.
    data = await _body(request, {"name", "from", "company_pays"}, {"name"})
    pays = data.get("company_pays", False)
    if type(pays) is not bool:
        refuse("invalid")
    seen = _name(data["from"]) if "from" in data else None
    return await model_choices.choose_default(_sessions(), _name(data["name"]), actor, seen=seen, company_pays=pays)


def _with_search_attention(request, view):
    service = getattr(request.app.state, "search_service", None)
    if service and service.needs_attention():
        view["asks_for_administrator"] = True
    return view


@router.get("")
async def overview(request: Request):
    service = getattr(request.app.state, "connection_service", None)
    return _with_search_attention(request, await model_overview.read(_sessions(), getattr(service, "model_providers", None)))


@router.get("/summary")
async def summary(request: Request):
    return _with_search_attention(request, (await model_overview.snapshot(_sessions())).summary())


@router.get("/web-search")
async def describe_search(request: Request):
    if getattr(request.app.state, "search_in_configuration", False):
        return {"source": "configuration"}
    with web_search.service(request) as service:
        return web_search.public_view(await service.describe())


@router.post("/web-search")
async def change_search(request: Request, actor=Depends(_admin)):
    required = {"action", "id", "version"}
    try:
        data = await _body(request, required | {"key"}, required)
    except HTTPException:
        web_search.reject("invalid")
    action, identifier, version, key = web_search.change_fields(data)
    with web_search.service(request) as service:
        view = await await_drained(service.change(actor, action, identifier, version, key=key))
        return web_search.public_view(view)


@router.get("/web-search/pictures/{slug}")
async def search_picture(request: Request, slug: str):
    from deerflow.mcp.service_pack import read_pack_picture

    if not web_search.valid_slug(slug):
        web_search.reject("missing", 404)
    with web_search.service(request) as service:
        picture = await service.picture(slug)
        data = await asyncio.to_thread(read_pack_picture, picture) if picture else None
    if not data:
        web_search.reject("missing", 404)
    return Response(content=data, media_type=picture.media_type, headers={"X-Content-Type-Options": "nosniff"})


_running: set[str] = set()
_lock = threading.Lock()


@router.post("/notices/check")
async def check_notice(request: Request):
    sessions = _sessions()
    data = await _body(request, {"notice"}, {"notice"})
    notice_id = _name(data["notice"])
    with _lock:
        if notice_id in _running:
            refuse("busy", 429)
        _running.add(notice_id)
    try:
        return _with_search_attention(request, await _check(sessions, notice_id))
    finally:
        with _lock:
            _running.remove(notice_id)


async def _check(sessions, notice_id):
    view = await model_overview.snapshot(sessions)
    issue = next((item for item in view.incidents() if item.id == notice_id), None)
    if issue is None:
        refuse("missing", 404)
    checks = []
    if issue.kind in ("company_key_moved", "company_key_unreadable"):
        if wrapper := company.cipher():
            providers = await asyncio.to_thread(company.catalogue, view.config)
            await company.refresh_keys(sessions, view.config, providers, wrapper)
    else:
        await company.reserve_check(sessions, time())
        for target in view.targets(issue):
            outcome = await model_states._outcome(target, sessions)
            checks.append(dict(works=outcome.works, kind=outcome.kind, at=outcome.at))
            if issue.silence and not outcome.works:
                break
        if not checks:
            refuse("unchecked", 409)
    return dict(checks=checks, **(await model_overview.snapshot(sessions)).summary())
