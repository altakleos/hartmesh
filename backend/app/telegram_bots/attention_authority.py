"""Current binding, account, role and instance authority for complete Work reads."""

from sqlalchemy import or_, select

from app.telegram_bots.attention_scope import scoped_projection
from app.telegram_bots.authority import AuthorityUnavailable, CeilingRefused, _PreparedLiveOwner
from app.telegram_bots.link_access import access_of
from app.telegram_bots.policy import POLICIES, pending_discard
from app.telegram_bots.route_permissions import prepare_routes
from app.telegram_bots.statement_aliases import one_statement
from app.telegram_bots.task_relations import related, with_relations
from deerflow.access import synths as agent_access
from deerflow.agent_instances.contract import AgentDenied
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.channel_connections.model import ChannelConnectionRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow, TelegramInstancePolicyRow
from deerflow.persistence.user.access import DisabledIdentityRow, RoleLimitRow
from deerflow.persistence.user.model import UserRow

_SCOPE = ("id", "owner_user_id", "agent_kind", "agent_ref", "bot_id", "token_revision", "binding_generation", "connection_id", "telegram_user_id", "chat_id")


async def current_attention(host, captured, *, projection=None):
    check = await prepare_attention(host, captured)
    return await check(projection=projection)


async def prepare_attention(host, captured, *, require_inspect=True, work_id=None):
    """Prepare off-writer configuration, then permit a shared transaction read.

    A projection that reads tasks is checked against each of them (``task_relations``).
    ``work_id`` names the task where a projection does not read it.
    """
    agents = host.work.agents
    engine = host.links.session_factory.kw.get("bind")
    if captured.agent_kind != "instance" or host.work._sf.kw.get("bind") is not engine:
        raise AgentDenied("Attention requires an instance binding")
    if getattr(host.authority.app.state, "agent_instances", None) is not agents:
        raise AuthorityUnavailable()
    routes = await prepare_routes(host.links.session_factory)
    # The joined snapshot supplies account facts. Capture its mode from the
    # same configuration as the provider, without a second config preparation.
    owner = _PreparedLiveOwner(captured.owner_user_id, "", routes.sign_on_only, routes.users, engine.sync_engine)
    bot, instance, grant, policy, connection = TelegramBotLinkRow, AgentInstanceRow, agent_access.people(), TelegramInstancePolicyRow, ChannelConnectionRow
    query = (
        select(bot, instance, grant.c.access, policy.policy, connection, UserRow, DisabledIdentityRow, RoleLimitRow)
        .join(instance, instance.id == bot.agent_ref)
        .join(grant, access_of(grant, instance, bot, captured))
        .outerjoin(policy, policy.instance_id == instance.id)
        .join(connection, connection.id == bot.connection_id)
        .join(UserRow, UserRow.id == bot.owner_user_id)
        .outerjoin(DisabledIdentityRow, or_(DisabledIdentityRow.subject == UserRow.id, DisabledIdentityRow.subject == UserRow.oauth_id))
        .outerjoin(RoleLimitRow, RoleLimitRow.subject == UserRow.oauth_id)
        .where(bot.id == captured.id)
    )

    base_query = query

    async def check(*, projection=None, session=None):
        projection = scoped_projection(projection)
        with one_statement():
            source = projection.extend(base_query) if projection is not None else base_query
        width = len(source.column_descriptions)
        query = with_relations(source, captured.owner_user_id, work_id=work_id)

        async def snapshot(held=None):
            if session is None:
                async with host.links.session_factory() as reader:
                    rows = (await reader.execute(query)).all()
            else:
                if session.get_bind() is not engine.sync_engine or not session.in_transaction() or not session.is_active:
                    raise AuthorityUnavailable()
                rows = (await session.execute(query.execution_options(populate_existing=True))).all()
            routes.check_configuration()
            if getattr(host.authority.app.state, "agent_instances", None) is not agents:
                raise AuthorityUnavailable()
            if not rows:
                raise AgentDenied("Attention is unavailable")
            rows = related(rows, width, unread=getattr(projection, "ends_unread_work", False))
            current, target, permissions, value, bound, user = rows[0][:6]
            owner.check_snapshot(user, [row[6] for row in rows])
            value = "allowed" if value is None else value
            if (
                any(getattr(current, key) != getattr(captured, key) for key in _SCOPE)
                or current.state != "connected"
                or current.health != "ok"
                or target.status != "active"
                or not agent_access.meets(permissions)
                or value not in POLICIES
                or value == "off"
                or pending_discard(current) is not None
                or (bound.owner_user_id, bound.provider, bound.status, bound.external_account_id, bound.workspace_id, bound.bot_user_id)
                != (current.owner_user_id, "telegram", "connected", str(current.telegram_user_id), str(current.bot_id), str(current.bot_id))
            ):
                raise AgentDenied("Attention is unavailable")
            if projection is not None:
                qualified = getattr(projection, "check_with_permissions", None)
                if qualified is None:
                    projection.check(rows)
                elif held is not None:
                    qualified(rows, held)
            return routes.row_user(user, [row[7] for row in rows]), (permissions, value, target.generation, target.definition_revision)

        user, target_basis = await snapshot()
        decision = await routes.evaluate(user)
        held = decision.held
        # Provider evaluation may await. The final joined read covers account,
        # role limits, binding, grants and policy together after that preparation.
        current_user, current_target = await snapshot(held)
        if routes.principal(current_user) != decision.principal or current_target != target_basis:
            raise AuthorityUnavailable()
        if "agents:read" not in held:
            raise CeilingRefused()
        return held, target_basis

    return check
