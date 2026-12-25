"""Browser routes for connecting one signed-in person's or the company's account."""

import asyncio
from functools import partial
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.json_schema import SkipJsonSchema

from app.connections.accounts import disconnect, read_connections
from app.connections.sign_in import callback, start
from app.connections.store import ConnectionRefusal, unavailable
from app.gateway import first_page
from app.gateway.deps import get_config, get_optional_user_from_request, is_admin_user
from app.gateway.once_open import OnceOpen
from app.gateway.routers.product import get_product
from deerflow.agent_instances.contract import AgentConflict, AgentDenied
from deerflow.mcp.service_catalog import current_service_catalog
from deerflow.mcp.service_pack import read_pack_picture
from deerflow.spaces.contract import PrincipalRef
from deerflow.utils.file_io import await_drained

router = APIRouter()
Scope = Literal["personal", "company"]


class SignInRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Scope
    return_to: str = "/workspace"


class SwitchingSignInRequest(SignInRequest):
    switch_on: SkipJsonSchema[bool] = False


def _sign_in_request() -> type[SignInRequest]:
    """While the gate is closed the body is the released one, and refuses the wish as any unknown field."""
    return SwitchingSignInRequest if first_page.FIRST_PAGE_READY else SignInRequest


class SignInWithChoice(_sign_in_request()):
    """A choice for the company's account, or the synth a person's own is for. Without either it is the ordinary request."""

    choice: Literal["with", "without"] | None = None
    synth: str | None = Field(default=None, pattern=r"^[0-9A-Za-z_-]{1,32}$")

    @model_validator(mode="after")
    def _each_where_it_belongs(self):
        sent = self.model_fields_set
        if "synth" in sent and (self.synth is None or self.scope != "personal"):
            raise ValueError("Only a person's own account is for a synth.")
        if "choice" in sent and (self.choice is None or self.scope != "company" and self.synth is None):
            raise ValueError("Only the company's connection, or one for a synth, has a choice.")
        return self


class _RouteOnceOpen(OnceOpen, APIRoute):
    pass


async def _caller(request):
    # The installation router also uses this session-only gate for its setup routes.
    from app.gateway.routers.connections import connection_caller

    user = await connection_caller(request)
    return str(user.id), await is_admin_user(request)


async def _slack_side(request):
    from app.gateway.routers.slack_app import slack_side

    return await slack_side(request)


@router.get("/callback")
async def return_from_service(request: Request):
    user = None if request.headers.get("authorization") is not None else await get_optional_user_from_request(request)
    service = getattr(request.app.state, "connection_service", None)
    if user is None:
        location = "/login?next=%2Fworkspace%3Fconnection_return%3Dinvalid"
    elif service is None:
        location = "/workspace?connection_return=invalid"
    else:
        parameters = {key: request.query_params[key] for key in ("code", "state", "error", "error_description", "iss") if key in request.query_params}
        try:
            agents = getattr(request.app.state, "agent_instances", None)
            location = await callback(service, user=str(user.id), administrator=await is_admin_user(request), parameters=parameters, slack=partial(_slack_side, request), agents=agents)
        except ConnectionRefusal as exc:
            # The state cannot be trusted or marked seen if its database went offline.
            if exc.reason != "sign-in-unavailable":
                raise
            location = "/workspace?connection_return=invalid"
    return RedirectResponse(location, status_code=303, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.get("")
async def list_connections(request: Request, response: Response, returned: str | None = None):
    user, administrator = await _caller(request)
    response.headers["Cache-Control"] = "private, no-store"
    service = getattr(request.app.state, "connection_service", None)
    if service is None:
        result = {
            "sign_in": False,
            "reason": "no-database",
            "administrator": administrator,
            "return_address": None,
            "returned": None,
            "services": [],
            "categories": [],
        }
        if administrator:
            result["catalogue"] = current_service_catalog().catalogue_state
        return result
    result = await await_drained(asyncio.to_thread(read_connections, service, user, administrator, returned=returned == "1"))
    if result["returned"] and "synth_id" in result["returned"]:
        result["returned"]["synth"] = await _synth_of(request, user, result["returned"].pop("synth_id"))
    return result


async def _synth_of(request, user, synth_id):
    """The synth a sign-in was for, as long as the person may still use it; nothing otherwise, whether it exists or not."""
    agents = getattr(request.app.state, "agent_instances", None)
    if agents is None:
        return None
    try:
        synth = await agents.get(actor=PrincipalRef("human", user), instance_id=synth_id)
    except (AgentDenied, AgentConflict):
        return None
    return {"id": synth.id, "name": synth.name}


@router.get("/{service_id:path}/picture")
async def service_picture(service_id: str, request: Request):
    await _caller(request)
    service = getattr(request.app.state, "connection_service", None)
    picture = service.catalog.picture(service_id) if service is not None else None
    data = await await_drained(asyncio.to_thread(read_pack_picture, picture)) if picture else None
    if data is None:
        raise HTTPException(404, "Picture not found")
    return Response(
        data,
        media_type=picture.media_type,
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cross-Origin-Resource-Policy": "same-origin",
        },
    )


async def start_sign_in_with_choice(service_id: str, body: SignInWithChoice, request: Request, response: Response):
    return await start_sign_in(service_id, body, request, response)


# Before the ordinary one, which it stands in for once it is open.
router.add_api_route("/{service_id}/sign-in", start_sign_in_with_choice, methods=["POST"], include_in_schema=False, route_class_override=_RouteOnceOpen)


@router.post("/{service_id}/sign-in")
async def start_sign_in(service_id: str, body: _sign_in_request(), request: Request, response: Response):
    user, administrator = await _caller(request)
    service = getattr(request.app.state, "connection_service", None)
    if service is None:
        raise unavailable("no-database")
    response.headers["Cache-Control"] = "private, no-store"
    if service.reason:
        raise unavailable(service.reason)
    product = await asyncio.to_thread(lambda: get_product(get_config()).name)
    # Only the bodies that are read once their gates are open have these.
    extra = {"choice": getattr(body, "choice", None), "switch_on": getattr(body, "switch_on", False), "synth": getattr(body, "synth", None)}
    return {"authorize_url": await start(service, service_id, scope=body.scope, user=user, administrator=administrator, return_to=body.return_to, product=product, **extra)}


@router.delete("/{service_id}")
async def disconnect_service(service_id: str, scope: Scope, request: Request):
    user, administrator = await _caller(request)
    service = getattr(request.app.state, "connection_service", None)
    if service is None:
        raise unavailable("no-database")
    return {"revoked": await disconnect(service, service_id, scope=scope, user=user, administrator=administrator)}
