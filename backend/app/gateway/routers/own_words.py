"""Writes a new synth's instructions from its creator's words. No row is written, and no log quotes them."""

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.gateway.authz import _is_internal_caller, authorize_model_use, require_permission
from app.gateway.deps import get_config, get_current_user_from_request
from app.gateway.once_open import OnceOpen
from app.gateway.routers.input_polish import _is_length_capped
from app.gateway.routers.spaces import StrictRequest
from app.gateway.services import NO_MODEL_DETAIL, until_client_leaves
from deerflow.agent_instances import own_words
from deerflow.config.agents_api_config import get_agents_api_config
from deerflow.config.app_config import AppConfig
from deerflow.mcp.service_catalog import current_service_catalog
from deerflow.models import offered_or_default
from deerflow.models.call_failures import UNANSWERED, failure_class, log_failed_call, provider_named, row_provider
from deerflow.utils.file_io import run_file_io
from deerflow.utils.oneshot_llm import run_oneshot_llm_detailed

logger = logging.getLogger(__name__)

#: For both tries together.
SECONDS = 45
#: Failures that the next try meets again. A person reads what a chat says then, as with too many requests (429).
_LASTING = frozenset({"limit_reached", "key_refused", "no_longer_offered"})


def _refused(status: int, detail: str, reason: str, **more: int) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": detail, "reason": reason, **more})


def _not_written() -> JSONResponse:
    return _refused(503, "Its instructions could not be written.", "not-written")


class _Route(OnceOpen, APIRoute):
    pass


router = APIRouter(prefix="/api/agent-instances", tags=["agent-instances"], route_class=_Route)


class OwnWords(StrictRequest):
    text: str
    # The last answer was a question, so this one is none.
    asked: bool = False


async def _may_use(request: Request, config: AppConfig, model_name: str | None) -> bool:
    user = await get_current_user_from_request(request)
    try:
        await asyncio.to_thread(authorize_model_use, user, model_name, is_internal=_is_internal_caller(request, user), app_config=config)
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        return False
    return True


async def own_words_state(request: Request, config: AppConfig) -> dict:
    """What the page that creates a synth needs to know before it offers the box."""
    settings = config.synth_instructions
    if not settings.enabled:
        return {"state": "off"}
    if not config.models:
        return {"state": "no-model"}
    model_name = offered_or_default(config, settings.model_name)
    if not await _may_use(request, config, model_name):
        return {"state": "not-allowed"}
    if not config.answers(model_name or config.models[0].name):
        # Every key that reaches it is refused or used up.
        return {"state": "no-model"}
    return {"state": "ready", "longest": settings.max_chars}


@router.post("/instructions", include_in_schema=False)
@require_permission("agents", "write")
async def write_instructions(body: OwnWords, request: Request, config: AppConfig = Depends(get_config)):
    if not (await run_file_io(get_agents_api_config)).enabled:
        raise HTTPException(403, "Agent management API is disabled")
    settings = config.synth_instructions
    if not settings.enabled:
        return _refused(404, "Writing instructions is disabled", "off")
    words = body.text.strip()
    if not words:
        raise HTTPException(400, "Words are required")
    if len(words) > settings.max_chars:
        return _refused(400, f"The words exceed {settings.max_chars} characters", "too-long", longest=settings.max_chars)
    if not config.models:
        return _refused(409, NO_MODEL_DETAIL["message"], "no-model")
    model_name = offered_or_default(config, settings.model_name)
    if not await _may_use(request, config, model_name):
        return _refused(403, "You can't use the AI model for this.", "not-allowed")

    async def ask(rules: str, given: str) -> str:
        result = await run_oneshot_llm_detailed(system_instruction=rules, user_content=given, run_name="synth_instructions", app_config=config, model_name=model_name, client_retries=False)
        if _is_length_capped(result.message):
            raise own_words.Fault("cut off")
        return result.text

    async def written():
        async with asyncio.timeout(SECONDS):
            services = {entry.id: entry.name for entry in current_service_catalog().entries()}
            return await own_words.write(ask, words, asked=body.asked, services=services)

    try:
        answer = await until_client_leaves(request, written())
    except own_words.Fault as fault:
        logger.warning("A synth's instructions were not written: %s", fault)
        return _not_written()
    except TimeoutError:
        logger.warning("A synth's instructions were not written within %s seconds", SECONDS)
        return _not_written()
    except Exception as exc:
        # By its status and code alone, and with no traceback: either could quote the words or the call's key.
        log_failed_call(logger, logging.ERROR, "A synth's instructions were not written", exc, traceback=False)
        cls, status = failure_class(exc, provider_named(row_provider(config, model_name or config.models[0].name)))
        return _refused(503, UNANSWERED, "no-answer") if cls in _LASTING or status == 429 else _not_written()
    return answer if answer is not None else Response(status_code=499)
