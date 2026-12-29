"""The places of a synth's Home that a person may reach, and the rule of each.

Nobody but the synth's own principal holds a right on its Home. A person reaches
a file only through a route that names one place, meets that place's rule in the
transaction that reads or writes, and is confined to the place. The synth itself
reaches all of them.
"""

from dataclasses import dataclass, replace

from sqlalchemy import select

from deerflow.agent_instances import agent_access, task_access, upgrade_move
from deerflow.agent_instances.contract import AgentDenied, InstanceIdentity, Refusal, ResidentFilesBusy
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import Permission, PrincipalRef, SpaceDenied
from deerflow.spaces.filesystem import UnsafeSpacePath, _path

LIBRARY, CONVERSATION, ASSIGNMENT, BEFORE_UPGRADE = "library", "conversation", "assignment", "before-upgrade"
HOME_ROOT = "/mnt/spaces/home"
FOLDERS = ("library", "conversations", "assignments")
_KEYED = {CONVERSATION: "conversations", ASSIGNMENT: "assignments"}
READ = Permission.READ | Permission.EXPORT


@dataclass(frozen=True)
class Place:
    """Where a path of a Home lies: its place, whose it is, and the path inside it."""

    kind: str
    key: str | None
    relative: str

    @property
    def root(self) -> str:
        return f"{_KEYED[self.kind]}/{self.key}" if self.kind in _KEYED else self.kind


def root_of(kind, key=None) -> str:
    return Place(kind, key, "").root


def place(path) -> Place | None:
    """The place a Home-relative path lies in, or None for a name no person reaches."""
    try:
        head, _, rest = _path(path).partition("/")
    except UnsafeSpacePath:
        return None
    if head in (LIBRARY, BEFORE_UPGRADE):
        return Place(head, None, rest)
    for kind, name in _KEYED.items():
        key, _, inside = rest.partition("/")
        if head == name and key:
            return Place(kind, key, inside)
    return None


_OLD_OUTPUTS = ("/mnt/user-data/outputs/", HOME_ROOT + "/outputs/")


def presented(path):
    """``(place, relative)`` of a stored presented path, or None for a path no run presents.

    The place is None for the two forms that runs stored before each conversation
    had its own folder: they name the Home's old ``outputs``.
    """
    if not isinstance(path, str):
        return None
    try:
        for prefix in _OLD_OUTPUTS:
            if path.startswith(prefix):
                return None, _path(path.removeprefix(prefix))
    except UnsafeSpacePath:
        return None
    found = place(path.removeprefix(HOME_ROOT + "/")) if path.startswith(HOME_ROOT + "/") else None
    return (found, found.relative) if found is not None and found.relative and found.kind != BEFORE_UPGRADE else None


async def owner_label(session, owner_id) -> str | None:
    """The name people see for an owner."""
    if owner_id is None:
        return None
    return await session.scalar(select(UserRow.email).where(UserRow.id == owner_id)) or owner_id


async def not_owner(session, row):
    if row.owner_id is None:
        return Refusal(f"{row.name} has no owner right now, so this cannot be changed. An administrator can assign an owner.", reason="ownerless")
    return Refusal(f"Only {await owner_label(session, row.owner_id)}, who owns {row.name}, can do this.", status=403, reason="not-owner", owner_id=row.owner_id)


async def paused(session, row):
    doing = f"{row.name} is paused, so nobody can send messages, start work or change its files until {await owner_label(session, row.owner_id)} resumes it."
    if row.owner_id is None:
        doing = f"{row.name} is paused and has no owner, so nobody can send messages, start work or change its files until an administrator assigns an owner who resumes it."
    return Refusal(doing, reason="synth-paused")


def full_sentence(name, reader_id, owner_id, owner) -> str:
    """What frees room in a full Home, for its reader: only what that reader can open or delete.

    The owner deletes files on the Files tab, which holds the library and the earlier
    files, or a conversation only he is in; nobody else is sent to the library.
    """
    first = f"{name}'s storage is full, so {name} cannot start."
    if owner_id is not None and reader_id == owner_id:
        return f"{first} Delete files on {name}'s Files tab, or delete a conversation only you are in."
    if owner_id is None:
        return f"{first} Delete files of a conversation you are in, or a conversation only you are in."
    return f"{first} Delete files of a conversation you are in, or a conversation only you are in, or ask {owner} to remove files from the library."


async def files_full(session_factory, instance, reader_id, refusal):
    """*refusal*, a ``files-full`` one, told in its reader's form, with the owner it names."""
    owner_id = owner = getattr(instance, "owner_id", None)
    if session_factory is not None:
        # Who owns it now, not when the run was admitted.
        async with session_factory() as session:
            owner_id = await session.scalar(select(AgentInstanceRow.owner_id).where(AgentInstanceRow.id == instance.id))
            owner = await owner_label(session, owner_id)
    sentence = full_sentence(instance.name, reader_id, owner_id, owner)
    refusal.detail, refusal.args = sentence, (sentence,)
    refusal.extra = {**refusal.extra, "owner_id": owner_id}
    return refusal


def not_yours(path):
    return Refusal("You did not save this file to the library, so you cannot delete it.", status=403, reason="not-yours", path=path)


def not_in_folder(name, path):
    return Refusal(f"Only files in this conversation's folder or in {name}'s library can be used here.", reason="not-in-folder", path=path)


#: Marks the reservation a branch holds on the conversation it is making. That one is a
#: checkpoint write, as others are, so only the mark tells it apart.
BRANCH_BEING_MADE = "branch_being_made"


async def _holding(session, thread_id):
    """The reservation on a conversation that a branch can hold, or None."""
    held = select(RunRow.operation_kind, RunRow.metadata_json).where(RunRow.thread_id == thread_id, RunRow.operation_kind.in_(("branch", "checkpoint_write")), RunRow.status.in_(("pending", "running")))
    return (await session.execute(held.limit(1))).first()


def _making(held) -> bool:
    return held is not None and held.operation_kind == "checkpoint_write" and bool((held.metadata_json or {}).get(BRANCH_BEING_MADE))


async def being_made(session, thread_id) -> bool:
    """Whether this conversation is a branch that is not finished."""
    return _making(await _holding(session, thread_id))


async def branching(session, thread_id) -> bool:
    """Whether a branch of this conversation is being made, or this conversation is one that is."""
    held = await _holding(session, thread_id)
    return held is not None and (held.operation_kind == "branch" or _making(held))


@dataclass(frozen=True)
class Area:
    """One place of one synth's Home, as one person reaches it."""

    authority: object
    instance: InstanceIdentity
    person: PrincipalRef
    home_generation: int
    kind: str
    key: str | None = None
    thread_incarnation: str | None = None
    # What the person may still do here with the place's own rule set aside:
    # take back a library file they saved, also while nobody owns the synth.
    as_member: bool = False
    # Another folder than the place's own, read by the place's rule: what a
    # conversation was shown lies in a folder that is not the conversation's.
    at: str | None = None

    @property
    def agents(self):
        return self.authority.instances

    @property
    def thread_id(self):
        return self.key if self.kind == CONVERSATION else None

    @property
    def files(self):
        return self.agents.files

    @property
    def root(self) -> str:
        return self.at if self.at is not None else root_of(self.kind, self.key)

    def member(self):
        return replace(self, as_member=True)

    def shown(self, folder):
        return replace(self, at=folder)

    def inside(self, path, *, root=False) -> str:
        """The Home-relative path of a path in this place. Nothing unclear and nothing leading out is accepted."""
        relative = _path(path, allow_root=root)
        return self.root if relative == "." else f"{self.root}/{relative}"

    def relative(self, home_path) -> str:
        return home_path.removeprefix(self.root + "/")

    @property
    def reader(self):
        """The host on the Home for this person. ``admission`` holds the place's own rule."""
        return agent_access.area(self.instance, self.person)

    def admission(self, *, change=False):
        """This place's rule, for the storage transaction that reads or writes."""

        async def admit(session, rows):
            home = rows.get(self.instance.home_id)
            if home is None or home[0].generation != self.home_generation:
                raise SpaceDenied("These files changed place; open them again")
            await self.admit(session, change=change)

        return admit

    async def admit(self, session, *, change=False, lock=True):
        """Thread, then synth, then the rule: the lock order of every change to either."""
        if self.kind == CONVERSATION:
            thread = await session.get(ThreadMetaRow, self.key, with_for_update=lock, populate_existing=True)
            if thread is None or thread.incarnation != self.thread_incarnation:
                raise AgentDenied("This conversation is unavailable")
        row = await session.get(AgentInstanceRow, self.instance.id, with_for_update=lock, populate_existing=True)
        await self.agents._human(self.person, session=session)
        held = await agent_access.access(session, self.instance.id, self.person.subject_id)
        if row is None or held is None or row.home_id != self.instance.home_id or row.status not in ("active", "suspended"):
            raise AgentDenied("This synth is unavailable")
        if self.kind == CONVERSATION:
            binding = await session.get(AgentConversationRow, self.key)
            if binding is None or binding.instance_id != row.id or not await self.authority._reads(session, self.key, self.person.subject_id):
                raise AgentDenied("This conversation is unavailable")
        if self.kind == ASSIGNMENT:
            here = await session.scalar(select(AgentWorkRow.id).where(AgentWorkRow.id == self.key, AgentWorkRow.instance_id == row.id)) is not None
            if not here or not await task_access.may_read(session, self.key, self.person.subject_id):
                raise AgentDenied("This task is unavailable")
        if self.kind == BEFORE_UPGRADE or (self.kind == LIBRARY and change and not self.as_member):
            if not agent_access.manages(held):
                raise await not_owner(session, row)
        if change and row.status != "active":
            raise await paused(session, row)
        if change and self.kind == CONVERSATION and await branching(session, self.key):
            raise ResidentFilesBusy(row.name)
        return row


async def conversation_area(authority, *, actor, instance_id, thread_id) -> Area:
    """One conversation's files, for a person who may read it."""
    inspection = await authority.inspection(actor=actor, thread_id=thread_id)
    if inspection.instance.id != instance_id:
        raise AgentDenied("This conversation is unavailable")
    await upgrade_move.require_moved(authority.instances.files, inspection.instance)
    return Area(authority, inspection.instance, actor, inspection.home_generation, CONVERSATION, thread_id, inspection.thread_incarnation)


async def synth_area(authority, *, actor, instance_id, kind, key=None) -> Area:
    """A place of a synth that is reached through access to it."""
    instance = await authority.instances.get(actor=actor, instance_id=instance_id)
    if instance.home_id is None or instance.status not in ("active", "suspended"):
        raise AgentDenied("This synth is unavailable")
    host = agent_access.area(instance, actor)
    home = await authority.instances.files.registry.get(actor=host, space_id=instance.home_id)
    await upgrade_move.require_moved(authority.instances.files, instance)
    return Area(authority, instance, actor, home.generation, kind, key)
