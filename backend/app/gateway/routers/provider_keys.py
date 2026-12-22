"""Model provider catalogue, and clearing a credential an upgrade left behind.

Search and model keys are managed under ``/api/ai-models/web-search`` and
``/api/company-model-keys``. The earlier list, history, write and test
answer ``409 moved`` without reading what was sent.
An administrator's interactive session only, as for adding a person.
"""

from __future__ import annotations

from typing import Any, Never

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.gateway.deps import require_admin_user
from app.gateway.provider_keys.service import MOVED, ProviderKeysRefused
from app.gateway.routers.auth import require_session_source

# Every route, reads included: an administrator's personal access token carries no admin capability.
router = APIRouter(prefix="/api/provider-keys", tags=["provider-keys"], dependencies=[Depends(require_session_source)])

_ADMIN_DETAIL = "Only an administrator manages provider keys"
_NOT_AVAILABLE = "This deployment does not manage provider keys in the product; its provider keys are set where it is deployed"


def _refuse(code: str, message: str, status: int = 409) -> Never:
    raise HTTPException(status, detail={"code": code, "message": message}, headers={"Cache-Control": "no-store"}) from None


@router.get("", include_in_schema=False)
@router.get("/events", include_in_schema=False)
@router.put("/{provider}", include_in_schema=False)
@router.post("/{provider}/test", include_in_schema=False)
async def retired(request: Request) -> None:
    """A page still open from an earlier release is told where keys are managed now."""
    await require_admin_user(request, detail=_ADMIN_DETAIL)
    _refuse("moved", MOVED)


@router.delete("/{provider}")
async def delete_provider_key(provider: str, request: Request, response: Response) -> dict[str, Any]:
    """Clear only a credential the upgrade left in the original store."""
    admin = await require_admin_user(request, detail=_ADMIN_DETAIL)
    service = getattr(request.app.state, "provider_keys", None)
    if service is None:
        _refuse("not_available", _NOT_AVAILABLE)
    try:
        result = await service.remove(provider, actor_id=str(admin.id), actor_email=getattr(admin, "email", None))
    except ProviderKeysRefused as refusal:
        _refuse(refusal.code, refusal.message, refusal.status)
    if result["action"] == "none":
        _refuse("moved", MOVED)
    if search := getattr(request.app.state, "search_service", None):
        await search.release(result["provider"]["variable"])
    response.headers["Cache-Control"] = "no-store"
    return result


def _catalog(request: Request):
    service = getattr(request.app.state, "connection_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Provider catalogue unavailable")
    return service.model_providers


@router.get("/catalog")
async def provider_catalog(request: Request, response: Response):
    await require_admin_user(request, detail=_ADMIN_DETAIL)
    response.headers["Cache-Control"] = "private, no-store"
    return {"providers": list(_catalog(request).public(only_offered=True))}


@router.get("/catalog/{identifier}/picture")
async def provider_picture(request: Request, identifier: str):
    await require_admin_user(request, detail=_ADMIN_DETAIL)
    return await _picture_response(_catalog(request).pictures.get(identifier))


@router.get("/catalog/makers/{identifier}/picture")
async def maker_picture(request: Request, identifier: str):
    await require_admin_user(request, detail=_ADMIN_DETAIL)
    return await _picture_response(_catalog(request).maker_pictures.get(identifier))


async def _picture_response(picture):
    import asyncio

    from deerflow.mcp.service_pack import read_pack_picture

    data = await asyncio.to_thread(read_pack_picture, picture) if picture else None
    if not data:
        raise HTTPException(status_code=404, detail="Picture unavailable")
    return Response(content=data, media_type=picture.media_type, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
