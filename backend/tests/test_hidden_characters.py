"""What a person can't see is refused in a text that a model will read, and no writing or emoji suffers for it."""

import pytest

from deerflow.config.hidden_characters import first_unseen_character


@pytest.mark.parametrize(
    "hidden",
    [
        *("\U000e0049", "\U000e0001", "\U000e007f"),  # tags
        *("\u200b", "\u2060", "\u2063", "\u2065", "\ufeff", "\u00ad", "\u180e", "\ufff9", "\ufff0", "\U0001d173", "\U0001bca0"),  # other formats
        *("\u200e", "\u200f", "\u061c", "\u202a", "\u202e", "\u2066", "\u2069", "\u206a"),  # directions
        *("\ufe00", "\ufe0d", "\ufe0e", "\ufe0f", "\U000e0100", "\U000e01ef", "\u180b"),  # variations
        *("\u200c", "\u200d", "\u034f", "\u115f", "\u1160", "\u17b4", "\u3164", "\uffa0"),  # joiners and fillers
    ],
    ids=lambda char: f"U+{ord(char):04X}",
)
@pytest.mark.parametrize("around", ["Count{}pears", "数{}梨", "{}Count", "Count{}", "7{}7"])
def test_what_nobody_sees_is_found(hidden, around):
    assert first_unseen_character(around.format(hidden)) == hidden


@pytest.mark.parametrize(
    "text",
    [
        "Count the pears.\nNaïve café – “ok” … 12 €",
        "数一数梨，写上树的编号。",
        "عُدّ الكمثرى ٣ مرات",
        "می\u200cخواهم",  # Persian, with a joiner that keeps two letters apart
        "ه\u200d",
        "\u0600١٢٣",  # the Arabic sign of a number, which is a format character and is drawn
        "क्\u200dष क्\u200cष",
        "ශ්\u200dරී",
        "র\u200d্য",
        "ספור את האגסים",
        "나무를 세다",
        "🍐 pears ❤️ ☎︎ ©️ ℹ️ ↔️ ‼️",
        "1️⃣ #️⃣",
        "👩🏽\u200d🌾 👨\u200d👩\u200d👧 🏳️\u200d🌈 👁️\u200d🗨️ 🤷🏽\u200d♀️ 🐦\u200d⬛",
        "🇩🇪 🏴\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f",
    ],
)
def test_writing_and_emoji_stay_possible(text):
    assert first_unseen_character(text, allow_newlines=True) is None


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        ("🏴\U000e0067\U000e0062\U000e0049\U000e007f", "\U000e0067"),  # a flag that is none
        ("🍐\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f", "\U000e0067"),
        ("❤\ufe0f\ufe0f", "\ufe0f"),
        ("👩\u200d\u200d🌾", "\u200d"),
        ("👩\u200d pears", "\u200d"),
        ("می\u200c\u200cخواهم", "\u200c"),
        ("1\ufe0f pear", "\ufe0f"),
    ],
)
def test_an_emoji_or_a_letter_hides_nothing_behind_it(text, hidden):
    assert first_unseen_character(text) == hidden
