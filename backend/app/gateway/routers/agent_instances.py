"""Persistent instance management; request metadata never authenticates agents."""

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import AwareDatetime, Field, model_validator

from app.gateway.agent_discovery import view, views
from app.gateway.agent_sharing import stop_work_of
from app.gateway.authz import require_permission
from app.gateway.refusals import SynthUnavailable, unavailable_response
from app.gateway.routers.spaces import StrictRequest, _actor, _http_error
from deerflow.agent_instances import agent_access
from deerflow.agent_instances.brief import BRIEF_MAX, brief_revision, document_of, validated_settings
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, CompanyProvisioningDenied, DefinitionSnapshot, NotOwner, Ownerless
from deerflow.agent_instances.service import AgentInstances
from deerflow.agent_instances.sharing import DONE, change_many, change_person, people_of
from deerflow.agents.memory.manager import MemoryConflictError, MemoryCorruptionError, _get_host_memory_manager
from deerflow.config.agents_api_config import get_agents_api_config
from deerflow.persistence.agents import get_agent_store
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
            except FileNotFoundError:
                raise HTTPException(404, "Agent definition is unavailable") from None
            except NotImplementedError as exc:
                raise HTTPException(501, str(exc)) from None
            except (SpaceDenied, SpaceConflict, FilesystemUnavailable, ValueError, OSError) as exc:
                raise _http_error(exc) from None

        return admitted


router = APIRouter(prefix="/api/agent-instances", tags=["agent-instances"], route_class=InstanceRoute)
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


class CreateInstance(StrictRequest):
    creation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    name: str = Field(min_length=1, max_length=128)
    definition_name: str = Field(pattern=r"^[a-z0-9-]{1,128}$")
    # The kind of prepared storage the Home takes, and nothing else.
    custody: Literal["personal", "company"] = "personal"


class RenameInstance(StrictRequest):
    generation: int = Field(ge=1, le=2**31 - 1)
    name: str = Field(min_length=1, max_length=128)


class CreateConversation(StrictRequest):
    creation_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class CreateCompanyCopy(StrictRequest):
    creation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    generation: int = Field(ge=1, le=2**31 - 1)
    name: str = Field(min_length=1, max_length=128)


async def _load_definition(request, actor, name):
    # Explicit owner selection stays inside trusted host code. The browser
    # cannot send another owner's ID, a snapshot, revision or capability grant.
    def load():
        store = get_agent_store()
        config = store.get(name, user_id=actor.subject_id)
        soul = store.get_soul(name, user_id=actor.subject_id) or ""
        document = config.model_dump(mode="json")
        document["name"] = name
        return DefinitionSnapshot.capture(owner_id=actor.subject_id, config=document, soul=soul)

    return await run_file_io(load)


@router.get("/roles")
@require_permission("agents", "read")
async def list_roles(request: Request):
    from deerflow.agent_instances.roles import role_templates

    if not (await run_file_io(get_agents_api_config)).enabled:
        raise HTTPException(403, "Agent management API is disabled")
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
    instances = await service.list(actor=actor, relation=relation, limit=limit, offset=offset, include_provisioning=include_provisioning)
    return {"instances": await views(service, actor, instances), "ai_assistants": await service.personal_counts(actor=actor), "unfinished": jsonable_encoder(await service.unfinished(actor=actor))}


@router.post("", status_code=201)
@require_permission("agents", "write")
@require_permission("agents", "read")
async def create_instance(body: CreateInstance, request: Request):
    service = await _service(request)
    await _require_ready(request, service)
    actor = await _actor(request)
    existing = await service.creation(actor=actor, creation_id=body.creation_id)
    expected = {"name": body.name, "custody": body.custody, "definition_name": body.definition_name}
    if existing is not None:
        intent, definition = existing
        if intent != expected:
            raise AgentConflict("Creation identity belongs to another agent request")
    else:
        definition = await _load_definition(request, actor, body.definition_name)
    try:
        instance = await service.create(actor=actor, creation_id=body.creation_id, name=body.name, custody=body.custody, definition=definition)
    except AgentDenied as exc:
        raise HTTPException(403, str(exc)) from None
    return await view(service, actor, instance)


@router.get("/{instance_id}")
@require_permission("agents", "read")
async def get_instance(instance_id: str, request: Request):
    from app.gateway.agent_discovery import detail

    service = await _service(request)
    actor = await _actor(request)
    instance = await service.get(actor=actor, instance_id=instance_id)
    return await detail(request.app, service, instance, actor=actor)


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


@router.post("/{instance_id}/company-copy", status_code=201)
@require_permission("agents", "write")
@require_permission("agents", "read")
async def create_company_copy(instance_id: str, body: CreateCompanyCopy, request: Request):
    from sqlalchemy import select

    from deerflow.persistence.agent_instances.model import AgentInstanceRow

    service = await _service(request)
    await _require_ready(request, service)
    actor = await _actor(request)
    existing = await service.creation(actor=actor, creation_id=body.creation_id)
    if existing is not None:
        intent, snapshot = existing
        expected = {"name": body.name, "custody": "company", "definition_name": snapshot.config["name"], "copy_from": instance_id, "copy_generation": body.generation}
        if intent != expected:
            raise AgentConflict("Company-copy identity belongs to another request")
    else:
        async with service._sf() as session, session.begin():
            await service._reserve_writer(session)
            row = (await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.id == instance_id).with_for_update())).scalar_one_or_none()
            if row is None or row.owner_id != actor.subject_id or row.creation_request.get("custody") != "personal" or row.status in {"deleted", "provisioning"}:
                raise AgentDenied("Company copying requires the current owner of a personal agent")
            await service._human(actor, session=session)
            if row.generation != body.generation:
                raise AgentConflict("Personal source changed; review it before copying")
            captured = await service._stored_definition(session, row.definition_revision)
            # Explicit business-data copy under the consenting custodian's namespace.
            # This grants no old owner identity, credentials or storage membership.
            snapshot = DefinitionSnapshot.capture(owner_id=actor.subject_id, config=captured.config, soul=captured.soul)
    try:
        instance = await service.create(actor=actor, creation_id=body.creation_id, name=body.name, custody="company", definition=snapshot, copy_from=instance_id, copy_generation=body.generation)
    except CompanyProvisioningDenied as exc:
        raise HTTPException(403, str(exc)) from None
    return await view(service, actor, instance)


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
    manager = agent_access.manages((await service.get(actor=actor, instance_id=instance_id)).access)
    if not await run_file_io(agent_connections_enabled):
        return {"connections": []}
    rows = await run_file_io(list_connections, instance_id, manager=manager)
    if manager:
        former = set()
        for member_id in {row["given_by"] for row in rows if row["given_by"]}:
            try:
                await service.get(actor=PrincipalRef("human", member_id), instance_id=instance_id, owner=True)
            except (AgentDenied, NotOwner, Ownerless):
                former.add(member_id)
        for row in rows:
            if row["given_by"] in former:
                row["given_by"] = None
        async with service._sf() as session:
            count = 0
            for user_id, _held in await agent_access.everyone(session, instance_id):
                try:
                    await service._human(PrincipalRef("human", user_id), session=session)
                except AgentDenied:
                    continue
                count += 1
        await service.get(actor=actor, instance_id=instance_id, owner=True)
        return {"connections": rows, "chat_member_count": count}
    await service.get(actor=actor, instance_id=instance_id)
    return {"connections": rows}


async def _change_instance_connection(request, instance_id, connection_id, *, give):
    from deerflow.agent_instances.connections import change_grant
    from deerflow.agent_instances.lifecycle import InstanceLifecycle
    from deerflow.config.app_config import agent_connections_enabled

    service = await _service(request)
    actor = await _actor(request)
    async with service._sf() as session, session.begin():
        await service._reserve_writer(session)
        await InstanceLifecycle(service)._parent(session, actor, instance_id)
        if not await run_file_io(agent_connections_enabled):
            raise AgentConflict("Company connections are unavailable.", reason="not-available")
        await await_drained(run_file_io(change_grant, instance_id, connection_id, actor.subject_id, give=give))
    return Response(status_code=204)


@router.put("/{instance_id}/connections/{connection_id}", status_code=204)
@require_permission("agents", "write")
async def give_instance_connection(instance_id: str, connection_id: str, request: Request):
    return await _change_instance_connection(request, instance_id, connection_id, give=True)


@router.delete("/{instance_id}/connections/{connection_id}", status_code=204)
@require_permission("agents", "write")
async def remove_instance_connection(instance_id: str, connection_id: str, request: Request):
    return await _change_instance_connection(request, instance_id, connection_id, give=False)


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
    if outcome == DONE:
        await stop_work_of(request.app, instance_id, [user_id])
    return {"outcome": outcome}


@router.patch("/{instance_id}")
@require_permission("agents", "write")
async def rename_instance(instance_id: str, body: RenameInstance, request: Request):
    service = await _service(request)
    actor = await _actor(request)
    return await view(service, actor, await service.rename(actor=actor, instance_id=instance_id, expected_generation=body.generation, name=body.name))


@router.post("/{instance_id}/conversations", status_code=201)
@require_permission("threads", "write")
@require_permission("agents", "read")
async def create_conversation(instance_id: str, body: CreateConversation, request: Request):
    service = await _service(request)
    actor = await _actor(request)
    await service.get(actor=actor, instance_id=instance_id)
    await _require_ready(request, service, instance_id)
    authority = getattr(request.app.state, "agent_conversations", None)
    if authority is None:
        raise HTTPException(501, "Agent conversation runtime is unavailable")
    return await authority.create(actor=actor, instance_id=instance_id, creation_id=body.creation_id)


@router.get("/conversations/{thread_id}/instance")
@require_permission("agents", "read")
@require_permission("threads", "read")
async def conversation_instance(thread_id: ThreadId, request: Request):
    await _service(request)
    authority = getattr(request.app.state, "agent_conversations", None)
    actor = await _actor(request)
    instance_id = await authority.binding(thread_id) if authority is not None else None
    if instance_id is None:
        return {"instance": None}
    if not await authority.allowed(actor=actor, thread_id=thread_id):
        raise AgentDenied("Conversation is unavailable")
    return {"instance": await get_instance(instance_id, request)}


class LifecycleChange(StrictRequest):
    operation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    generation: int = Field(ge=1, lt=2**31 - 1)
    action: Literal["suspend", "delete", "restore", "adopt"]
    brief: str | None = Field(default=None, max_length=BRIEF_MAX)
    settings: dict | None = None
    only_if_idle: bool = False

    @model_validator(mode="after")
    def fields_match_action(self):
        adopts = self.action == "adopt"
        if any((sent is not None) != adopts for sent in (self.brief, self.settings)):
            raise ValueError("The brief and settings are sent with adopt and with nothing else")
        if adopts:
            validated_settings(self.settings)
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
    lifecycle = InstanceLifecycle(service, proposal_admission=_proposal_admission(request, actor, write=True))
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
    lifecycle = InstanceLifecycle(service, proposal_admission=_proposal_admission(request, actor, write=True))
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


async def _memory_manager(request, instance_id, *, write=False):
    from deerflow.agent_instances.memory import instance_memory_service
    from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
    from deerflow.agents.memory.manager import _resolve_manager_class
    from deerflow.config.memory_config import get_memory_config

    agents = await _service(request)
    actor = await _actor(request)
    await agents.get(actor=actor, instance_id=instance_id, owner=True)
    config = await run_file_io(get_memory_config)
    supported = await run_file_io(_resolve_manager_class, config.manager_class)
    if supported is not DeerMem or config.backend_config.get("storage_class", "") not in ("", "file", "markdown") or config.backend_config.get("retrieval_adapter", "fts5") not in ("", "fts5"):
        raise HTTPException(501, "The configured memory backend has no qualified instance scope")
    base = await run_file_io(_get_host_memory_manager)
    if type(base) is not DeerMem or base._config.storage_class not in ("", "file", "markdown") or base._config.retrieval_adapter not in ("", "fts5"):
        raise HTTPException(501, "The configured memory backend has no qualified instance scope")
    storage = await instance_memory_service(agents).bind(actor=actor, instance_id=instance_id, management_write=write)
    return base.with_storage(storage), storage.scope.agent_name, actor.subject_id


async def _memory_call(request, instance_id, operation, *, write=False, **kwargs):
    manager, agent_name, user_id = await _memory_manager(request, instance_id, write=write)
    try:
        work = run_file_io(getattr(manager, operation), agent_name=agent_name, user_id=user_id, **kwargs)
        return await await_drained(work) if write else await work
    except KeyError:
        raise HTTPException(404, "Instance memory fact is unavailable") from None


@router.get("/{instance_id}/memory")
@router.get("/{instance_id}/memory/export")
@require_permission("agents", "read")
@require_permission("memory", "read")
async def get_instance_memory(instance_id: str, request: Request):
    return await _memory_call(request, instance_id, "get_memory")


@router.delete("/{instance_id}/memory")
@require_permission("agents", "write")
@require_permission("memory", "write")
@require_permission("memory", "read")
async def clear_instance_memory(instance_id: str, request: Request):
    return await _memory_call(request, instance_id, "clear_memory", write=True)


@router.post("/{instance_id}/memory/import")
@require_permission("agents", "write")
@require_permission("memory", "write")
@require_permission("memory", "read")
async def import_instance_memory(instance_id: str, body: ImportMemory, request: Request):
    return await _memory_call(request, instance_id, "import_memory", write=True, memory_data=body.document)


@router.post("/{instance_id}/memory/facts", status_code=201)
@require_permission("agents", "write")
@require_permission("memory", "write")
@require_permission("memory", "read")
async def create_instance_memory_fact(instance_id: str, body: CreateMemoryFact, request: Request):
    document, fact_id = await _memory_call(request, instance_id, "create_fact", write=True, **body.model_dump())
    return {"memory": document, "fact_id": fact_id}


@router.patch("/{instance_id}/memory/facts/{fact_id}")
@require_permission("agents", "write")
@require_permission("memory", "write")
@require_permission("memory", "read")
async def update_instance_memory_fact(instance_id: str, fact_id: str, body: UpdateMemoryFact, request: Request):
    return await _memory_call(request, instance_id, "update_fact", write=True, fact_id=fact_id, **body.model_dump(exclude_unset=True))


@router.delete("/{instance_id}/memory/facts/{fact_id}")
@require_permission("agents", "write")
@require_permission("memory", "write")
@require_permission("memory", "read")
async def delete_instance_memory_fact(instance_id: str, fact_id: str, request: Request):
    return await _memory_call(request, instance_id, "delete_fact", write=True, fact_id=fact_id)


class ProposalBasis(StrictRequest):
    base_generation: int = Field(ge=1, le=2**31 - 1)
    base_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    candidate_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


def _proposal_admission(request, actor, *, write):
    from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
    from app.gateway.authz import resolve_route_permissions_for_request
    from app.gateway.deps import resolve_session_cookie

    async def admit(session):
        if getattr(request.state, "auth_source", None) != AUTH_SOURCE_SESSION:
            raise HTTPException(403, "Configuration review requires a human web session")
        user = await resolve_session_cookie(request, session=session)
        if str(user.id) != actor.subject_id:
            raise HTTPException(401, "The review session changed")
        permissions = await resolve_route_permissions_for_request(request, user)
        if "agents:read" not in permissions or (write and "agents:write" not in permissions):
            raise HTTPException(403, "Permission to review this proposal changed")
        if not (await run_file_io(get_agents_api_config)).enabled:
            raise HTTPException(403, "Agent management API is disabled")

    return admit


async def _proposal_service(request, *, write=False):
    from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
    from deerflow.agent_instances.proposal_tools import installed_forms
    from deerflow.agent_instances.proposals import ConfigurationProposals

    service = await _service(request)
    if not installed_forms(getattr(request.app.state, "extensions", None)):
        raise HTTPException(404, "Employee configuration proposals are unavailable")
    actor = await _actor(request)
    if getattr(request.state, "auth_source", None) != AUTH_SOURCE_SESSION:
        raise HTTPException(403, "Configuration review requires a human web session")

    return ConfigurationProposals(service, admission=_proposal_admission(request, actor, write=write)), actor


@router.get("/{instance_id}/proposals")
@require_permission("agents", "read")
async def list_proposals(instance_id: str, request: Request, limit: int = Query(20, ge=1, le=100), cursor: str | None = Query(None, max_length=4096)):
    service, actor = await _proposal_service(request)
    return await service.list(actor, instance_id, limit=limit, cursor=cursor)


@router.get("/{instance_id}/proposals/{proposal_id}")
@require_permission("agents", "read")
async def proposal_detail(instance_id: str, proposal_id: str, request: Request):
    service, actor = await _proposal_service(request)
    return await service.detail(actor, instance_id, proposal_id)


@router.post("/{instance_id}/proposals/{proposal_id}/decline")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def decline_proposal(instance_id: str, proposal_id: str, body: StrictRequest, request: Request):
    service, actor = await _proposal_service(request, write=True)
    return await service.decline(actor, instance_id, proposal_id)


@router.post("/{instance_id}/proposals/{proposal_id}/adopt")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def adopt_proposal(instance_id: str, proposal_id: str, body: ProposalBasis, request: Request, response: Response):
    service, actor = await _proposal_service(request, write=True)
    projection = await service.adopt(actor, instance_id, proposal_id, body.model_dump())
    response.status_code = 202 if projection["status"] == "applying" else 200
    return projection
