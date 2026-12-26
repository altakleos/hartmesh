"""The new chat's rows, for the person's own browser."""

import logging
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.gateway import first_page
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.deps import get_config, get_current_user_from_request, is_admin_user
from app.gateway.storable_text import refuse_unstorable
from app.telegram_bots.router import telegram_feature
from deerflow.config.agents_api_config import get_agents_api_config
from deerflow.config.app_config import AppConfig
from deerflow.persistence.engine import get_session_factory
from deerflow.utils.file_io import run_file_io

logger = logging.getLogger(__name__)


def _open_gate() -> None:
    if not first_page.FIRST_PAGE_READY:
        raise HTTPException(404, "Not Found")


async def _owner(request: Request, x_expected_user_id: str = Header(...)) -> str:
    user = await get_current_user_from_request(request)
    if getattr(request.state, "auth_source", None) != AUTH_SOURCE_SESSION:
        raise HTTPException(403, "This page requires an authenticated browser session")
    if str(user.id) != x_expected_user_id:
        raise HTTPException(409, "The signed-in account changed; reload this page")
    return str(user.id)


router = APIRouter(prefix="/api/first-page", tags=["first-page"], dependencies=[Depends(_open_gate)])

Owner = Annotated[str, Depends(_owner)]


class Page(BaseModel):
    rows: list[dict]
    # Beside the rows of the list, and not among its three.
    synths: list[dict]
    company: dict | None


class Company(BaseModel):
    away: bool
    people: int | None


class Seen(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: date
    keys: list[Annotated[str, Field(max_length=80)]] = Field(max_length=16)


class Used(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # A row of the list is used by sending a message; this one has none.
    key: Literal["company"]


def _near(day: date) -> date:
    if not first_page.near_today(day):
        raise HTTPException(422, "The date is not today's")
    return day


def _stored(stored: bool) -> Response:
    if not stored:
        raise HTTPException(403, "This account can no longer be used")
    return Response(status_code=204)


@router.get("/company", response_model=Company)
async def read_company(request: Request, owner: Owner, config: AppConfig = Depends(get_config)) -> Company:
    """What the page for setting up needs beside the released pages' own answers."""
    if not await is_admin_user(request):
        raise HTTPException(403, "Only an administrator sets the company up")
    return Company(**await first_page.company_page(owner, _company_facts(request, owner, config)["people"]))


@router.get("", response_model=Page)
async def read_page(day: date, request: Request, owner: Owner, config: AppConfig = Depends(get_config)) -> Page:
    rows = await first_page.page(config, owner, _near(day))
    try:
        synths = await first_page.synth_rows(await _agents(request), owner, day)
    except Exception:
        logger.warning("The shared synths of the new chat cannot be read", exc_info=True)
        synths = []
    # Nothing of the company is read for anybody else.
    company = await first_page.company_row(owner, day, **_company_facts(request, owner, config)) if await is_admin_user(request) else None
    return Page(rows=rows, synths=synths, company=company)


async def _agents(request: Request):
    if not (await run_file_io(get_agents_api_config)).enabled:
        return None
    return getattr(request.app.state, "agent_instances", None)


def _company_facts(request: Request, owner: str, config: AppConfig) -> dict:
    """What the page for setting up shows as done, read as the released pages read it."""

    async def connected():
        from app.connections.accounts import read_connections

        service = getattr(request.app.state, "connection_service", None)
        if service is None or service.store.sessions is None:
            return None
        view = await run_file_io(read_connections, service, owner, True)
        return [item["name"] for item in view["services"] if (item.get("company") or {}).get("state") == "connected"]

    async def people():
        from app.gateway.auth.repositories.sqlite import SQLiteUserRepository

        return await SQLiteUserRepository(get_session_factory()).count_seated_users()

    async def apps():
        from app.gateway.routers.channel_connections import get_channel_providers

        listed = await get_channel_providers(request)
        names = [item.display_name for item in listed.providers if (item.switched_on if "switched_on" in item.model_fields_set else item.enabled and item.configured)]
        # Telegram's bots have their own section and switch, beside the chat apps.
        telegram = telegram_feature(request.app, config)
        if telegram is not None and telegram.enabled and telegram.reason is None and "Telegram" not in names:
            names.append("Telegram")
        return names

    return {"connected": connected, "people": people, "apps": apps}


@router.post("/seen", status_code=204, response_class=Response)
async def report_seen(body: Seen, owner: Owner, config: AppConfig = Depends(get_config)) -> Response:
    refuse_unstorable(body.keys)
    return _stored(await first_page.seen(config, owner, _near(body.day), body.keys))


@router.post("/used", status_code=204, response_class=Response)
async def report_used(body: Used, owner: Owner) -> Response:
    return _stored(await first_page.repository().use(owner, [body.key]))


@router.put("/company/away", status_code=204, response_class=Response)
async def put_away(owner: Owner) -> Response:
    return _stored(await first_page.repository().put_away(owner))


@router.delete("/company/away", status_code=204, response_class=Response)
async def bring_back(owner: Owner) -> Response:
    return _stored(await first_page.repository().bring_back(owner))
