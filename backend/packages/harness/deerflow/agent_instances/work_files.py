"""The files of one conversation that a person gives to a new assignment.

Each is copied into the assignment's folder by one host file operation, as the
synth's principal. The caller reads the conversation, which every step checks
again in its own transaction. Every identifier is derived from the request, so
that the same request repeated copies nothing twice.
"""

from hashlib import sha256
from io import BytesIO
from pathlib import PurePosixPath

from deerflow.agent_instances.agent_files import AgentFileRefusal
from deerflow.agent_instances.contract import AgentDenied, ResidentFilesBusy
from deerflow.agent_instances.conversations import AgentConversations
from deerflow.agent_instances.work_contract import ConversationFiles, WorkSource
from deerflow.persistence.agent_instances.model import AgentConversationRow
from deerflow.persistence.spaces.files import SpaceFileOperationRow
from deerflow.spaces.filesystem import FileTooLarge, UnsafeSpacePath
from deerflow.spaces.service import MAX_TRANSFER_BYTES, SpaceOperationPending


def derived(*parts: str) -> str:
    return sha256("\n".join(parts).encode()).hexdigest()[:32]


def work_id_of(instance_id: str, requester_id: str, operation_id: str) -> str:
    """The id of the assignment this request creates, known before its files are copied."""
    return derived("synth-assignment-v1", instance_id, requester_id, operation_id)


async def copy_conversation_files(agents, *, instance, requester, work_id: str, given: ConversationFiles) -> list[WorkSource]:
    """Copy each named file of the conversation's folder to ``assignments/<work id>/<name>``."""
    if agents.files_moving is not None and await agents.files_moving(instance):
        raise ResidentFilesBusy(instance.name)
    conversations, files = AgentConversations(agents), agents.files

    async def admission(session, _rows):
        bound = await session.get(AgentConversationRow, given.thread_id)
        if bound is None or bound.instance_id != instance.id or not await conversations.locked_permission(session, given.thread_id, requester.subject_id):
            raise AgentDenied("The conversation is unavailable")

    async def put(operation_id, action, path, **content):
        return await agents.agent_files.apply(instance=instance, requester=requester, operation_id=operation_id, action=action, path=path, admission=admission, **content)

    async with agents._sf() as session:
        await admission(session, None)
    folder = f"assignments/{work_id}"
    sources = []
    for path in given.paths:
        operation_id = derived("synth-assignment-file-v1", work_id, path)
        async with agents._sf() as session:
            done = await session.get(SpaceFileOperationRow, (instance.home_id, operation_id))
            landed = done.result["value"]["path"] if done is not None and done.phase == "complete" else None
        if landed is None:
            try:
                content = await files.read_regular(actor=instance.principal, space_id=instance.home_id, path=f"conversations/{given.thread_id}/{path}", max_bytes=MAX_TRANSFER_BYTES, controller_admission=admission)
            except (FileNotFoundError, NotADirectoryError):
                raise AgentFileRefusal("not-found") from None
            except FileTooLarge:
                raise AgentFileRefusal("file-too-large") from None
            except UnsafeSpacePath:
                raise AgentFileRefusal("invalid-name") from None
            except SpaceOperationPending as exc:
                raise ResidentFilesBusy(instance.name, cause=exc.cause) from None
            for parent in ("assignments", folder):
                try:
                    await files.entry_stat(actor=instance.principal, space_id=instance.home_id, path=parent, controller_admission=admission)
                except FileNotFoundError:
                    await put(derived("synth-assignment-folder-v1", work_id, parent), "mkdir", parent)
            landed = (await put(operation_id, "put", f"{folder}/{PurePosixPath(path).name}", content=BytesIO(content), size=len(content))).path
        sources.append(WorkSource(space_id=instance.home_id, path=landed))
    return sources
