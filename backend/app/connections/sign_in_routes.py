"""Browser routes for connecting one signed-in person's or the company's account."""

import asyncio
from typing import Literal

from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict

from app.connections.accounts import disconnect, read_connections
from app.connections.sign_in import callback, start
from app.connections.store import ConnectionRefusal, unavailable
from app.gateway.deps import get_config, get_optional_user_from_request, is_admin_user
from app.gateway.routers.product import get_product
from deerflow.utils.file_io import await_drained

router = APIRouter()
Scope = Literal["personal", "company"]


class SignInRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Scope
    return_to: str = "/workspace"


async def _caller(request):
    # The installation router also uses this session-only gate for its setup routes.
    from app.gateway.routers.connections import connection_caller

    user = await connection_caller(request)
    return str(user.id), await is_admin_user(request)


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
            location = await callback(service, user=str(user.id), administrator=await is_admin_user(request), parameters=parameters)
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
        return {"sign_in": False, "reason": "no-database", "administrator": administrator, "return_address": None, "returned": None, "services": []}
    return await await_drained(asyncio.to_thread(read_connections, service, user, administrator, returned=returned == "1"))


@router.post("/{service_id}/sign-in")
async def start_sign_in(service_id: str, body: SignInRequest, request: Request, response: Response):
    user, administrator = await _caller(request)
    service = getattr(request.app.state, "connection_service", None)
    if service is None:
        raise unavailable("no-database")
    response.headers["Cache-Control"] = "private, no-store"
    if service.reason:
        raise unavailable(service.reason)
    product = await asyncio.to_thread(lambda: get_product(get_config()).name)
    return {"authorize_url": await start(service, service_id, scope=body.scope, user=user, administrator=administrator, return_to=body.return_to, product=product)}


@router.delete("/{service_id}")
async def disconnect_service(service_id: str, scope: Scope, request: Request):
    user, administrator = await _caller(request)
    service = getattr(request.app.state, "connection_service", None)
    if service is None:
        raise unavailable("no-database")
    return {"revoked": await disconnect(service, service_id, scope=scope, user=user, administrator=administrator)}
