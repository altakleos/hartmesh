"""Pure product renderer and fresh administrator lookup regressions."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.telegram_bots import authority
from app.telegram_bots.render import render, render_plain


@pytest.mark.parametrize("locale,administrator", [("en", "an administrator"), ("zh-CN", "管理员")])
def test_support_reads_an_administrator_for_a_user_and_the_provider_for_an_administrator(locale, administrator):
    values = {"file": "data.txt", "product": "HartMesh", "provider": "R&D <service>", "support": "injected provider"}
    assert administrator in render("file.own_full", locale, **values)
    assert "injected provider" not in render("file.own_full", locale, **values)
    assert "R&amp;D &lt;service&gt;" in render("file.own_full", locale, reader_is_administrator=True, **values)
    assert "R&D <service>" in render_plain("file.own_full", locale, reader_is_administrator=True, **values)


def test_text_key_values_are_escaped():
    assert render("file.saved_ask_plain", "en", file="R&D <b> 'quoted' &amp;") == "Received R&amp;D &lt;b&gt; &#x27;quoted&#x27; &amp;amp;. What should be done with it?"
    with pytest.raises(KeyError):
        render("no.such.key", "en")
    with pytest.raises(KeyError):
        render("file.saved_ask_plain", "en")


def test_plain_text_values_are_not_escaped():
    assert render_plain("profile.name.chat", "en", product="R&D <b>") == "R&D <b>"
    assert render_plain("clarify.answer_line", "en", label="R&D <b>") == "Your answer: R&D <b>"


@pytest.mark.parametrize("locale", ["en", "zh-CN"])
def test_unavailable_endings_hide_reference_from_users(locale):
    values = {"file": "data.txt", "provider": "Service", "code": "storage-missing"}
    assert "Service" not in render("file.own_unavailable", locale, **values)
    assert "storage-missing" not in render("file.own_unavailable", locale, **values)
    assert "Service" in render("file.own_unavailable", locale, reader_is_administrator=True, **values)
    assert "storage-missing" in render("file.own_unavailable", locale, reader_is_administrator=True, **values)
    assert "files-unchecked" in render("file.own_unchecked", locale, reader_is_administrator=True, file="a.txt", provider="Service")
    assert "More accounts exist here than seats" in render("file.own_no_seat", "en", reader_is_administrator=True, **values)
    assert render("unavailable.reference", locale, code="storage-missing") == ""
    with pytest.raises(ValueError):
        render("file.own_unavailable", locale, reader_is_administrator=True, **(values | {"code": "internal-pool-code"}))


def test_optional_wording_has_safe_defaults_and_explicit_facts():
    assert render("stop.answer", "en", written=False, waiting=True) == "Stopped. Messages that were waiting were not answered."
    assert "voice note" not in render("help.chat", "en", product="HartMesh", voice_enabled=False)
    assert "voice notes" not in render("media.unsupported", "en", voice_enabled=False)
    assert "voice note" in render("help.chat", "en", product="HartMesh", voice_enabled=True)


def test_titles_are_clipped_but_canonical_preview_values_are_complete(monkeypatch):
    import app.telegram_bots.render as module

    templates = {"test.preview": "{objective}\n{objective_full}\n{success_criteria}\n{owner}", "test.first": "{person}: {objective}\n{name}"}
    monkeypatch.setattr(module, "catalog", lambda locale: templates)
    monkeypatch.setattr(module, "FIRST_KEYS", frozenset({"test.first"}))
    full = "long word " * 100
    text = render_plain("test.preview", "en", objective=full, objective_full=full, success_criteria=full, owner="Rosa")
    assert len(text.split("\n")[0]) <= 64  # The name of a task, as the web cuts it.
    assert text.split("\n")[1:3] == [full, full]
    assert text.split("\n")[-1] == "Rosa"
    first = render_plain("test.first", "en", person="P" * 100, name="N" * 100, objective=full)
    assert len(first.split("\n")[0]) <= 60
    assert first.split("\n")[1] == "N" * 100


@pytest.mark.asyncio
async def test_administrator_lookup_reads_current_account_and_role_limit(monkeypatch):
    provider = SimpleNamespace(get_user=AsyncMock(return_value=SimpleNamespace(system_role="admin", role_limit=None)))
    monkeypatch.setattr(authority, "get_local_provider", lambda: provider)
    assert await authority.is_administrator("owner")
    provider.get_user.return_value.role_limit = "user"
    assert not await authority.is_administrator("owner")
    provider.get_user.return_value = SimpleNamespace(system_role="user", role_limit=None)
    assert not await authority.is_administrator("owner")
    provider.get_user.return_value = None
    assert not await authority.is_administrator("owner")
    provider.get_user.side_effect = LookupError("unavailable account")
    assert not await authority.is_administrator("owner")
    assert provider.get_user.await_count == 5
    assert all(call.args == ("owner",) for call in provider.get_user.await_args_list)


def test_forms_support_the_owner_an_ownerless_synth_the_administrator_and_topics_without_later_catalog_keys(monkeypatch):
    import app.telegram_bots.render as module

    monkeypatch.setattr(module, "catalog", lambda locale: {"test.form": "Ask {owner}."})
    monkeypatch.setattr(
        module,
        "forms",
        lambda locale: {
            "test.form": {
                "owner": "Do it on the web.",
                "administrator": "Administrator: {owner}. Ask {support}.",
                "ownerless": "Ask an administrator.",
                "topics_hint": "\nTopics hint.",
            }
        },
    )
    assert render("test.form", "en", owner="Rosa") == "Ask Rosa."
    assert render("test.form", "en", supervisor="Rosa") == "Ask Rosa."
    assert render("test.form", "en", owner="Rosa", reader_is_manager=True) == "Do it on the web."
    assert render("test.form", "en", reader_is_administrator=True, owner="Rosa", provider="Service") == "Administrator: Rosa. Ask Service."
    assert render("test.form", "en", owner=None, topics_hint=True) == "Ask an administrator.\nTopics hint."


@pytest.mark.parametrize("locale", ["en", "zh-CN"])
def test_every_proactive_first_line_fits_without_clipping_later_brand_values(locale):
    from string import Formatter

    from app.telegram_bots.texts import FIRST_KEYS, catalog

    for key in FIRST_KEYS:
        values = {name: "Very long product " * 20 for _, name, _, _ in Formatter().parse(catalog(locale)[key]) if name}
        text = render_plain(key, locale, **values)
        assert len(text.split("\n", 1)[0]) <= 60
        if key == "access.off":
            assert values["product"] in text.split("\n", 1)[1]


def test_delivery_failure_catalog_keeps_exact_sentences_and_renderer_only_adds_line_break():
    from app.telegram_bots.texts import catalog

    english = "A message could not be shown here. Retry delivery sends it again and starts nothing new."
    assert catalog("en")["delivery.failed"] == english
    assert render("delivery.failed", "en").replace("\n", " ") == english
    assert render("delivery.failed", "zh-CN").replace("\n", "") == catalog("zh-CN")["delivery.failed"]


@pytest.fixture
def owner_lookup(monkeypatch):
    # Load both consumers before patching the factory. A lazy import during
    # rendering would otherwise retain a test provider after teardown.
    from app.telegram_bots import presentation

    reader = AsyncMock()
    provider = SimpleNamespace(get_user=reader)
    for module in (authority, presentation):
        monkeypatch.setattr(module, "get_local_provider", lambda: provider)
    return reader


@pytest.mark.asyncio
@pytest.mark.parametrize("administrator", [True, False])
@pytest.mark.parametrize("mounted", [True, False])
async def test_bot_provider_follows_the_owner_after_a_redacted_feature_read(monkeypatch, owner_lookup, tmp_path, administrator, mounted):
    import json

    from app.telegram_bots.adapter import TelegramBotChannel
    from app.telegram_bots.publication import fixed_source

    name = "Support Desk"
    cfg = SimpleNamespace(tenant_bundle=SimpleNamespace(path=str(tmp_path)))
    if not mounted:
        (tmp_path / "provider.json").write_text(json.dumps({"display_name": name, "support_url": "https://help.example.test"}), encoding="utf-8")
    monkeypatch.setattr("deerflow.config.product_identity.identity_for", lambda config: {"provider": {"name": name} if mounted else None})
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: cfg)
    owner_lookup.return_value = SimpleNamespace(system_role="admin" if administrator else "user")
    link = SimpleNamespace(owner_user_id="owner", agent_kind="instance", binding_generation=1)
    settings = SimpleNamespace(get=AsyncMock(return_value=SimpleNamespace(locale="en")))
    channel = SimpleNamespace(_services=SimpleNamespace(product_name="Example", settings=settings))
    values = await TelegramBotChannel._file_values(channel, link, {"filename": "data.txt"}, features={"branding": {"provider": {"display_name": None, "support_url": None}}})
    host = SimpleNamespace(_app_config=cfg, authority=SimpleNamespace(instance_view=AsyncMock(return_value=SimpleNamespace(name="Planning"))))
    source = await fixed_source(host, link, "unavailable.off")
    assert "provider" not in values
    file_text = await TelegramBotChannel._render_source(channel, link, {"key": "file.own_full", "values": values}, plain=True)
    for text in [file_text, render_plain(source["key"], "en", **source["values"])]:
        assert (name in text) is administrator
        assert ("ask an administrator" in text.lower()) is not administrator
    assert [call.args for call in owner_lookup.await_args_list] == [("owner",)] * 3


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["instance", "lead_agent", "custom_agent"])
@pytest.mark.parametrize("plain", [True, False])
async def test_queued_file_reply_uses_current_owner_role(monkeypatch, owner_lookup, kind, plain):
    from app.telegram_bots.adapter import TelegramBotChannel

    owner = SimpleNamespace(system_role="user")
    owner_lookup.return_value = owner
    monkeypatch.setattr("app.telegram_bots.support.support_name", lambda *args: "Current Support")
    settings = SimpleNamespace(get=AsyncMock(return_value=SimpleNamespace(locale="en")))
    channel = SimpleNamespace(_services=SimpleNamespace(product_name="Example", settings=settings))
    link = SimpleNamespace(owner_user_id="owner", binding_generation=1, agent_kind=kind)
    source = {"key": "file.own_no_seat", "values": {"file": "book.txt", "reader_is_administrator": True, "provider": "Former Support"}}
    text = await TelegramBotChannel._render_source(channel, link, source, plain=plain)
    assert "Ask an administrator" in text and "Support" not in text
    owner.system_role = "admin"
    text = await TelegramBotChannel._render_source(channel, link, source, plain=plain)
    assert "Ask Current Support" in text and "Former Support" not in text
    assert [call.args for call in owner_lookup.await_args_list] == [("owner",), ("owner",)]


@pytest.mark.asyncio
@pytest.mark.parametrize("plain", [True, False])
@pytest.mark.parametrize("administrator_at_delivery", [True, False])
async def test_repeated_start_failure_checks_owner_when_delivered(monkeypatch, owner_lookup, plain, administrator_at_delivery):
    from app.telegram_bots.adapter import TelegramBotChannel
    from app.telegram_bots.publication import fixed_source

    owner = SimpleNamespace(system_role="user" if administrator_at_delivery else "admin")
    owner_lookup.return_value = owner
    monkeypatch.setattr("app.telegram_bots.support.support_name", lambda *args: "Sample Support")
    settings = SimpleNamespace(get=AsyncMock(return_value=SimpleNamespace(locale="en")))
    authority = SimpleNamespace(instance_view=AsyncMock(return_value=SimpleNamespace(name="Planning")))
    host = SimpleNamespace(product_name="Example", settings=settings, authority=authority)
    link = SimpleNamespace(owner_user_id="owner", binding_generation=1, agent_kind="instance")
    source = await fixed_source(host, link, "start.ws_failed")
    source["values"]["start_failed_again"] = True
    owner.system_role = "admin" if administrator_at_delivery else "user"
    text = await TelegramBotChannel._render_source(SimpleNamespace(_services=host), link, source, plain=plain)
    assert ("ask Sample Support" in text) is administrator_at_delivery
    assert ("ask an administrator" in text) is not administrator_at_delivery
    assert ("Sample Support" in text) is administrator_at_delivery


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,key", [("lead_agent", "file.own_full"), ("custom_agent", "file.own_full"), ("instance", "file.own_full"), ("instance", "start.ws_failed")])
async def test_role_change_inside_rate_limit_wait_retires_provider_copy(monkeypatch, owner_lookup, kind, key):
    from app.telegram_bots.adapter import TelegramBotChannel
    from app.telegram_bots.producer import DeliveryClaimRetired, DeliveryEligibility

    owner = SimpleNamespace(system_role="admin")
    owner_lookup.return_value = owner
    monkeypatch.setattr("app.telegram_bots.support.support_name", lambda *args: "Sample Support")
    link = SimpleNamespace(id="id", owner_user_id="owner", agent_kind=kind, agent_ref="ref", bot_id=123, connection_id="cid", binding_generation=1, telegram_user_id=5, chat_id=5, token_revision=1)
    values = {"file": "data.txt", "product": "Example"} if key == "file.own_full" else {"name": "Planning", "provider": "Sample Support", "reader_is_administrator": True, "start_failed_again": True}
    part = {"kind": "text", "source_ref": {"key": key, "values": values}}
    item = SimpleNamespace(dedupe_key="notice:file-admission:1:5:1", payload={}, parts=[part], class_="reply", silent=True, chat_id=5, message_thread_id=None)
    saved = SimpleNamespace(link=link, item=item, part=part)
    services = SimpleNamespace(
        product_name="Example",
        authority=SimpleNamespace(instance_view=AsyncMock(return_value=SimpleNamespace(name="Planning"))),
        eligibility=AsyncMock(return_value=DeliveryEligibility.allow()),
        outbox=SimpleNamespace(capture_sending_part=AsyncMock(return_value=saved)),
        settings=SimpleNamespace(get=AsyncMock(return_value=SimpleNamespace(locale="en"))),
        channel=lambda link_id: channel,
    )
    channel = SimpleNamespace(
        link=link,
        application=SimpleNamespace(running=True),
        _stopping=False,
        _services=services,
        transport_revision=1,
        _send_allowed=lambda: True,
        _callback_current=lambda link: True,
        _after_send_success=AsyncMock(),
        _chat_message_sent=lambda *args: None,
    )
    channel._render_source = TelegramBotChannel._render_source.__get__(channel)
    sent = []

    async def send_message(*, text, rate_limit_args, **kwargs):
        owner.system_role = "user"
        if rate_limit_args:
            await rate_limit_args.check()
        sent.append(text)
        return SimpleNamespace(message_id=123)

    channel.bot = SimpleNamespace(send_message=send_message)
    claim = dict(outbox_id="i", part_id="p", claim_owner="o", claim_id="c")
    with pytest.raises(DeliveryClaimRetired):
        await TelegramBotChannel.send_part(channel, **claim)
    assert sent == []
    await TelegramBotChannel.send_part(channel, **claim)
    assert len(sent) == 1 and "Sample Support" not in sent[0] and "administrator" in sent[0]

    # Membership can change while the support details are being loaded.
    owner.system_role = "admin"

    def demote_during_lookup(*args):
        owner.system_role = "user"
        return "Sample Support"

    monkeypatch.setattr("app.telegram_bots.support.support_name", demote_during_lookup)
    assert "Sample Support" not in await channel._render_source(link, part["source_ref"])
    monkeypatch.setattr("app.telegram_bots.support.support_name", lambda *args: "Sample Support")
    owner.system_role = "admin"

    async def demote_during_settings(*args):
        owner.system_role = "user"
        return SimpleNamespace(locale="en")

    services.settings.get.side_effect = demote_during_settings
    assert "Sample Support" not in await channel._render_source(link, part["source_ref"])
    services.settings.get.side_effect = None

    # The final delivery policy check must still follow the last wording read.
    async def render_and_pause(*args, **kwargs):
        result = await TelegramBotChannel._render_source(channel, *args, **kwargs)
        if channel._render_source.await_count == 2:
            services.eligibility.return_value = DeliveryEligibility.skip("policy-off")
        return result

    channel._render_source = AsyncMock(side_effect=render_and_pause)
    with pytest.raises(DeliveryClaimRetired):
        await TelegramBotChannel.send_part(channel, **claim)
    assert channel._render_source.await_count == 2
    assert len(sent) == 1


def test_unmarked_interruption_preserves_previously_stored_text():
    from app.telegram_bots.attempt_text import attempt_html

    values = {"objective": "Check stock", "name": "Planning", "reason": "operator", "reader_is_administrator": False}
    stored = attempt_html("interrupted", values, "en")
    assert "work stopped for maintenance." in stored
    assert "Ask an administrator." not in stored
    assert attempt_html("interrupted", {**values, "ask_administrator": True}, "en") == stored + "\nAsk an administrator."
