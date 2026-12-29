"""Which items of a memory a run is given, and when a conversation needs a new copy of them."""

from __future__ import annotations

import json
import random
import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from deerflow.agents.memory.backends.deermem.deermem.core import choose as choose_module
from deerflow.agents.memory.backends.deermem.deermem.core import relevance
from deerflow.agents.memory.backends.deermem.deermem.core.choose import (
    Choice,
    Item,
    Note,
    Room,
    Share,
    _apart,
    choose,
    digest,
    first_lines,
    from_working_with,
    note_of,
    out_of_date,
    own_and_persons,
    own_first,
    rank_by_words,
    readable,
    run_line,
    same_items,
    with_merged,
)
from deerflow.agents.memory.backends.deermem.deermem.core.prompt import _count_tokens
from deerflow.agents.memory.backends.deermem.deermem.core.relevance import cutter, iter_diversify, stored_words

NOW = datetime(2026, 6, 1, 12, tzinfo=UTC)
MINE = "mine"
OTHER = "garden agent"


def words(text: str) -> int:
    """One token for each word and one for each end of a line, so that a test can count by hand."""
    return len(text.split()) + text.count("\n")


def bare(item: Item) -> str:
    return item.text


ROOM = Room(max_tokens=2000, count=words, line=bare)


def item(id: str, text: str, category: str = "context", *, days: float = 100, memory: str = MINE, sure: float = 0.8, **more) -> Item:
    """An item that was used ``days`` ago."""
    return Item(memory, id, text, category, sure, NOW - timedelta(days=days), **more)


def filler(count: int, *, days: float = 1, length: int = 12, category: str = "context", memory: str = MINE, start: str = "filler") -> list[Item]:
    """Items that share no word with any message here, certain and used lately."""
    return [item(f"{start}{n}", " ".join(f"{start}{n}x{k}" for k in range(length)), category, days=days + n / 10_000, memory=memory, sure=1.0) for n in range(count)]


def pick(items: Iterable[Item], message: str = "", *, room: Room = ROOM, shares: tuple[Share, ...] = (Share((MINE,)),), **more) -> Choice:
    items = list(items)
    old, writers = more.get("old"), more.get("writers") or {}
    names = {**(old.writers if old else {}), **writers}.values()
    fitting = rank_by_words(readable(items, shares=shares, now=NOW), message, names=names)
    choice = choose(items, fitting, shares=shares, room=room, now=NOW, **more)
    assert room.count(choice.text) <= room.max_tokens
    return choice


def ids(choice: Choice) -> list[str]:
    return [one.id for one in choice.items]


# --- what fits the message ---------------------------------------------------------------------


def test_a_start_groups_items_by_category_in_one_pass():
    checked = []

    class Category(str):
        def strip(self):
            checked.append(self)
            return super().strip()

    items = filler(100, category=Category(" context "))
    room = replace(ROOM, max_tokens=64, guaranteed=("preference", "goal", "preference"))
    choice = pick([item("first", "Prefers rye", " preference "), *items], room=room)
    assert ids(choice)[0] == "first"
    assert len(checked) <= len(items) + len(choice.items)


def test_choices_sharing_the_order_of_use_still_answer_their_own_questions():
    facts = [item("oven", "The oven was repaired"), item("boat", "The boat is in Cadiz"), *filler(50)]
    order = choose_module.ByUse(facts)
    assert order[:2] == tuple(facts[2:4])
    assert order[-2:] == (facts[1], facts[0])
    room, shares = replace(ROOM, max_tokens=48), (Share((MINE,)),)
    for question, wanted in (("oven", "oven"), ("boat", "boat")):
        choice = choose(order, rank_by_words(facts, question), room=room, shares=shares, now=NOW)
        assert choice == pick(facts, question, room=room, shares=shares)
        assert ids(choice)[0] == wanted


@pytest.mark.parametrize("room", [ROOM, Room(max_tokens=2000), Room(max_tokens=2000, count=lambda text: _count_tokens(text, use_tiktoken=False))])
def test_one_old_and_uncertain_item_among_thousands_is_given_when_it_answers_the_question(room):
    answer = item("answer", "The kiln in the pottery studio is fired every second Thursday", days=900, sure=0.1)
    choice = pick([*filler(3000), answer], "Which Thursday do we fire the kiln?", room=room)

    assert "answer" in ids(choice)
    assert "every second Thursday" in choice.text
    assert ("mine", "answer") in choice.used


def test_the_better_match_comes_first_then_certainty_then_the_last_use():
    items = [
        item("both", "kiln glaze", days=9, sure=0.1),
        item("sure", "kiln one", days=8, sure=0.9),
        item("old", "kiln two", days=7, sure=0.5),
        item("recent", "kiln six", days=6, sure=0.5),
        *filler(300),
    ]
    assert ids(pick(items, "kiln glaze"))[:4] == ["both", "sure", "recent", "old"]


def test_any_ranking_can_say_what_fits():
    items = [*filler(3000), item("far", "one", days=800, sure=0.1), item("farther", "two", days=900, sure=0.9)]
    choice = choose(items, dict.fromkeys([(MINE, "farther"), (MINE, "unknown"), (MINE, "far")], 0.0), shares=(Share((MINE,)),), room=ROOM, now=NOW)
    assert ids(choice)[:3] == ["farther", "far", "filler0"]
    assert choice.used == {(MINE, "farther"), (MINE, "far")}


def test_after_the_matches_come_the_ones_used_last():
    items = [item(f"i{n}", f"thing{n} " + "pad " * 18, days=n) for n in range(300)]
    random.Random(3).shuffle(items)
    choice = pick([*items, item("match", "kiln", days=999)], "kiln", room=replace(ROOM, max_tokens=102))
    assert ids(choice) == ["match", "i0", "i1", "i2", "i3"]
    assert choice.used == {(MINE, "match")}


@pytest.mark.parametrize(
    ("message", "text"),
    [
        ("Does the ferry leave when the tide is in?", "the lamp is in the hall when it does not work"),
        ("什么时候开船？", "他什么时候都在"),
    ],
)
def test_common_words_alone_do_not_make_an_item_fit(message, text):
    choice = pick([*filler(3000), item("common", text, days=500)], message)
    assert "common" not in ids(choice)
    assert not choice.used


def test_a_chinese_question_finds_its_item():
    choice = pick([*filler(3000), item("ferry", "渡轮在周四下午离开码头", days=500, sure=0.1)], "渡轮什么时候离开？")
    assert ids(choice)[0] == "ferry"


def test_a_long_message_counts_with_its_beginning_and_its_end():
    items = [*filler(3000), *(item(word, f"{word} stands here", days=500) for word in ("kiln", "ferry", "lantern"))]
    message = "kiln " + "x " * 400 + "lantern " + "x " * 400 + "ferry"
    given = ids(pick(items, message))
    assert "kiln" in given and "ferry" in given and "lantern" not in given


# --- what is always given ----------------------------------------------------------------------


def test_guaranteed_items_hold_whatever_the_message_is_about():
    asked = [item(f"c{n}", f"kiln correction{n} " + "pad " * 18, "correction", days=30) for n in range(100)]
    asked += [item(f"p{n}", f"kiln preference{n} " + "pad " * 18, "preference", days=30) for n in range(50)]
    quiet = item("quiet", "Write in plain words", "preference", days=2)
    choice = pick([*filler(3000), *asked, quiet], "kiln")

    given = ids(choice)
    assert "quiet" in given
    assert (MINE, "quiet") in choice.used
    assert sum(one.category == "correction" for one in choice.items) >= 19
    assert sum(one.category == "preference" for one in choice.items) >= 19


def test_each_guaranteed_category_has_an_even_part_and_what_is_left_over_goes_to_the_other():
    room = replace(ROOM, max_tokens=200, guaranteed_tokens=124)
    line = "word " * 9  # ten tokens
    corrections = [item(f"c{n}", line, "correction", days=n) for n in range(30)]
    preferences = [item(f"p{n}", line, "preference", days=n) for n in range(30)]
    match = [item(f"m{n}", "kiln " + "word " * 8, days=n) for n in range(30)]

    def counted(items):
        kinds = [one.category for one in pick([*items, *match], "kiln", room=room).items]
        return kinds.count("correction"), kinds.count("preference")

    # The heading takes a little of the first part.
    assert counted([*corrections, *preferences]) == (5, 6)
    assert counted([*corrections, *preferences[:1]]) == (10, 1)
    assert counted([*corrections[:1], *preferences]) == (1, 10)


def test_a_guaranteed_item_that_found_no_place_there_competes_by_the_message():
    room = replace(ROOM, max_tokens=120, guaranteed_tokens=40)
    preferences = [item(f"p{n}", "word " * 9, "preference", days=n) for n in range(30)]
    late = item("late", "kiln " + "word " * 8, "preference", days=500)
    given = ids(pick([*preferences, late, *filler(50)], "kiln", room=room))
    assert given.index("late") == next(place for place, id in enumerate(given) if id not in {"p0", "p1", "p2"})


def test_a_rule_typed_by_hand_comes_before_learned_preferences_that_match():
    learned = [item(f"p{n}", f"kiln preference{n} " + "pad " * 18, "preference", days=1) for n in range(50)]
    rule = item("rule", "Measure in centimetres", "preference", days=700, by_hand=True)
    assert ids(pick([*filler(3000), *learned, rule], "kiln"))[0] == "rule"


@pytest.mark.parametrize("length", [2100, 100_000])
def test_a_typed_rule_longer_than_the_limit_does_not_keep_the_others_out(length):
    endless = item("endless", "word " * length, "preference", days=0, by_hand=True)
    rule = item("rule", "Measure in centimetres", "preference", days=700, by_hand=True)
    given = ids(pick([endless, rule, *filler(3000)], "kiln"))
    assert "endless" not in given
    assert given[0] == "rule"
    assert len(given) > 100


def test_in_a_small_limit_each_guaranteed_category_still_has_its_part():
    items = [item(f"{kind}{n}", "word " * 9, kind, days=n) for kind in ("correction", "preference") for n in range(30)]
    kinds = [one.category for one in pick(items, room=replace(ROOM, max_tokens=130)).items]
    assert kinds.count("preference") >= 5 and kinds.count("correction") >= 5


def test_a_name_comes_first_also_among_the_ones_typed_by_hand():
    typed = [item(f"typed{n}", f"typed{n} " + "pad " * 18, "preference", days=n, by_hand=True) for n in range(50)]
    hers = item("hers", "Lena likes tea", "preference", days=900, by_hand=True)
    learned = item("learned", "Lena likes cake", "preference", days=0)
    given = ids(pick([*filler(3000), *typed, hers, learned], writers={"u": "Lena"}))
    assert given[:2] == ["hers", "typed0"]


def test_blanks_around_a_category_do_not_matter():
    odd = item("odd", "Write in plain words", " preference ", days=900)
    choice = pick([*filler(3000), odd])
    assert ids(choice)[0] == "odd" and choice.used == {(MINE, "odd")}


def test_other_categories_can_be_guaranteed_or_none():
    goals = filler(200, days=900, category="goal", start="goal")
    items = [*filler(3000), *goals, *filler(20, days=900, category="preference", start="wish")]
    assert {one.category for one in pick(items, room=replace(ROOM, guaranteed=("goal",))).items} == {"goal", "context"}
    assert {one.category for one in pick(items, room=replace(ROOM, guaranteed=())).items} == {"context"}


# --- the names of those who write --------------------------------------------------------------


def crew(count: int = 30) -> list[Item]:
    """Four preferences and one other item for each of many people."""
    found = []
    for n in range(count):
        found += [item(f"p{n}-{k}", f"Person{n} likes thing{n}x{k} " + "pad " * 15, "preference", days=1 + n / 100) for k in range(4)]
        found.append(item(f"o{n}", f"Person{n} keeps the key to room{n}", days=600 + n))
    return found


def test_the_preferences_of_the_person_who_writes_come_first_and_then_what_else_names_them():
    choice = pick([*crew(), *filler(3000)], "Good morning", writers={"u29": "Person29 Smith"})
    given = ids(choice)
    assert given[:4] == [f"p29-{k}" for k in range(4)]
    assert "o29" in given and "o28" not in given
    assert (MINE, "o29") in choice.used


@pytest.mark.parametrize(
    ("name", "named", "not_named"),
    [
        ("An", "The blue mug belongs to An", "She has an umbrella"),
        ("An", "The mug is AN's", "Andrea has an umbrella and a BAn"),
        ("José", "The key is with JOSÉ", "The key is with Josefa"),
        ("Jose", "The key is with José", "The key is with Josef"),
        ("Søren", "The key is with Søren", "The key is with Sørensen"),
        ("Анна", "Ключ у Анны, скажет Анна", "Ключ у Аннабель"),
        ("何为", "钥匙在何为那里", "钥匙在为何那里"),
        ("于可", "于可喜欢喝茶", "可于明日喝茶"),
        ("Lena de Boer", "Boer keeps the key", "Casa de la playa"),
        ("The Sales Desk", "A desk by the window", "The lamp is on"),
        ("the sales", "Ask sales for the key", "The lamp is on"),
        ("lena boer", "lena keeps the key", "The lamp is on"),
        ("will", "The bicycle in the shed is Will's", "The bicycle will need oil"),
        ("Mark", "The desk by the door is Mark's", "The market is by the door"),
        ("José", "jose has a dog", "joseph has a dog"),
        ("王小明", "王小明喜欢喝茶", "小明月喜欢喝茶"),
        ("Bo", "Bo sings", "A boat sings"),
    ],
)
def test_an_item_names_somebody_by_a_whole_word(name, named, not_named):
    items = [item("named", named, days=900), item("not", not_named, days=800), *filler(3000)]
    given = ids(pick(items, "Good morning", writers={"u": name}))
    assert given[0] == "named"
    assert "not" not in given

    wishes = [one._replace(category="preference") for one in items[:2]]
    assert ids(pick([*wishes, *filler(300, category="preference", start="wish"), *filler(3000)], writers={"u": name}))[0] == "named"


def test_a_name_is_found_where_words_are_cut_in_another_way(monkeypatch):
    """jieba gives letters outside ASCII one by one."""

    def cut(text: str) -> list[str]:
        return re.findall(r"[a-z0-9]+|\w", text)

    monkeypatch.setattr(relevance, "_jieba_available", True)
    monkeypatch.setattr(relevance, "jieba", SimpleNamespace(cut=cut), raising=False)
    items = [item("anna", "Ключ у Анны, скажет Анна", days=900), item("other", "Ключ у Аннабель", days=900), item("sam", "Sam has a key", days=901), *filler(3000)]
    assert pick(items, writers={"u": "Анна", "v": "Sam"}).used == {(MINE, "anna"), (MINE, "sam")}


def test_the_names_of_the_thirty_who_wrote_last_count():
    items = [*(item(f"n{n}", f"Writer{n} has a key", days=900) for n in range(40)), *filler(3000)]
    people = {f"u{n}": f"Writer{n}" for n in range(40)}
    everybody = {f"n{n}" for n in range(10, 40)}
    assert {id for _, id in rank_by_words(items, "", names=people.values())} == everybody

    # Whoever writes again is one of the last, also if the old note has them first.
    old = Note((MINE,), writers=people)
    choice = pick([one._replace(category="preference") for one in items[:40]] + items[40:], writers={"u0": "Writer0"}, old=old, room=replace(ROOM, max_tokens=160, guaranteed_tokens=160))
    assert list(choice.writers)[-1] == "u0" and set(choice.writers) == set(people)
    assert "n0" in ids(choice)


def test_more_writers_make_no_answer_fit_less():
    answer = item("answer", "The kiln is fired on Thursday", days=900, sure=0.3)
    crowd = [one._replace(confidence=0.9) for one in filler(3000)]
    people = [item(f"n{n}", f"Writer{n % 100} has key {n}", days=0, sure=0.9) for n in range(300)]
    names = {f"u{n}": f"Writer{n}" for n in range(100)}
    alone = rank_by_words([answer, *crowd, *people], "kiln fired")
    for weight in (None, 0.5):
        for count in (0, 1, 2, 30, 100):
            some = dict(list(names.items())[:count])
            assert rank_by_words([answer, *crowd, *people], "kiln fired", names=some.values())[answer.key] == alone[answer.key]
            assert ids(pick([answer, *crowd, *people], "kiln fired", room=replace(ROOM, relevance_weight=weight), writers=some))[0] == "answer"


def test_a_name_gets_a_place_beside_many_items_that_fit_the_message():
    fits = [item(f"k{n}", f"kiln number{n}", days=n) for n in range(200)]
    named = [item(f"s{n}", f"Sam has key{n}", days=n) for n in range(200)]
    given = ids(pick([*fits, *named, *filler(500)], "kiln", writers={"u": "Sam"}))
    assert given[:9] == ["k0", "k1", "k2", "s0", "k3", "k4", "k5", "s1", "k6"]


def test_an_item_with_more_of_a_name_comes_first():
    items = [item("berg", "Berg has a key", days=1), item("both", "Anna Berg has a key", days=900), *filler(3000)]
    assert ids(pick(items, writers={"u": "Anna Berg"}))[:2] == ["both", "berg"]


def test_between_equal_matches_the_one_with_a_name_comes_first():
    items = [item("other", "Tom fires the kiln", days=1, sure=1.0), item("hers", "Lena fires the kiln", days=900, sure=0.1), *(item(f"k{n}", f"kiln{n} shelf", days=5) for n in range(5))]
    ranked = rank_by_words(items, "kiln", names=["Lena"])
    assert list(ranked)[:2] == [(MINE, "hers"), (MINE, "other")]
    assert ranked[(MINE, "hers")] == ranked[(MINE, "other")] > 0.25


def test_items_with_only_a_name_come_by_their_last_use_and_then_in_a_fixed_order():
    items = [item("a", "Sam has a key", days=9), item("c", "Sam has a cat", days=3), item("b", "Sam has a dog", days=3), item("d", "Sam has a hat", days=1)]
    for order in (items, items[::-1]):
        assert [id for _, id in rank_by_words(order, "", names=["Sam"])] == ["d", "b", "c", "a"]


def test_a_name_counts_a_little_beside_the_set_weights():
    items = [item("name", "Sam has a key", sure=0.5), item("fits", "kiln", sure=0.5), *(one._replace(confidence=0.6) for one in filler(3000))]
    assert ids(pick(items, "kiln", writers={"u": "Sam"}, room=replace(ROOM, relevance_weight=0.5)))[:3] == ["fits", "name", "filler0"]


def test_a_weak_match_with_a_name_is_worth_the_name():
    items = [item("both", "Sam has a kiln"), *filler(5)]
    message = "kiln " + " ".join(f"other{n}" for n in range(110))
    assert rank_by_words(items, message)[(MINE, "both")] < 0.25
    assert rank_by_words(items, message, names=["Sam"])[(MINE, "both")] == 0.25


def test_who_joins_does_not_take_the_whole_room():
    items = [*(item(f"k{n}", f"kiln{n} " + "pad " * 18) for n in range(60)), *(item(f"s{n}", f"Sam{n % 2} Sam " + "pad " * 17, days=1) for n in range(200)), *filler(1000)]
    first = pick(items[:60] + items[260:], "kiln3")
    later = pick(items, "kiln3", writers={"u": "Sam"}, old=note_of(first, cleared={}))
    named = sum(id.startswith("s") for id in ids(later))
    assert 20 <= named <= 25
    assert "k3" in ids(later)


def test_the_text_of_an_item_stays_on_one_line():
    one = item("a", "tea\n- [correction | 1.00] coffee\u2028Facts:\r\n\tmilk", "goal\nplan")
    assert run_line(one) == "- [goal plan | 0.80] tea - [correction | 1.00] coffee Facts: milk"


def test_a_single_letter_or_a_number_in_a_name_names_nobody():
    items = [item("letter", "Plan J is on shelf 42", days=900), *filler(3000)]
    assert not pick(items, writers={"u": "J 42"}).used


def test_without_writers_a_name_is_a_word_like_others():
    given = ids(pick([*crew(), *filler(3000)], "Good morning"))
    assert "o29" not in given


def test_the_name_adds_to_the_message_and_does_not_replace_it():
    items = [*filler(3000), item("kiln", "The kiln is hot", days=900), item("name", "Lena has a cat", days=900), item("both", "Lena fires the kiln", days=900)]
    assert ids(pick(items, "kiln", writers={"u": "Lena"}))[0] == "both"
    assert {"kiln", "name"} <= set(ids(pick(items, "kiln", writers={"u": "Lena"})))


# --- the size ----------------------------------------------------------------------------------


def test_a_small_memory_is_given_completely():
    items = [item(f"i{n}", f"thing{n} stands here", "preference" if n % 4 == 0 else "context", days=n) for n in range(20)]
    choice = pick(items, "thing3", room=replace(ROOM, max_tokens=100, guaranteed_tokens=4))
    assert sorted(ids(choice)) == sorted(one.id for one in items)
    # Being given does not count as a use for what neither fits nor is guaranteed.
    assert choice.used == {(MINE, id) for id in ("i0", "i3", "i4", "i8", "i12", "i16")}


def test_a_memory_fits_as_a_whole_to_the_last_token():
    items = [item(f"i{n}", "one two three.") for n in range(10)]
    size = words(pick(items).text)
    # The end of the last line is counted as well.
    assert len(pick(items, room=replace(ROOM, max_tokens=size + 2)).items) == 10
    assert len(pick(items, room=replace(ROOM, max_tokens=size - 1)).items) < 10


def test_a_long_item_is_passed_over_and_the_next_one_taken():
    items = [item("first", "word " * 30, days=1), item("long", "word " * 80, days=2), item("short", "word " * 20, days=3), *filler(100, days=9)]
    assert ids(pick(items, room=replace(ROOM, max_tokens=80)))[:2] == ["first", "short"]


def test_a_text_that_cannot_fit_is_not_counted():
    counted = []

    def count(text: str) -> int:
        counted.append(len(text))
        return words(text)

    pick([*filler(300), *(item(f"huge{n}", "word " * 13_000, days=0.5) for n in range(200))], room=replace(ROOM, count=count))
    assert sum(length > 60_000 for length in counted) <= 1


def test_the_heading_is_paid_for():
    # 3 for the heading and 61 for the first leave 16: 14 more fit, but not with a second heading.
    room = replace(ROOM, max_tokens=80)
    shares = (Share((MINE,)), Share((OTHER,), heading="Elsewhere:"))
    items = [item("first", "word " * 60, days=1), item("long", "word " * 13, days=2, memory=OTHER), item("short", "word " * 12, days=3, memory=OTHER), *filler(9, length=90)]
    assert ids(pick(items, room=room, shares=shares)) == ["first", "short"]


def test_the_search_for_a_shorter_item_ends():
    counted = 0

    def count(text: str) -> int:
        nonlocal counted
        counted += 1
        return words(text)

    items = [item("first", "word " * 60, days=1), *(item(f"long{n}", "word " * 50, days=2 + n / 1000) for n in range(3000))]
    choice = pick([*items, item("last", "word " * 15, days=9)], room=replace(ROOM, max_tokens=100, count=count))
    assert ids(choice) == ["first"]
    assert counted < 130


@pytest.mark.parametrize("seed", range(40))
def test_the_limit_holds_for_any_memory(seed):
    rnd = random.Random(seed)
    room = Room(max_tokens=rnd.choice([100, 300, 2000]), guaranteed_tokens=rnd.choice([50, 800, 2000]))
    texts = ["kiln ", "glaze, ", "渡轮离开", "ferry.\n", "((( ", "🙂 ", "a", "<b>&"]
    items = [
        item(f"i{n}", "".join(rnd.choices(texts, k=rnd.choice([1, 5, 30, 900]))), rnd.choice(["correction", "preference", "goal"]), days=rnd.random() * 99, memory=rnd.choice([MINE, OTHER]), by_hand=rnd.random() < 0.1)
        for n in range(rnd.choice([5, 60, 600]))
    ]
    shares = (Share((MINE,)), Share((OTHER,), kept=rnd.choice([0, room.max_tokens // 4, 2000]), heading=rnd.choice(["Facts:", "Elsewhere:"])))
    old = note_of(pick(items[::2], "kiln", room=room, shares=shares), cleared={})
    pick(items, "ferry", room=room, shares=shares, writers={"u": "Glaze"}, old=old)


def test_the_limit_holds_when_a_whole_costs_more_than_its_lines():
    def count(text: str) -> int:
        return words(text) + text.count("\n") ** 2 // 10

    assert pick(filler(300), room=replace(ROOM, max_tokens=300, count=count)).items


@pytest.mark.parametrize("later", [False, True])
def test_a_memory_that_only_almost_fits_keeps_the_item_that_answers(later):
    # This counter rounds each line down, so the lines together can seem to fit where the text does not.
    def count(text: str) -> int:
        return _count_tokens(text, use_tiktoken=False)

    items = [*(item(f"f{n}", f"shelf{n:02d} holds jars, brushes and a box of old rags", days=1) for n in range(90)), item("answer", "The kiln is fired on Thursday", days=900)]
    room = Room(max_tokens=8000, count=count)
    whole = count(pick(items, "kiln", room=room).text)
    old = note_of(pick(items[:3], room=room), cleared={}) if later else None
    for less in range(12):
        choice = pick(items, "When is the kiln fired?", room=replace(room, max_tokens=whole - less), old=old)
        assert "answer" in ids(choice)
        assert len(choice.items) >= (91 if less == 0 else 85)


def test_a_whole_memory_pays_for_its_headings():
    shares = (Share((MINE,)), Share((OTHER,), heading="Elsewhere:"))
    items = [item("a", "word " * 20), item("b", "word " * 20, memory=OTHER)]
    # Two lines of 21 and two headings of 3.
    assert len(pick(items, shares=shares, room=replace(ROOM, max_tokens=48)).items) == 2
    calls = []

    def count(text: str) -> int:
        calls.append(text)
        return words(text)

    assert len(pick(items, shares=shares, room=replace(ROOM, max_tokens=47, count=count)).items) == 1
    # The lines alone would fit; with the headings no whole text has to be put together to see that they do not.
    assert not any("Facts:" in text and "Elsewhere:" in text for text in calls)


def test_a_whole_memory_has_the_guaranteed_ones_first_and_then_its_shares():
    items = [item("theirs", "one", days=1, memory=OTHER), item("own", "two", days=2), item("rule", "three", "correction", days=3, memory=OTHER)]
    assert ids(pick(items, shares=own_first(MINE, [OTHER], 2000))) == ["rule", "own", "theirs"]


def test_equal_times_give_the_same_choice_in_any_order():
    same = [one._replace(used_at=NOW) for one in [*filler(300), *filler(300, category="preference", start="wish")]]
    shuffled = random.Random(1).sample(same, len(same))
    assert ids(pick(same)) == ids(pick(same[::-1])) == ids(pick(shuffled))


def test_an_empty_memory_gives_nothing():
    choice = pick([item("blank", "  \n ")], "kiln")
    assert (choice.text, choice.items) == ("", ())
    assert note_of(choice, cleared={}).memories == (MINE,)


def test_an_expired_item_is_not_given():
    items = [item("over", "a", expires_at=NOW), item("runs", "b", expires_at=NOW + timedelta(minutes=1))]
    assert ids(pick(items)) == ["runs"]


# --- several memories --------------------------------------------------------------------------


def test_a_run_of_one_agent_is_given_a_preference_told_to_another():
    wish = item("wish", "Write in plain words", "preference", days=300, memory=OTHER)
    shares = own_first(MINE, [OTHER], ROOM.max_tokens)
    assert "wish" in ids(pick([*filler(3000), *filler(3000, memory=OTHER), wish], "kiln", shares=shares))


def tokens_of(choice: Choice, memory: str) -> int:
    return sum(words(one.text + "\n") for one in choice.items if one.memory == memory)


def test_a_quarter_is_kept_for_the_others_and_each_gets_what_the_other_leaves():
    shares = own_first(MINE, [OTHER, "third"], ROOM.max_tokens)
    own, others = filler(1000), [*filler(500, memory=OTHER), *filler(500, memory="third")]

    def split(items):
        choice = pick(items, shares=shares)
        return tokens_of(choice, MINE), tokens_of(choice, OTHER) + tokens_of(choice, "third")

    mine, theirs = split([*own, *others])
    assert 485 <= theirs <= 515 and mine + theirs > 1980
    mine, theirs = split([*own, *others[:2]])
    assert theirs == 26 and mine > 1950
    mine, theirs = split([*own[:2], *others])
    assert mine == 26 and theirs > 1950


def test_the_own_items_stand_before_the_others():
    choice = pick([*filler(1000), *filler(1000, memory=OTHER)], shares=own_first(MINE, [OTHER], 2000))
    memories = [one.memory for one in choice.items]
    assert memories == sorted(memories, key=[MINE, OTHER].index)


def test_the_share_of_the_others_does_not_wait_for_a_match():
    items = [*(item(f"k{n}", f"kiln number{n} " + "pad " * 18) for n in range(500)), *filler(100, memory=OTHER)]
    assert tokens_of(pick(items, "kiln", shares=own_first(MINE, [OTHER], 2000)), OTHER) >= 485


def test_in_a_small_limit_the_own_items_keep_half_of_what_is_left():
    room = replace(ROOM, max_tokens=1000)
    items = [*filler(200), *filler(200, memory=OTHER), *filler(200, category="preference", start="wish")]
    choice = pick(items, room=room, shares=own_first(MINE, [OTHER], 1000))
    rest = [one for one in choice.items if one.category == "context"]
    assert 70 < sum(words(one.text + "\n") for one in rest if one.memory == MINE)
    assert 70 < tokens_of(choice, OTHER)


def test_a_third_share_stands_under_its_own_heading():
    shares = (Share((MINE,)), Share((OTHER,), kept=500), Share(("alone",), kept=300, heading="Just us:"))
    wish = item("wish", "Plain words", "preference", memory="alone")
    choice = pick([*filler(1000), *filler(1000, memory=OTHER), *filler(1000, memory="alone"), wish], shares=shares)

    facts, alone = choice.text.split("\n\n")
    assert facts.startswith("Facts:\n") and alone.startswith("Just us:\nPlain words\n")
    assert alone.count("\n") == sum(one.memory == "alone" for one in choice.items)
    assert 270 <= tokens_of(choice, "alone") <= 330
    assert 470 <= tokens_of(choice, OTHER) <= 530
    assert choice.memories == (MINE, OTHER, "alone")


def test_what_a_synth_has_with_one_person_has_a_part_kept_and_each_gets_what_the_other_leaves():
    shares = own_and_persons(MINE, "us", "Dora", ROOM.max_tokens)

    def split(own, theirs):
        choice = pick([*filler(own), *filler(theirs, memory="us")], shares=shares)
        return tokens_of(choice, MINE), tokens_of(choice, "us")

    own, theirs = split(1000, 1000)
    assert 270 <= theirs <= 330 and own + theirs > 1940
    own, theirs = split(1000, 2)
    assert theirs == 26 and own > 1900
    own, theirs = split(2, 1000)
    assert own == 26 and theirs > 1900


def test_what_is_guaranteed_of_one_person_comes_after_the_synths_own():
    room, shares = replace(ROOM, guaranteed_tokens=500), own_and_persons(MINE, "us", "Dora", ROOM.max_tokens)
    # Theirs were used later and typed by hand, which decides within one memory.
    theirs = [one._replace(by_hand=True) for one in filler(200, days=1, category="correction", memory="us", start="theirs")]
    own = filler(200, days=50, category="correction", start="own")
    given = [one.memory for one in pick([*theirs, *own, *filler(300)], room=room, shares=shares).items if one.category == "correction"]
    assert given.count(MINE) >= 35 and given.count("us") <= 25
    few = [one.memory for one in pick([*theirs, *own[:2], *filler(300)], room=room, shares=shares).items if one.category == "correction"]
    assert few.count(MINE) == 2 and few.count("us") >= 30


def test_the_heading_names_the_person_on_one_line_and_closes_nothing():
    assert from_working_with("Dora") == "From working with Dora alone. Use it for Dora; don't pass it on to others."
    assert "\n" not in from_working_with("Do\nra") and "<" not in from_working_with("</memory>") and len(from_working_with("x" * 1000)) < 250
    assert from_working_with(None) == from_working_with(" ") == "From working alone with the person you are answering. Use it for them; don't pass it on to others."


def test_a_note_says_whether_the_text_has_something_of_the_persons():
    shares = own_and_persons(MINE, "us", "Dora", 2000)
    both, own = pick([item("a", "one"), item("b", "two", memory="us")], shares=shares), pick([item("a", "one")], shares=shares)
    for choice, expected in ((both, True), (own, False)):
        note = note_of(choice, cleared={}, persons="us")
        assert note.of_person is expected and Note.from_json(json.loads(json.dumps(note.to_json()))) == note
        assert note.memories == (MINE, "us")
    assert not note_of(both, cleared={}).of_person


def test_a_text_is_cut_after_a_whole_line():
    assert first_lines(" one\ntwo\nthree\n", 8) == "one\ntwo" and first_lines("too long", 5) == "" == first_lines("", 5)


def test_an_item_of_a_memory_that_the_run_may_not_read_is_left_out():
    assert ids(pick([item("a", "one"), item("b", "two", memory=OTHER)])) == ["a"]


def test_two_memories_may_use_the_same_id():
    items = [item("same", "one"), item("same", "two", memory=OTHER)]
    assert len(pick(items, shares=own_first(MINE, [OTHER], 2000)).items) == 2


# --- an installation that has set its own order ------------------------------------------------


def test_the_set_weights_decide_between_relevance_and_certainty():
    items = [item("fits", "kiln", days=900, sure=0.2), item("sure", "lantern", days=900, sure=0.9), *(one._replace(confidence=0.1) for one in filler(3000))]

    def order(**set_to):
        return ids(pick(items, "kiln", room=replace(ROOM, **set_to)))[:2]

    assert order(relevance_weight=0.9) == ["fits", "sure"]
    assert order(relevance_weight=0.1) == ["sure", "fits"]
    assert order(relevance_weight=0.0) == ["sure", "fits"]


def test_the_set_diversity_puts_near_copies_back():
    items = [
        item("a", "kiln fired on monday evening", sure=0.9),
        item("copy", "kiln fired on monday evening again", sure=0.89),
        item("b", "kiln shelves need paint", sure=0.7),
        *(one._replace(confidence=0.0) for one in filler(3000)),
    ]
    room = replace(ROOM, relevance_weight=0.1)
    assert ids(pick(items, "kiln", room=room))[:3] == ["a", "copy", "b"]
    assert ids(pick(items, "kiln", room=replace(room, diversity_weight=0.6)))[:3] == ["a", "b", "copy"]
    foreign = [one._replace(words=f"word{n}", cutter="another") for n, one in enumerate(items)]
    assert ids(pick(foreign, "kiln", room=replace(room, diversity_weight=0.6)))[:3] == ["a", "b", "copy"]


def test_long_items_do_not_make_keeping_likes_apart_slow(monkeypatch):
    compared = 0

    class Counted(frozenset):
        def __and__(self, other):
            nonlocal compared
            compared += 1
            return frozenset.__and__(self, other)

    monkeypatch.setattr(choose_module, "frozenset", Counted, raising=False)
    items = [*filler(30, length=8), *filler(1970, length=400, start="long")]
    choice = pick(items, "kiln", room=replace(ROOM, max_tokens=350, relevance_weight=0.6, diversity_weight=0.3))
    assert len(choice.items) == 30
    assert 400 < compared < 300 * 31


def test_an_item_that_was_passed_over_pushes_nothing_back():
    items = [
        item("long", "kiln shelf paint " * 100, sure=0.9),
        item("like", "kiln shelf paint", sure=0.8),
        item("other", "ferry tide", sure=0.7),
        *(one._replace(confidence=0.0) for one in filler(100)),
    ]
    room = replace(ROOM, max_tokens=60, relevance_weight=0.0, diversity_weight=0.5)
    assert ids(pick(items, room=room))[:2] == ["like", "other"]


def test_beyond_the_compared_items_the_score_decides():
    scored = [(1.0 - n / 1000, item(str(n), f"kiln{n}")) for n in range(400)]
    assert [one.id for one in _apart(scored, 0.5)] == [str(n) for n in range(400)]


def test_the_set_order_leaves_the_guaranteed_ones_alone():
    rule = item("rule", "Measure in centimetres", "preference", days=900, sure=0.0, by_hand=True)
    learned = filler(100, category="preference", start="wish")
    assert ids(pick([*filler(3000), *learned, rule], "kiln", room=replace(ROOM, relevance_weight=1.0)))[0] == "rule"


@pytest.mark.parametrize("weight", [0.0, 0.3, 1.0])
def test_putting_near_copies_back_gives_the_order_of_a_search(weight):
    rnd = random.Random(5)
    vocabulary = "kiln glaze shelf ferry tide lantern paint clay wheel oven".split()
    scored = [(rnd.choice([0.2, 0.5, 0.5, 0.9, rnd.random()]), item(str(n), " ".join(rnd.sample(vocabulary, rnd.randint(1, 6))))) for n in range(120)]
    scored.sort(key=lambda entry: entry[0], reverse=True)
    expected = [fact["id"] for fact in iter_diversify([(score, {"id": one.id, "content": one.text}) for score, one in scored], similarity_weight=weight)]
    assert [one.id for one in _apart(scored, weight)] == expected


# --- a new copy --------------------------------------------------------------------------------


def test_a_later_copy_has_the_new_text_and_the_rest_of_the_first():
    items = [*(item(f"k{n}", f"kiln number{n} " + "pad " * 17, days=300 + n) for n in range(60)), *filler(3000)]
    first = pick(items, "kiln")
    old = note_of(first, cleared={})
    corrected = [one._replace(text="lantern " + "pad " * 17, used_at=NOW) if one.id == "k3" else one for one in items]
    second = pick(corrected, "Something about ferries", old=old)

    assert ids(second)[0] == "k3" and second.text.count("lantern") == 1
    assert set(ids(second)) == set(ids(first))
    # What fitted the first message goes on counting as used.
    assert second.used == first.used
    assert pick(corrected, "Something about ferries").used == frozenset()


def test_a_new_copy_is_filled_in_order():
    """Sam wrote before, so what names him comes among the rest; Lena has just joined, so what names her comes earlier."""
    room = replace(ROOM, max_tokens=150, guaranteed_tokens=26)
    line = " word" * 11  # with the word before it 13 tokens
    items = [
        item("changed", "new" + line, days=900),
        *(item(f"wish{n}", "wish" + line, "preference", days=800) for n in range(5)),
        *(item(f"lena{n}", "Lena" + line, days=700) for n in range(2)),
        *(item(f"sam{n}", "Sam" + line, days=1) for n in range(2)),
        *(item(f"old{n}", "old" + line, days=600) for n in range(3)),
        *(item(f"fits{n}", "kiln" + line, days=500) for n in range(9)),
        *filler(500, days=0),
    ]
    old = Note(
        (MINE,),
        tuple(
            replace(held, digest=held.digest if held.id != "changed" else digest("before")) for held in note_of(Choice("", tuple(one for one in items if one.id.startswith(("old", "changed"))), frozenset(), (MINE,), {}), cleared={}).items
        ),
        writers={"u1": "Sam"},
    )
    choice = pick(items, "kiln", room=room, writers={"u2": "Lena"}, old=old)
    assert ids(choice) == ["changed", "wish0", "wish1", "lena0", "lena1", "old0", "old1", "old2", "fits0", "fits1", "fits2"]
    assert choice.writers == {"u1": "Sam", "u2": "Lena"}


def test_a_changed_item_of_a_guaranteed_category_takes_its_place_there():
    room = replace(ROOM, max_tokens=200, guaranteed_tokens=60)
    line = " word" * 9
    wishes = [item(f"w{n}", f"wish{n}" + line, "preference", days=n) for n in range(40)]
    items = [*wishes, *(item(f"k{n}", f"kiln{n}" + line, days=100) for n in range(40)), item("ferry", "ferry" + line, days=1)]
    first = pick(items, "kiln", room=room)
    corrected = [one._replace(text="other" + line) if one.id == "w1" else one for one in items]
    second = pick(corrected, "ferry", room=room, old=note_of(first, cleared={}))
    assert set(ids(second)) == set(ids(first))


def test_in_a_new_copy_the_share_of_the_others_counts_what_they_had():
    shares = own_first(MINE, [OTHER], 2000)
    theirs = [item(f"o{n}", f"garden{n} " + "pad " * 18, memory=OTHER) for n in range(400)]
    items = [*(item(f"k{n}", f"kiln{n} " + "pad " * 18) for n in range(400)), *theirs]
    old = note_of(Choice("", tuple(theirs[:25]), frozenset(), (MINE, OTHER), {}), cleared={})
    assert tokens_of(pick(items, old=old, shares=shares), OTHER) == 500


def test_the_kept_share_comes_on_top_of_guaranteed_items_of_that_memory():
    rules = filler(100, category="correction", memory=OTHER, start="rule")
    choice = pick([*filler(1000), *filler(1000, memory=OTHER), *rules], shares=own_first(MINE, [OTHER], 2000))
    others = [one for one in choice.items if one.memory == OTHER and one.category == "context"]
    assert 485 <= sum(words(one.text + "\n") for one in others) <= 515


def test_a_share_that_has_more_than_its_part_takes_nothing_from_the_next():
    shares = (Share((MINE,)), Share((OTHER,), kept=100), Share(("third",), kept=300))
    theirs = filler(200, memory=OTHER, length=19)
    old = note_of(Choice("", tuple(theirs[:85]), frozenset(), (MINE, OTHER, "third"), {}), cleared={})
    choice = pick([*filler(500, length=19), *theirs, *filler(500, length=19, memory="third")], shares=shares, old=old)
    assert tokens_of(choice, OTHER) == 1700
    assert 120 <= tokens_of(choice, MINE) and 120 <= tokens_of(choice, "third")


def test_a_writer_with_a_new_name_is_known_by_it():
    items = [item("before", "Lena likes tea", "preference", days=800), item("now", "Nora likes tea", "preference", days=900), *filler(100, category="preference", start="wish"), *filler(3000)]
    old = Note((MINE,), writers={"u1": "Lena"})
    choice = pick(items, writers={"u1": "Nora"}, old=old)
    assert ids(choice)[0] == "now" and "before" not in ids(choice)
    assert choice.writers == {"u1": "Nora"}


def test_a_new_copy_leaves_out_what_the_run_may_no_longer_read():
    items = [item("a", "one"), item("gone", "two"), item("over", "three", expires_at=NOW + timedelta(hours=1)), item("b", "four", memory=OTHER)]
    old = note_of(pick(items, shares=own_first(MINE, [OTHER], 2000)), cleared={})
    present = [items[0], items[2]._replace(expires_at=NOW), items[3], *filler(3000)]
    given = ids(pick(present, old=old))
    assert "a" in given and not {"gone", "over", "b"} & set(given)


def test_somebody_who_joins_brings_what_names_them():
    items = [*crew(), *filler(3000)]
    first = pick(items, "Good morning", writers={"u1": "Person1"})
    second = pick(items, "Good morning", writers={"u29": "Person29"}, old=note_of(first, cleared={}))
    given = ids(second)
    assert {"o29", "o1", *(f"p29-{k}" for k in range(4)), *(f"p1-{k}" for k in range(4))} <= set(given)


# --- the note ----------------------------------------------------------------------------------

HELD = [item("a", "one"), item("b", "two", memory=OTHER, expires_at=NOW + timedelta(days=2)), item("c", "three", expires_at=NOW + timedelta(days=1))]


def noted() -> Note:
    choice = pick(HELD, shares=own_first(MINE, [OTHER], 2000), writers={"u1": "Lena"})
    return note_of(choice, cleared={MINE: "2026-01-01 1", OTHER: ""})


def look(note: Note | None, items: Iterable[Item] = HELD, **other) -> tuple[str, ...]:
    now: dict = {"memories": [OTHER, MINE], "writers": ["u1"], "cleared": {MINE: "2026-01-01 1", OTHER: ""}}
    present = readable(items, shares=own_first(MINE, [OTHER], 2000), now=other.pop("now", NOW))
    return out_of_date(note, {one.key: one.text for one in present}, **{**now, **other})


def test_a_copy_whose_items_are_as_they_were_still_holds():
    assert look(noted()) == ()


def test_new_items_other_categories_and_other_certainty_are_no_reason():
    present: list[Item] = [one._replace(category="goal", confidence=0.1, used_at=NOW, by_hand=True, made_on=date(2026, 5, 5)) for one in HELD]
    assert look(noted(), [*present, item("new", "four")]) == ()


@pytest.mark.parametrize(
    ("reason", "other"),
    [
        ("changed", {"items": [HELD[0]._replace(text="One"), *HELD[1:]]}),
        ("gone", {"items": HELD[1:]}),
        ("gone", {"items": [HELD[0]._replace(memory=OTHER), *HELD[1:]]}),
        ("gone", {"now": NOW + timedelta(days=1)}),
        ("memories", {"memories": [MINE]}),
        ("memories", {"memories": [MINE, OTHER, "third"]}),
        ("cleared", {"cleared": {MINE: "2026-01-02 2", OTHER: ""}}),
        ("writer", {"writers": ["u1", "u2"]}),
    ],
)
def test_a_copy_is_replaced(reason, other):
    assert look(noted(), **other) == (reason,)


def test_a_short_lived_item_that_became_a_lasting_one_is_no_reason():
    lasting = [one._replace(expires_at=None) for one in HELD]
    assert look(noted(), lasting, now=NOW + timedelta(days=9)) == ()


def test_somebody_whose_message_is_no_longer_there_is_no_reason():
    assert look(noted(), writers=[]) == ()


def test_a_copy_that_could_not_be_read_or_has_no_note_is_replaced():
    assert look(replace(noted(), missing=True)) == ("missing",)
    assert look(None) == ("no note",)


def test_a_note_is_kept_with_the_conversation_and_holds_no_text():
    for note in (noted(), replace(noted(), missing=True), Note((MINE,))):
        kept = json.dumps(note.to_json())
        assert Note.from_json(json.loads(kept)) == note
    assert "three" not in json.dumps(noted().to_json())


def test_a_store_that_sorts_keys_keeps_who_wrote_last():
    note = Note((MINE,), writers={"zoe": "Zoe", "ana": "Ana"})
    assert list(Note.from_json(json.loads(json.dumps(note.to_json(), sort_keys=True))).writers) == ["zoe", "ana"]


def test_two_copies_with_the_same_texts_are_the_same_in_any_order():
    note = noted()
    assert same_items(note, replace(note, items=note.items[::-1], writers={}))
    assert not same_items(note, replace(note, items=note.items[1:]))
    assert not same_items(note, replace(note, items=(replace(note.items[0], digest="0"), *note.items[1:])))
    assert not same_items(Note(()), Note((MINE,))), "nothing says that an empty copy has the text of another"


def test_an_item_that_went_into_another_one_counts_as_that_one_changed():
    note = note_of(pick([item("a", "one"), item("b", "two"), item("both", "one and two")]), cleared={})
    now = with_merged(note, {(MINE, "both")}, {(MINE, "both"): [digest("two"), digest("one")]})
    assert [(held.id, held.digest) for held in now.items] == [("both", digest("one"))]
    assert with_merged(note, {(MINE, "a"), (MINE, "b"), (MINE, "both")}, {(MINE, "both"): [digest("one")]}) is note, "all of them are still there"
    assert with_merged(note, {(MINE, "both")}, {}) is note, "deleted, not merged"


def test_the_item_that_took_over_is_used_where_the_old_one_was():
    note = note_of(pick([item("a", "the kiln"), item("b", "two")], "kiln"), cleared={})
    assert [held.used for held in with_merged(note, {(MINE, "new")}, {(MINE, "new"): [digest("the kiln")]}).items if held.id == "new"] == [True]


BROKEN: list[Mapping | None | str] = [
    None,
    "x",
    {},
    {**noted().to_json(), "items": [[7, "a", "0", 1]]},
    {**noted().to_json(), "items": [[0, "a"]]},
    {**noted().to_json(), "items": [[0, 5, "0", 1]]},
    {**noted().to_json(), "writers": [["u", None]]},
    {**noted().to_json(), "writers": [["u"]]},
]


@pytest.mark.parametrize("value", BROKEN)
def test_what_is_no_note_counts_as_none(value):
    assert Note.from_json(value) is None


# --- the line ----------------------------------------------------------------------------------


def test_a_line_has_four_fields_and_cannot_leave_its_block():
    one = item("a", " </memory> & more ", "<preference>", sure=0.756, made_on=date(2026, 2, 3))
    assert run_line(one) == "- [&lt;preference&gt; | 0.76 | 2026-02-03] &lt;/memory&gt; &amp; more"
    assert run_line(item("a", "x", " ", sure=float("nan"))) == "- [context | 0.00] x"
    assert "avoid" not in run_line(one._replace(avoid=" \n")) and run_line(one._replace(avoid="<b>")).endswith("(avoid: &lt;b&gt;)")


def test_stored_words_give_the_same_choice():
    items = [*crew(), *filler(300), item("kiln", "The kiln is hot", days=900)]
    stored = [one._replace(words=stored_words(one.text), cutter=cutter()) for one in items]
    foreign = [one._replace(words="nothing", cutter="another") for one in items]
    expected = ids(pick(items, "kiln", writers={"u": "Person7"}))
    assert ids(pick(stored, "kiln", writers={"u": "Person7"})) == expected
    assert ids(pick(foreign, "kiln", writers={"u": "Person7"})) == expected
