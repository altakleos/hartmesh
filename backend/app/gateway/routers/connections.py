"""Session-scoped configuration of services from the installation's service catalogue."""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool

from app.connections.store import unavailable
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.deps import get_current_user_from_request, is_admin_user
from app.gateway.once_open import OnceOpen
from app.gateway.persistent_writes import run_drained_write
from deerflow.agent_instances.company import NotAdministrator
from deerflow.agent_instances.contract import Refusal
from deerflow.config import synth_start


class ConnectionRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request):
            try:
                response = await original(request)
            except RequestValidationError:
                # Default request-validation responses can include the submitted credentials.
                raise HTTPException(422, "Invalid connection settings.") from None
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return handler


router = APIRouter(prefix="/api/connections", tags=["connections"], route_class=ConnectionRoute)


class SwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


class ClientRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_id: str = Field(min_length=1, max_length=255)
    client_secret: SecretStr | None = Field(default=None, min_length=1, max_length=1000)


class AppRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    use: Literal["provider", "own"]


class PrivateAccountsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allowed: StrictBool


class CompanyChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    choice: Literal["with", "without"]


async def connection_caller(request: Request):
    if getattr(request.state, "auth_source", AUTH_SOURCE_SESSION) != AUTH_SOURCE_SESSION:
        raise HTTPException(401, "Sign in to manage connections.")
    return await get_current_user_from_request(request)


async def _administrator(request: Request, *, needs_host: bool = False):
    caller = await connection_caller(request)
    service = getattr(request.app.state, "connection_service", None)
    if service is None:
        raise unavailable("no-database")
    if service.reason in {"no-secret", "no-database"} or (needs_host and service.reason == "no-public-host"):
        raise unavailable(service.reason)
    if not await is_admin_user(request):
        raise NotAdministrator()
    return service, str(caller.id)


@router.put("/services/{service_id}")
async def switch_service(service_id: str, body: SwitchRequest, request: Request):
    service, actor = await _administrator(request)
    return await run_drained_write("set connection service switch", service.set_enabled, (Refusal,), service_id, body.enabled, actor=actor)


@router.put("/clients/{client_key}")
async def set_client(client_key: str, body: ClientRequest, request: Request):
    service, actor = await _administrator(request, needs_host=True)
    secret = body.client_secret.get_secret_value() if body.client_secret is not None else None
    return await run_drained_write("save connection client", service.set_client, (Refusal,), client_key, body.client_id, secret, actor=actor)


@router.delete("/clients/{client_key}", status_code=204)
async def clear_client(client_key: str, request: Request, kept: bool = False):
    """``kept``: remove the company's own app only as an old one, and not if it came back into use meanwhile."""
    service, _ = await _administrator(request)
    await run_drained_write("clear connection client", service.clear_client, (Refusal,), client_key, **({"kept": True} if kept else {}))
    return Response(status_code=204)


@router.put("/clients/{client_key}/app")
async def choose_app(client_key: str, body: AppRequest, request: Request):
    from app.connections.app_choice import use_app

    service, actor = await _administrator(request, needs_host=True)
    return await use_app(service, client_key, body.use, actor)


@router.put("/clients/{client_key}/private-accounts")
async def set_private_accounts(client_key: str, body: PrivateAccountsRequest, request: Request):
    service, actor = await _administrator(request)
    return await run_drained_write("set private accounts switch", service.set_private_accounts, (Refusal,), client_key, body.allowed, actor)


def _named_choice(request):
    """What everybody may do with the company's account, beside the body: a service names the fields of its key itself."""
    named = request.query_params.getlist("choice") if synth_start.SYNTH_START_READY else []
    if len(named) > 1 or not {"with", "without"}.issuperset(named):
        raise HTTPException(422, "Invalid connection fields.")
    return named[0] if named else None


@router.put("/{service_id}/key")
async def save_company_key(service_id: str, body: dict[str, Annotated[str, Field(strict=True, min_length=1, max_length=2000)]], request: Request):
    from app.connections.probes import InvalidConnectionFields, put_key

    service, actor = await _administrator(request)
    try:
        # Read here, not declared: a declared parameter would refuse values that are ignored while the gate is closed.
        return await put_key(service, service_id, actor, body, choice=_named_choice(request), switch_on=request.query_params.get("switch_on") == "true")
    except InvalidConnectionFields:
        raise HTTPException(422, "Invalid connection fields.") from None


class _RouteOnceOpen(OnceOpen, ConnectionRoute):
    pass


async def choose_for_company(service_id: str, body: CompanyChoice, request: Request):
    from app.connections.company_choice import set_company_choice

    service, actor = await _administrator(request)
    return await run_drained_write("save company connection choice", set_company_choice, (Refusal,), service, service_id, body.choice, actor)


router.add_api_route("/{service_id}/choice", choose_for_company, methods=["PUT"], include_in_schema=False, route_class_override=_RouteOnceOpen)


@router.post("/{service_id}/check")
async def check_service_connection(service_id: str, scope: Literal["personal", "company"], request: Request):
    from app.connections.probes import check

    caller = await connection_caller(request)
    service = getattr(request.app.state, "connection_service", None)
    if service is None or service.reason in {"no-secret", "no-database"}:
        raise unavailable(service.reason if service else "no-database")
    if scope == "company" and not await is_admin_user(request):
        raise NotAdministrator()
    return await check(service, service_id, scope, str(caller.id))
