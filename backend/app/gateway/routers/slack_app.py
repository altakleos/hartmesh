"""The provider's Slack app, for administrators: adding it, the question about another workspace, and every way out.

``GET /api/connections/callback`` takes the browser back; this router starts
the way there and tells what came of it. While the app is closed no address
here matches, so that each answers as one that does not exist.
"""

import asyncio
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.routing import Match

from app.channels import slack_app_changes as changes
from app.connections import chat_leaving, chat_sign_in
from app.gateway.routers import channel_connections
from app.gateway.routers.connections import ConnectionRoute, _administrator
from deerflow.config import channel_catalog


class SlackAppRoute(ConnectionRoute):
    @property
    def include_in_schema(self):
        return channel_catalog.SLACK_APP_READY

    @include_in_schema.setter
    def include_in_schema(self, _value):
        """Each route is given one when it is made."""

    def matches(self, scope):
        return super().matches(scope) if channel_catalog.SLACK_APP_READY else (Match.NONE, {})


router = APIRouter(prefix="/api/channels/slack/app", tags=["channel-connections"], route_class=SlackAppRoute)


class UseHeld(BaseModel):
    model_config = ConfigDict(extra="forbid")
    use: Literal["held"]
    id: str = Field(min_length=1, max_length=64)


class UseOwn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    use: Literal["own"]


async def slack_side(request: Request) -> chat_sign_in.SlackSide:
    from app.channels.service import get_channel_service

    store = await channel_connections._get_runtime_config_store(request)
    channels = ((await asyncio.to_thread(channel_connections._get_app_config)).model_extra or {}).get("channels") or {}
    configured, running = channels.get("slack"), get_channel_service()
    return chat_sign_in.SlackSide(store, configured if isinstance(configured, dict) else {}, running.follow_config if running else None)


@router.post("/sign-in")
async def start_adding(request: Request):
    service, user = await _administrator(request)
    return {"authorize_url": await chat_sign_in.start(service, await slack_side(request), user=user)}


@router.get("/return")
async def read_return(request: Request):
    service, user = await _administrator(request)
    return await chat_sign_in.read_return(service, await slack_side(request), user=user)


@router.put("")
async def use_app(body: Annotated[UseHeld | UseOwn, Field(discriminator="use")], request: Request):
    service, user = await _administrator(request)
    if isinstance(body, UseOwn):
        await (await slack_side(request)).change(changes.use_own, user)
        return {"outcome": "own"}
    await chat_sign_in.use_workspace(service, await slack_side(request), body.id, user=user)
    return {"outcome": "added"}


@router.delete("/held/{held_id}", status_code=204)
async def cancel_held(held_id: str, request: Request):
    _, user = await _administrator(request)
    await chat_sign_in.cancel_workspace(await slack_side(request), held_id, user=user)


@router.delete("/kept", status_code=204)
async def remove_kept_keys(request: Request):
    """Forget the keys of the company's own app. The provider's goes on."""
    _, user = await _administrator(request)
    await (await slack_side(request)).change(changes.drop_kept, user)


@router.delete("", status_code=204)
async def disconnect(request: Request):
    """The app leaves the workspace, then every account, kept key and code is forgotten."""
    service, user = await _administrator(request)
    await chat_leaving.disconnect(service, await slack_side(request), user=user)
