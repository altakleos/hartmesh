from datetime import UTC, datetime
from itertools import product
from string import Formatter
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.telegram_bots.message_settings import present
from app.telegram_bots.render import render_plain
from app.telegram_bots.settings import format_time, format_work_dates
from app.telegram_bots.texts import catalog, forms, words


@pytest.mark.parametrize("locale", ("en", "zh-CN"))
def test_fixed_chat_text_keeps_the_provider_for_administrators(locale):
    text = catalog(locale)
    variants = forms(locale)
    templates = list(text.values()) + [body for choices in variants.values() for body in choices.values()]
    placeholders = {field for template in templates for _, field, _, _ in Formatter().parse(template) if field}
    common = dict.fromkeys(placeholders, "sample")
    common.update(code="files-unchecked", lines=({"key": "synths.none", "values": {"product": "Sample assistant"}},), role=None, role_description=None, transcriber=None)
    for key in text:
        for provider, manager, owner, sharing, voice, topics, host, waiting, written in product(
            ("Harbor Support", None),
            (False, True),
            ("Jamie", None),
            ("private", "shared"),
            (False, True),
            (False, True),
            ("supplies.example.test", None),
            (False, True),
            (False, True),
        ):
            result = render_plain(
                key,
                locale,
                topics_hint=topics,
                **{**common, "provider": provider, "reader_is_manager": manager, "owner": owner, "sharing": sharing, "voice_enabled": voice, "host": host, "waiting": waiting, "written": written},
            )
            assert "Harbor Support" not in result, key
            assert words(locale)["provider"] not in result, key
    assert all("HartMesh" not in template for template in templates)


@pytest.mark.parametrize("locale", ("en", "zh-CN"))
@pytest.mark.parametrize("provider", ("Harbor Support", None))
def test_outage_and_maintenance_text_selects_the_readers_form(locale, provider):
    name, operator = "Tess", provider or words(locale)["provider"]
    values = {"name": name, "provider": provider, "host": "supplies.example.test", "code": "server-moved"}
    translations = catalog(locale)
    administrator = forms(locale)
    for key in ("unavailable.off", "unavailable.paused", "unavailable.moved", "interrupted.reason.operator", "net.blocked"):
        expected_member = translations[key].format(**values)
        expected_administrator = administrator[key]["administrator"].format(**{**values, "provider": operator})
        if key == "unavailable.moved":
            expected_member += " " + translations["unavailable.ask_admin"]
            expected_administrator += " " + translations["unavailable.next"].format(provider=operator)
            expected_administrator += "\n" + translations["unavailable.reference"].format(code="server-moved")
        assert render_plain(key, locale, **values) == expected_member
        assert render_plain(key, locale, reader_is_administrator=True, **values) == expected_administrator
    why = render_plain("unavailable.ask_admin", locale)
    assert why == ("Ask an administrator." if locale == "en" else "请联系管理员。")


@pytest.mark.parametrize("locale", ("en", "zh-CN"))
@pytest.mark.parametrize("key", ("unavailable.moved", "unavailable.files_unchecked", "unavailable.fix", "file.own_unchecked", "file.own_unavailable"))
def test_outage_endings_follow_the_reader_for_each_referenced_failure(locale, key):
    provider = "Harbor Support"
    values = {"name": "Tess", "file": "depot-list.txt", "provider": provider, "code": "files-unchecked"}
    member = render_plain(key, locale, **values)
    administrator = render_plain(key, locale, reader_is_administrator=True, **values)
    assert member.endswith("Ask an administrator." if locale == "en" else "请联系管理员。")
    assert "files-unchecked" not in member
    if locale == "en":
        assert administrator.endswith("Ask Harbor Support to fix this.\nReference for support: files-unchecked")
    else:
        assert administrator.endswith("请联系Harbor Support修复此问题。\n供支持人员参考：files-unchecked")


@pytest.mark.parametrize(
    ("locale", "due", "day", "quiet_place", "quiet_utc"),
    [
        ("en", "Fri 16 Oct, 18:00", "8 Oct", "New York time", "UTC."),
        ("zh-CN", "周五 10月16日，18:00", "10月8日", "New York时间", "（UTC）"),
    ],
)
def test_fixed_chat_text_uses_product_and_readers_calendar(locale, due, day, quiet_place, quiet_utc):
    brand = "Lakeview Desk"
    withdrawn = render_plain("work.withdrawn", locale, objective_full="Check the deliveries", product=brand)
    assert brand in withdrawn
    off = render_plain("access.off", locale, product=brand)
    assert ("This chat will not answer. Ask an administrator." if locale == "en" else "此聊天将不再回答。请联系管理员。") in off
    base = dict(locale=locale, quiet_start_minute=22 * 60 + 30, quiet_end_minute=6 * 60 + 30, quiet_enabled=True, notify="all", summary_minute=540, summary_enabled=False, timezone="America/New_York")
    settings = SimpleNamespace(**base)
    record = {"created_at": "2026-10-08T13:12:00Z", "due_at": "2026-10-16T22:00:00Z"}
    zone = ZoneInfo(settings.timezone)
    assert format_work_dates(record, settings, zone=zone) == {"date": day, "due": due}
    moment = datetime.fromisoformat(record["due_at"])
    assert format_time(moment, settings, zone=zone, now=datetime(2026, 10, 16, 15, tzinfo=UTC)) == "18:00"
    assert format_time(moment, settings, zone=zone, now=datetime(2026, 10, 15, 15, tzinfo=UTC)) == due
    link = SimpleNamespace(id="1" * 32)
    assert quiet_place in present(settings, link=link, product=brand)["values"]["body"]
    assert quiet_utc in present(SimpleNamespace(**{**base, "timezone": "UTC"}), link=link, product=brand)["values"]["body"]


@pytest.mark.parametrize(
    ("locale", "shown_at", "expected"),
    [
        ("en-US", "2026-10-16T15:00:00Z", "Accepted by you, 18:00."),
        ("en-US", "2026-10-17T15:00:00Z", "Accepted by you, Fri 16 Oct, 18:00."),
        ("zh-CN", "2026-10-16T15:00:00Z", "你已于 18:00 验收。"),
        ("zh-CN", "2026-10-17T15:00:00Z", "你已于 周五 10月16日，18:00 验收。"),
        ("en-US", None, "Accepted by you, 2026-10-16 18:00."),
    ],
)
def test_acceptance_line_uses_the_frozen_reader_day(locale, shown_at, expected):
    from app.telegram_bots.work_outcome_delivery import materialize

    data = {
        "act": {"id": "synthetic-acceptance", "kind": "accept", "state": "done"},
        "accepted_at": "2026-10-16T22:00:00Z",
        "name": "Tess",
        "supervisor": "Jamie",
        "person": None,
        "purpose": "review",
        "permissions": None,
        "attempt_status": None,
        "continued": False,
        "protected": False,
    }
    if shown_at is not None:
        data["shown_at"] = shown_at
    parts, keyboard, _ = materialize(None, data, locale=locale, timezone="America/New_York", product="Lakeview Desk")
    assert [part["visible_text"] for part in parts] == [expected]
    assert not keyboard
