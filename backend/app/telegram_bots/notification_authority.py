"""One final SQL snapshot of notification preferences and send authority."""

import asyncio
from datetime import timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select

from app.telegram_bots.notifications import aware, preference_skip
from app.telegram_bots.settings import _snapshot
from deerflow.access import schedules as schedules_access
from deerflow.persistence.channel_connections.model import ChannelConnectionRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow, TelegramOutboxRow, TelegramPersonSettingsRow
from deerflow.persistence.user.access import DisabledIdentityRow, RoleLimitRow
from deerflow.persistence.user.model import UserRow
from deerflow.utils.file_io import await_drained


async def authorize_notification(host, captured, *, silent, now):
    """Prepare external readers first; check mutable SQL facts together last."""
    from app.telegram_bots.authority import AccessOff, AuthorityUnavailable
    from app.telegram_bots.producer import DeliveryClaimRetired
    from app.telegram_bots.rejected_notices import RejectedProjection, owns
    from app.telegram_bots.route_permissions import prepare_routes

    async def read():
        owner = await host.authority.prepare_live_owner(captured.link.owner_user_id)
        rejected = RejectedProjection(captured.link, captured.item) if owns(captured.item) else None
        source_routes = None
        if rejected is not None and rejected.source_is_synth:
            routes = await prepare_routes(host.links.session_factory)
            source_routes = await routes.evaluate(await routes.users.get_user_by_id(captured.link.owner_user_id))
            if "agents:read" not in source_routes.held:
                raise DeliveryClaimRetired()
        preferences = await host.settings.get(captured.link.owner_user_id)
        if preferences is None:
            raise DeliveryClaimRetired()
        zone = await asyncio.to_thread(ZoneInfo, preferences.timezone)
        bot, delivery, settings, connection = TelegramBotLinkRow, TelegramOutboxRow, TelegramPersonSettingsRow, ChannelConnectionRow
        query = (
            select(bot, delivery, settings, connection, UserRow, DisabledIdentityRow)
            .join(delivery, and_(delivery.link_id == bot.id, delivery.id == captured.item.id))
            .join(settings, settings.owner_user_id == bot.owner_user_id)
            .join(connection, connection.id == bot.connection_id)
            .join(UserRow, UserRow.id == bot.owner_user_id)
            .outerjoin(DisabledIdentityRow, or_(DisabledIdentityRow.subject == UserRow.id, DisabledIdentityRow.subject == UserRow.oauth_id))
            .where(bot.id == captured.link.id)
            .execution_options(populate_existing=True)
        )
        agents = None
        if captured.link.agent_kind == "instance":
            from app.telegram_bots.link_access import access_of
            from deerflow.access import synths as agent_access
            from deerflow.access import tasks as task_access
            from deerflow.agent_instances import timed_tasks
            from deerflow.persistence.agent_instances.model import AgentInstanceRow
            from deerflow.persistence.telegram_bots.model import TelegramInstancePolicyRow

            person = agent_access.people()
            agents = getattr(getattr(host.authority.app, "state", None), "agent_instances", None)
            if agents is None or agents.directory.session_factory.kw.get("bind") is not host.links.session_factory.kw.get("bind"):
                raise DeliveryClaimRetired()
            query = (
                query.add_columns(AgentInstanceRow, person.c.access, TelegramInstancePolicyRow.policy)
                .join(AgentInstanceRow, AgentInstanceRow.id == bot.agent_ref)
                .join(person, access_of(person, AgentInstanceRow, bot, captured.link))
                .outerjoin(TelegramInstancePolicyRow, TelegramInstancePolicyRow.instance_id == AgentInstanceRow.id)
            )
            if timed_tasks.SYNTH_TASKS_READY and captured.item.work_id is not None:
                # The task may have been closed to this person since the message was prepared.
                query = query.where(task_access.may_read_now(captured.item.work_id, captured.link.owner_user_id))
        if rejected is not None:
            query = rejected.extend(query)
        task_id = captured.item.payload.get("scheduled_task")
        if task_id is not None:
            from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

            # A queued task notice belongs to its task's current owner and
            # ordinary-chat binding through the final dispatch boundary.
            task = ScheduledTaskRow
            query = query.join(task, and_(task.id == task_id, schedules_access.owned_by(task, bot.owner_user_id))).where(bot.agent_kind == "lead_agent", bot.agent_ref == "lead_agent")
        time_id = captured.item.payload.get("task_time")
        if time_id is not None:
            from app.telegram_bots.task_time_notices import may_speak, still_told
            from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
            from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
            from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

            if agents is None:
                raise DeliveryClaimRetired()
            time, piece, task, details = ScheduledTaskRunRow, ScheduledTaskPieceRow, ScheduledTaskRow, ScheduledTaskDetailsRow
            query = query.join(time, time.id == time_id).join(piece, piece.occurrence_id == time.id).join(task, task.id == time.task_id).join(details, details.task_id == task.id).where(still_told(), may_speak())
        if source_routes is not None:
            query = query.add_columns(RoleLimitRow).outerjoin(RoleLimitRow, RoleLimitRow.subject == UserRow.oauth_id)
        async with host.links.session_factory() as reader:
            facts = (await reader.execute(query)).all()
        if not facts:
            raise DeliveryClaimRetired()
        current, row, saved_settings, bound, user, _disabled = facts[0][:6]
        owner.check_snapshot(user, [fact[5] for fact in facts])
        latest = host.outbox._sending(
            current,
            row,
            link_id=captured.link.id,
            part_id=captured.part["part_id"],
            claim_owner=captured.claim_owner,
            claim_id=captured.claim_id,
            token_revision=captured.token_revision,
        )
        scope = ("id", "owner_user_id", "agent_kind", "agent_ref", "bot_id", "token_revision", "binding_generation", "connection_id", "telegram_user_id", "chat_id")
        if latest.part != captured.part or latest.item != captured.item or any(getattr(latest.link, field) != getattr(captured.link, field) for field in scope):
            raise DeliveryClaimRetired()
        if (bound.owner_user_id, bound.provider, bound.status, bound.external_account_id, bound.workspace_id, bound.bot_user_id) != (
            current.owner_user_id,
            "telegram",
            "connected",
            str(current.telegram_user_id),
            str(current.bot_id),
            str(current.bot_id),
        ):
            raise DeliveryClaimRetired()
        if agents is not None:
            from app.telegram_bots.policy import POLICIES, pending_discard

            instance, permissions, policy = facts[0][6:9]
            policy = "allowed" if policy is None else policy
            if (
                instance.status != "active"
                and time_id is None  # may_speak() decided it in the query.
                or not agent_access.meets(permissions)
                or policy not in POLICIES
                or policy == "off"
                or policy == "protected"
                and not captured.part.get("protect_content")
                or pending_discard(current) is not None
                or getattr(getattr(host.authority.app, "state", None), "agent_instances", None) is not agents
            ):
                raise DeliveryClaimRetired()
        if rejected is not None:
            rejected.check(facts)
            if agents is not None and policy == "protected":
                raise DeliveryClaimRetired()
        if source_routes is not None:
            try:
                source_routes.check_snapshot(user, [fact[-1] for fact in facts])
            except AuthorityUnavailable:
                raise DeliveryClaimRetired() from None
        actual = _snapshot(saved_settings)
        if actual.timezone != preferences.timezone or preference_skip(latest.item, actual, now):
            raise DeliveryClaimRetired()
        # Use the prepared zone object: this final projection performs no I/O.
        local = now.astimezone(zone)
        minute, start, end = local.hour * 60 + local.minute, actual.quiet_start_minute, actual.quiet_end_minute
        quiet = actual.quiet_enabled and (minute >= start or minute < end if start > end else start <= minute < end)
        recent = current.last_update_at is not None and now - aware(current.last_update_at) <= timedelta(seconds=host.config.outbox.recent_act_seconds)
        actual_silent = bool(row.silent or captured.part.get("silent") or quiet and not recent)
        if actual_silent != bool(silent):
            raise DeliveryClaimRetired()

    try:
        await await_drained(read())
    except AccessOff:
        raise DeliveryClaimRetired() from None
