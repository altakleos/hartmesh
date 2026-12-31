"""Manager admission for actual instance network requests; no policy grants here."""

from sqlalchemy import and_, or_, select

from app.telegram_bots.callbacks import CallbackRefused
from app.telegram_bots.link_access import access_of
from app.telegram_bots.policy import POLICIES, pending_discard
from deerflow.access import synths as agent_access
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow, TelegramCallbackRow, TelegramInstancePolicyRow, TelegramOutboxRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow


def is_temporary_allow(kwargs):
    reply = kwargs.get("human_input_response", {})
    return reply.get("source") == "sandbox_network" and reply.get("option_id") == "allow_temporary"


def interrupted_choice(proof):
    row = proof.get("row", {})
    facts = proof.get("error", {}).get("facts", {})
    return row.get("status") == "interrupted" or (row.get("status") == "error" and (row.get("stop_reason") == "network-allow-unapplied" or facts.get("name") == "ResidentInterrupted"))


async def suppress_interrupted_retry(session, parent):
    """Older queued outcomes can already contain a Try again button."""
    from app.telegram_bots.inbox import _callback_owner, publication_identity

    basis = parent.payload.get("turn_outcome_basis", {})
    publication = basis.get("publication", {})
    callback_id = publication.get("owner_callback_id")
    if callback_id is None or not interrupted_choice(basis.get("proof", {})):
        return False
    owner = await session.get(TelegramCallbackRow, callback_id)
    if owner is None or owner.link_id != parent.link_id:
        return True
    _, stage = _callback_owner(owner.payload, callback_id)
    if stage.record is None or publication_identity(stage.record) != publication:
        return True
    return is_temporary_allow(stage.human_message_kwargs)


async def _website_choice(callbacks, saved, callback_id, details):
    """Read the answer staged by the original tap, never the receipt's wording."""
    from app.telegram_bots.inbox import _callback_owner
    from app.telegram_bots.producer import SourceGone, _canonical_primary

    row = await callbacks.get(callback_id)
    basis = saved.item.payload["reply_basis"]
    if (
        row is None
        or row.kind != "network"
        or (row.link_id, row.chat_id, row.binding_generation) != (saved.link.id, saved.item.chat_id, saved.link.binding_generation)
        or row.payload.get("thread_id") != basis["publication"]["scope"]["thread_id"]
        or row.payload.get("host") != details["host"]
        or row.payload.get("port") != details["port"]
    ):
        raise SourceGone
    try:
        owner, stage = _callback_owner(row.payload, callback_id)
    except ValueError:
        raise SourceGone from None
    submitted = stage.submission
    if (
        not submitted
        or submitted["version"] != 1
        or submitted["gesture"].get("callback_id") != callback_id
        or submitted["gesture"]["callback_kind"] != "network"
        or submitted["source_outbox_id"] != row.payload.get("anchor_outbox_id")
        or submitted["source_outbox_id"] != owner["source_outbox_id"]
        or _canonical_primary(submitted["parent_publication"]) != _canonical_primary(basis["publication"])
        or _canonical_primary(submitted["request_basis"]) != _canonical_primary(basis["outcome"]["request_basis"])
    ):
        raise SourceGone
    answer = stage.human_message_kwargs["human_input_response"]
    if answer["option_id"] != row.payload.get("option_id") or answer["request_id"] != row.payload.get("request_id"):
        raise SourceGone
    return answer["option_id"]


async def website_presentation(callbacks, saved, request, locale):
    """Translate only verified network cards. Keep saved parts and callback authority intact."""
    from app.telegram_bots.callbacks import canonical_keyboard
    from app.telegram_bots.card_shape import same_buttons
    from app.telegram_bots.human_input import present_request, site_choice, site_host
    from app.telegram_bots.inbox import PublicationScope
    from app.telegram_bots.producer import SourceGone
    from app.telegram_bots.render import render, render_plain
    from app.telegram_bots.split import split_html, visible_text

    basis = saved.item.payload["reply_basis"]
    step = basis.get("step_id") or ""
    scope = PublicationScope(**basis["publication"]["scope"])
    view = present_request(request, scope=scope, reply_to_message_id=saved.part["reply_to_message_id"], locale=locale)
    html = "".join(part["html"] for part in view.parts)
    labels = ()
    if step.startswith(("answer:", "closed:")):
        if basis["keyboard"] or not view.keyboard:
            raise SourceGone
        details = request["details"]
        if step.startswith("answer:"):
            option = await _website_choice(callbacks, saved, step.removeprefix("answer:"), details)
            key, values = site_choice(details, option)
            html += "\n\n" + render(key, locale, **values)
        else:
            html = render("net.cancelled_request" if scope.agent_kind == "instance" else "net.cancelled", locale, host=site_host(details))
    elif not step or step.startswith("reopen:"):
        if not same_buttons(basis["keyboard"], canonical_keyboard(view.keyboard)):
            raise SourceGone
        labels = tuple(tuple(render_plain(b["label"], locale, **b.get("label_values", {})) for b in line) for line in view.keyboard)
    else:
        # A keyboard-clear edit sends no text and has no controls.
        if not saved.part.get("remove_keyboard"):
            raise SourceGone
    parts = split_html(html)
    if len(parts) != len(basis.get("human_input_parts", basis["parts"])):
        raise SourceGone
    body = parts[saved.part["source_ref"]["values"]["part"]]
    return (visible_text(body) if saved.part.get("plain_fallback") else body), labels


async def expired_choice(authority, link, thread_id, kwargs):
    """A queue entry can expire before it owns any publication or run."""
    import asyncio

    from fastapi import Request

    from app.gateway.checkpoint_lineage import checkpoint_messages
    from app.gateway.services import _open_network_card, build_checkpoint_state_accessor
    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
    from deerflow.agent_instances.network_answers import NetworkRequestExpired, require_original
    from deerflow.agent_instances.runtime import check_network_decision
    from deerflow.agents.human_input import read_human_input_response
    from deerflow.sandbox.overwrite import unwrap_sandbox
    from deerflow.spaces.contract import PrincipalRef
    from deerflow.utils.assembly_io import run_assembly
    from deerflow.utils.file_io import await_drained

    if link.agent_kind != "instance" or not thread_id:
        return False
    reply = read_human_input_response(kwargs)
    if not reply or reply["source"] != "sandbox_network" or reply["response_kind"] != "option":
        return False
    try:
        state = authority.app.state
        await authority.instance_view(link)
        execution = await state.agent_conversations.execution(actor=PrincipalRef("human", link.owner_user_id), thread_id=thread_id, require_ready=False)
        if execution.instance.id != link.agent_ref or not agent_access.manages(execution.instance.access):
            return False
        await await_drained(asyncio.to_thread(check_network_decision, {AGENT_EXECUTION_CONTEXT_KEY: execution}, reply["option_id"]))
        inspection = await state.agent_conversations.inspection(actor=execution.requester, thread_id=thread_id)
        request = Request({"type": "http", "app": authority.app})
        accessor, head = await run_assembly(build_checkpoint_state_accessor, request, thread_id=thread_id, agent_inspection=inspection)
        residents = execution.authority.instances.residents
        async with residents.entry(execution.instance).lock:
            snapshot = await accessor.aget(head)
            card = _open_network_card(checkpoint_messages(snapshot), reply)
            if not any(option["id"] == reply["option_id"] and option["value"] == reply["value"] for option in card["options"]):
                return False
            sandbox, _ = unwrap_sandbox(snapshot.values["sandbox"])
            await require_original(execution, sandbox["sandbox_id"])
    except NetworkRequestExpired:
        return True
    except Exception:
        # This read cannot admit a choice. An inconclusive read leaves the
        # normal queue rules and the Gateway's mandatory verification in force.
        return False
    return False


def is_network_card(item, part=None):
    """Called after closed reply-basis validation; file parts own no card authority."""
    basis = item.payload.get("reply_basis", {})
    if basis.get("version") not in {5, 7}:
        return False
    from app.telegram_bots.producer import _FINAL_PARTS

    if part is None:
        version = item.payload.get("presentation_version", 0)
        part = next((value for value in item.parts if value.get("presentation_version") == version and value.get("state") not in _FINAL_PARTS), None)
    selected = [part] if part is not None else []
    if not any(value.get("source_ref", {}).get("key") == "human_input.presentation" for value in selected):
        return False
    return any(button.get("kind") == "network" for row in basis["keyboard"] for button in row)


async def check_network_manager(host, link, writer, owner, *, captured=None, notice_manager=None):
    """Borrow the UI writer; its final joined snapshot precedes commit/effect."""
    agents = getattr(getattr(host.authority.app, "state", None), "agent_instances", None)
    engine = host.links.session_factory.kw.get("bind")
    if agents is None or agents.directory.session_factory.kw.get("bind") is not engine or writer.bind is not engine or not writer.in_transaction():
        raise CallbackRefused()
    bot, instance, grant, policy = TelegramBotLinkRow, AgentInstanceRow, agent_access.people(), TelegramInstancePolicyRow
    statement = (
        select(bot, instance.status, grant.c.access, policy.policy, UserRow, DisabledIdentityRow)
        .join(instance, instance.id == bot.agent_ref)
        .outerjoin(grant, access_of(grant, instance, bot, link))
        .outerjoin(policy, policy.instance_id == instance.id)
        .join(UserRow, UserRow.id == bot.owner_user_id)
        .outerjoin(DisabledIdentityRow, or_(DisabledIdentityRow.subject == UserRow.id, DisabledIdentityRow.subject == UserRow.oauth_id))
        .where(bot.id == link.id)
        .execution_options(populate_existing=True)
    )
    if captured is not None:
        statement = statement.add_columns(TelegramOutboxRow).join(TelegramOutboxRow, and_(TelegramOutboxRow.id == captured.item.id, TelegramOutboxRow.link_id == bot.id))
        if notice_manager is not None:
            from sqlalchemy.orm import aliased

            from app.telegram_bots.network_notices import validate_notice

            if type(notice_manager) is not bool:
                raise CallbackRefused()
            validate_notice(captured.item, captured.part)
            primary = aliased(TelegramOutboxRow)
            statement = statement.add_columns(primary).outerjoin(primary, primary.id == captured.item.payload["reply_basis"]["parent_id"])
        else:
            version = captured.item.payload.get("presentation_version", 0)
            groups = {part["callback_group_id"] for part in captured.item.parts if part.get("presentation_version") == version and part.get("source_ref", {}).get("key") == "human_input.presentation" and part.get("callback_group_id")}
            if len(groups) != 1:
                raise CallbackRefused()
            statement = statement.add_columns(TelegramCallbackRow).outerjoin(TelegramCallbackRow, TelegramCallbackRow.group_id == next(iter(groups)))
    rows = (await writer.execute(statement)).all()
    if not rows:
        raise CallbackRefused()
    current, status, permissions, value, user, _ = rows[0][:6]
    owner.check_snapshot(user, [row[5] for row in rows])
    value = "allowed" if value is None else value
    fields = ("owner_user_id", "agent_kind", "agent_ref", "bot_id", "token_revision", "binding_generation", "connection_id", "telegram_user_id", "chat_id")
    if (
        any(getattr(current, key) != getattr(link, key) for key in fields)
        or current.state != "connected"
        or current.health != "ok"
        or status != "active"
        or not agent_access.meets(permissions)
        or value not in POLICIES
        or value == "off"
        or pending_discard(current) is not None
        or getattr(host.authority.app.state, "agent_instances", None) is not agents
    ):
        raise CallbackRefused()
    manager = agent_access.manages(permissions)
    if notice_manager is not None and manager is not notice_manager:
        raise CallbackRefused()
    if notice_manager is None and not manager:
        raise CallbackRefused("net.blocked_ask")
    if captured is not None:
        from app.telegram_bots.callbacks import _validate_rows
        from app.telegram_bots.producer import Outbox, _item

        parent = rows[0][6]
        fresh = Outbox._sending(current, parent, link_id=link.id, part_id=captured.part["part_id"], claim_owner=captured.claim_owner, claim_id=captured.claim_id, token_revision=captured.token_revision)
        if fresh != captured:
            raise CallbackRefused()
        if notice_manager is not None:
            from app.telegram_bots.network_notices import parent_ready

            if rows[0][7] is None or not parent_ready(captured.item, _item(rows[0][7]), state=rows[0][7].state):
                raise CallbackRefused()
        else:
            controls = {row[7].id: row[7] for row in rows if row[7] is not None}
            _validate_rows(parent, list(controls.values()))
            for control in controls.values():
                host.callbacks._usable(control)
    return value


async def authorize_network_card(host, captured, *, _notice_manager=None):
    """Final SDK decision shares one snapshot for grants, account, claim and UI."""
    from app.telegram_bots.authority import AccessOff, AuthorityUnavailable, CeilingRefused, require
    from app.telegram_bots.producer import DeliveryClaimRetired
    from deerflow.utils.file_io import await_drained

    async def perform():
        try:
            await require(captured.link.owner_user_id, "agents:read")
            owner = await host.prepare_live_owner(captured.link.owner_user_id)
            async with host.links.session_factory() as reader, reader.begin():
                policy = await check_network_manager(host, captured.link, reader, owner, captured=captured, notice_manager=_notice_manager)
                if policy == "protected" and not captured.part.get("protect_content"):
                    raise DeliveryClaimRetired()
        except (AccessOff, AuthorityUnavailable, CeilingRefused, ValueError, PermissionError):
            raise DeliveryClaimRetired() from None

    return await await_drained(perform())


async def authorize_network_notice(host, captured, *, manager):
    if type(manager) is not bool:
        from app.telegram_bots.producer import DeliveryClaimRetired

        raise DeliveryClaimRetired()
    return await authorize_network_card(host, captured, _notice_manager=manager)
