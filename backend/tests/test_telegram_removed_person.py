"""A person who lost access to a synth learns nothing about it through their Telegram bot.

The real managed supervisor, SQL and offline SDK. After access ends the synth is renamed, its Telegram
setting changed or the synth deleted, and the person's bot says only that it is not available.
"""

import asyncio
from uuid import uuid4

import pytest
from _telegram_repository_test_support import db as db
from sqlalchemy import update
from test_telegram_bot_adapter import message as sent_message
from test_telegram_instance_lifecycle import lifecycle as lifecycle
from test_telegram_supervisor import _supervisor_logging as _supervisor_logging

from app.telegram_bots.render import render
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio

SECRET = "Secret new name"
GENERIC = render("access.agent_off", "en")


async def lose_access(e, *, reconcile=True):
    """The synth goes to someone else, and the person is left with nothing."""
    owner = str(uuid4())
    async with e.db.sessions.begin() as writer:
        writer.add(UserRow(id=owner, email="new-owner@example.com", system_role="user"))
        await e.db.hold(writer, e.link.agent_ref, e.link.owner_user_id, None, next_owner=owner)
    if reconcile:
        await e.supervisor.reconcile()
        assert (await e.db.links.get(e.link.id)).health == "agent_unavailable"
    return owner


async def rename(e, **values):
    async with e.db.sessions.begin() as writer:
        await writer.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == e.link.agent_ref).values(name=SECRET, **values))


def said(e):
    return [call.parameters["text"] for call in e.runtime.normal.calls if call.endpoint == "sendMessage"]


def told(e):
    """Everything the SDK was asked to send or set, as text."""
    return " ".join(str(call.parameters) for call in e.runtime.normal.calls)


@pytest.mark.parametrize("value", ["protected", "off"])
async def test_a_policy_change_tells_a_removed_person_nothing_of_the_synth(lifecycle, value):
    from app.telegram_bots.policy import InstancePolicy

    e = lifecycle
    owner = await lose_access(e)
    await rename(e)
    for _ in range(3):
        sent_message(e.runtime.normal)

    async def current(_session):
        return None

    await InstancePolicy(e.db.sessions).set(e.link.agent_ref, value, updated_by=owner, check_current=current)
    await e.supervisor.reconcile()
    await asyncio.sleep(0.2)
    assert SECRET not in told(e)
    assert set(said(e)) <= {GENERIC}, said(e)


async def test_a_deleted_synth_tells_a_removed_person_nothing_and_leaves_no_name_for_the_web(lifecycle):
    e = lifecycle
    await lose_access(e)
    await rename(e, status="deleted")
    sent_message(e.runtime.normal)
    e.runtime.normal.enqueue("setMyDescription", result=True)
    await e.supervisor.reconcile()
    assert SECRET not in told(e)
    assert set(said(e)) <= {GENERIC}, said(e)
    assert not any(row.get("agent_name") == SECRET for row in await e.db.links.removed_for_owner(e.link.owner_user_id))


async def test_a_deleted_synth_still_tells_the_people_who_had_access_to_it(lifecycle):
    e = lifecycle
    await rename(e, status="deleted")
    sent_message(e.runtime.normal)
    e.runtime.normal.enqueue("setMyDescription", result=True)
    await e.supervisor.reconcile()
    assert any(SECRET in text and "was deleted" in text for text in said(e))
    assert [row["agent_name"] for row in await e.db.links.removed_for_owner(e.link.owner_user_id)] == [SECRET]


async def test_a_new_name_is_not_pushed_to_the_bot_of_a_removed_person(lifecycle):
    e = lifecycle
    await lose_access(e)
    await rename(e)
    e.runtime.normal.enqueue_get_me(bot_id=e.link.bot_id)
    for endpoint in ("setMyName", "setMyShortDescription", "setMyDescription", "setMyCommands", "setChatMenuButton", "setMyProfilePhoto"):
        e.runtime.normal.enqueue(endpoint, result=True)
    await e.supervisor.profile_sync.push(await e.db.links.get(e.link.id), parts=frozenset({"name", "descriptions", "commands", "picture"}))
    assert SECRET not in told(e)
    assert (await e.db.links.get(e.link.id)).bot_name != SECRET


@pytest.mark.parametrize("removed", [None, "before-planning", "after-planning", "final-snapshot", "ceiling-snapshot"])
async def test_the_stop_of_a_removed_persons_bot_is_not_reported_by_name_through_another_bot(lifecycle, removed, monkeypatch):
    """The notice that names the stopped bot goes through the person's other bot, so it must not name a synth they lost."""
    from _telegram_repository_test_support import code_of, welcome
    from sqlalchemy import select

    from app.telegram_bots.notification_authority import authorize_notification
    from app.telegram_bots.producer import DeliveryClaimRetired, _item
    from app.telegram_bots.rejected_notices import RejectedNotices
    from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow, TelegramOutboxRow

    e = lifecycle
    owner = e.link.owner_user_id
    chat = await e.db.links.add(owner_user_id=owner, agent_kind="lead_agent", agent_ref="lead_agent", bot_id=9_000_000_077, bot_username="chat_fixture_bot", encrypted_token="wrapped-fixture", actor_id=owner)
    await e.db.links.bind(
        chat,
        telegram_user_id=e.link.telegram_user_id,
        chat_id=e.link.chat_id,
        first_name="Fixture",
        username=None,
        code=code_of(await e.db.links.mint_code(chat)),
        start_identity={"update_id": 2301, "message_id": 2301, "chat_id": e.link.chat_id},
        hello_parts=welcome("hello.chat"),
    )
    if removed == "before-planning":
        await lose_access(e)
        await rename(e)
    async with e.db.sessions.begin() as writer:
        (await writer.get(TelegramBotLinkRow, e.link.id)).health = "token_rejected"
    planned = await RejectedNotices(e.supervisor).plan(await e.db.links.get(e.link.id))
    async with e.db.sessions() as reader:
        everything = " ".join(str(row.payload) + str(row.parts) for row in await reader.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.dedupe_key.like("rejected:%"))))
    if removed == "before-planning":
        assert SECRET not in everything and "Fixture employee" not in everything
    else:
        assert planned is not None and "Fixture employee" in everything
    if removed == "after-planning":
        await lose_access(e, reconcile=False)
        async with e.db.sessions() as reader:
            item = _item(await reader.get(TelegramOutboxRow, planned))
        decision = await e.live.authority.delivery(await e.db.links.get(chat.id), item)
        assert decision.decision == "skip"
    if removed in {"final-snapshot", "ceiling-snapshot"}:
        chat = await e.db.links.get(chat.id)
        async with e.db.sessions.begin() as writer:
            row = await writer.get(TelegramOutboxRow, planned)
            row.state, row.claim_owner, row.claim_id = "sending", "test-worker", "test-claim"
            row.parts = [{**row.parts[0], "state": "sending"}]
            part_id = row.parts[0]["part_id"]
            item = _item(row)
        assert (await e.live.authority.delivery(chat, item, item.parts[0])).decision == "allow"
        captured = await e.supervisor.outbox.capture_sending_part(
            link_id=chat.id,
            outbox_id=planned,
            part_id=part_id,
            claim_owner="test-worker",
            claim_id="test-claim",
            token_revision=chat.token_revision,
        )
        await authorize_notification(e.supervisor, captured, silent=False, now=e.runtime.clock.now())
        get_settings = e.supervisor.settings.get

        async def revoke_while_loading_preferences(owner):
            if removed == "final-snapshot":
                await lose_access(e, reconcile=False)
            else:
                from deerflow.config import app_config

                replacement = e.live.config.model_copy(deep=True)
                replacement.authorization.fail_closed = not replacement.authorization.fail_closed
                app_config.set_app_config(replacement)
            return await get_settings(owner)

        monkeypatch.setattr(e.supervisor.settings, "get", revoke_while_loading_preferences)
        with pytest.raises(DeliveryClaimRetired):
            await authorize_notification(e.supervisor, captured, silent=False, now=e.runtime.clock.now())


@pytest.mark.parametrize("revoked_at", ["between-requests", "inside-limiter"])
async def test_profile_stops_sending_target_details_when_access_is_removed_during_upload(lifecycle, monkeypatch, revoked_at):
    from app.telegram_bots.profile import _Retired

    e = lifecycle
    e.runtime.normal.enqueue_get_me(bot_id=e.link.bot_id)
    e.runtime.normal.enqueue("setMyShortDescription", result=True)
    channel = e.channel
    send_short = channel.bot.set_my_short_description
    revoked = []

    async def revoke_while_waiting(_delay):
        channel.bot.rate_limiter._short_hold_until = 0
        revoked.append(await lose_access(e, reconcile=False))

    async def send_and_revoke(_bot, **options):
        if revoked_at == "inside-limiter":
            limiter = channel.bot.rate_limiter
            limiter._sleep = revoke_while_waiting
            limiter._short_hold_until = limiter._time() + 10
            return await send_short(**options)
        result = await send_short(**options)
        revoked.append(await lose_access(e, reconcile=False))
        return result

    monkeypatch.setattr(type(channel.bot), "set_my_short_description", send_and_revoke)
    monkeypatch.setattr(e.supervisor, "send_allowed", lambda: True)
    previous = len(e.runtime.normal.calls)
    with pytest.raises(_Retired):
        await e.supervisor.profile_sync._push(await e.db.links.get(e.link.id), frozenset({"name", "descriptions", "picture"}))
    assert len(revoked) == 1
    calls = [call.endpoint for call in e.runtime.normal.calls[previous:] if call.endpoint.startswith("setMy")]
    assert calls == (["setMyShortDescription"] if revoked_at == "between-requests" else [])


async def test_a_removed_person_is_not_given_the_name_of_the_synth_by_the_host(lifecycle):
    """The identity the host reads for a notice or a profile carries the name only for a person who has access."""
    from deerflow.persistence.agent_instances.model import AgentInstanceRow  # noqa: F401

    e = lifecycle
    assert (await e.live.authority.instance_identity(e.link)).name == "Fixture employee"
    await lose_access(e)
    await rename(e)
    assert SECRET not in (await e.live.authority.instance_identity(e.link)).name
    assert SECRET not in (await e.supervisor.prepare_ingress_values(e.link))["name"]
    state, identity = await e.live.authority.instance_lifecycle(e.link)
    assert (state, SECRET in identity.name) == ("access.agent_off", False)
    await rename(e, status="deleted")
    state, identity = await e.live.authority.instance_lifecycle(e.link)
    assert (state, SECRET in identity.name) == ("access.agent_off", False)


async def test_a_notice_about_the_synth_is_refused_at_the_send_for_a_person_who_lost_access(lifecycle):
    """The last check before Telegram sees a policy or deletion notice asks for access, as a reply does."""
    from app.telegram_bots.adapter import SendContext
    from app.telegram_bots.producer import DeliveryClaimRetired

    e = lifecycle
    await lose_access(e)
    link = await e.db.links.get(e.link.id)

    def context(**options):
        return SendContext(link_id=link.id, chat_id=link.chat_id, binding_generation=link.binding_generation, token_revision=link.token_revision, purpose="optional", **options)

    for options in ({"expected_policy": "protected"}, {"expected_policy": "off"}):
        with pytest.raises(DeliveryClaimRetired):
            await e.live.authority.protect_notice(context(**options))
    await rename(e, status="deleted")
    with pytest.raises(DeliveryClaimRetired):
        await e.live.authority.protect_notice(context(expected_lifecycle="agent.deleted"))
    # What the generic text needs still holds without access.
    assert await e.live.authority.protect_notice(context(expected_lifecycle="access.agent_off")) is False


async def test_the_web_list_of_removed_bots_leaves_out_the_name_of_a_synth_the_person_cannot_read(lifecycle):
    from datetime import UTC, datetime

    from deerflow.persistence.telegram_bots.model import TelegramBotLinkEventRow

    e = lifecycle
    now = datetime.now(UTC)
    async with e.db.sessions.begin() as writer:
        writer.add(
            TelegramBotLinkEventRow(
                id=uuid4().hex,
                link_id=uuid4().hex,
                owner_user_id=e.link.owner_user_id,
                bot_id=9_000_000_099,
                action="agent_removed",
                actor_id="host",
                detail={"agent_kind": "instance", "agent_ref": e.link.agent_ref, "agent_name": SECRET, "bot_username": "gone_bot"},
                created_at=now,
            )
        )
    assert [row["agent_name"] for row in await e.db.links.removed_for_owner(e.link.owner_user_id)] == [SECRET]
    await lose_access(e)
    rows = await e.db.links.removed_for_owner(e.link.owner_user_id)
    assert [(row["agent_ref"], row["agent_name"]) for row in rows] == [(None, None)]
