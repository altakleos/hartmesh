"""Read what a synth conversation was shown, for the people who may read that conversation."""

from fastapi import HTTPException

from app.gateway.agent_conversations import inspection_for_read
from app.gateway.deps import get_run_event_store
from app.gateway.refusals import SynthUnavailable
from app.gateway.routers.spaces import _ERRORS, _http_error
from app.gateway.synth_files import AreaFileResponse, open_area, read_area
from deerflow.agent_instances import areas
from deerflow.agent_instances.agent_files import AgentFileRefusal
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.earlier_files import presented_root
from deerflow.spaces.contract import SpaceDenied, SpaceNotFound
from deerflow.spaces.filesystem import FileConflict, FileTooLarge, UnsafeSpacePath
from deerflow.spaces.service import MAX_TRANSFER_BYTES

_UNAVAILABLE = "The agent’s file storage is unavailable"


def _missing():
    return HTTPException(404, "Conversation or file is unavailable")


def presentable(path) -> bool:
    """Whether a stored path is one a synth's run can have presented."""
    return areas.presented(path) is not None


async def _shown(request, thread_id, path):
    """The place a presented path lies in, read by the rule of the conversation it is shown in."""
    found = areas.presented(path)
    inspection = await inspection_for_read(request, thread_id)
    if inspection is None or found is None:
        raise _missing()
    area = await open_area(request, inspection.instance.id, areas.CONVERSATION, thread_id)
    where, relative = found
    if where is not None and where.kind == areas.CONVERSATION and where.key != thread_id:
        raise _missing()
    root = where.root if where is not None else await presented_root(area.files, area.instance.home_id, get_run_event_store(request), thread_id, relative)
    if root is None:
        raise _missing()
    return area.shown(root), relative


async def admit_agent_presented_source(request, thread_id):
    inspection = await inspection_for_read(request, thread_id)
    if inspection is None:
        raise _missing()
    area = await open_area(request, inspection.instance.id, areas.CONVERSATION, thread_id)
    try:
        async with area.files.registry.admitted(actor=area.reader, requests={area.instance.home_id: (areas.READ, area.home_generation)}) as (session, rows):
            await area.admission()(session, rows)
    except (AgentDenied, SpaceDenied, SpaceNotFound):
        raise SynthUnavailable() from None
    except _ERRORS as exc:
        raise HTTPException(_http_error(exc).status_code, _UNAVAILABLE) from None


async def read_agent_presented_file(request, thread_id, path, *, maximum_bytes=None):
    area, relative = await _shown(request, thread_id, path)
    try:
        return await read_area(area, relative, max_bytes=maximum_bytes)
    except AgentFileRefusal as refusal:
        if refusal.reason == "not-found":
            raise _missing() from None
        if refusal.reason == "file-too-large":
            raise HTTPException(413, "File exceeds the attachment limit") from None
        raise HTTPException(409, "The file changed during the read") from None
    except _ERRORS as exc:
        raise HTTPException(_http_error(exc).status_code, _UNAVAILABLE) from None


async def agent_artifact(request, thread_id, path, download):
    area, relative = await _shown(request, thread_id, "/" + path.lstrip("/"))
    return AreaFileResponse(area, relative, download)


async def export_presented_output(inspection, path, maximum_bytes, admit, *, actor):
    prefix = "/mnt/user-data/outputs/"
    if not path.startswith(prefix):
        raise _missing()
    files = inspection.authority.instances.files
    home = inspection.instance.home_id
    if maximum_bytes is not None:
        maximum_bytes = min(maximum_bytes, MAX_TRANSFER_BYTES)
    try:
        return await files.export_regular(actor=actor, space_id=home, path="outputs/" + path.removeprefix(prefix), maximum_bytes=maximum_bytes, controller_admission=admit)
    except (AgentDenied, SpaceDenied, SpaceNotFound):
        raise HTTPException(403, "The agent's files require export access") from None
    except (FileNotFoundError, PermissionError, UnsafeSpacePath):
        raise _missing() from None
    except FileTooLarge:
        raise HTTPException(413, "File exceeds the attachment limit") from None
    except FileConflict:
        raise HTTPException(409, "The file changed during the read") from None
    except _ERRORS as exc:
        raise HTTPException(_http_error(exc).status_code, _UNAVAILABLE) from None
