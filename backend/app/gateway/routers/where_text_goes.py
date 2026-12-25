"""``GET /api/where-text-goes`` and ``GET /api/who-can-see`` for each signed-in person, and an administrator's answer per model.

Closed until ``where_text_goes.WHERE_TEXT_GOES_READY``: until then no
path is there. ``language`` is the reader's; the names of places and the notes
come in it. Kept by no cache (``company_model_keys.PrivateResponses``).
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.routing import APIRoute
from starlette.routing import Match

from app.gateway import where_text_goes as answers
from app.gateway import who_can_see_here
from app.gateway.deps import is_admin_user
from app.gateway.routers import ai_models
from app.gateway.routers.auth import require_session_source
from app.gateway.routers.company_model_keys import WHERE_TEXT_GOES, WHO_CAN_SEE
from app.gateway.who_can_see_here import searches_here
from deerflow.config import where_text_goes
from deerflow.config.app_config import get_app_config
from deerflow.config.place_names import language_of
from deerflow.utils.file_io import run_file_io


class _OnceReady(APIRoute):
    def matches(self, scope):
        return super().matches(scope) if where_text_goes.WHERE_TEXT_GOES_READY else (Match.NONE, {})


router = APIRouter(tags=["where-text-goes"], route_class=_OnceReady, include_in_schema=where_text_goes.WHERE_TEXT_GOES_READY)


def _build(request: Request, language: str | None, build) -> dict:
    """In a worker thread: the configuration, the identity and the names of places are read from files."""
    config = get_app_config()
    catalog = answers.catalog_of(request.app, config)
    try:
        provider = answers.provider_name(config)
    except ValueError:
        # Without the provider's name nobody can say what a person may not read.
        raise HTTPException(503, "Service identity unavailable") from None
    return build(config, catalog, searches_here(request.app, config), language=language_of(language), provider=provider)


@router.get(WHERE_TEXT_GOES, dependencies=[Depends(require_session_source)])
async def where_text_goes_here(request: Request, language: str | None = None):
    return await run_file_io(_build, request, language, answers.for_a_person)


@router.get(ai_models.PREFIX + "/where-text-goes", dependencies=[Depends(require_session_source), Depends(ai_models._admin)])
async def where_each_models_text_goes(request: Request, language: str | None = None):
    return await run_file_io(_build, request, language, answers.for_an_administrator)


@router.get(WHO_CAN_SEE, dependencies=[Depends(require_session_source)])
async def who_can_see(request: Request, language: str | None = None):
    """The page "Who can see what", in words, as this person reads it now."""
    config = await run_file_io(get_app_config)
    user = getattr(request.state, "user", None)
    reader = {"user_id": str(user.id) if user is not None else None, "listens": who_can_see_here.server_listens(request, config)}
    try:
        return {"parts": await who_can_see_here.parts(request.app, administrator=await is_admin_user(request), language=language_of(language), **reader)}
    except ValueError:
        raise HTTPException(503, "Service identity unavailable") from None
