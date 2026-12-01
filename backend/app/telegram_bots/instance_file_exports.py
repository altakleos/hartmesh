"""Direct Home exports as the current human recipient, without resident access."""

from copy import deepcopy
from dataclasses import dataclass

from sqlalchemy import and_, or_, select

from app.telegram_bots.authority import AuthorityUnavailable, require
from app.telegram_bots.instance_file_authority import _SCOPE
from app.telegram_bots.links import BotLink
from app.telegram_bots.policy import POLICIES, pending_discard
from deerflow.agent_instances import agent_access, upgrade_move
from deerflow.agent_instances.areas import CONVERSATION, presented
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.earlier_files import presented_root
from deerflow.agent_instances.service import AgentInstances
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentInstanceRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow, TelegramInstancePolicyRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import Permission, PrincipalRef, SpaceDenied
from deerflow.spaces.service import SpaceFiles, SpaceOperationPending
from deerflow.utils.file_io import await_drained


async def require_moved(files, home_id):
    """Wait, as for any pending change of these files, until the earlier ones are moved."""
    found = await upgrade_move.record(files, home_id)
    if found is None:
        raise SpaceOperationPending("The earlier files of this Home are being moved")
    return found


def _presented(path, thread_id):
    """The place and path of a file that this conversation's runs presented."""
    found = presented(path) if type(path) is str and "\\" not in path and not any(ord(char) < 32 or ord(char) == 127 for char in path) else None
    if found is None or (found[0] is not None and found[0].kind == CONVERSATION and found[0].key != thread_id):
        raise ValueError("instance-output-path-unavailable") from None
    return found


@dataclass(frozen=True)
class _FileExport:
    authority: object
    link: BotLink
    instance: object
    service: AgentInstances
    files: SpaceFiles
    home_generation: int
    live_owner: object
    guard: object
    current: object

    @property
    def host(self):
        return agent_access.area(self.instance, PrincipalRef("human", self.link.owner_user_id))

    def _current(self):
        state = self.authority.app.state
        if self.current() is not True or state.agent_instances is not self.service or state.storage_spaces is not self.files or self.service.files is not self.files:
            raise ValueError("instance-export-retired") from None

    async def _admit(self, writer, admitted, *, protect_content=None):
        self._current()
        bind = self.authority.links.session_factory.kw.get("bind")
        if not writer.in_transaction() or not writer.is_active or writer.get_bind() is not getattr(bind, "sync_engine", bind):
            raise ValueError("instance-export-writer-required") from None
        home = admitted.get(self.instance.home_id)
        if home is None or home[0].generation != self.home_generation:
            raise SpaceDenied("The original file Home is no longer available")
        await self.guard.check(writer)
        bot, instance, grant, policy = TelegramBotLinkRow, AgentInstanceRow, agent_access.people(), TelegramInstancePolicyRow
        facts = (
            await writer.execute(
                select(bot, instance, grant.c.access, policy.policy, SpaceRow.generation, SpaceRow.status, UserRow, DisabledIdentityRow)
                .join(instance, instance.id == bot.agent_ref)
                .join(grant, and_(grant.c.instance_id == instance.id, grant.c.user_id == bot.owner_user_id))
                .join(SpaceRow, SpaceRow.id == instance.home_id)
                .join(UserRow, UserRow.id == bot.owner_user_id)
                .outerjoin(policy, policy.instance_id == instance.id)
                .outerjoin(DisabledIdentityRow, or_(DisabledIdentityRow.subject == UserRow.id, DisabledIdentityRow.subject == UserRow.oauth_id))
                .where(bot.id == self.link.id)
                .execution_options(populate_existing=True)
            )
        ).all()
        if not facts:
            raise SpaceDenied("The file is no longer available")
        actual, target, permissions, value, home_generation, home_status, user, _ = facts[0]
        self.live_owner.check_snapshot(user, [row[-1] for row in facts])
        value = "allowed" if value is None else value
        if (
            any(getattr(actual, key) != getattr(self.link, key) for key in _SCOPE)
            or actual.state != "connected"
            or actual.health != "ok"
            or target.status != "active"
            or (target.id, target.principal_id, target.home_id, target.generation, target.definition_revision)
            != (self.instance.id, self.instance.principal.subject_id, self.instance.home_id, self.instance.generation, self.instance.definition_revision)
            or not agent_access.meets(permissions)
            or value not in POLICIES
            or value == "off"
            or pending_discard(actual) is not None
        ):
            raise AgentDenied("The current file recipient is unavailable")
        if home_status != "active" or home_generation != self.home_generation:
            raise SpaceDenied("The original file Home is no longer available")
        if value == "protected" and protect_content is False:
            from app.telegram_bots.producer import DeliveryClaimRetired

            raise DeliveryClaimRetired()
        self._current()

    async def authorize(self, *, check_delivery=None, protect_content=None):
        if protect_content is not None and type(protect_content) is not bool or check_delivery is not None and not callable(check_delivery):
            raise ValueError("instance-export-dispatch-unavailable") from None

        async def perform():
            fresh = await prepare_file_export(self.authority, self.link, current=self.current)
            if (
                fresh.service is not self.service
                or fresh.files is not self.files
                or (fresh.instance.id, fresh.instance.home_id, fresh.instance.generation, fresh.instance.definition_revision, fresh.home_generation)
                != (self.instance.id, self.instance.home_id, self.instance.generation, self.instance.definition_revision, self.home_generation)
            ):
                raise SpaceDenied("The original file Home is no longer available")
            self._current()
            async with self.files.registry.admitted(actor=self.host, requests={self.instance.home_id: (Permission.READ | Permission.EXPORT, self.home_generation)}) as (writer, admitted):
                if check_delivery is not None:
                    await check_delivery(writer)
                if protect_content is None:
                    await self._admit(writer, admitted)
                else:
                    await self._admit(writer, admitted, protect_content=protect_content)

        return await await_drained(perform())

    async def read(self, path, *, thread_id, max_bytes, check_delivery=None):
        where, relative = _presented(path, thread_id)
        conversations = getattr(self.authority.app.state, "agent_conversations", None)
        if type(max_bytes) is not int or not 0 < max_bytes <= 50_000_000:
            raise ValueError("instance-export-limit-unavailable") from None

        async def perform():
            await self.authorize(check_delivery=check_delivery)

            async def admitted(writer, rows):
                if check_delivery is not None:
                    await check_delivery(writer)
                await self._admit(writer, rows)
                # The person is sent what a conversation they may read was shown.
                binding = await writer.get(AgentConversationRow, thread_id)
                if conversations is None or binding is None or binding.instance_id != self.instance.id or not await conversations._reads(writer, thread_id, self.link.owner_user_id):
                    raise AgentDenied("The current file recipient is unavailable")

            await require_moved(self.files, self.instance.home_id)
            events = getattr(self.authority.app.state, "run_event_store", None)
            root = where.root if where is not None else await presented_root(self.files, self.instance.home_id, events, thread_id, relative)
            if root is None:
                raise FileNotFoundError("The file is no longer available")
            return await self.files.export_file(actor=self.host, space_id=self.instance.home_id, path=f"{root}/{relative}", max_bytes=max_bytes, follow_symlinks=False, controller_admission=admitted)

        return await await_drained(perform())


async def prepare_file_export(authority, link, *, current):
    async def perform():
        if type(link) is not BotLink or link.agent_kind != "instance" or not callable(current) or current() is not True:
            raise ValueError("instance-export-retired") from None
        service = getattr(authority.app.state, "agent_instances", None)
        files = getattr(authority.app.state, "storage_spaces", None)
        bind = authority.links.session_factory.kw.get("bind")
        if type(service) is not AgentInstances or type(files) is not SpaceFiles or service.files is not files or service.directory.session_factory.kw.get("bind") is not bind or files.registry._sf.kw.get("bind") is not bind:
            raise AuthorityUnavailable

        def check():
            if current() is not True or authority.app.state.agent_instances is not service or authority.app.state.storage_spaces is not files or service.files is not files:
                raise ValueError("instance-export-retired") from None

        instance = await authority.instance_view(link)
        check()
        if instance.status != "active" or not agent_access.meets(instance.access):
            raise AgentDenied("The current file recipient is unavailable")
        await require(link.owner_user_id, "agents:read", "threads:read", "runs:read")
        check()
        home = await files.registry.get(actor=agent_access.area(instance, PrincipalRef("human", link.owner_user_id)), space_id=instance.home_id, permission=Permission.READ | Permission.EXPORT)
        check()
        owner = await authority.prepare_live_owner(link.owner_user_id)
        check()
        guard = authority.links.publication_guard(link, check_live_owner=owner, check_attempt_current=current)
        return _FileExport(authority, deepcopy(link), instance, service, files, home.generation, owner, guard, current)

    return await await_drained(perform())
