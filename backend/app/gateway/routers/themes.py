"""Read the installation's theme snapshot with a browser session."""

import hashlib

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.deps import get_current_user_from_request
from deerflow.mcp.theme_pack import ThemePack

router = APIRouter(prefix="/api/v1/themes", tags=["themes"])
_NOSNIFF = {"X-Content-Type-Options": "nosniff"}
_EMPTY = ThemePack("unset")


def json_response(payload, condition):
    response = JSONResponse(payload)
    tag = '"' + hashlib.sha256(response.body).hexdigest() + '"'
    headers = {**_NOSNIFF, "Cache-Control": "private, no-cache", "ETag": tag}
    if any(token.strip().removeprefix("W/") in ("*", tag) for token in condition.split(",")):
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return response


async def _snapshot(request):
    await get_current_user_from_request(request)
    if getattr(request.state, "auth_source", None) != AUTH_SOURCE_SESSION:
        raise HTTPException(403, "A browser session is required.")
    return getattr(getattr(request.app.state, "connection_service", None), "themes", _EMPTY)


@router.get("")
async def catalogue(request: Request):
    snapshot = await _snapshot(request)
    return json_response(snapshot.index, request.headers.get("if-none-match", ""))


@router.get("/{key:path}")
async def asset(request: Request, key: str):
    snapshot = await _snapshot(request)
    record = snapshot.records.get(snapshot.default if key == "default" else key)
    if record is not None:
        return json_response(record, request.headers.get("if-none-match", ""))
    if key.startswith("fonts/") and key.endswith(".woff2"):
        data = snapshot.fonts.get(key[6:-6])
        if data is not None:
            return Response(
                data, media_type="font/woff2", headers={**_NOSNIFF, "Cache-Control": "private, max-age=31536000, immutable", "Cross-Origin-Resource-Policy": "same-origin", "Content-Security-Policy": "default-src 'none'; sandbox"}
            )
    return Response(status_code=404, headers={**_NOSNIFF, "Cache-Control": "no-store"})
