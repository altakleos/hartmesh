"""Script-aware word splitting for DeerMem's dependency-free tokenizers.

``re``'s ``\\w`` is the wrong tool for this on its own: it drops combining
marks (Devanagari vowel signs, Arabic diacritics, decomposed accents), which
shreds words into fragments, and it glues every script together, so a Latin
identifier next to kana or Hangul (``Pythonを``) stops being searchable.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator

_MARK_CATEGORIES = frozenset({"Mn", "Mc", "Me"})
# Zero-width (non-)joiners sit inside words in Indic and Persian text.
_JOINERS = frozenset({"\u200c", "\u200d"})

_LATIN = 0
_OTHER = 1


def is_cjk_char(char: str) -> bool:
    """Han ideographs (BMP and supplementary planes), tokenized as bigrams."""
    return "\u3400" <= char <= "\u4dbf" or "\u4e00" <= char <= "\u9fff" or "\U00020000" <= char <= "\U0002fa1f"


def _is_word_char(char: str) -> bool:
    return char.isalnum() or char == "_"


def _is_word_continuation(char: str) -> bool:
    """Combining marks and joiners stay attached to the word before them."""
    return char in _JOINERS or unicodedata.category(char) in _MARK_CATEGORIES


def _script_class(char: str) -> int:
    if char.isascii():
        return _LATIN
    return _LATIN if unicodedata.name(char, "").startswith("LATIN") else _OTHER


class _CharClasses(dict):
    """``str.translate`` table from a character to its class, filled as characters are met.

    ``C`` ideograph, ``L`` Latin and ``O`` other word character, ``M`` mark or
    joiner, ``S`` other whitespace, a space for everything else.
    """

    def __missing__(self, code: int) -> str:
        char = chr(code)
        if is_cjk_char(char):
            kind = "C"
        elif _is_word_char(char):
            kind = "LO"[_script_class(char)]
        elif _is_word_continuation(char):
            kind = "M"
        else:
            kind = "S" if char.isspace() else " "
        self[code] = kind
        return kind


_CHAR_CLASSES = _CharClasses()
_RUNS = re.compile(r"L[LM]*|O[OM]*|C[CM]*")
_SPACED_RUNS = re.compile(r"L[LM]*|O[OM]*|C[CM]*(?:S+C[CM]*)*")


def iter_word_runs(text: str, *, join_spaced_cjk: bool = False) -> Iterator[tuple[bool, str]]:
    """Yield ``(is_cjk, run)`` for each word in ``text``.

    A run is a maximal sequence of one script class: CJK ideographs
    (``is_cjk_char``), Latin letters and digits (accented ones included),
    or any other script (Cyrillic, Hangul, kana, Arabic, Devanagari, ...).
    A change of class ends a run, so ``Pythonを`` yields ``Python`` and ``を``,
    while ``café`` and ``मुझे`` stay whole. Everything that is neither a word
    character nor a mark attached to one (spaces, punctuation) separates runs.

    With ``join_spaced_cjk`` a CJK run continues across whitespace into the
    next CJK character; the whitespace stays in the run for the caller to drop.

    Ours differs from DeerFlow's, which walks the text character by character and
    cost several times more: each character is classified once, then one pattern
    cuts the classes. The words are the same.
    """
    for match in (_SPACED_RUNS if join_spaced_cjk else _RUNS).finditer(text.translate(_CHAR_CLASSES)):
        yield match.group()[0] == "C", text[match.start() : match.end()]
