"""Session-only administration of the models people pick from: switch a row off or on, choose the default.

Row names can hold ``/``, ``:`` and ``@``, so they travel in the body, never
in the path; and nothing here is under ``/api/models/``, whose
``{model_name:path}`` route answers every GET below it. An act based on a
state that has since changed is refused as ``changed``, carrying the current
facts.
Answers are kept out of caches (``company_model_keys.PrivateResponses``).
"""

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.exc import SQLAlchemyError

from app.gateway.deps import require_admin_user
from app.gateway.provider_keys import company, model_choices
from app.gateway.routers.auth import require_session_source
from deerflow.persistence.engine import get_session_factory

PREFIX = "/api/ai-models"
ERRORS = {
    "invalid": "Check the model and what to do with it.",
    "absent": "There is no such model here.",
    "off": "This model is switched off. Switch it on first.",
    "default": "This model is the default. Make another model the default first.",
    "only_model": "This is the only model switched on, so it stays on.",
    "changed": "Someone changed this a moment ago. Refresh to see it.",
    "unavailable": "The model settings are unavailable.",
}


def refuse(code, status=422, facts=None):
    raise HTTPException(status, detail={"code": code, "message": ERRORS[code], **(facts or {})})


async def _admin(request: Request):
    user = await require_admin_user(request, detail="Only administrators can manage AI models.")
    try:
        yield company.Actor(str(user.id), getattr(user, "display_name", None) or getattr(user, "email", None) or str(user.id))
    except company.Conflict as exc:
        refuse(str(exc), 409, exc.facts)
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
    data = await _body(request, {"name", "on"}, {"name", "on"})
    if type(data["on"]) is not bool:
        refuse("invalid")
    return await model_choices.switch(_sessions(), _name(data["name"]), data["on"], actor)


@router.put("/default")
async def choose_default(request: Request, actor=Depends(_admin)):
    # ``from``: the default as displayed when the administrator acted; when absent, no staleness check.
    data = await _body(request, {"name", "from"}, {"name"})
    seen = _name(data["from"]) if "from" in data else None
    return await model_choices.choose_default(_sessions(), _name(data["name"]), actor, seen=seen)
