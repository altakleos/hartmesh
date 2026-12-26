"""Characters that nobody sees and a model reads all the same.

The one rule for them is ``without_unseen``: names a configuration gives, lists
read entry by entry and the texts of jobs all go through it.

A few of them do something that can be seen, in the right place only: a
variation selector after an emoji, a joiner between emoji or after a letter of
a script that needs one, and the tags of the three flags that are made of them.
Anywhere else they can carry a text of their own.
"""

import logging
from collections.abc import Iterator
from functools import lru_cache
from unicodedata import category

logger = logging.getLogger(__name__)

#: More marks than this on one letter is a pile and no writing.
MAX_MARKS = 8
#: Letters and symbols by their category, yet blank on screen.
_BLANK = frozenset("\u115f\u1160\u3164\uffa0\u2800")
_GROWING_RANGES = (("\U0001f000", "\U0001faff"), ("\U00020000", "\U0003fffd"))
#: The word separator of Khmer and Thai and the vowel separator of Mongolian: neither is drawn.
_SEPARATORS = "\u200b\u180e"
_JOINERS = "\u200c\u200d"
_ZWJ = "\u200d"
_EMOJI_VARIATIONS = "\ufe0e\ufe0f"
_KEYCAP = "\u20e3"
#: Variation selectors: of emoji, of ideographs and of Mongolian letters.
_SELECTORS = frozenset(map(chr, (*range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0), 0x180B, 0x180C, 0x180D, 0x180F)))
#: Emoji that are not in the category of symbols the others are in.
_OTHER_EMOJI = frozenset("\u203c\u2049\u2139\u2194\u25fb\u25fc\u25fd\u25fe\u2934\u2935\u3030")
#: England, Scotland and Wales: a black flag, the letters of the country as tags, and the end of the tags.
_FLAGS = tuple("\U0001f3f4" + "".join(chr(0xE0000 + ord(letter)) for letter in country) + "\U000e007f" for country in ("gbeng", "gbsct", "gbwls"))
#: Format characters that are drawn: signs of numbers, verses and abbreviations.
_DRAWN = frozenset("\u0600\u0601\u0602\u0603\u0604\u0605\u06dd\u070f\u0890\u0891\u08e2\U000110bd\U000110cd")
#: Blank or ignored, and in other categories than the format characters.
_IGNORED = frozenset("\u034f\u115f\u1160\u17b4\u17b5\u180b\u180c\u180d\u180f\u2065\u3164\uffa0")
_IGNORED_RANGES = (("\ufe00", "\ufe0f"), ("\ufff0", "\ufff8"), ("\U000e0000", "\U000e0fff"))
#: From Arabic to Mongolian and its neighbours, and the further blocks of Arabic and Indic letters.
_JOINING_SCRIPTS = (("\u0600", "\u109f"), ("\u1700", "\u1cff"), ("\ua800", "\uabff"), ("\ufb50", "\ufefc"), ("\U00010a00", "\U00011fff"), ("\U0001e900", "\U0001e95f"))


def _within(char: str, ranges: tuple[tuple[str, str], ...]) -> bool:
    return any(first <= char <= last for first, last in ranges)


def _hidden(char: str) -> bool:
    return (category(char) == "Cf" and char not in _DRAWN) or char in _IGNORED or _within(char, _IGNORED_RANGES)


def _emoji(char: str) -> bool:
    # By its block too, because a newer emoji has no category here yet.
    return bool(char) and (category(char) == "So" or char in _OTHER_EMOJI or "\U0001f000" <= char <= "\U0001faff")


def _does_something(char: str, before: str, after: str) -> bool:
    if char in _EMOJI_VARIATIONS:
        return _emoji(before) or (before in tuple("0123456789#*") and after == _KEYCAP)
    if char not in _JOINERS or not before:
        return False
    if category(before)[0] in "LM" and _within(before, _JOINING_SCRIPTS):
        return True
    return char == _ZWJ and (_emoji(before) or before in _EMOJI_VARIATIONS) and _emoji(after)


def _newer(char: str) -> bool:
    """In a block that gains emoji or ideographs, so having no category here may only mean that it is new."""
    return _within(char, _GROWING_RANGES)


def can_be_seen(char: str) -> bool:
    """Whether this puts something on the screen by itself."""
    kind = category(char)
    return char not in _BLANK and (kind[0] not in "MZC" or (kind == "Cn" and _newer(char)))


def _alone(char: str, before: str) -> bool:
    """One joiner or one selector, not a run of them: a run is how a text is smuggled."""
    for kind in (_JOINERS, _SELECTORS):
        if char in kind:
            return not before or before not in kind
    return False


def _parts_words(char: str, before: str, after: str) -> bool:
    """One separator after a letter or its mark and before a letter. Only reached where it was accepted before."""
    return char in _SEPARATORS and bool(before) and bool(after) and category(before)[0] in "LM" and category(after)[0] == "L"


def _unseen(text: str, allow_newlines: bool) -> Iterator[int]:
    """Where the characters are that nobody sees."""
    in_flags = set()
    for flag in _FLAGS:
        start = text.find(flag)
        while start >= 0:
            in_flags.update(range(start + 1, start + len(flag)))
            start = text.find(flag, start + 1)
    marks = 0
    for position, char in enumerate(text):
        if position in in_flags or (char == "\n" and allow_newlines):
            marks = 0
            continue
        kind = category(char)
        if kind in {"Cc", "Cs", "Co", "Zl", "Zp"} or char == "\u2800" or (kind == "Cn" and not _newer(char)):
            yield position
            continue
        if _hidden(char):
            # A selector or a joiner neither adds to a pile of marks nor ends it.
            before = text[position - 1 : position]
            if not _does_something(char, before, text[position + 1 : position + 2]) and not _alone(char, before) and not _parts_words(char, before, text[position + 1 : position + 2]):
                yield position
        elif kind[0] == "M":
            marks += 1
            if marks > MAX_MARKS:
                yield position
        else:
            marks = 0


def first_hidden_character(text: str) -> str | None:
    """The first hidden character for which a job's text is left out, or None.

    Narrower than what ``without_unseen`` takes out, and it stays so: an entry
    that is shown today must not disappear with an upgrade.
    """
    for flag in _FLAGS:
        text = text.replace(flag, flag[0])
    for position, char in enumerate(text):
        if _hidden(char) and not _does_something(char, text[position - 1 : position], text[position + 1 : position + 2]):
            return char
    return None


@lru_cache(maxsize=256)
def _say_taken_out(where: str, value: str) -> None:
    # Once for each value: some of these files are read again for every request.
    logger.warning("%s: characters nobody sees were taken out", where)


def without_unseen(value: str, *, where: str, stand_in: str, allow_newlines: bool = False) -> str:
    """``value`` without what nobody sees: the one rule for every name and listed text.

    Controls, directions, private use, what is no character, blanks and marks
    piled on one letter go; one joiner or one variation selector stays wherever
    it stands. A line break or a tab leaves a space behind. What a place refused
    or left out before, it checks first. ``stand_in`` is for a value of which
    nothing that can be seen is left. ``where`` names the setting for the log
    and holds nothing of the value.
    """
    text = value
    # Again until none is left: taking one out changes what its neighbours do.
    while found := set(_unseen(text, allow_newlines)):
        text = "".join(char if position not in found else " " if char.isspace() else "" for position, char in enumerate(text))
    if text == value and any(map(can_be_seen, value)):
        return value
    _say_taken_out(where, value)
    # A space that the value ended with on purpose is kept.
    text = text.lstrip() if value != value.rstrip() else text.strip()
    return text if any(map(can_be_seen, text)) else stand_in
