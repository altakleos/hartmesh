"""Persistent instance management; request metadata never authenticates agents."""

import asyncio
import logging
from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import AfterValidator, AwareDatetime, Field, model_validator
from pydantic_core import PydanticKnownError, core_schema

from app.gateway.agent_discovery import view, views
from app.gateway.agent_sharing import stop_work_of
from app.gateway.auth.people import UserIdentifier
from app.gateway.authz import require_permission
from app.gateway.large_json import checked, described, large_json
from app.gateway.once_open import OnceOpen
from app.gateway.refusals import SynthUnavailable, unavailable_response
from app.gateway.routers.features import DescribedOnceOpen
from app.gateway.routers.memory import FREE_TEXT, MemoryResponse, _page_mark, _unreadable_503, memory_full, memory_too_large, page_answer, written_json
from app.gateway.routers.spaces import StrictRequest, _actor, _http_error
from app.gateway.storable_text import storable_text
from deerflow.access import synths as agent_access
from deerflow.agent_instances import jobs
from deerflow.agent_instances.brief import BRIEF_MAX, brief_revision, document_of, validated_settings
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, Refusal
from deerflow.agent_instances.memory import run_memory_call
from deerflow.agent_instances.service import AgentInstances
from deerflow.agent_instances.sharing import change_many, change_person, people_of
from deerflow.agents.memory import reach
from deerflow.agents.memory.manager import MemoryConflictError, MemoryCorruptionError, MemoryFull, MemoryManagerError, MemoryReadError, MemoryTooLarge
from deerflow.agents.memory.pages import seen_by
from deerflow.config import synth_start
from deerflow.config.agents_api_config import get_agents_api_config
from deerflow.config.job_catalog import MAX_NEEDS, read_job_text
from deerflow.config.pack_list import Fault
from deerflow.persistence.memory_item_fields import for_owner
from deerflow.spaces.contract import PrincipalRef, SpaceConflict, SpaceDenied
from deerflow.spaces.filesystem import FilesystemUnavailable
from deerflow.utils.file_io import await_drained, run_file_io
from deerflow.utils.thread_id import ThreadId


class InstanceRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def admitted(request):
            try:
                return await handler(request)
            except Refusal:
                # Its reason is the answer, also where the harness treats it as a denial.
                raise
            except (AgentDenied, SynthUnavailable):
                return unavailable_response()
            except AgentConflict as exc:
                if exc.reason:
                    return JSONResponse(status_code=409, content={"detail": str(exc), "reason": exc.reason})
                raise HTTPException(409, str(exc)) from None
            except MemoryConflictError:
                raise HTTPException(409, "Instance memory changed; reload before retrying") from None
            except MemoryCorruptionError:
                raise HTTPException(500, "Instance memory data is invalid") from None
            except MemoryFull as exc:
                raise memory_full(exc.limit) from None
            except MemoryTooLarge as exc:
                raise memory_too_large(exc.limit) from None
            except FileNotFoundError:
                raise HTTPException(404, "Agent definition is unavailable") from None
            except NotImplementedError as exc:
                raise HTTPException(501, str(exc)) from None
            except (SpaceDenied, SpaceConflict, FilesystemUnavailable, ValueError, OSError) as exc:
                raise _http_error(exc) from None

        return admitted


_FREE_TEXT = (*FREE_TEXT, "description")
router = APIRouter(prefix="/api/agent-instances", tags=["agent-instances"], route_class=InstanceRoute, dependencies=[Depends(storable_text(*_FREE_TEXT))])
logger = logging.getLogger(__name__)


async def _service(request: Request) -> AgentInstances:
    if not (await run_file_io(get_agents_api_config)).enabled:
        raise HTTPException(403, "Agent management API is disabled")
    service = getattr(request.app.state, "agent_instances", None)
    if not isinstance(service, AgentInstances):
        raise HTTPException(501, "Persistent instances require qualified Storage Spaces and a durable database")
    return service


async def _require_ready(request, service, instance_id=None):
    if service.execution_probe is not None:
        from app.gateway.storage_spaces import require_execution

        await require_execution(request.app, instance_id)


async def _lifecycle_ready(service, instance_id, *, allow_unverified=False):
    if service.execution_probe is not None:
        from deerflow.agent_instances.contract import ExecutionUnavailable

        state = await service.execution_probe(instance_id)
        if state.execution == "unavailable" and not (allow_unverified and state.reason == "space-unverified"):
            raise ExecutionUnavailable(state.reason)


def _checked_settings(sent: dict) -> dict:
    validated_settings(sent)
    return sent


# A NUL is the one character the database cannot hold.
Brief = Annotated[str, Field(max_length=BRIEF_MAX, pattern=r"^[^\x00]*$")]
Settings = Annotated[dict, AfterValidator(_checked_settings)]


def _own_words(text: str) -> str:
    try:
        # Braces are the person's own here, not a placeholder.
        return read_job_text(text, "text", 60, wished=text)
    except Fault as fault:
        raise ValueError(str(fault)) from None


class _OnceOpen(DescribedOnceOpen):
    """A field of this type that is refused as an unknown one while ``synth_start`` is closed.

    The field itself is annotated ``Any``: FastAPI describes every model it finds in an annotation.
    """

    def __init__(self, type_):
        super().__init__(lambda: synth_start.SYNTH_START_READY)
        self.type = type_

    def __get_pydantic_core_schema__(self, _source, handler):
        return core_schema.no_info_before_validator_function(self._known, handler(self.type))

    def _known(self, value):
        if not self.is_open():
            raise PydanticKnownError("extra_forbidden")
        return value


OwnWords = Annotated[str, AfterValidator(_own_words)]
JobId = Annotated[str, Field(pattern=r"^[a-z0-9-]{1,40}$")]


class ReadJob(StrictRequest):
    """A job of the list, and the ``digest`` it had when the person read it. The server takes its texts from its own list."""

    id: JobId
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class NeededFile(StrictRequest):
    file: OwnWords
    use: Literal["message", "library"] = Field(alias="for")


class NeededService(StrictRequest):
    service: JobId


class NeededTime(StrictRequest):
    time: OwnWords


class CreateInstance(StrictRequest):
    creation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    name: str = Field(min_length=1, max_length=128)
    # Chosen once, by the person: no default chooses for them, and no other route writes it.
    sharing: Literal["private", "shared"]
    brief: Brief
    settings: Settings = Field(default_factory=dict)
    # A job of the list, or what the person's own words named.
    job: Annotated[Any, _OnceOpen(ReadJob | None)] = None
    needs: Annotated[Any, _OnceOpen(Annotated[list[NeededFile | NeededService | NeededTime], Field(max_length=MAX_NEEDS)] | None)] = None

    # The caller's private synth that this one is a shared copy of.
    copy_of: Annotated[Any, _OnceOpen(Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")] | None)] = None

    @model_validator(mode="after")
    def a_copy_is_shared_and_brings_its_needs(self):
        if self.copy_of is not None and (self.sharing != "shared" or self.job is not None or self.needs is not None):
            raise ValueError("a copy is shared, and its needs are those of the synth it is made from")
        return self

    @model_validator(mode="after")
    def needs_are_those_of_the_job(self):
        if self.job is not None and self.needs is not None:
            raise ValueError("needs go with the person's own words; a job brings its own")
        return self


class RenameInstance(StrictRequest):
    generation: int = Field(ge=1, le=2**31 - 1)
    name: str = Field(min_length=1, max_length=128)


class CreateConversation(StrictRequest):
    creation_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class AddParticipant(StrictRequest):
    user_id: UserIdentifier = Field(min_length=1, max_length=128)


class LeaveConversation(StrictRequest):
    pass


@router.get("/roles")
@require_permission("agents", "read")
async def list_roles(request: Request):
    from deerflow.agent_instances.roles import role_templates, roles_and_jobs

    if not (await run_file_io(get_agents_api_config)).enabled:
        raise HTTPException(403, "Agent management API is disabled")
    if synth_start.SYNTH_START_READY:
        from app.gateway.deps import get_config
        from app.gateway.routers.own_words import own_words_state

        return {**await run_file_io(roles_and_jobs), "own_words": await own_words_state(request, await run_file_io(get_config))}
    return {"roles": await run_file_io(role_templates)}


PersonId = Annotated[str, Field(min_length=1, max_length=128)]


class ChangeSharing(StrictRequest):
    instance_ids: list[Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]] = Field(min_length=1, max_length=100)
    add: list[PersonId] = Field(default_factory=list, max_length=50)
    remove: list[PersonId] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def each_is_named_once(self):
        people = [*self.add, *self.remove]
        if not people or len(set(people)) != len(people) or len(set(self.instance_ids)) != len(self.instance_ids):
            raise ValueError("Name people to add or to remove, and each synth and person once")
        return self


# These paths come before every route of one synth, whose id would take the word.
@router.post("/sharing")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def change_sharing(body: ChangeSharing, request: Request):
    async def removed(instance_id, user_ids):
        await stop_work_of(request.app, instance_id, user_ids)

    return {"results": await change_many(await _service(request), actor=await _actor(request), instance_ids=body.instance_ids, add=body.add, remove=body.remove, removed=removed)}


class GiveOwners(StrictRequest):
    operation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    instance_ids: list[Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]] = Field(min_length=1, max_length=100)
    owner_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:@+-]{0,127}$")


class NoticesSeen(StrictRequest):
    loaded_at: AwareDatetime = Field(strict=False)


@router.get("/company")
@require_permission("agents", "read")
async def company_synths(request: Request, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
    from deerflow.agent_instances.company import company

    service = await _service(request)
    return jsonable_encoder(await company(service, await _actor(request), limit=limit, offset=offset))


@router.post("/company/owner")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def give_company_owners(body: GiveOwners, request: Request):
    from deerflow.agent_instances.company import give_owners

    service = await _service(request)
    return {"results": await give_owners(service, await _actor(request), instance_ids=body.instance_ids, owner_id=body.owner_id, operation_id=body.operation_id)}


@router.get("/notices")
@require_permission("agents", "read")
async def synth_notices(request: Request):
    from deerflow.agent_instances.company import notices

    service = await _service(request)
    return await notices(service, await _actor(request))


@router.post("/notices/seen", status_code=204)
@require_permission("agents", "write")
@require_permission("agents", "read")
async def see_synth_notices(body: NoticesSeen, request: Request):
    from deerflow.agent_instances.company import mark_seen

    service = await _service(request)
    await mark_seen(service, await _actor(request), loaded_at=body.loaded_at)
    return Response(status_code=204)


@router.get("")
@require_permission("agents", "read")
async def list_instances(request: Request, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), relation: Literal["mine", "shared"] | None = Query(None, alias="filter"), include_provisioning: bool = False):
    service = await _service(request)
    actor = await _actor(request)
    # Before the list is read: what is shared afterwards is not on it, and stays new.
    loaded_at = datetime.now(UTC)
    instances = await service.list(actor=actor, relation=relation, limit=limit, offset=offset, include_provisioning=include_provisioning)
    return {
        "instances": await views(service, actor, instances),
        "synths": await service.counts(actor=actor),
        "unfinished": jsonable_encoder(await service.unfinished(actor=actor)),
        "loaded_at": loaded_at.isoformat(),
    }


@router.post("", status_code=201)
@require_permission("agents", "write")
@require_permission("agents", "read")
async def create_instance(body: CreateInstance, request: Request):
    service = await _service(request)
    await _require_ready(request, service)
    actor = await _actor(request)
    instance = await service.create(actor=actor, creation_id=body.creation_id, name=body.name, sharing=body.sharing, brief=body.brief, settings=body.settings, **body.model_dump(include={"job", "needs", "copy_of"}, by_alias=True))
    return await view(service, actor, instance)


@router.get("/{instance_id}")
@require_permission("agents", "read")
async def get_instance(instance_id: str, request: Request):
    from app.gateway.agent_discovery import detail

    service = await _service(request)
    actor = await _actor(request)
    instance = await service.get(actor=actor, instance_id=instance_id)
    return await detail(request.app, service, instance, actor=actor)


class ChatPage(StrictRequest):
    limit: int | None = Field(default=None, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=512)


@router.post("/{instance_id}/conversations/page")
@require_permission("agents", "read")
@require_permission("threads", "read")
async def conversation_page(instance_id: str, request: Request, body: ChatPage):
    from app.gateway.conversation_pages import page

    return await page(request, await _service(request), await _actor(request), instance_id, body)


@router.get("/{instance_id}/conversations")
@require_permission("agents", "read")
@require_permission("threads", "read")
async def list_conversations(instance_id: str, request: Request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    from app.gateway.agent_discovery import conversations

    service = await _service(request)
    actor = await _actor(request)
    instance = await service.get(actor=actor, instance_id=instance_id)
    return {"conversations": await conversations(request.app, service, instance, actor=actor, limit=limit, offset=offset)}


@router.delete("/{instance_id}", status_code=204)
@require_permission("agents", "write")
@require_permission("agents", "read")
async def remove_unfinished_instance(instance_id: str, request: Request):
    from deerflow.spaces.recovery import SpaceRecovery

    service = await _service(request)
    actor = await _actor(request)
    await service.creator_or_owner(actor=actor, instance_id=instance_id)
    home_id = await service.abandon_creation(instance_id, on_behalf_of=actor.subject_id)
    if home_id is not None:
        try:
            await SpaceRecovery(service.files).host_release(home_id)
        except Exception as exc:
            logger.warning("Unfinished agent release remains pending: cause=%s", type(exc).__name__)
    return Response(status_code=204)


@router.get("/{instance_id}/definition")
@require_permission("agents", "read")
async def adopted_definition(instance_id: str, request: Request):
    return document_of(await (await _service(request)).definition(actor=await _actor(request), instance_id=instance_id))


@router.get("/{instance_id}/connections")
@require_permission("agents", "read")
async def instance_connections(instance_id: str, request: Request):
    from deerflow.agent_instances.connections import list_connections
    from deerflow.config.app_config import agent_connections_enabled

    service = await _service(request)
    actor = await _actor(request)
    owner = agent_access.manages((await service.get(actor=actor, instance_id=instance_id)).access)
    if not await run_file_io(agent_connections_enabled):
        return {"connections": []}
    from app.gateway.deps import is_admin_user

    rows = await run_file_io(list_connections, instance_id, manager=owner, administrator=owner and await is_admin_user(request))
    if owner:
        # Name nobody whose account is gone as the person who switched a connection on.
        gone = set()
        for member_id in {row["given_by"] for row in rows if row["given_by"]}:
            try:
                await service._human(PrincipalRef("human", member_id))
            except AgentDenied:
                gone.add(member_id)
        for row in rows:
            if row["given_by"] in gone:
                row["given_by"] = None
        await service.get(actor=actor, instance_id=instance_id, owner=True)
    else:
        await service.get(actor=actor, instance_id=instance_id)
    return {"connections": rows}


class ConnectionChoice(StrictRequest):
    choice: Literal["with", "without"]


class _RouteOnceOpen(OnceOpen, InstanceRoute):
    pass


async def _change_instance_connection(request, instance_id, connection_id, *, give=True, named=None, choose=None):
    """``named``: what the synth may do once it is given. ``choose``: only change that, where it is switched on already."""
    from deerflow.agent_instances.connections import change_grant, choose_for_grant
    from deerflow.agent_instances.owner_gate import require_owner
    from deerflow.config.app_config import agent_connections_enabled
    from deerflow.persistence.service_questions.sql import ending_for_company

    service = await _service(request)
    actor = await _actor(request)
    async with service._sf() as session, session.begin():
        await service._reserve_writer(session)
        await service._human(actor, session=session)
        synth = await require_owner(session, instance_id, actor.subject_id, directory=service.directory)
        if not await run_file_io(agent_connections_enabled):
            raise AgentConflict("Connections for synths are switched off for this installation.", reason="not-available")
        if choose:
            saved = await await_drained(run_file_io(choose_for_grant, instance_id, connection_id, choose, synth_name=synth.name))
        else:
            saved = await await_drained(run_file_io(change_grant, instance_id, connection_id, actor.subject_id, give=give, choice=named))
        # The synth's row is still held, so a question that arrives meanwhile reads what was saved.
        if saved and (ending := ending_for_company(*saved, synth_id=instance_id)) is not None:
            await session.execute(ending)
    return Response(status_code=204)


@require_permission("agents", "write")
async def give_instance_connection_with_choice(instance_id: str, connection_id: str, request: Request, body: ConnectionChoice | None = None):
    return await _change_instance_connection(request, instance_id, connection_id, named=body and body.choice)


# Before the ordinary one, which it stands in for once it is open.
router.add_api_route("/{instance_id}/connections/{connection_id}", give_instance_connection_with_choice, methods=["PUT"], status_code=204, include_in_schema=False, route_class_override=_RouteOnceOpen)


@router.put("/{instance_id}/connections/{connection_id}", status_code=204)
@require_permission("agents", "write")
async def give_instance_connection(instance_id: str, connection_id: str, request: Request):
    return await _change_instance_connection(request, instance_id, connection_id, give=True)


@router.delete("/{instance_id}/connections/{connection_id}", status_code=204)
@require_permission("agents", "write")
async def remove_instance_connection(instance_id: str, connection_id: str, request: Request):
    return await _change_instance_connection(request, instance_id, connection_id, give=False)


def _card_route(method: str, path: str, **options):
    """The card of a synth's first conversation, saved by its owner and read with the synth."""

    def add(endpoint):
        router.add_api_route(f"/{{instance_id}}/job/{path}", endpoint, methods=[method], route_class_override=_RouteOnceOpen, include_in_schema=False, **options)
        return endpoint

    return add


#: A file's name or its path in the library: no control character and none that reorders the text.
GivenName = Annotated[str, Field(min_length=1, max_length=1024, pattern=r"^[^\x00-\x1f\x7f-\x9f\x{202a}-\x{202e}\x{2066}-\x{2069}]+$")]
FileNumber = Annotated[int, Path(ge=0, lt=MAX_NEEDS)]


class FirstConversation(StrictRequest):
    thread_id: str = Field(min_length=1, max_length=64, pattern=r"^[^\x00-\x1f\x7f-\x9f]+$")


class GivenFile(StrictRequest):
    name: GivenName


async def _save_on_card(request, instance_id, save, *arguments):
    from deerflow.agent_instances.owner_gate import require_owner

    service = await _service(request)
    actor = await _actor(request)
    async with service._sf() as session, session.begin():
        await service._reserve_writer(session)
        await service._human(actor, session=session)
        await require_owner(session, instance_id, actor.subject_id, directory=service.directory)
        return await save(session, instance_id, actor.subject_id, *arguments)


@_card_route("PUT", "conversation")
@require_permission("agents", "write")
async def keep_first_conversation(instance_id: str, body: FirstConversation, request: Request):
    return {"conversation": await _save_on_card(request, instance_id, jobs.claim_conversation, body.thread_id)}


@_card_route("PUT", "files/{number}", status_code=204)
@require_permission("agents", "write")
async def note_given_file(instance_id: str, number: FileNumber, body: GivenFile, request: Request):
    await _save_on_card(request, instance_id, jobs.note_file, number, body.name)
    return Response(status_code=204)


@_card_route("DELETE", "files/{number}", status_code=204)
@require_permission("agents", "write")
async def forget_given_file(instance_id: str, number: FileNumber, request: Request):
    await _save_on_card(request, instance_id, jobs.note_file, number, None)
    return Response(status_code=204)


@_card_route("PUT", "hidden", status_code=204)
@require_permission("agents", "write")
async def hide_card(instance_id: str, request: Request):
    await _save_on_card(request, instance_id, jobs.hide)
    return Response(status_code=204)


@router.get("/{instance_id}/my-connections")
@require_permission("agents", "read")
async def my_instance_connections(instance_id: str, request: Request):
    from app.connections.personal_grants import list_personal_grants

    rows = await list_personal_grants(await _service(request), getattr(request.app.state, "connection_service", None), await _actor(request), instance_id)
    return {"connections": rows}


async def _my_connection(request, instance_id, service_id, *, give):
    from app.connections.personal_grants import change_personal_grant

    await change_personal_grant(await _service(request), getattr(request.app.state, "connection_service", None), await _actor(request), instance_id, service_id, give=give)
    return Response(status_code=204)


@router.put("/{instance_id}/my-connections/{service_id}", status_code=204)
@require_permission("agents", "write")
@require_permission("agents", "read")
async def give_my_connection(instance_id: str, service_id: str, request: Request):
    return await _my_connection(request, instance_id, service_id, give=True)


@router.delete("/{instance_id}/my-connections/{service_id}", status_code=204)
@require_permission("agents", "write")
@require_permission("agents", "read")
async def remove_my_connection(instance_id: str, service_id: str, request: Request):
    return await _my_connection(request, instance_id, service_id, give=False)


@require_permission("agents", "write")
@require_permission("agents", "read")
async def choose_for_my_connection(instance_id: str, service_id: str, body: ConnectionChoice, request: Request):
    from app.connections.personal_grants import choose_for_personal_grant

    await choose_for_personal_grant(await _service(request), getattr(request.app.state, "connection_service", None), await _actor(request), instance_id, service_id, choice=body.choice)
    return Response(status_code=204)


@require_permission("agents", "write")
async def choose_for_instance_connection(instance_id: str, connection_id: str, body: ConnectionChoice, request: Request):
    return await _change_instance_connection(request, instance_id, connection_id, choose=body.choice)


@require_permission("agents", "read")
async def needed_services_of_instance(instance_id: str, request: Request, service: Annotated[list[str], Query(min_length=1, max_length=4)]):
    from app.connections.needed_services import needed_services
    from app.gateway.deps import is_admin_user

    agents, connections = await _service(request), getattr(request.app.state, "connection_service", None)
    return {"services": await needed_services(agents, connections, await _actor(request), instance_id, service, administrator=await is_admin_user(request))}


router.add_api_route("/{instance_id}/needed-services", needed_services_of_instance, methods=["GET"], include_in_schema=False, route_class_override=_RouteOnceOpen)


for path, choose in (("/{instance_id}/my-connections/{service_id}/choice", choose_for_my_connection), ("/{instance_id}/connections/{connection_id}/choice", choose_for_instance_connection)):
    router.add_api_route(path, choose, methods=["PUT"], status_code=204, include_in_schema=False, route_class_override=_RouteOnceOpen)


@router.get("/{instance_id}/sharing")
@require_permission("agents", "read")
async def instance_people(instance_id: str, request: Request):
    return await people_of(await _service(request), actor=await _actor(request), instance_id=instance_id)


@router.put("/{instance_id}/sharing/{user_id}")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def share_instance(instance_id: str, user_id: str, request: Request):
    return {"outcome": await change_person(await _service(request), actor=await _actor(request), instance_id=instance_id, user_id=user_id, share=True)}


@router.delete("/{instance_id}/sharing/{user_id}")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def unshare_instance(instance_id: str, user_id: str, request: Request):
    outcome = await change_person(await _service(request), actor=await _actor(request), instance_id=instance_id, user_id=user_id, share=False)
    # Also when nothing was left to remove: sent again, it stops what an earlier one failed to stop.
    await stop_work_of(request.app, instance_id, [user_id])
    return {"outcome": outcome}


@router.patch("/{instance_id}")
@require_permission("agents", "write")
async def rename_instance(instance_id: str, body: RenameInstance, request: Request):
    service = await _service(request)
    actor = await _actor(request)
    return await view(service, actor, await service.rename(actor=actor, instance_id=instance_id, expected_generation=body.generation, name=body.name))


@router.post("/{instance_id}/conversations", status_code=201)
@require_permission("agents", "write")
@require_permission("threads", "write")
@require_permission("agents", "read")
async def create_conversation(instance_id: str, body: CreateConversation, request: Request):
    from app.gateway.conversation_people import paused

    service = await _service(request)
    actor = await _actor(request)
    synth = await service.get(actor=actor, instance_id=instance_id)
    if synth.status == "suspended":
        raise await paused(synth)
    await _require_ready(request, service, instance_id)
    authority = getattr(request.app.state, "agent_conversations", None)
    if authority is None:
        raise HTTPException(501, "Agent conversation runtime is unavailable")
    try:
        return await authority.create(actor=actor, instance_id=instance_id, creation_id=body.creation_id, starts_empty=True)
    except AgentDenied:
        synth = await service.get(actor=actor, instance_id=instance_id)
        if synth.status == "suspended":
            raise await paused(synth) from None
        raise


async def _conversation_authority(request, instance_id):
    service = await _service(request)
    actor = await _actor(request)
    await service.get(actor=actor, instance_id=instance_id)
    authority = getattr(request.app.state, "agent_conversations", None)
    if authority is None:
        raise HTTPException(501, "Agent conversation runtime is unavailable")
    return authority, actor


def _participant(row):
    return {"user_id": row.user_id, "added_by": row.added_by, "added_at": row.added_at.replace(tzinfo=UTC) if row.added_at.tzinfo is None else row.added_at}


@router.get("/{instance_id}/conversations/{thread_id}/participants")
@require_permission("agents", "read")
@require_permission("threads", "read")
async def list_participants(instance_id: str, thread_id: ThreadId, request: Request):
    from deerflow.agent_instances import conversation_people

    authority, actor = await _conversation_authority(request, instance_id)
    kind, requester_id, rows = await conversation_people.participants(authority, actor=actor, instance_id=instance_id, thread_id=thread_id)
    return {"participants": [_participant(row) for row in rows], "kind": kind, "requester_id": requester_id}


@router.post("/{instance_id}/conversations/{thread_id}/participants", status_code=201)
@require_permission("agents", "write")
@require_permission("agents", "read")
@require_permission("threads", "write")
async def add_participant(instance_id: str, thread_id: ThreadId, body: AddParticipant, request: Request):
    from app.gateway import conversation_people

    authority, actor = await _conversation_authority(request, instance_id)
    return _participant(await conversation_people.add(request, authority, actor=actor, instance_id=instance_id, thread_id=thread_id, person_id=body.user_id))


@router.post("/{instance_id}/conversations/{thread_id}/participants/leave", status_code=204)
@require_permission("agents", "write")
@require_permission("agents", "read")
@require_permission("threads", "write")
async def leave_conversation(instance_id: str, thread_id: ThreadId, body: LeaveConversation, request: Request):
    from app.gateway import conversation_people

    authority, actor = await _conversation_authority(request, instance_id)
    await conversation_people.leave(request, authority, actor=actor, instance_id=instance_id, thread_id=thread_id)
    return Response(status_code=204)


@router.get("/conversations/{thread_id}/instance")
@require_permission("agents", "read")
@require_permission("threads", "read")
async def conversation_instance(thread_id: ThreadId, request: Request):
    await _service(request)
    authority = getattr(request.app.state, "agent_conversations", None)
    actor = await _actor(request)
    instance_id = await authority.binding(thread_id) if authority is not None else None
    if instance_id is None:
        from app.gateway.agent_conversations import offers_synths, thread_known
        from app.gateway.unowned_chats import may_use

        threads = getattr(request.app.state, "thread_store", None)
        if offers_synths(request) and (not await thread_known(request, thread_id) or (threads is not None and not await may_use(request, threads, thread_id, [actor.subject_id], require_existing=False))):
            raise AgentDenied("Conversation is unavailable")
        return {"instance": None}
    if not await authority.allowed(actor=actor, thread_id=thread_id):
        raise AgentDenied("Conversation is unavailable")
    return {"instance": await get_instance(instance_id, request)}


class LifecycleChange(StrictRequest):
    operation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    generation: int = Field(ge=1, lt=2**31 - 1)
    action: Literal["suspend", "delete", "restore", "adopt"]
    brief: Brief | None = None
    settings: Settings | None = None
    only_if_idle: bool = False

    @model_validator(mode="after")
    def fields_match_action(self):
        adopts = self.action == "adopt"
        if any((sent is not None) != adopts for sent in (self.brief, self.settings)):
            raise ValueError("The brief and settings are sent with adopt and with nothing else")
        return self


@router.get("/{instance_id}/lifecycle")
@require_permission("agents", "read")
async def lifecycle_status(instance_id: str, request: Request):
    from deerflow.agent_instances.lifecycle import InstanceLifecycle

    return {"operations": await InstanceLifecycle(await _service(request)).status(actor=await _actor(request), instance_id=instance_id)}


@router.post("/{instance_id}/lifecycle")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def change_lifecycle(instance_id: str, body: LifecycleChange, request: Request, response: Response):
    from deerflow.agent_instances.lifecycle import InstanceLifecycle

    service = await _service(request)
    actor = await _actor(request)
    lifecycle = InstanceLifecycle(service)
    instance = await lifecycle.target(actor=actor, instance_id=instance_id, operation_id=body.operation_id)
    await _lifecycle_ready(service, instance_id, allow_unverified=body.action == "delete")
    definition = None
    if body.action == "adopt":
        async with service._sf() as session:
            definition = await brief_revision(service, session, author=actor, instance=instance, operation_id=body.operation_id, brief=body.brief, settings=body.settings)
    result = await lifecycle.change(
        actor=actor,
        instance_id=instance_id,
        expected_generation=body.generation,
        operation_id=body.operation_id,
        action=body.action,
        definition=definition,
        only_if_idle=body.only_if_idle,
        runs_in_flight=(lambda: service.residents.in_flight(instance_id)) if service.residents is not None else None,
    )
    response.status_code = 200 if result["complete"] else 202
    if body.action == "delete" and result["complete"] and not result.get("abandoned") and result["instance"].status == "deleted":
        from app.gateway.storage_reclamation import release_deleted_space

        release = await release_deleted_space(request.app, result["instance"].home_id)
        result["space_released"] = release.get("complete") is True and release.get("slot_released") is True
    return {**result, "instance": await view(service, actor, result["instance"])}


class AbandonLifecycle(StrictRequest):
    operation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    generation: int = Field(ge=1, le=2**31 - 1)


@router.post("/{instance_id}/lifecycle/abandon")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def abandon_lifecycle(instance_id: str, body: AbandonLifecycle, request: Request):
    from deerflow.agent_instances.lifecycle import InstanceLifecycle

    service = await _service(request)
    actor = await _actor(request)
    lifecycle = InstanceLifecycle(service)
    await lifecycle.target(actor=actor, instance_id=instance_id, operation_id=body.operation_id)
    await _lifecycle_ready(service, instance_id, allow_unverified=True)
    result = await lifecycle.abandon(actor=actor, instance_id=instance_id, expected_generation=body.generation, operation_id=body.operation_id)
    return {**result, "instance": await view(service, actor, result["instance"])}


class HandOver(StrictRequest):
    operation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    owner_id: str = Field(min_length=1, max_length=128)


@router.post("/{instance_id}/owner")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def hand_over_instance(instance_id: str, body: HandOver, request: Request):
    from deerflow.agent_instances.ownership import hand_over

    service = await _service(request)
    actor = await _actor(request)
    return await view(service, actor, await hand_over(service, actor=actor, instance_id=instance_id, operation_id=body.operation_id, owner_id=body.owner_id))


class CreateMemoryFact(StrictRequest):
    content: str = Field(min_length=1, max_length=65536)
    category: str = Field(default="context", min_length=1, max_length=128)
    confidence: float = Field(default=0.7, ge=0, le=1)


class UpdateMemoryFact(StrictRequest):
    content: str | None = Field(default=None, min_length=1, max_length=65536)
    category: str | None = Field(default=None, min_length=1, max_length=128)
    confidence: float | None = Field(default=None, ge=0, le=1)


class ImportMemory(StrictRequest):
    document: dict


_MANUAL_SOURCES = {"manual", "import"}


async def _present_memory(agents, result):
    """What the owner reads: a fact's source says how the synth came to know it, never which conversation.

    A fact the owner wrote or imported is ``manual``; one learned in an assignment is ``assignment``;
    every other one was learned in a ``conversation``. No thread id leaves the host, because the people
    of a thread are the only ones who may know it exists.
    """
    from sqlalchemy import select

    from deerflow.persistence.agent_instances.model import AgentConversationRow

    document = result[0] if isinstance(result, tuple) else result
    facts = document.get("facts") if isinstance(document, dict) else None
    if not isinstance(facts, list):
        return result
    for field, empty in MemoryResponse().model_dump(exclude_none=True).items():
        document.setdefault(field, empty)  # A backend can keep facts and nothing else.

    def sources():
        # What a fact said earlier has a source of its own.
        sourced = [part for fact in facts if isinstance(fact, dict) for part in (fact, *(old for old in fact.get("earlier") or () if isinstance(old, dict)))]
        return sourced, {part["source"] for part in sourced if isinstance(part.get("source"), str) and part["source"] not in _MANUAL_SOURCES}

    def name_sources():
        for part in sourced:
            source = part.get("source")
            part["source"] = "manual" if source in _MANUAL_SOURCES else "assignment" if source in assignments else "conversation"

    # Off the loop, since there can be thousands.
    sourced, threads = await asyncio.to_thread(sources)
    assignments = set()
    if threads:
        async with agents._sf() as session:
            assignments = set(await session.scalars(select(AgentConversationRow.thread_id).where(AgentConversationRow.thread_id.in_(threads), AgentConversationRow.kind == "assignment")))
    await asyncio.to_thread(name_sources)
    return result


async def _written_out(content, status_code=200):
    """The answer as text, made on a thread: a synth can remember thousands of facts, and the loop serves everybody."""
    return await asyncio.to_thread(written_json, content, status_code)


async def _instance_call(request, instance_id, operation, *, write=False, **kwargs):
    agents = await _service(request)
    actor = await _actor(request)
    try:
        manager, scope = await reach.of_instance(agents, actor, instance_id, write=write)
    except NotImplementedError as exc:
        raise HTTPException(501, str(exc)) from None
    except MemoryReadError:
        raise _unreadable_503() from None
    try:
        work = reach.ask_instance(run_memory_call, manager, operation, write=write, **scope, **kwargs)
        result = await await_drained(work) if write else await work
    except KeyError:
        raise HTTPException(404, "Instance memory fact is unavailable") from None
    except MemoryReadError:
        # The backend logged it; its own message stays out of the answer.
        raise _unreadable_503() from None
    return manager, result


async def _memory_call(request, instance_id, operation, *, write=False, **kwargs):
    _manager, result = await _instance_call(request, instance_id, operation, write=write, **kwargs)
    return await _present_memory(await _service(request), result)


async def _present_items(request, manager, items):
    """Items as the owner reads them; a memory that keeps origins has left out what is not theirs."""
    if not manager.shows_items:
        items = await asyncio.to_thread(lambda: [seen_by(item, for_owner) for item in items])
    return (await _present_memory(await _service(request), {"facts": items}))["facts"]


async def _item_answer(request, manager, done, status_code=200):
    item = None if done.item is None else {**(await _present_items(request, manager, [done.item]))[0], "agent_name": None}
    return await _written_out({"item": item, "total": done.total, "revision": done.revision}, status_code)


@router.get("/{instance_id}/memory/items")
@require_permission("agents", "read")
@require_permission("memory", "read")
async def list_instance_memory_items(instance_id: str, request: Request, before: str | None = None, limit: int = Query(default=100, ge=1, le=100), search: str | None = None):
    mark = _page_mark(before)
    manager, page = await _instance_call(request, instance_id, "page", before=mark, search=search, limit=limit)
    items = await _present_items(request, manager, page.items)
    return await asyncio.to_thread(page_answer, page, items, None)


@router.get("/{instance_id}/memory/items/{fact_id}")
@require_permission("agents", "read")
@require_permission("memory", "read")
async def get_instance_memory_item(instance_id: str, fact_id: str, request: Request):
    manager, item = await _instance_call(request, instance_id, "read_item", item_id=fact_id)
    if item is None:
        raise HTTPException(404, "Instance memory fact is unavailable")
    return await _written_out({"item": {**(await _present_items(request, manager, [item]))[0], "agent_name": None}})


@router.get("/{instance_id}/memory")
@router.get("/{instance_id}/memory/export")
@require_permission("agents", "read")
@require_permission("memory", "read")
async def get_instance_memory(instance_id: str, request: Request):
    return await _written_out(await _memory_call(request, instance_id, "get_memory"))


@router.delete("/{instance_id}/memory")
@require_permission("agents", "write")
@require_permission("memory", "write")
@require_permission("memory", "read")
async def clear_instance_memory(instance_id: str, request: Request):
    agents = await _service(request)
    try:
        result = await reach.clear_instance(agents, await _actor(request), instance_id)
    except (MemoryConflictError, MemoryCorruptionError):
        raise
    except MemoryManagerError:
        raise HTTPException(500, "Failed to clear memory data.") from None
    return await _present_memory(await _service(request), result)


@router.post("/{instance_id}/memory/import", openapi_extra=described(ImportMemory))
@require_permission("agents", "write")
@require_permission("memory", "write")
@require_permission("memory", "read")
async def import_instance_memory(instance_id: str, request: Request):
    body = await large_json(request, partial(checked, ImportMemory), *_FREE_TEXT)
    return await _written_out(await _memory_call(request, instance_id, "import_memory", write=True, memory_data=body.document))


@router.post("/{instance_id}/memory/facts", status_code=201)
@require_permission("agents", "write")
@require_permission("memory", "write")
@require_permission("memory", "read")
async def create_instance_memory_fact(instance_id: str, body: CreateMemoryFact, request: Request, answer: Literal["item"] | None = None):
    if answer:
        manager, done = await _instance_call(request, instance_id, "add_item", write=True, **body.model_dump())
        if done.item is None:
            raise memory_full(manager.item_limit)
        return await _item_answer(request, manager, done, 201)
    document, fact_id = await _memory_call(request, instance_id, "create_fact", write=True, **body.model_dump())
    return await _written_out({"memory": document, "fact_id": fact_id}, 201)


@router.patch("/{instance_id}/memory/facts/{fact_id}")
@require_permission("agents", "write")
@require_permission("memory", "write")
@require_permission("memory", "read")
async def update_instance_memory_fact(instance_id: str, fact_id: str, body: UpdateMemoryFact, request: Request, answer: Literal["item"] | None = None):
    if answer:
        manager, done = await _instance_call(request, instance_id, "change_item", write=True, item_id=fact_id, **body.model_dump(exclude_unset=True))
        return await _item_answer(request, manager, done)
    return await _written_out(await _memory_call(request, instance_id, "update_fact", write=True, fact_id=fact_id, **body.model_dump(exclude_unset=True)))


@router.delete("/{instance_id}/memory/facts/{fact_id}")
@require_permission("agents", "write")
@require_permission("memory", "write")
@require_permission("memory", "read")
async def delete_instance_memory_fact(instance_id: str, fact_id: str, request: Request, answer: Literal["item"] | None = None):
    if answer:
        manager, done = await _instance_call(request, instance_id, "remove_item", write=True, item_id=fact_id)
        return await _item_answer(request, manager, done)
    return await _written_out(await _memory_call(request, instance_id, "delete_fact", write=True, fact_id=fact_id))
