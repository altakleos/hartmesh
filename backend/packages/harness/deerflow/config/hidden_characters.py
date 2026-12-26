"""Characters that nobody sees and a model reads all the same.

A few of them do something that can be seen, in the right place only: a
variation selector after an emoji, a joiner between emoji or after a letter of
a script that needs one, and the tags of the three flags that are made of them.
Anywhere else they can carry a text of their own.
"""

from unicodedata import category

_JOINERS = "\u200c\u200d"
_ZWJ = "\u200d"
_EMOJI_VARIATIONS = "\ufe0e\ufe0f"
_KEYCAP = "\u20e3"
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


def first_hidden_character(text: str) -> str | None:
    """The first character that nobody sees and that changes nothing anybody sees, or None."""
    for flag in _FLAGS:
        text = text.replace(flag, flag[0])
    for position, char in enumerate(text):
        if _hidden(char) and not _does_something(char, text[position - 1 : position], text[position + 1 : position + 2]):
            return char
    return None
