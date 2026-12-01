"""Instance presentation uses actual grants and adopted definition evidence."""

import pytest
import pytest_asyncio
from _telegram_repository_test_support import db as db
from sqlalchemy import delete, update
from test_telegram_instance import instance_environment
from test_telegram_threads import close

from deerflow.agent_instances import roles as role_catalog
from deerflow.agent_instances.contract import DefinitionSnapshot
from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceGrantRow, AgentInstanceRow
from deerflow.spaces.contract import PrincipalRef

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def presentation(db, monkeypatch):
    e = await instance_environment(db, monkeypatch)
    e.db = db
    e.live.config.ui.roles = []
    monkeypatch.setattr(role_catalog, "get_app_config", lambda: e.live.config)
    e.services = e.channel._services
    e.services.authority = e.live.authority
    e.services._app_config = e.live.config
    e.services._app = e.http_app
    from app.telegram_bots.supervisor import TelegramSupervisor

    async def values(link):
        return await TelegramSupervisor.prepare_ingress_values(e.services, link)

    e.services.prepare_ingress_values = values
    e.services.prepare_live_owner = e.live.authority.prepare_live_owner
    e.services.product_name = "HartMesh"
    from app.telegram_bots.callbacks import CallbackRepository, Prompts

    e.callbacks = e.services.callbacks = CallbackRepository(db.sessions, config=db.config)
    e.prompts = e.services.prompts = Prompts(e.callbacks)
    e.services.channels = lambda: (e.channel,)
    e.services.channel = lambda identity: e.channel if identity == e.link.id else None
    try:
        yield e
    finally:
        await close(e)


async def definition(e, name):
    snapshot = DefinitionSnapshot.capture(owner_id=e.link.owner_user_id, config={"name": name, "description": "Private definition text"}, soul="Private adopted soul")
    async with e.db.sessions.begin() as writer:
        writer.add(AgentDefinitionRevisionRow(revision=snapshot.revision, owner_id=snapshot.owner_id, config=snapshot.config, soul=snapshot.soul))
        await writer.flush()
        await writer.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == e.link.agent_ref).values(definition_revision=snapshot.revision))


@pytest.mark.parametrize("name,held,found", [("analyst-1234abcd", "owner", True), ("analyst-1234abcd", "shared", True), ("analyst-1234abcd", None, False), ("analyst", "owner", False), ("removed-1234abcd", "owner", False)])
async def test_role_requires_access_valid_definition_suffix_and_current_catalog(presentation, monkeypatch, name, held, found):
    from app.telegram_bots.roles import role_of
    from deerflow.config.ui_config import RoleConfig

    e = presentation
    e.live.config.ui.roles = [RoleConfig(id="analyst", name="Reporting analyst", description="Explains reports", soul="Public role guidance")]
    await definition(e, name)
    async with e.db.sessions.begin() as writer:
        await e.db.hold(writer, e.link.agent_ref, e.link.owner_user_id, held)
    result = await role_of(e.http_app, PrincipalRef("human", e.link.owner_user_id), e.link.agent_ref)
    assert (result is not None) is found
    if found:
        assert result["name"] == "Reporting analyst" and result["description"] == "Explains reports"
        assert "Private" not in str(result)


MEMORY = "remembers what it learns in every conversation and assignment, and may use it with anyone it is shared with, now or later."


async def shown(e, key):
    """What the person reads in Telegram now, from a source saved earlier."""
    from app.telegram_bots.presentation import instance_values

    values = {**await instance_values(e.live.authority, e.link, product="HartMesh"), "email": "reader@example.test"}
    return await e.channel._render_source(e.link, {"key": key, "values": values})


@pytest.mark.parametrize("key", ["hello.synth", "privacy.full"])
async def test_who_reads_is_the_same_before_during_and_after_sharing_and_whatever_the_brief(presentation, key):
    e = presentation
    await definition(e, "custom")
    async with e.db.sessions.begin() as writer:
        await e.db.hold_every(writer, e.link.owner_user_id, "owner")
    before = await shown(e, key)
    assert MEMORY in before and "You can see and change what it remembers." in before
    assert "Only you and Fixture employee can read this conversation" in before
    async with e.db.sessions.begin() as writer:
        writer.add(AgentInstanceGrantRow(instance_id=e.link.agent_ref, user_id="another-reader"))
    assert await shown(e, key) == before
    async with e.db.sessions.begin() as writer:
        await writer.execute(delete(AgentInstanceGrantRow))
    assert await shown(e, key) == before
    await definition(e, "another-brief")
    assert await shown(e, key) == before


@pytest.mark.parametrize("key", ["hello.synth", "privacy.full"])
async def test_a_private_synth_says_only_that_nobody_but_its_owner_can_use_it(presentation, key):
    e = presentation
    await definition(e, "custom")
    async with e.db.sessions.begin() as writer:
        await e.db.hold_every(writer, e.link.owner_user_id, "owner")
        await writer.execute(update(AgentInstanceRow).values(sharing="private"))
    text = await shown(e, key)
    assert "Only you can use Fixture employee. It can never be shared." in text
    assert "remembers" not in text and "can read this conversation" not in text


async def test_a_message_queued_before_the_synth_lost_its_owner_is_sent_in_the_current_form(presentation):
    from app.telegram_bots.presentation import instance_values

    e = presentation
    await definition(e, "custom")
    async with e.db.sessions.begin() as writer:
        await e.db.hold_every(writer, e.link.owner_user_id, "owner")
    saved = {"key": "privacy.full", "values": await instance_values(e.live.authority, e.link, product="HartMesh")}
    async with e.db.sessions.begin() as writer:
        await e.db.hold_every(writer, e.link.owner_user_id, "shared")
    text = await e.channel._render_source(e.link, saved)
    assert "Its next owner will be able to see what it remembers." in text
    assert "You can see and change" not in text


async def test_help_privacy_and_pages_use_current_instance_grants(presentation):
    from app.telegram_bots.commands import CallbackCommands

    e = presentation
    await definition(e, "custom")
    e.live.config.model_extra["telegram_bots"] = {"enabled": True, "public_base_url": "https://app.example"}
    commands = CallbackCommands(e.services)
    help_ = await commands._presentation("help", e.link)
    assert help_["key"] == "help.agent" and help_["values"]["sharing"] == "shared"
    privacy = await commands._presentation("privacy", e.link)
    assert privacy["key"] == "privacy.full" and privacy["values"]["sharing"] == "shared"

    async def urls():
        return [button["url"] for row in await commands._web_keyboard(e.link) for button in row]

    async with e.db.sessions.begin() as writer:
        await e.db.hold(writer, e.link.agent_ref, e.link.owner_user_id, "shared")
    pages = await urls()
    assert any("tab=files" in url for url in pages) and any("tab=settings" in url for url in pages)
    assert not any("memory" in url or "tab=access" in url for url in pages)
    async with e.db.sessions.begin() as writer:
        await e.db.hold(writer, e.link.agent_ref, e.link.owner_user_id, "owner")
    pages = await urls()
    assert any("tab=settings&section=memory" in url for url in pages)
    assert not any("tab=access" in url for url in pages)


@pytest.mark.parametrize(("locale", "terms"), [("en-US", ("memory", "files", "assignments")), ("zh-CN", ("记忆", "文件", "任务"))])
async def test_new_conversation_explains_retained_agent_data(presentation, monkeypatch, locale, terms):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.telegram_bots.commands import CallbackCommands
    from app.telegram_bots.render import render_plain

    e = presentation
    commands = CallbackCommands(e.services)
    complete = AsyncMock()
    monkeypatch.setattr(e.services, "threads", SimpleNamespace(new_conversation=complete), raising=False)
    offer = await commands._presentation("new", e.link)
    settled = await commands._started_new(e.link, "original command")
    for source in (offer, settled):
        text = render_plain(source["key"], locale, **source["values"])
        assert all(term in text for term in terms)
    complete.assert_awaited_once_with(e.link, origin="original command")


@pytest.mark.parametrize("sharing", ["private", "shared"])
@pytest.mark.parametrize("locale", ["en-US", "zh-CN"])
async def test_synth_profile_names_it_and_registers_current_menu(presentation, sharing, locale):
    from test_telegram_profile import script, sent

    from app.telegram_bots.profile import ProfileSync

    e = presentation
    await e.db.settings.update(e.link.owner_user_id, locale=locale)
    await definition(e, "custom")
    async with e.db.sessions.begin() as writer:
        await writer.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == e.link.agent_ref).values(sharing=sharing))
    # The actual SDK request recorder belongs to the channel created by the fixture.
    e.request = e.channel.bot.request
    script(e)
    assert await ProfileSync(e.services).push(e.link)
    menu = sent(e, "setMyCommands")["commands"]
    assert [item["command"] for item in menu] == ["work", "assign", "new", "stop", "settings", "help"]
    assert menu[0]["description"] == ("What Fixture employee is working on" if locale == "en-US" else "查看 Fixture employee 正在做的工作")
    assert menu[1]["description"] == ("Hand over a piece of work" if locale == "en-US" else "交付一项工作")
    assert menu[3]["description"] == ("Stop what is in progress" if locale == "en-US" else "停止正在进行的工作")
    assert "status" not in {item["command"] for item in menu}
    assert "Synth" in sent(e, "setMyShortDescription")["short_description"]
    description = sent(e, "setMyDescription")["description"]
    assert "Fixture employee" in description and "synth" in description.lower()
    assert "Private definition" not in str(e.request.calls)


@pytest.mark.parametrize("locale", ["en-US", "zh-CN"])
@pytest.mark.parametrize("version", [3, 4])
async def test_an_earlier_profile_gets_the_current_menu_once_on_startup(presentation, locale, version):
    from test_telegram_profile import count, script, sent

    from app.telegram_bots.profile import ProfileSync
    from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow

    e = presentation
    await definition(e, "custom")
    await e.db.settings.update(e.link.owner_user_id, locale=locale)
    async with e.db.sessions.begin() as writer:
        row = await writer.get(TelegramBotLinkRow, e.link.id)
        row.profile_version, row.profile_pending = version, False
    e.request = e.channel.bot.request
    script(e)
    sync = ProfileSync(e.services)
    await sync.push_owed()
    assert [item["command"] for item in sent(e, "setMyCommands")["commands"]] == ["work", "assign", "new", "stop", "settings", "help"]
    assert (await e.db.links.get(e.link.id)).profile_version == 5
    assert count(e, "setMyCommands") == 1
    await sync.push_owed()
    assert count(e, "setMyCommands") == 1


@pytest.mark.parametrize("sharing", ["private", "shared"])
async def test_connect_records_instance_hello_and_silent_privacy(presentation, sharing):
    from _telegram_repository_test_support import code_of, rows
    from test_telegram_bot_handlers import message

    from app.telegram_bots.strangers import StrangerLedger
    from deerflow.persistence.telegram_bots.model import TelegramOutboxRow

    e = presentation
    await definition(e, "custom")
    async with e.db.sessions.begin() as writer:
        await writer.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == e.link.agent_ref).values(sharing=sharing))
    e.services.strangers = StrangerLedger()
    e.link = await e.db.links.unbind(e.link, actor_id=e.link.owner_user_id)
    e.channel.link = e.link
    code = code_of(await e.db.links.mint_code(e.link))
    assert await e.channel.handle_update(message(e, 1800, content="/start " + code))
    planned = [row for row in await rows(e.db, TelegramOutboxRow) if row.binding_generation == e.channel.link.binding_generation and row.state != "skipped"]
    assert len(planned) == 1
    first, privacy = planned[0].parts
    assert first["source_ref"]["key"] == "hello.synth" and first["source_ref"]["values"]["sharing"] == sharing
    assert privacy["source_ref"]["key"] == "hello.privacy" and privacy["silent"] is True


async def test_instance_unknown_slash_never_looks_up_a_skill(presentation, monkeypatch):
    from test_telegram_bot_handlers import message

    from app.telegram_bots import adapter

    e = presentation

    def forbidden(*args):
        raise AssertionError("An instance command must never resolve a custom skill")

    monkeypatch.setattr(adapter, "slash_skill_outcome", forbidden)
    assert await e.channel.handle_update(message(e, 1801, content="/fictional_skill something"))
    from _telegram_repository_test_support import rows

    from deerflow.persistence.telegram_bots.model import TelegramOutboxRow

    assert any(part.get("source_ref", {}).get("key") == "cmd.unknown" for row in await rows(e.db, TelegramOutboxRow) for part in row.parts)


@pytest.mark.parametrize("in_limiter", [False, True])
async def test_saved_role_presentation_requires_inspect_at_delivery(presentation, in_limiter):
    from _telegram_repository_test_support import rows
    from test_telegram_bot_handlers import message

    from app.telegram_bots.commands import CallbackCommands
    from app.telegram_bots.producer import OutboxItem
    from deerflow.config.ui_config import RoleConfig
    from deerflow.persistence.telegram_bots.model import TelegramOutboxRow

    e = presentation
    await e.db.links.end_pending(e.link.id, skip_reason="superseded")
    e.live.config.ui.roles = [RoleConfig(id="analyst", name="Reporting analyst", description="Explains reports", soul="Public role guidance")]
    await definition(e, "analyst-1234abcd")
    e.services.commands = CallbackCommands(e.services)
    e.services.callbacks = e.callbacks
    e.services.prompts = e.prompts
    assert await e.channel.handle_update(message(e, 1802, content="/help"))
    row = next(row for row in await rows(e.db, TelegramOutboxRow) if row.parts[0].get("source_ref", {}).get("key") == "help.agent")
    item = OutboxItem(**{name: getattr(row, name) for name in OutboxItem.__dataclass_fields__})
    assert item.parts[0]["source_ref"]["values"]["role"] == "Reporting analyst"
    assert (await e.live.authority.delivery(e.link, item, item.parts[0])).decision == "allow"

    async def withdraw():
        async with e.db.sessions.begin() as writer:
            await e.db.hold(writer, e.link.agent_ref, e.link.owner_user_id, None)

    if in_limiter:
        import asyncio

        from app.telegram_bots.producer import OutboxSender

        e.services.eligibility = e.live.authority.delivery
        limiter = e.channel.bot.rate_limiter

        async def changed(delay):
            await withdraw()
            limiter._short_hold_until = 0

        limiter._sleep = changed
        limiter._short_hold_until = limiter._time() + 1

        async def raw(*, link_id, **kwargs):
            return await e.channel.send_part(**kwargs)

        sender = OutboxSender(e.services.outbox, run_id="role-limiter-fixture", deliver_part=raw, eligibility=e.live.authority.delivery)
        try:
            assert await sender.tick() == 1
            await asyncio.wait_for(sender.drain(), 3)
            assert [call.endpoint for call in e.channel.bot.request.calls] == ["getMe"]
        finally:
            await sender.stop()
    else:
        await withdraw()
    assert (await e.live.authority.delivery(e.link, item, item.parts[0])).decision != "allow"


async def test_a_colleagues_synth_says_who_can_see_what_it_remembers(presentation):
    from uuid import uuid4

    from app.telegram_bots.presentation import instance_values
    from app.telegram_bots.render import render_plain
    from deerflow.persistence.user.model import UserRow

    e = presentation
    await definition(e, "custom")
    owner = str(uuid4())
    async with e.db.sessions.begin() as writer:
        writer.add(UserRow(id=owner, email="colleague@example.com", system_role="user"))
        await e.db.hold(writer, e.link.agent_ref, e.link.owner_user_id, "shared")
        await writer.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == e.link.agent_ref).values(owner_id=owner, previous_owner_id=None, ownerless_since=None, ownerless_reason=None))
    values = await instance_values(e.live.authority, e.link, product="HartMesh")
    assert values["sharing"] == "shared" and values["owner"] == "colleague@example.com" and values["reader_is_manager"] is False
    text = render_plain("hello.synth", "en", email="reader@example.test", **values)
    assert "colleague@example.com can see and change what it remembers." in text


async def test_invalid_adopted_definition_omits_role_without_blocking_fixed_commands(presentation):
    from app.telegram_bots.commands import CallbackCommands

    e = presentation
    await definition(e, "analyst-1234abcd")
    async with e.db.sessions.begin() as writer:
        await writer.execute(update(AgentDefinitionRevisionRow).values(config={"name": "corrupt"}))
    commands = CallbackCommands(e.services)
    help_ = await commands._presentation("help", e.link)
    assert help_["values"]["role"] is None and help_["values"]["role_description"] is None
    assert (await commands._presentation("privacy", e.link))["key"] == "privacy.full"
    assert (await commands._presentation("settings", e.link))["key"] == "settings.state_basic"


async def test_rename_pushes_name_and_picture_to_every_bot_and_records_full_target(presentation):
    from test_telegram_bot_adapter import build, start
    from test_telegram_profile import count, script

    from app.telegram_bots.profile import ProfileSync

    e = presentation
    from app.gateway.auth.models import User

    # A name goes only to a bot of a person who has an account and access to the synth.
    reader = str((await e.live.users.create_user(User(email="second-reader@example.com"))).id)
    await e.db.settings.ensure(reader, timezone="UTC", locale="en-US")
    other = await e.db.links.add(owner_user_id=reader, agent_kind="instance", agent_ref=e.link.agent_ref, bot_id=9_000_000_003, bot_username="second_fixture_bot", encrypted_token="wrapped-fixture", actor_id=reader)
    async with e.db.sessions.begin() as writer:
        await e.db.hold(writer, e.link.agent_ref, reader, "shared")
    second = await build(e.db, connected=False, link=other)
    await start(second)
    e.request = e.channel.bot.request
    sync = ProfileSync(e.services)
    e.services.channels = lambda: (e.channel, second.channel)
    e.services.channel = lambda identity: {e.link.id: e.channel, other.id: second.channel}.get(identity)
    try:
        for transport in (e, second):
            script(transport)
            assert await sync.push(transport.link)
        renamed = "A long public name " * 4
        async with e.db.sessions.begin() as writer:
            await writer.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == e.link.agent_ref).values(name=renamed))
        identity = await e.live.authority.instance_identity(e.link)
        for transport in (e, second):
            assert await e.db.links.owe_instance_profile(await e.db.links.get(transport.link.id), name=identity.name)
            script(transport)
        await sync.push_owed()
        for transport in (e, second):
            assert count(transport, "setMyName") == count(transport, "setMyProfilePhoto") == 2
            row = await e.db.links.get(transport.link.id)
            assert row.notices["profile_target"] == {"name": renamed}
            assert not await e.db.links.owe_instance_profile(row, name=renamed)
            assert row.profile_pending is False
    finally:
        await second.channel.stop()


async def test_privacy_does_not_send_names_revoked_while_waiting_to_deliver(presentation, monkeypatch):
    import asyncio

    from test_telegram_bot_handlers import message

    from app.telegram_bots import presentation as facts
    from app.telegram_bots.commands import CallbackCommands
    from app.telegram_bots.producer import OutboxSender

    e = presentation
    await definition(e, "custom")
    await e.db.links.end_pending(e.link.id, skip_reason="superseded")
    e.services.commands = CallbackCommands(e.services)
    e.services.eligibility = e.live.authority.delivery
    current = [{"name": "Weekly notes", "host": "notes.example.test"}]
    monkeypatch.setattr(facts, "connections_enabled", lambda: True)
    monkeypatch.setattr(facts, "visible_connections", lambda _: list(current))
    assert await e.channel.handle_update(message(e, 1804, content="/privacy"))
    limiter = e.channel.bot.rate_limiter

    async def revoke(_):
        current.clear()
        limiter._short_hold_until = 0

    limiter._sleep = revoke
    limiter._short_hold_until = limiter._time() + 1

    async def send(*, link_id, **kwargs):
        return await e.channel.send_part(**kwargs)

    sender = OutboxSender(e.services.outbox, run_id="privacy-connection-fixture", deliver_part=send, eligibility=e.live.authority.delivery)
    try:
        assert await sender.tick() == 1
        await asyncio.wait_for(sender.drain(), 3)
        assert current == []
        assert [c.endpoint for c in e.channel.bot.request.calls] == ["getMe"]
    finally:
        await sender.stop()
