"""Current human account, binding and target authority for managed Telegram."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol

from deerflow.utils.file_io import await_drained

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.telegram_bots.adapter import SendContext
    from app.telegram_bots.links import BotLink, BotLinkRepository
    from app.telegram_bots.producer import DeliveryEligibility, OutboxItem
    from deerflow.agent_instances.contract import InstanceIdentity
    from deerflow.config.app_config import AppConfig
    from deerflow.persistence.channel_connections.sql import ChannelConnectionRepository


# What a person without access is given in place of the synth's name.
WITHHELD_NAME = "Synth"


class AccessOff(Exception):
    """The human account is missing, disabled, released or inert."""


class CeilingRefused(Exception):
    reason = "ceiling"


class AuthorityUnavailable(Exception):
    """Authority cannot currently be read; saved delivery must wait."""


class LiveOwnerCheck(Protocol):
    @property
    def email(self) -> str: ...

    async def __call__(self, owner_user_id: str, writer: AsyncSession) -> None: ...

    def check_snapshot(self, user, disabled_identities) -> None: ...


@dataclass(frozen=True)
class _PreparedLiveOwner:
    owner_user_id: str
    email: str
    sign_on_only_mode: bool
    _users: object
    _bind: object

    def check_snapshot(self, user, disabled_identities) -> None:
        """Validate account facts returned by the caller's one final SQL read.

        Match the auth repository's local/legacy-provider identity semantics;
        an unrelated provider's identical subject cannot disable a local user.
        No I/O follows the caller's grant, policy and account snapshot.
        """
        from app.gateway.auth.mode import account_refusal
        from deerflow.persistence.user.access import turned_off

        if user is None or user.id != self.owner_user_id:
            raise AccessOff
        disabled_at = turned_off(user, [fact for fact in disabled_identities if fact is not None])
        if account_refusal(self._users._row_to_user(user, disabled_at), sign_on_only_mode=self.sign_on_only_mode) is not None:
            raise AccessOff

    async def __call__(self, owner_user_id: str, writer: AsyncSession) -> None:
        from app.gateway.auth.mode import account_refusal

        if owner_user_id != self.owner_user_id:
            raise AccessOff
        try:
            if not writer.in_transaction() or not writer.is_active or writer.get_bind() is not self._bind:
                raise AuthorityUnavailable
            # The writer retains its SQL ownership through caller cancellation;
            # it may only roll back after this borrowed cursor has finished.
            user = await await_drained(self._users.get_user_by_id(owner_user_id, session=writer))
            if user is None or str(user.id) != owner_user_id or account_refusal(user, sign_on_only_mode=self.sign_on_only_mode) is not None:
                raise AccessOff
        except AccessOff:
            raise
        except Exception:
            raise AuthorityUnavailable from None


def get_local_provider():
    # Keep catalog and operator imports independent of Gateway startup.
    from app.gateway.deps import get_local_provider as provider

    return provider()


async def ceilings(owner_user_id: str, *, prepared_config: AppConfig | None = None, session: AsyncSession | None = None) -> frozenset[str]:
    """Read the live human's route ceilings without a permissive error fallback.

    A lent ``session`` has a transaction open. It gives its connection back once the account is read: the configuration
    waits for a thread, which commands in sandboxes may hold for minutes, and a provider may need a connection itself.
    """
    from app.gateway.auth.mode import account_refusal
    from app.gateway.authz import resolve_route_permissions
    from deerflow.config.app_config import get_app_config

    try:
        if session is None:
            user = await get_local_provider().get_user(owner_user_id)
        else:
            user = await get_local_provider().get_user(owner_user_id, session=session)
            await session.rollback()
        if user is None or str(user.id) != owner_user_id or getattr(user, "disabled_at", None) is not None or getattr(user, "released_at", None) is not None:
            raise AccessOff
        config = prepared_config if prepared_config is not None else await await_drained(asyncio.to_thread(get_app_config))
        if account_refusal(user, sign_on_only_mode=config.auth.local.enabled is False) is not None:
            raise AccessOff
        permissions = frozenset(await resolve_route_permissions(user, is_internal=False, prepared_config=config.authorization, strict=True))
        if session is not None:
            await session.connection()
        return permissions
    except AccessOff:
        raise
    except Exception:
        raise AuthorityUnavailable from None


async def require(owner_user_id: str, *needed: str, prepared_config: AppConfig | None = None, session: AsyncSession | None = None) -> frozenset[str]:
    permissions = await ceilings(owner_user_id, prepared_config=prepared_config, session=session)
    if not set(needed).issubset(permissions):
        raise CeilingRefused
    return permissions


def internal_request(app, owner_user_id: str):
    """Build a trusted Gateway request attributed to the bound human owner.

    This carries identity, not the owner's route ceilings. Callers must require
    those ceilings and current bot authority before admitting an operation.
    """
    from types import SimpleNamespace

    from app.gateway.auth_disabled import AUTH_SOURCE_INTERNAL
    from app.gateway.internal_auth import INTERNAL_OWNER_USER_ID_HEADER_NAME, get_internal_user

    if not isinstance(owner_user_id, str) or not owner_user_id.strip() or owner_user_id != owner_user_id.strip():
        raise ValueError("An internal request requires an exact human owner")
    return SimpleNamespace(app=app, headers={INTERNAL_OWNER_USER_ID_HEADER_NAME: owner_user_id}, state=SimpleNamespace(user=get_internal_user(), auth_source=AUTH_SOURCE_INTERNAL), cookies={})


async def check_reply_resources(instances, view, message_kwargs):
    """The Gateway owns reservation. Only a network choice needs an early use check."""
    from deerflow.agent_instances.resident_preparation import require_free_room
    from deerflow.agents.human_input import read_human_input_response

    residents = getattr(instances, "residents", None)
    if residents is None:
        return
    reply = read_human_input_response(message_kwargs)
    if reply and reply["source"] == "sandbox_network" and reply["response_kind"] == "option":
        await residents.admit(view, work=False)
    else:
        residents.require_eligible(view)
    await require_free_room(instances.files, view)


class TelegramAuthority:
    """One collaborator shared by claim, part and final raw-dispatch checks.

    Fixed product/status text reads no private thread/run/agent definition, so its
    required read ceilings are (). A model source also needs `threads:read` and
    `runs:read`, and `delivery` validates its basis.
    """

    def __init__(self, *, links: BotLinkRepository, connections: ChannelConnectionRepository, app=None):
        self.links = links
        self.connections = connections
        self.app = app

    async def _instance_read(self, link: BotLink):
        """The synth's row and what this person holds of it. A deleted synth keeps the relations it had."""
        from deerflow.access import synths as agent_access
        from deerflow.agent_instances.contract import InstanceIdentity
        from deerflow.persistence.agent_instances.model import AgentInstanceRow

        async with self.links.session_factory() as session:
            row = await session.get(AgentInstanceRow, link.agent_ref)
            if row is None:
                raise AuthorityUnavailable
            return InstanceIdentity.from_row(row), await agent_access.access(session, row.id, link.owner_user_id, deleted=True)

    async def instance_identity(self, link: BotLink):
        """Host lifecycle metadata. The name is given only to a person who has access to the synth.

        What a person without access reads here is as generic as what the bot tells them: the synth's
        current name never reaches a notice, a profile or a list through this.
        """
        identity, held = await await_drained(self._instance_read(link))
        return identity if held is not None else replace(identity, name=WITHHELD_NAME)

    async def instance_policy(self, link: BotLink) -> str:
        from app.telegram_bots.policy import InstancePolicy

        if link.agent_kind != "instance":
            return "allowed"
        identity = await self.instance_identity(link)
        return await InstancePolicy(self.links.session_factory).get(identity.id)

    async def instance_lifecycle(self, link: BotLink):
        """Own every lifecycle SQL read through repeated cancellation."""
        return await await_drained(self._instance_lifecycle(link))

    async def _instance_lifecycle(self, link: BotLink):
        """Read a real target; unavailable services never imply deletion."""
        from deerflow.agent_instances.contract import AgentDenied
        from deerflow.agent_instances.service import AgentInstances

        agents = getattr(getattr(self.app, "state", None), "agent_instances", None)
        if type(agents) is not AgentInstances or agents.directory.session_factory.kw.get("bind") is not self.links.session_factory.kw.get("bind"):
            raise AuthorityUnavailable
        identity, held = await self._instance_read(link)
        if getattr(self.app.state, "agent_instances", None) is not agents:
            raise AuthorityUnavailable
        # Access settles first: a person without it is told the generic text, whatever became of the synth.
        if held is None:
            return "access.agent_off", replace(identity, name=WITHHELD_NAME)
        if identity.status == "deleted":
            return "agent.deleted", identity
        try:
            view = await self.instance_view(link)
        except (AgentDenied, CeilingRefused):
            if getattr(self.app.state, "agent_instances", None) is not agents:
                raise AuthorityUnavailable
            return "access.agent_off", replace(identity, name=WITHHELD_NAME)
        if getattr(self.app.state, "agent_instances", None) is not agents:
            raise AuthorityUnavailable
        return {"suspended": "agent.paused"}.get(view.status), view

    async def instance_view(self, link: BotLink):
        from deerflow.spaces.contract import PrincipalRef

        await require(link.owner_user_id, "agents:read")
        agents = getattr(getattr(self.app, "state", None), "agent_instances", None)
        if agents is None:
            raise AuthorityUnavailable
        return await agents.get(actor=PrincipalRef("human", link.owner_user_id), instance_id=link.agent_ref)

    async def instance_send_policy(
        self,
        link: BotLink,
        *,
        require_use: bool,
        bound: bool = True,
        require_inspect: bool = False,
        require_manage: bool = False,
        require_access: bool = False,
        read_paused: bool = False,
        expected_lifecycle: str | None = None,
        projection=None,
        before_snapshot=None,
    ) -> str:
        """Final point-in-time grant, target, policy and discard decision.

        Live host authority is checked first. The final joined SQL statement
        observes all mutable send facts together; no link refresh or separate
        policy/grant read can carry an earlier decision past a newer one.
        Source preparation after preflight runs outside that final reader.
        """
        from sqlalchemy import select

        from app.telegram_bots.link_access import access_of
        from app.telegram_bots.policy import POLICIES, pending_discard
        from deerflow.access import synths as agent_access
        from deerflow.agent_instances.contract import AgentDenied
        from deerflow.agent_instances.conversations import READABLE
        from deerflow.persistence.agent_instances.model import AgentInstanceRow
        from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow, TelegramInstancePolicyRow
        from deerflow.persistence.user.access import RoleLimitRow
        from deerflow.persistence.user.model import UserRow

        agents = getattr(getattr(self.app, "state", None), "agent_instances", None)
        if require_use:
            await self.instance_view(link)
            if agents.directory.session_factory.kw.get("bind") is not self.links.session_factory.kw.get("bind"):
                raise AuthorityUnavailable

        lifecycle_ceiling, lifecycle_decision = True, None
        if expected_lifecycle is not None:
            from app.telegram_bots.route_permissions import prepare_routes

            actual, _identity = await self.instance_lifecycle(link)
            if actual != expected_lifecycle:
                raise AuthorityUnavailable
            routes = await prepare_routes(self.links.session_factory)
            lifecycle_decision = await routes.evaluate(await routes.users.get_user_by_id(link.owner_user_id))
            lifecycle_ceiling = "agents:read" in lifecycle_decision.held

        if before_snapshot is not None:
            await before_snapshot()

        async def read():
            async with self.links.session_factory() as session:
                bot, instance, grant, policy = TelegramBotLinkRow, AgentInstanceRow, agent_access.people(), TelegramInstancePolicyRow
                query = (
                    select(bot, instance.status, grant.c.access, policy.policy)
                    .join(instance, instance.id == bot.agent_ref)
                    .outerjoin(grant, access_of(grant, instance, bot, link))
                    .outerjoin(policy, policy.instance_id == instance.id)
                    .where(bot.id == link.id)
                )
                if lifecycle_decision is not None:
                    query = query.add_columns(UserRow, RoleLimitRow).join(UserRow, UserRow.id == bot.owner_user_id).outerjoin(RoleLimitRow, RoleLimitRow.subject == UserRow.oauth_id)
                facts = (await session.execute(projection.extend(query) if projection is not None else query)).all()
                if not facts or any(tuple(row[:4]) != tuple(facts[0][:4]) for row in facts):
                    raise AuthorityUnavailable
                if lifecycle_decision is not None:
                    lifecycle_decision.check_snapshot(facts[0][4], [row[5] for row in facts])
                current, status, permissions, value = facts[0][:4]
                basis = ("owner_user_id", "agent_kind", "agent_ref", "bot_id", "token_revision", "binding_generation", "connection_id", "chat_id", "telegram_user_id")
                if any(getattr(current, key) != getattr(link, key) for key in basis) or bound and current.state != "connected":
                    raise AuthorityUnavailable
                value = "allowed" if value is None else value
                if value not in POLICIES:
                    raise AuthorityUnavailable
                allowed_statuses = READABLE if read_paused else ("active",)
                if require_use and (not agent_access.meets(permissions) or status not in allowed_statuses or pending_discard(current) is not None):
                    raise AgentDenied("The current Telegram send is unavailable")
                if expected_lifecycle is not None:
                    # The same order as `instance_lifecycle`: access, then deletion, then the account's ceiling.
                    actual = "access.agent_off" if not agent_access.meets(permissions) else "agent.deleted" if status == "deleted" else "access.agent_off" if not lifecycle_ceiling else {"suspended": "agent.paused"}.get(status)
                    if actual != expected_lifecycle or getattr(getattr(self.app, "state", None), "agent_instances", None) is not agents:
                        raise AuthorityUnavailable
                if require_access and not agent_access.meets(permissions):
                    raise AgentDenied("The current Telegram notice is unavailable")
                if require_manage and not agent_access.manages(permissions):
                    raise AgentDenied("The current Telegram manager action is unavailable")
                if require_inspect and not agent_access.meets(permissions):
                    raise AgentDenied("The current Telegram presentation is unavailable")
                if require_use and getattr(getattr(self.app, "state", None), "agent_instances", None) is not agents:
                    raise AuthorityUnavailable
                if projection is not None:
                    # The caller's source may add facts and veto this same
                    # final snapshot; every default policy check still runs.
                    projection.check(facts)
                if pending_discard(current) is not None and value != "off":
                    return "restoring"
                return value

        return await await_drained(read())

    async def admit_instance(self, link: BotLink, *, message_kwargs=None):
        """Check current Use before readiness, sandbox lifecycle and free file space."""
        return await self.admit_synth(await self.instance_view(link), message_kwargs=message_kwargs)

    async def admit_synth(self, view: InstanceIdentity, *, message_kwargs=None) -> InstanceIdentity:
        """The same for a synth that was just read. The machine reads and may wait on its own: lend it no session."""
        from app.gateway.storage_spaces import require_execution
        from deerflow.agent_instances.contract import AgentDenied

        if view.status != "active":
            raise AgentDenied("The agent is not active")
        await require_execution(self.app, view.id)
        await check_reply_resources(self.app.state.agent_instances, view, message_kwargs)
        return view

    async def prepare_live_owner(self, owner_user_id: str) -> LiveOwnerCheck:
        """Prepare strict policy off-writer, then recheck the human in its writer.

        The email is presentation only. No saved preflight grants authority to
        a missing/disabled/released/inert account at the later SQL check.
        """
        from app.gateway.auth.mode import account_refusal
        from app.gateway.deps import bind_user_repo
        from deerflow.config.app_config import get_app_config

        try:
            config = await await_drained(asyncio.to_thread(get_app_config))
            await await_drained(require(owner_user_id, prepared_config=config))
            sessions = self.links.session_factory
            users = bind_user_repo(sessions)
            user = await await_drained(users.get_user_by_id(owner_user_id))
            mode = config.auth.local.enabled is False
            if user is None or str(user.id) != owner_user_id or account_refusal(user, sign_on_only_mode=mode) is not None:
                raise AccessOff
            bind = sessions.kw.get("bind")
            if bind is None:
                raise AuthorityUnavailable
            return _PreparedLiveOwner(owner_user_id, str(user.email), mode, users, getattr(bind, "sync_engine", bind))
        except AccessOff:
            raise
        except Exception:
            raise AuthorityUnavailable from None

    async def _connection_matches(self, link: BotLink, *, states=("connected",), session=None) -> bool:
        if self.connections is None or link.state not in states or link.chat_id is None or link.telegram_user_id is None or link.connection_id is None:
            return False
        connection = await self.connections.find_connection_by_external_identity(provider="telegram", external_account_id=str(link.telegram_user_id), workspace_id=str(link.bot_id), session=session)
        return bool(
            connection
            and connection["id"] == link.connection_id
            and connection["owner_user_id"] == link.owner_user_id
            and connection["provider"] == "telegram"
            and connection["status"] == "connected"
            and connection["external_account_id"] == str(link.telegram_user_id)
            and connection["workspace_id"] == str(link.bot_id)
            and connection["bot_user_id"] == str(link.bot_id)
        )

    async def _supported_target(self, link: BotLink) -> str:
        if link.agent_kind == "lead_agent" and link.agent_ref == "lead_agent":
            return "ok"
        if link.agent_kind == "custom_agent":
            from deerflow.config.agents_config import load_agent_config

            try:
                await asyncio.to_thread(load_agent_config, link.agent_ref, user_id=link.owner_user_id)
            except FileNotFoundError:
                return "agent_unavailable"
            return "ok"
        if link.agent_kind == "instance":
            from deerflow.agent_instances.contract import AgentDenied

            if await self.instance_policy(link) == "off":
                return "policy_off"
            try:
                view = await self.instance_view(link)
            except (AgentDenied, CeilingRefused):
                return "agent_unavailable"
            from app.telegram_bots.policy import pending_discard

            if pending_discard(link) is not None:
                return "policy_restoring"
            if view.status == "suspended":
                return "instance_paused"
            return "ok" if view.status == "active" else "agent_unavailable"
        return "unsupported"

    async def target(self, link: BotLink, *, needed: tuple[str, ...] = (), session=None) -> str:
        """Current startup/reconcile target state; uncertainty raises, never holds. A lent ``session`` is for the person and the connection."""
        try:
            await require(link.owner_user_id, *needed, session=session)
            if link.state in {"held", "connected", "blocked"} and not await self._connection_matches(link, states=("held", "connected", "blocked"), session=session):
                return "held"
            if session is not None:
                await session.rollback()  # Its connection is not held for a file.
            return await self._supported_target(link)
        except AccessOff:
            return "held"
        except AuthorityUnavailable:
            raise
        except Exception:
            raise AuthorityUnavailable from None

    async def delivery(self, link: BotLink, item: OutboxItem, part: dict | None = None) -> DeliveryEligibility:
        from app.telegram_bots.producer import DeliveryEligibility, SourceGone, uses_model_source

        try:
            await require(link.owner_user_id)
            current = await self.links.get(link.id)
            fields = ("owner_user_id", "agent_kind", "agent_ref", "bot_id", "token_revision", "binding_generation", "chat_id", "telegram_user_id", "connection_id")
            if (
                current is None
                or any(getattr(current, field) != getattr(link, field) for field in fields)
                or item.link_id != link.id
                or item.owner_user_id != link.owner_user_id
                or item.binding_generation != link.binding_generation
                or item.chat_id != link.chat_id
                or not await self._connection_matches(current)
            ):
                return DeliveryEligibility.skip("link-not-connected")
            from app.telegram_bots.rejected_notices import eligibility as rejected_eligibility

            rejected = await rejected_eligibility(self, current, item)
            if rejected is not None:
                return rejected
            from app.telegram_bots import task_time_notices

            untold = await task_time_notices.eligibility(self.links.session_factory, current, item)
            if untold is not None:
                return untold
            policy = await self.instance_policy(current)
            if policy == "off":
                return DeliveryEligibility.skip("policy-off")

            async def allowed(*, read_paused=False):
                role_visible = any(value.get("source_ref", {}).get("key") in {"hello.synth", "help.agent"} and value.get("source_ref", {}).get("values", {}).get("role") for value in selected)
                files_replies = [value for value in selected if value.get("source_ref", {}).get("key") in {"refused.files_full", "refused.interrupted_recovery", "file.files_full", "file.too_large_in"}]
                files_link = any(value.get("url_button", {}).get("page") == "web.files" for value in files_replies)
                manager_text = any(
                    value.get("source_ref", {}).get("key") in {"refused.files_full", "file.files_full"}
                    and (value.get("source_ref", {}).get("values", {}).get("reader_is_manager") is True or value.get("url_button", {}).get("page") == "web.files")
                    or value.get("source_ref", {}).get("key") == "file.too_large_in"
                    and value.get("url_button", {}).get("page") == "web.files"
                    for value in files_replies
                )
                if current.agent_kind == "instance" and uses_model_source(item):
                    from app.telegram_bots.network import is_network_card

                    manager_text = manager_text or is_network_card(item, part)
                value = (
                    await self.instance_send_policy(current, require_use=target == "ok" or read_paused, require_inspect=bool(role_visible) or files_link, require_manage=manager_text, read_paused=read_paused)
                    if current.agent_kind == "instance"
                    else "allowed"
                )
                if value == "off":
                    return DeliveryEligibility.skip("policy-off")
                if value == "restoring":
                    return DeliveryEligibility.wait()
                return DeliveryEligibility.allow(protect_content=value == "protected")

            selected = [part] if part is not None else item.parts
            if uses_model_source(item) or not selected or any(not isinstance(value, dict) or set(value.get("source_ref", {})) != {"key", "values"} for value in selected):

                def validate_model():
                    from app.telegram_bots.model_source import validate_model_reply_basis

                    return validate_model_reply_basis(item, part)

                try:
                    proof = await await_drained(asyncio.to_thread(validate_model))
                except ValueError:
                    if not uses_model_source(item):
                        raise  # A Work or command answer is saved before its parts are written, so it may still become valid.
                    # A model's reply is saved whole. One that does not validate will not later, and waiting would keep it unseen for ever.
                    raise SourceGone from None
                if proof.kind == "network_denials":
                    from app.telegram_bots.network_notices import notice_eligibility

                    decision = await await_drained(notice_eligibility(self, current, item))
                    if decision is not None:
                        return decision
                scope = proof.record.scope
                if current.id != scope.link_id or any(
                    getattr(current, field) != getattr(scope, field) for field in ("owner_user_id", "agent_kind", "agent_ref", "bot_id", "connection_id", "telegram_user_id", "chat_id", "binding_generation")
                ):
                    return DeliveryEligibility.wait()
                await require(link.owner_user_id, "threads:read", "runs:read")
                target = await self._supported_target(current)
                if target == "instance_paused" and proof.kind in {"file_outputs", "human_input_files"}:
                    media_kinds = {"document", "photo", "album"}
                    version = item.payload.get("presentation_version", 0)
                    cleanup = item.payload.get("caption_cleanup", {})
                    cleanup_id = cleanup.get("part_id") if cleanup.get("state") == "pending" else None
                    media = (value for value in item.parts if value["kind"] in media_kinds and value["presentation_version"] == version)
                    pending_media = any(value["state"] in {"pending", "sending"} or value["part_id"] == cleanup_id for value in media)
                    if (part is None and pending_media) or (part is not None and part["kind"] in media_kinds):
                        return await allowed(read_paused=True)
                    file_warning = part is not None and "file_retry_source" in part
                    if part is not None and pending_media and part["kind"] in {"text", "edit"} and (proof.kind == "file_outputs" or file_warning):
                        # A preceding answer or file warning must not block the retained files that follow.
                        verdict = await allowed(read_paused=True)
                        return DeliveryEligibility.retire_part() if verdict.decision == "allow" else verdict
                if target != "ok":
                    return DeliveryEligibility.wait()
                return await allowed()
            if type(item.payload.get("reply_basis")) is dict and item.payload["reply_basis"].get("version") == 3:
                from app.telegram_bots.producer import validate_restart_reply_basis

                proof = await await_drained(asyncio.to_thread(validate_restart_reply_basis, item, part))
                scope = proof.record.scope
                if current.id != scope.link_id or any(
                    getattr(current, field) != getattr(scope, field) for field in ("owner_user_id", "agent_kind", "agent_ref", "bot_id", "connection_id", "telegram_user_id", "chat_id", "binding_generation")
                ):
                    return DeliveryEligibility.wait()
            target = await self._supported_target(current)
            # The producer validates the reserved status allowlist and shape.
            if target in {"agent_unavailable", "instance_paused"} and item.payload.get("delivery_kind") == "status_notice":
                return await allowed()
            if target == "instance_paused" and await task_time_notices.tells_of_pause(self.links.session_factory, item):
                return await allowed()
            if target != "ok":
                return DeliveryEligibility.wait()
            return await allowed()
        except AccessOff:
            return DeliveryEligibility.skip("disabled")
        except CeilingRefused:
            return DeliveryEligibility.skip("no-access")
        except SourceGone:
            raise
        except Exception:
            return DeliveryEligibility.wait()

    async def protect_notice(self, context: SendContext) -> bool:
        """Select fixed-notice protection without preventing access.off notices.

        The caller authorizes the lifecycle transition separately. No identity,
        generation or captured bound destination may be adopted from a successor.
        """
        from app.telegram_bots.producer import DeliveryClaimRetired

        link = await self.links.get(context.link_id)
        if (
            link is None
            or link.token_revision != context.token_revision
            or link.binding_generation != context.binding_generation
            or context.purpose == "bound_message"
            and link.chat_id != context.chat_id
            or link.agent_kind not in {"lead_agent", "custom_agent", "instance"}
        ):
            raise DeliveryClaimRetired
        if link.agent_kind != "instance":
            return False
        try:
            # A notice about the synth's setting is sent only to a person who still has access to it.
            policy = await self.instance_send_policy(
                link, require_use=context.purpose == "bound_message", bound=context.purpose == "bound_message", require_access=context.expected_policy is not None, expected_lifecycle=context.expected_lifecycle
            )
            if context.expected_policy is not None and policy != context.expected_policy:
                raise DeliveryClaimRetired
            if context.purpose == "bound_message" and policy in {"off", "restoring"}:
                raise DeliveryClaimRetired
            # Optional lifecycle notices remain possible after Use/account
            # withdrawal. Off or restoration never weakens their protection.
            return policy in {"protected", "off", "restoring"}
        except Exception:
            raise DeliveryClaimRetired from None


async def is_administrator(owner_user_id: str) -> bool:
    """Read the binding owner's effective administrator role at each use."""
    try:
        user = await get_local_provider().get_user(owner_user_id)
        return user is not None and user.system_role == "admin" and getattr(user, "role_limit", None) != "user"
    except Exception:
        # Missing or unreadable accounts confer no administrator presentation.
        return False
