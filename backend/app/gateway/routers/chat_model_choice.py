"""The signed-in person's own model and thinking time: for one chat, and for new chats.

Nobody reads or changes anybody else's, administrators neither. ``model_name``
null means the default model, ``mode`` null the usual thinking time. Closed
with everything else in ``where_text_goes.WHERE_TEXT_GOES_READY``: until then
none of the paths is there. Rules: ``backend/docs/CHAT_MODEL_CHOICE.md``.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED, AUTH_SOURCE_INTERNAL, AUTH_SOURCE_SESSION
from app.gateway.authz import require_permission
from app.gateway.internal_auth import get_trusted_internal_owner_user_id
from app.gateway.routers.where_text_goes import _OnceReady
from deerflow.config import where_text_goes
from deerflow.persistence.thread_model_choices import MAX_MODEL_NAME, NOTHING, USUAL_MODE, Choice, ThreadModelChoices
from deerflow.runtime.user_context import get_effective_user_id
from deerflow.utils.thread_id import ThreadId


async def _by_a_person(request: Request, response: Response) -> None:
    """In the browser, or with a chat app's command."""
    if getattr(request.state, "auth_source", None) != AUTH_SOURCE_INTERNAL:
        await _in_a_browser(request)
    response.headers["Cache-Control"] = "no-store"


async def _in_a_browser(request: Request) -> None:
    if getattr(request.state, "auth_source", None) not in (AUTH_SOURCE_SESSION, AUTH_SOURCE_AUTH_DISABLED):
        raise HTTPException(403, "This endpoint requires interactive session authentication")


router = APIRouter(tags=["chat-model-choice"], route_class=_OnceReady, include_in_schema=where_text_goes.WHERE_TEXT_GOES_READY, dependencies=[Depends(_by_a_person)])
_BROWSER = [Depends(_in_a_browser)]


def _printable(name: str) -> str:
    if not name.isprintable() or not name.strip():
        raise ValueError("expected the name of a model")
    return name


class ModelChoice(BaseModel):
    """Both are required, so that leaving one out never empties it."""

    model_config = ConfigDict(extra="forbid", strict=True)
    model_name: Annotated[str, Field(max_length=MAX_MODEL_NAME), AfterValidator(_printable)] | None
    mode: Literal["flash", "thinking", "pro", "ultra"] | None

    def choice(self) -> Choice:
        return Choice(self.model_name, None if self.mode == USUAL_MODE else self.mode)


class KeptModelChoice(BaseModel):
    model_name: str | None = None
    mode: str | None = None
    # False: the person was never asked. True with neither: the default and the usual one hold.
    kept: bool
    # For a chat: they have not written in it yet, so what new chats start with holds.
    begins: Literal[True] | None = Field(default=None, exclude_if=lambda value: value is None)

    @classmethod
    def of(cls, choice: Choice | None) -> "KeptModelChoice":
        return cls(**(choice or NOTHING)._asdict(), kept=choice is not None)


class FromBrowser(BaseModel):
    """What a browser of the release before kept by itself."""

    model_config = ConfigDict(extra="forbid", strict=True)
    # Models by chat. Whatever is no chat of the person's is dropped.
    chats: dict[str, str] = Field(max_length=20_000)
    # What it sent where a chat had none, and what new chats start with.
    general: ModelChoice
    new_chats: ModelChoice


def _choices(request: Request) -> ThreadModelChoices:
    found = getattr(request.app.state, "thread_model_choices", None)
    if found is None:
        raise HTTPException(503, "Choices of a model are not kept on this deployment")
    return found


def _person(request: Request) -> str:
    # A chat app speaks for whoever is connected to it, as its messages do.
    return get_trusted_internal_owner_user_id(request) or str(get_effective_user_id())


@router.get("/api/threads/{thread_id}/model-choice", response_model=KeptModelChoice)
@require_permission("threads", "read", owner_check=True, require_existing=True)
async def model_choice(thread_id: ThreadId, request: Request) -> KeptModelChoice:
    choice, begins = await _choices(request).holding(thread_id, _person(request))
    return KeptModelChoice(kept=False, begins=True) if begins else KeptModelChoice.of(choice)


@router.put("/api/threads/{thread_id}/model-choice", response_model=KeptModelChoice)
@require_permission("threads", "read", owner_check=True, require_existing=True)
async def keep_model_choice(thread_id: ThreadId, body: ModelChoice, request: Request) -> KeptModelChoice:
    # Reading is enough: it is the reader's own, and nobody else in the chat notices.
    if not await _choices(request).keep(thread_id, _person(request), body.choice()):
        raise HTTPException(404, f"Thread {thread_id} not found")
    return KeptModelChoice.of(body.choice())


@router.get("/api/model-choices/new-chats", response_model=KeptModelChoice, dependencies=_BROWSER)
async def model_choice_for_new_chats(request: Request) -> KeptModelChoice:
    return KeptModelChoice.of(await _choices(request).for_new_chats(_person(request)))


@router.put("/api/model-choices/new-chats", response_model=KeptModelChoice, dependencies=_BROWSER)
async def keep_model_choice_for_new_chats(body: ModelChoice, request: Request) -> KeptModelChoice:
    if not await _choices(request).keep_for_new_chats(_person(request), body.choice()):
        raise HTTPException(503, "Settings are kept for accounts only")
    return KeptModelChoice.of(body.choice())


@router.post("/api/model-choices/from-browser", status_code=204, response_class=Response, dependencies=_BROWSER)
async def take_over_from_browser(body: FromBrowser, request: Request) -> Response:
    """Fill in, once for each browser, what this one kept; nothing that is here changes."""
    from app.gateway.deps import get_thread_store
    from app.gateway.unowned_chats import may_use

    choices, person, threads = _choices(request), _person(request), get_thread_store(request)
    chats, to_ask = await choices.chats_of(person, body.chats)
    for thread_id in sorted(to_ask):
        if await may_use(request, threads, thread_id, [person], require_existing=True):
            chats.add(thread_id)
    own = {thread_id: name for thread_id, name in body.chats.items() if name.isprintable()}
    await choices.hand_over(person, chats, own=own, general=body.general.choice(), new_chats=body.new_chats.choice())
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
