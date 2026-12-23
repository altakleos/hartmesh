"""The name a task has from its words, the same for every screen and every message."""

import re
from unicodedata import combining, east_asian_width

from deerflow.persistence.user.directory import clean_display_name

NAME_MAX = 64

# A mark that can end a sentence, with the quotes and brackets it closes. In
# Latin text a space follows; Chinese text goes straight on.
_MARKS = re.compile(r"""[。！？]+[”’」』）]*|(?P<latin>[.!?]+["'”’)\]]*)(?=\s|$)""")
# What a list or a heading begins with, also one in the other: "- [ ]", "1)",
# "##", "一、". A space follows, except where none is usual.
_LIST_MARKS = re.compile(r"^(?:(?:[-*+–—>]|#{1,6}|\d{1,3}[.)]|\(\d{1,3}\)|\[[ xX]?\])\s+|[•·‣◦▪●○]\s*|\d{1,3}[、）]\s*|（\d{1,3}）\s*|[一二三四五六七八九十]{1,3}、(?![一二三四五六七八九十]))+")
# "e.g", "U.S" and an initial: their point ends the word alone.
_LETTERS = re.compile(r"(?:[^\W\d_]\.)*[^\W\d_]")
_TITLES = frozenset({"dr", "mr", "mrs", "ms", "prof", "st", "vs"})
_BEFORE_A_NUMBER = frozenset({"no", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec"})
_JOINER = "\u200d"


def task_name(words: str) -> str | None:
    """The first sentence, or as many of its words as fit; None if nothing of the words could be seen."""
    for line in _lines(words):
        for sentence in _sentences(_LIST_MARKS.sub("", line)):
            # A number, a bullet or dots before the words are no sentence.
            if any(letter.isalpha() for letter in sentence):
                name = clean_display_name(sentence)
                if name is not None:
                    return clean_display_name(_cut(name))
    name = clean_display_name(" ".join(words.split()))
    return clean_display_name(_cut(name)) if name is not None else None


def _lines(words: str) -> list[str]:
    """Each line of the words. One that goes on in small letters belongs to the one before."""
    lines: list[str] = []
    for line in words.splitlines():
        line = " ".join(line.split())
        if lines and line[:1].islower():
            lines[-1] += " " + line
        elif line:
            lines.append(line)
    return lines


def _sentences(line: str):
    begin = 0
    for mark in _MARKS.finditer(line):
        if mark["latin"] is not None and _goes_on(line, mark):
            continue
        yield _without_point(line[begin : mark.end()])
        begin = mark.end()
    yield _without_point(line[begin:])


def _goes_on(line: str, mark) -> bool:
    """Whether the sentence goes on behind this mark."""
    following = line[mark.end() + 1 : mark.end() + 2]
    word = _last_word(line[: mark.start()])
    return following.islower() or (mark["latin"] == "." and bool(following) and (_is_short(word) or (word.lower() in _BEFORE_A_NUMBER and following.isdigit())))


def _last_word(text: str) -> str:
    return text.rsplit(" ", 1)[-1].lstrip("\"'“‘([")


def _is_short(word: str) -> bool:
    return word.lower() in _TITLES or _LETTERS.fullmatch(word) is not None


def _without_point(sentence: str) -> str:
    sentence = sentence.strip()
    bare = sentence.rstrip(".。").rstrip()
    return sentence if "." in _last_word(bare) and _is_short(_last_word(bare)) else bare


def _cut(name: str) -> str:
    if len(name) <= NAME_MAX:
        return name
    end = NAME_MAX
    if _in_word(name[end - 1]) and _in_word(name[end]):
        begin = end
        while begin and _in_word(name[begin - 1]):
            begin -= 1
        # The first real word is cut all the same: a bullet or a number before it names nothing.
        end = begin if any(letter.isalpha() for letter in name[:begin]) else end
    while end > 1 and (name[end - 1] == _JOINER or _belongs_to_the_one_before(name[end])):
        end -= 1
    return name[:end].rstrip(" ,;:，、；：-–—(（") or name[:end]


def _in_word(letter: str) -> bool:
    """Chinese and Japanese are written without spaces, so there each sign ends a word."""
    return not letter.isspace() and east_asian_width(letter) not in "WF"


def _belongs_to_the_one_before(letter: str) -> bool:
    return combining(letter) != 0 or letter in {_JOINER, "\ufe0f", "\u20e3"} or "\U0001f3fb" <= letter <= "\U0001f3ff"
