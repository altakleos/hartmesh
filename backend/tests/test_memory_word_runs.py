"""The words the memory's readers cut a text into.

``iter_word_runs`` is written differently here than in DeerFlow. These fixed
expectations check that a later merge does not change a word.
"""

import hashlib
import random

import pytest

from deerflow.agents.memory.backends.deermem.deermem.core.word_runs import iter_word_runs


def _words(text: str, *, spaced: bool = False) -> list[str]:
    return [("~" if is_cjk else "") + run for is_cjk, run in iter_word_runs(text, join_spaced_cjk=spaced)]


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("", []),
        ("snake_case, v2.1 - don't!", ["snake_case", "v2", "1", "don", "t"]),
        ("Straße in München; ｆｕｌｌ ½ Ⅻ", ["Straße", "in", "München", "ｆｕｌｌ", "½", "Ⅻ"]),
        ("cafe\u0301 \u0301lone", ["cafe\u0301", "lone"]),
        ("Привет,Python3и ελληνικά", ["Привет", "Python3", "и", "ελληνικά"]),
        ("المستخدم يحب كَتَبَ", ["المستخدم", "يحب", "كَتَبَ"]),
        ("मुझे लाल पसंद है می\u200cخواهم", ["मुझे", "लाल", "पसंद", "है", "می\u200cخواهم"]),
        ("사용자는 SQL을", ["사용자는", "SQL", "을"]),
        ("ユーザーはPythonを使用", ["ユーザーは", "Python", "を", "~使用"]),
        ("ภาษาไทย 2 คำ", ["ภาษาไทย", "2", "คำ"]),
        ("用户,在\u3000北京。\U00020000\U0002fa1f", ["~用户", "~在", "~北京", "~\U00020000\U0002fa1f"]),
        ("a\U0001f600b\u200bc\xa0d", ["a", "b", "c", "d"]),
    ],
)
def test_words_of_many_scripts(text, words):
    assert _words(text) == words


def test_spaced_ideographs_stay_in_one_run():
    text = "用 户\n\u3000在\u0301 北京 ok 用 , 户 "
    assert _words(text, spaced=True) == ["~用 户\n\u3000在\u0301 北京", "ok", "~用", "~户"]


_POOL = [
    "abcXYZ019_",
    " \t\n\r\x0b\x1c\x85\xa0\u2028\u3000",
    ".,;:!?-'\"()<>&",
    "éüñçßÅŁｅ１²½Ⅻ",
    "\u0301\u0308\u20dd\u093e\u094d\u064e\u200c\u200d\ufe0f\u200b",
    "приветЖЁελλ",
    "مرحباعربيशब्दहिन्दी",
    "한글かなー・ไทย่้",
    "用户北京\u3400\u9fff\U00020000\U0002fa1f。「",
    "😀ǅʰﬁ",
]


@pytest.mark.parametrize(("seed", "digest"), [(1, "123c13e0111555b5"), (2, "532ab1168a4e32bb"), (3, "db264e210d8e8cf6")])
def test_words_of_mixed_texts(seed, digest):
    random_ = random.Random(seed)
    seen = hashlib.sha256()
    for _ in range(2000):
        groups = random_.sample(_POOL, random_.randrange(1, 6))
        text = "".join(random_.choice(random_.choice(groups)) for _ in range(random_.randrange(40)))
        seen.update(repr((_words(text), _words(text, spaced=True))).encode())
    assert seen.hexdigest()[:16] == digest
