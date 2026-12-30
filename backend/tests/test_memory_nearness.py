import math
import weakref

import pytest

from deerflow.agents.memory.backends.deermem.deermem.core.nearness import four_and_one, nearest, pack


def test_each_item_fills_the_signed_byte_range():
    expected = bytes([129, 32, 0, 64])
    assert pack([-4, 1, 0, 2]) == expected
    assert pack([-0.04, 0.01, 0, 0.02]) == expected
    assert pack([1, -1]) == bytes([127, 129])


@pytest.mark.parametrize("vector", [[], [0, 0], [1, math.inf], [math.nan, 1], [[1, 2]]])
def test_invalid_vectors_cannot_be_stored_or_asked_about(vector):
    with pytest.raises(ValueError):
        pack(vector)
    with pytest.raises(ValueError):
        nearest([], [vector])


def test_direction_counts_and_each_item_uses_its_best_question():
    rows = [
        (("north", 6), pack([-3, -4])),
        (("north", 3), None),
        (("north", 8), b""),
        (("north", 4), pack([1, 1])),
    ]
    other = [(("south", 6), pack([0, 1])), (("south", 8), pack([1, 0.25]))]
    results = nearest([rows, [], other], [[10, 0], [0, 0.01]])
    assert [key for key, _ in results] == [("south", 6), ("south", 8), ("north", 4), ("north", 6)]
    assert [score for _, score in results] == pytest.approx([1, 127 / math.hypot(127, 32), math.sqrt(0.5), -95 / math.hypot(95, 127)])


def test_normalize_questions_before_comparing_their_scores():
    rows = [(3, pack([1, 0]))]
    assert nearest([rows], [[4, 3], [100, 100]]) == [(3, pytest.approx(0.8))]


@pytest.mark.parametrize("questions", [[], [[0, 1], [1]], [[1, 2, 3]]])
def test_question_widths_must_agree_with_each_other_and_the_items(questions):
    with pytest.raises(ValueError):
        nearest([[(7, pack([1, 2]))]], questions)


@pytest.mark.parametrize("vectors", [[b"\0\0"], [b"x", b"xyz"]])
def test_bad_stored_rows_cannot_shift_the_rest_of_the_batch(vectors):
    with pytest.raises(ValueError):
        nearest([enumerate(vectors)], [[1, 2]])


def test_keep_the_best_across_batches_and_break_ties_by_input_order():
    keys = [object() for _ in range(2100)]
    rows = ((key, b"\x01\x01") for key in keys)
    tail = [(1, b"\x00\x01"), (2, b"\x01\x00")]
    assert [k for k, _ in nearest([rows, tail], [[1, 0]])] == [2, *keys[:149]]
    assert nearest([tail], [[1, 0]], limit=1) == [(2, 1.0)]
    assert nearest([tail], [[1, 0]], limit=0) == []


def test_discard_losing_keys_as_the_rows_arrive():
    class Key:
        pass

    def rows():
        yield 1, b"\x01"
        early = Key()
        ref = weakref.ref(early)
        yield early, b"\xff"
        del early
        for i in range(1998):
            yield i, b"\xff"
        assert ref() is None
        yield 2, b"\xff"

    assert nearest([rows()], [[1]], limit=1) == [(1, 1.0)]


def test_mix_skips_duplicates_in_both_orders_including_previous_word_hits():
    meaning = iter("aabcdeghijklm")
    words = iter("ccaiillzz")
    assert four_and_one(meaning, words, 11) == list("abcdieghjlk")


@pytest.mark.parametrize(("meaning", "words", "expected"), [("", "abc", "abc"), ("abc", "", "abc"), ("b", "abc", "bac"), ("abcdef", "a", "abcdef"), ("", "", "")])
def test_either_order_can_run_out(meaning, words, expected):
    assert four_and_one(meaning, words, 10) == list(expected)


def test_only_consume_the_requested_prefix():
    meaning, words = iter(range(10)), iter(range(20, 30))
    assert four_and_one(meaning, words, 0) == []
    assert four_and_one(meaning, words, 6) == [0, 1, 2, 3, 20, 4]
    assert next(meaning) == 5
    assert next(words) == 21
