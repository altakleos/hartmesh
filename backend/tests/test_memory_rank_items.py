"""Ranking many memory items: the order of ``rank_matching_facts``, over whole texts."""

import gc
import random
import weakref
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest

from deerflow.agents.memory.backends.deermem.deermem.core import relevance
from deerflow.agents.memory.backends.deermem.deermem.core.common_words import is_common_word
from deerflow.agents.memory.backends.deermem.deermem.core.relevance import (
    build_idf,
    cut_words,
    cutter,
    fold,
    lexical_relevance,
    nearest_items,
    rank_items,
    rank_matching_facts,
    stored_words,
    tokenize,
)
from deerflow.agents.memory.backends.deermem.deermem.core.retrieval import FTS5Retrieval
from deerflow.agents.memory.backends.deermem.deermem.core.word_runs import is_cjk_char

try:
    import jieba
except ImportError:
    jieba = None


@dataclass
class Item:
    key: Any
    text: str
    confidence: Any = 0.5
    words: str | None = None
    cutter: str | None = None


def _stored(key, text, confidence=0.5) -> Item:
    return Item(key, text, confidence, stored_words(text), cutter())


def _keys(ranked):
    return [item.key for _, item in ranked]


def _stand_in_cut(text):
    """Cuts like a dictionary segmenter: words, punctuation and blanks of their own."""
    for mark in "。，,.?":
        text = text.replace(mark, f" {mark} ")
    for word in text.split(" "):
        if word:
            yield from _split_signs(word)
        yield " "


def _split_signs(word):
    if all(is_cjk_char(char) for char in word):
        for start in range(0, len(word), 2):
            yield word[start : start + 2]
    else:
        yield word


@pytest.fixture(params=["pairs", "stand-in", "jieba"])
def segmenter(request, monkeypatch):
    if request.param == "jieba" and jieba is None:
        pytest.skip("requires the optional memory-zh extra")
    monkeypatch.setattr(relevance, "_jieba_available", request.param != "pairs")
    if request.param != "pairs":
        monkeypatch.setattr(relevance, "jieba", jieba if request.param == "jieba" else SimpleNamespace(cut=_stand_in_cut), raising=False)
    return request.param


_ENGLISH_WORDS = (
    "the of a to when does is data date database databases datum deploy deployed deployment orchard prune pruned pruning ladder ladders apple apples Boat boats boathouse tide tides 30 60 2026 alpha_beta real-time don't"
).split()
_CHINESE_WORDS = "花园 浇水 梯子 树苗 什么 时候 的 了 部署 数据库 重试 任务 船 潮汐 我们 客户".split()


#: Short words that stand in longer ones, and words that differ by accents or capitals alone.
_ALIKE = "tax syntax taxi taxis Öl Völker öl oliv sup supper supp support supporter Müller MULLER mull Mühle ПЕЧЬ печь печник CAFÉ cafe Ёлка елка An Anna plan ki kiln kilns x1 x12 烤箱 大烤箱 箱".split()


def _sentence(rng, language, length):
    if language == "alike":
        return " ".join(rng.choice(_ALIKE) for _ in range(length)) + rng.choice(["", "?"])
    if language == "en":
        return rng.choice(["", " "]) + " ".join(rng.choice(_ENGLISH_WORDS) for _ in range(length)) + rng.choice(["", ".", "?"])
    if language == "zh":
        return "".join(rng.choice(_CHINESE_WORDS) + rng.choice(["", "", "", "，"]) for _ in range(length)) + rng.choice(["", "。"])
    return " ".join(rng.choice(_ENGLISH_WORDS + _CHINESE_WORDS) + rng.choice(["", "", "学校"]) for _ in range(length))


def _question(rng, language, texts):
    kind = rng.randrange(5)
    if kind == 0 and texts:
        text = rng.choice(texts)
        start = rng.randrange(len(text) + 1)
        return text[start : start + rng.randint(1, 30)]
    if kind == 1 and texts:
        return rng.choice(texts) + " " + _sentence(rng, language, 3)
    if kind == 2:
        return rng.choice(["", "?", "。", "dat", "zzz", "付"])
    return _sentence(rng, language, rng.randint(1, 8))


@pytest.mark.parametrize("language", ["en", "zh", "mixed", "alike"])
def test_order_and_scores_are_those_of_rank_matching_facts(segmenter, language):
    rng = random.Random(f"rank-{language}")
    for _ in range(150):
        texts = [_sentence(rng, language, rng.randint(0, 20)) for _ in range(rng.randint(1, 40))]
        items = []
        for number, text in enumerate(texts):
            confidence = rng.choice([0.2, 0.5, 0.5, 0.9, None, "high", float("nan"), 7])
            item = _stored((rng.randrange(3), number), text, confidence)
            # Some rows were never cut, some by another cutter: both are cut on reading.
            chance = rng.random()
            if chance < 0.2:
                item.words = item.cutter = None
            elif chance < 0.3:
                item.words, item.cutter = "stale words", "other"
            items.append(item)
        question = _question(rng, language, texts)
        if rng.random() < 0.1:
            # More words than are looked for one after the other.
            question += " " + " ".join(f"word{number} {chr(97 + number)}{number}ly" for number in range(20))
        size = rng.randint(1, 9)
        ranked = rank_items((items[start : start + size] for start in range(0, len(items), size)), question)

        # Here accents make no difference, there they do.
        read = fold if language == "alike" else str
        question = read(question)
        facts = [(item.key, {"key": item.key, "content": read(item.text), "confidence": item.confidence}) for item in items]
        expected = [fact["key"] for fact in rank_matching_facts(facts, question)]
        idf = build_idf([tokenize(read(item.text)) for item in items])
        by_key = {item.key: read(item.text) for item in items}
        assert _keys(ranked) == expected, question
        assert [score for score, _ in ranked] == [lexical_relevance(question, by_key[key], idf=idf) for key in expected], question
        assert _keys(rank_items([items], question, limit=3)) == expected[:3]


#: Items and questions of the tests of the index, which finds each of them.
_FOUND_BY_THE_INDEX = [
    ("中文检索支持验证", "检索"),
    ("调度器会重试失败的任务", "重试"),
    ("调度器会重试失败的任务", "重"),
    ("上海天气不错", "上海 天气"),
    ("warm retrieval fact", "warm"),
    ("Alice private alpha", "alpha"),
    ("Project prefers Python deployment with pinned dependencies", "Python deployment"),
    ("initial searchable value", "initial"),
    ("replacement searchable value", "replacement"),
    ("recoverable indexed value", "recoverable"),
    ("concurrent memory item 7", "concurrent memory"),
    ("retrieval BM25 keeps its weights", "retrieval BM25"),
    ("restart retrieval keeps the index", "restart retrieval"),
    ("zero confidence keeps its weight", "confidence"),
    ("zeta common memory number 001", "zeta"),
    ("Python same content", "Python"),
    ("pod a remembers the deployment region", "deployment region"),
    ("remember deployment preference", "deployment"),
    ("fixturequery visible", "fixturequery"),
    ("querytoken allowed", "querytoken"),
    ("recreated derived index", "recreated"),
    ("Project uses Python 3.12", "python"),
    ("The café on the quay opens at nine", "when does the café open"),
    ("Crème brûlée is on Noor's menu", "brûlée recipe"),
    ("Ladders hang in the orchard shed", "where are the ladders"),
]
_ACCENTED = str.maketrans("aeiou", "áéíóú")
_PLAIN = str.maketrans("áéíóúûè", "aeiouue")
_FILLER = " ".join(f"filler{number}" for number in range(300))


@pytest.mark.parametrize(("content", "question"), _FOUND_BY_THE_INDEX)
def test_finds_what_the_index_finds(content, question):
    index = FTS5Retrieval()
    try:
        index.index_fact("one", content)
        assert [fact["id"] for fact in index.search(question)] == ["one"]
    finally:
        index.close()

    variants = [
        (content, question),
        (content.translate(_ACCENTED), question.translate(_PLAIN)),
        (content, question.translate(_PLAIN)),
        (f"{_FILLER} {content}", question),
    ]
    # A single sign among other words is no word of the items.
    if len(question) > 1:
        variants.append((f"{_FILLER} {content.translate(_ACCENTED)}", f"unheard {question.translate(_PLAIN)}"))
    for text, asked in variants:
        assert _keys(rank_items([[_stored("one", text)]], asked)) == ["one"], asked


def test_folding_takes_accents_and_leaves_other_marks():
    assert fold("  Crème BRÛLÉE Ünïted İ ") == "creme brulee united i"
    assert fold("Ёлка ΆΛΦΑ") == "ёлка αλφα"
    assert fold("ＡＢＣ１２") == "abc12"
    # Signs that decompose into capitals.
    assert fold("ℌ ™") == "h tm"
    # These Cyrillic letters are letters of their own, not accented forms of others.
    for unchanged in ("が", "한글", "मुझे", "花园", "йод", "ёлка", "ўсё", "мої", "ѓ", "ќ"):
        assert fold(unchanged) == unchanged


def test_stress_marks_of_cyrillic_words_make_no_difference():
    stressed = "ста\u0301рый за\u0301мок"
    assert fold(stressed + " \u045d") == "старый замок \u0438"
    assert _keys(rank_items([[_stored("a", stressed)]], "замок")) == ["a"]


def test_whole_texts_are_cut_and_stored_once_each(segmenter):
    text = " ".join(f"Wörd{number}" for number in range(2000)) + " wörd1 wörd1"
    assert cut_words(text)[-3:] == ["word1999", "word1", "word1"]
    assert stored_words(text).split(" ") == [f"word{number}" for number in range(2000)]
    # Its number first, and jieba's own version last.
    assert cutter().split(" ")[1] == ("pairs" if segmenter == "pairs" else "jieba")
    assert len(tokenize(text)) == 128
    assert _keys(rank_items([[_stored("long", text)]], "word1999")) == ["long"]


def test_stored_words_are_used_as_they_are_and_anothers_are_not():
    assert rank_items([[Item("a", "Noor sails", words="tides", cutter=cutter())]], "tides")
    assert not rank_items([[Item("a", "Noor sails", words="tides", cutter="other")]], "tides")
    assert rank_items([[Item("a", "Noor sails", words="tides", cutter="other")]], "sails")


@pytest.mark.parametrize(
    ("content", "question"),
    [
        ("The harbour is closed", "when does the orchard open"),
        ("The", "what is the price"),
        ("We start with coffee", "withdrawal"),
        ("We start with coffee", "within"),
        ("花园在夏天关闭", "这个是什么的"),
        ("我的船很大", "花园的梯子"),
        ("怎么", "怎么浇水"),
        ("他是谁的客户", "是谁"),
    ],
)
def test_common_words_make_nothing_fit_when_asked(segmenter, content, question):
    items = [[_stored("a", content)]]
    assert not rank_items(items, question, without_common=True)


def test_common_words_count_in_a_search():
    items = [[_stored("a", "The harbour is closed")]]
    assert rank_items(items, "when does the orchard open")
    assert rank_items([[_stored("a", "花园在夏天关闭")]], "在")


def test_other_words_still_fit_without_common_words(segmenter):
    items = [[_stored("a", "The orchard opens on Mondays"), _stored("b", "The boat is blue"), _stored("c", "花园周三浇水")]]
    assert _keys(rank_items(items, "when does the orchard open", without_common=True)) == ["a"]
    assert _keys(rank_items(items, "什么时候浇水", without_common=True)) == ["c"]
    # The common words do not weigh either.
    [(score, _)] = rank_items([[_stored("a", "orchard")]], "when is the orchard", without_common=True)
    assert score == 1.0


@pytest.mark.parametrize("word", ["想", "要", "想要", "需要", "得到", "会所", "应对", "want", "need"])
def test_words_that_carry_a_wish_or_a_subject_count(word):
    assert not is_common_word(word)


@pytest.mark.parametrize("word", "one something someone anything everything nothing yet already thanks hello 能 每 该 此 非常 以后 之后 一起 通过 根据 除了 任何".split())
def test_function_words_do_not_count(word):
    assert is_common_word(word)


def test_common_pairs_of_two_common_signs():
    assert is_common_word("么的") and is_common_word("什么") and is_common_word("the")
    assert not is_common_word("花园") and not is_common_word("的花") and not is_common_word("orchard")


def test_only_items_that_can_match_are_held_after_their_slice():
    references = []

    def slices():
        for number in range(20):
            part = [_stored((number, place), "tides" if place == 0 else "nothing here") for place in range(50)]
            references.extend(weakref.ref(item) for item in part)
            yield part
            del part
            gc.collect()
            assert sum(reference() is not None for reference in references) <= number + 1 + 50

    assert len(rank_items(slices(), "tides")) == 20


def test_nearest_reads_the_lists_in_turns_the_newest_message_first():
    items = [_stored(f"boat{number}", f"boat number {number}", 0.9 - number / 100) for number in range(5)]
    items += [_stored(f"tide{number}", f"tide table {number}", 0.9 - number / 100) for number in range(5)]
    items.append(_stored("lantern", "a lantern hangs by the gate", 0.1))
    messages = ["which boat", "when is the tide", "is the lantern lit"]

    assert [item.key for item in nearest_items([items], messages, limit=5)] == ["lantern", "tide0", "boat0", "tide1", "boat1"]
    assert [item.key for item in nearest_items([items], messages, limit=100)][-2:] == ["tide4", "boat4"]
    assert nearest_items([items], ["what is it", ""]) == []
    assert nearest_items([items], messages, limit=0) == []


def test_nearest_takes_an_item_once_and_150_at_most():
    items = [_stored(number, f"ladder {number}") for number in range(400)]
    nearest = nearest_items([items], ["ladder", "the ladder"])
    assert [item.key for item in nearest] == list(range(150))


def test_nearest_counts_old_texts_and_reads_long_messages_whole():
    moved = _stored("ferry", "The ferry sails after nine bells")
    before = {"ferry": ["The ferry sails after six whistles"]}
    other = [_stored(number, f"note {number}") for number in range(200)]
    message = " ".join(f"chatter{number}" for number in range(500)) + " whistles"

    assert nearest_items([other, [moved]], [message]) == []
    assert nearest_items([other, [moved]], [message], also=lambda item: before.get(item.key, [])) == [moved]
    # An old text that is the whole message counts too.
    assert nearest_items([[moved]], ["ix whi"]) == []
    assert nearest_items([[moved]], ["ix whi"], also=lambda item: before["ferry"]) == [moved]


def test_nearest_is_the_order_of_rank_items_for_one_message(segmenter):
    rng = random.Random("nearest")
    items = [_stored(number, _sentence(rng, "mixed", 12), rng.choice([0.2, 0.8])) for number in range(300)]
    for _ in range(20):
        message = _sentence(rng, "mixed", 10)
        expected = [item.key for _, item in rank_items([items], message, without_common=True, limit=150)]
        assert [item.key for item in nearest_items([items], [message])] == expected


def test_nearest_takes_from_the_list_rank_items_gives_for_each_message(segmenter):
    rng = random.Random("turns")
    items = [_stored(number, _sentence(rng, "mixed", rng.randint(1, 12)), rng.choice([0.2, 0.8])) for number in range(200)]
    for _ in range(20):
        messages = [_question(rng, "mixed", [item.text for item in items]) for _ in range(rng.randint(2, 12))]
        # Small limits are filled by the newest messages before the older ones are looked at.
        limit = rng.choice([1, 2, 4, 40])
        lists = [_keys(rank_items([items], message, without_common=True, limit=limit)) for message in reversed(messages)]
        turns = dict.fromkeys(one[place] for place in range(limit) for one in lists if place < len(one))
        assert [item.key for item in nearest_items([items], messages, limit=limit)] == list(turns)[:limit]


def test_items_that_stand_inside_long_questions_are_found_by_that_alone():
    word = "abcdefghijklmnopqrstuvwxyz0123456789"
    question = f"lantern {word} " + " ".join(f"filler{number}" for number in range(50))
    items = [
        _stored("long", word[3:30]),
        _stored("short", word[5:9]),
        _stored("one sign", word[7]),
        _stored("end differs", word[3:25] + "qq"),
        _stored("beginning differs", "qq" + word[10:35]),
    ]
    assert sorted(_keys(rank_items([items], question))) == ["long", "one sign", "short"]
    # Each message is looked in for itself, whatever its length.
    nearest = nearest_items([items], [question, "boat", f"is {word[3:30]} there"])
    assert sorted(item.key for item in nearest) == ["long", "one sign", "short"]


def test_words_that_share_a_beginning_match_as_in_rank_matching_facts(segmenter):
    rng = random.Random("beginnings")
    words = ["abc", "abcd", "abcde", "abcdef", "abcdefgh", "abcdeg", "abcdx", "abcdxyzzy", "abce", "abcf"]
    for _ in range(200):
        items = [_stored(number, " ".join(rng.sample(words, rng.randint(1, 3)))) for number in range(8)]
        question = " ".join(rng.sample(words, rng.randint(1, 8)))
        facts = [(item.key, {"key": item.key, "content": item.text, "confidence": item.confidence}) for item in items]
        idf = build_idf([tokenize(item.text) for item in items])
        ranked = rank_items([items], question)
        assert _keys(ranked) == [fact["key"] for fact in rank_matching_facts(facts, question)], question
        assert [score for score, item in ranked] == [lexical_relevance(question, item.text, idf=idf) for _, item in ranked], question
