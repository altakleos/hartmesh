"""The name a task gets from its words."""

import pytest

from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.task_name import task_name

LONG = "Compare the prices of our five largest suppliers with last year and list each change above two percent"
LINK = "https://docs.example.com/teams/finance/reports/2026/quarterly/overview-of-open-invoices.html"


@pytest.mark.parametrize(
    ("words", "name"),
    [
        ("Chase unpaid invoices. Write to each customer once.", "Chase unpaid invoices"),
        ("Chase unpaid invoices", "Chase unpaid invoices"),
        ("  Chase\t unpaid   invoices.  ", "Chase unpaid invoices"),
        ("Sales overview\nSend reminders", "Sales overview"),
        ("Compare the\nprices of tea.\nThen stop.", "Compare the prices of tea"),
        ("销售概览\n发送提醒", "销售概览"),
        ("Which shops are open? List them.", "Which shops are open?"),
        ("Hurry! The shop closes at five.", "Hurry!"),
        # A point inside a sentence ends nothing.
        ("Send version 2.5 to a.b@example.com today. Then wait.", "Send version 2.5 to a.b@example.com today"),
        ("Ask Dr. Weber for the plan. Then file it.", "Ask Dr. Weber for the plan"),
        ("Collect reports, e.g. the weekly ones. Then file them.", "Collect reports, e.g. the weekly ones"),
        ("Check the U.S. Office of Weights. Then stop.", "Check the U.S. Office of Weights"),
        ("Wait... then write. Stop.", "Wait... then write"),
        # What stands before the words does not name them.
        ("1. Read the guide. 2. List the gaps.", "Read the guide"),
        ("... Read the guide.", "Read the guide"),
        # At most 64 characters, and no half word.
        (LONG, "Compare the prices of our five largest suppliers with last year"),
        ("a" * 64, "a" * 64),
        ("a" * 65, "a" * 64),
        ("x" * 60 + " and more", "x" * 60 + " and"),
        ("x" * 62 + ", and more", "x" * 62),
        # Chinese ends a sentence with its own marks and has no spaces between words.
        ("催收未付发票。给每位客户写一封信。", "催收未付发票"),
        ("哪些商店营业？请列出来。", "哪些商店营业？"),
        ("快！五点关门。", "快！"),
        ("汇总" * 40, "汇总" * 32),
        ("汇总 Excel " + "表" * 80, "汇总 Excel " + "表" * 55),
        ("表" * 60 + "Excel文件", "表" * 60),
        # What is one sign for a reader stays whole.
        ("x" * 63 + "👩‍🔧 repairs", "x" * 63),
        ("表" * 63 + "e\u0301", "表" * 63),
        ("***", "***"),
        # Only a bullet or a number stands before a word too long for a name: the word is cut.
        (f"- {LINK}", LINK[:64]),
        (f"• {LINK}\nRead this and list the gaps.", LINK[:64]),
        (f"2026 {LINK}", f"2026 {LINK}"[:64]),
        (f"- Read {LINK}", "Read"),
        # The mark of a list or a heading is not part of the name.
        ("- Read the guide\n- List the gaps", "Read the guide"),
        ("* Read the guide.", "Read the guide"),
        ("•Read the guide", "Read the guide"),
        ("## Read the guide", "Read the guide"),
        ("1) Read the guide. 2) List the gaps.", "Read the guide"),
        ("(1) Read the guide", "Read the guide"),
        ("- [ ] Read the guide", "Read the guide"),
        ("> 1. Read the guide", "Read the guide"),
        ("1、汇总销售数据。", "汇总销售数据"),
        ("（1）汇总销售数据", "汇总销售数据"),
        ("一、汇总销售数据", "汇总销售数据"),
        # These are words.
        ("1.5 litres of paint are missing. Order them.", "1.5 litres of paint are missing"),
        ("-5 degrees is too cold. Warn me.", "-5 degrees is too cold"),
        ("#sales gets the report", "#sales gets the report"),
        ("3 offers are open", "3 offers are open"),
        ("一、二线城市的报告", "一、二线城市的报告"),
        ("- - -", "- - -"),
        (LINK, LINK[:64]),
        ("—" * 70 + "a", "—" * 64),
        # The point of a short month before a number.
        ("Send it on Dec. 5 to the bank. Then wait.", "Send it on Dec. 5 to the bank"),
        ("Close the year on 31 Dec. 2026 at noon. Then wait.", "Close the year on 31 Dec. 2026 at noon"),
        ("Close the year in Dec. Then wait.", "Close the year in Dec"),
    ],
)
def test_the_name_is_the_first_sentence(words, name):
    assert task_name(words) == name
    assert len(name) <= 64


@pytest.mark.parametrize("words", ["", " \n ", "\u200b\u2060", "\u202e"])
def test_words_that_show_nothing_give_no_name(words):
    assert task_name(words) is None


@pytest.mark.parametrize("ready", [True, False])
@pytest.mark.parametrize("locale", ["en", "zh-CN"])
def test_telegram_names_an_assignment_the_same_way_once_tasks_are_open(monkeypatch, locale, ready):
    from app.telegram_bots.render import render_plain

    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", ready)
    words = "Read the guide. Then list the gaps."
    assert (words if not ready else "Read the guide") in render_plain("work.changed", locale, person="Toni", objective=words)
    assert ("Then list" in render_plain("work.changed", locale, person="Toni", objective=words)) is not ready


@pytest.mark.parametrize("ready", [True, False])
def test_a_name_of_64_characters_is_not_cut_again_below_the_first_line(monkeypatch, ready):
    from app.telegram_bots.render import render_plain

    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", ready)
    assert (f'"{"a" * 64}"' in render_plain("work.changed", "en", person="Toni", objective="a" * 64)) is ready
