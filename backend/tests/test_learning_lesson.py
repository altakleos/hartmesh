"""What the installation's settings leave of one answer of the learning step, before the storage decides what may be done."""

from __future__ import annotations

import json
from datetime import timedelta

from test_learning_step_sees_numbers import NOW, TALK, config, fact, shown_of, stored

from deerflow.agents.memory.backends.deermem.deermem.core import learn as step
from deerflow.agents.memory.backends.deermem.deermem.core.learn import read_answer


def lesson(answer, items, *, order=lambda _facts, _room: [], metrics=None, **settings):
    shown = shown_of(items, **settings)
    return step.lesson_of(read_answer(json.dumps(answer), shown, TALK), shown, TALK, items, config(**settings), order=order, metrics={} if metrics is None else metrics, now=NOW)


def removal(number, **more):
    return {"id": number, "scope": "user", "reason": "moved", **more}


def test_a_lesson_names_items_by_their_ids_and_says_where_each_text_comes_from():
    made = lesson(
        {
            "newFacts": [
                fact("said otherwise", repeats=1, **{"from": [1]}),
                fact("again", restates=2, **{"from": [1]}),
                fact("shorter", restates=3, covered=True, **{"from": [2]}),
                fact("instead", sourceError=" a misprint ", expected_valid_days=10**9, **{"from": [2]}),
                fact("nobody says"),
            ],
            "factsToRemove": [removal(4, replacementFactIndex=3, **{"from": [3]}), removal(5, why="over", **{"from": [2]}), removal(6, why="taken_back")],
        },
        [stored(number) for number in range(1, 7)],
        staleness_review_enabled=False,
        staleness_age_days=30,
        staleness_max_lifetime_multiplier=2,
    )
    assert [(entry.content, entry.repeats, entry.restates, entry.covered, entry.replaces) for entry in made.new] == [
        ("said otherwise", "f1", None, False, ()),
        ("again", None, "f2", False, ()),
        ("shorter", None, "f3", True, ()),
        ("instead", None, None, False, ("f4",)),
        ("nobody says", None, None, False, ()),
    ]
    # A replacement comes from the messages of both its entries.
    assert [(entry.said.kind, entry.said.message) for entry in made.new] == [("person", "m1"), ("person", "m1"), ("reply", "r2"), ("person", "m3"), ("unknown", None)]
    assert made.new[3].more == {"sourceError": "a misprint", "expected_valid_days": 60} and made.new[0].more == {}
    assert [(entry.id, entry.said.kind, entry.over) for entry in made.removed] == [("f5", "reply", True), ("f6", "unknown", False)]
    assert made.people == {TALK.said[1].by_id, TALK.said[3].by_id} and made.texts["f1"] == "Shelf 1 holds jar 1" and made.revisions["f1"] == 1


def test_the_settings_leave_out_and_count():
    metrics = {}
    made = lesson(
        {
            "newFacts": [fact("good"), fact("unsure", confidence=0.2), fact("task", scope="task"), fact("both", scope="task", confidence=0.2), fact("soon over", durability="temporary")],
            "factsToRemove": [removal(1, replacementFactIndex=1), removal(2) | {"reason": " "}, removal(3) | {"scope": "task"}, removal(4)],
        },
        [stored(number) for number in range(1, 6)],
        metrics=metrics,
        staleness_review_enabled=False,
    )
    assert [entry.content for entry in made.new] == ["good"] and [entry.id for entry in made.removed] == ["f4"]
    assert (metrics["facts_extracted"], metrics["facts_passed_confidence"], metrics["rejected_low_confidence"], metrics["facts_passed_scope_gate"], metrics["rejected_by_scope_gate"]) == (5, 3, 2, 2, 6)
    assert metrics["scope_gate_rejections"]["removals"] == {"missing": 1, "scope": 1, "replacement": 1}


def test_the_least_certain_are_reviewed_away_first_and_not_too_many_at_once():
    items = [stored(number, confidence=confidence) for number, confidence in enumerate((0.9, 0.2, 0.7, 0.3), 1)]
    made = lesson({"newFacts": [], "staleFactsToRemove": [{"id": number, "reason": "old"} for number in range(1, 5)]}, items, staleness_min_candidates=1, staleness_max_removals_per_cycle=2)
    assert made.outdated == ["f2", "f4"] and made.reviewed == {}


def test_the_next_review_is_never_too_far_off():
    items = [stored(number, made=NOW - timedelta(days=90)) for number in range(1, 5)]
    settings = {"staleness_min_candidates": 1, "staleness_max_extension_days": 100, "staleness_age_days": 30}
    made = lesson({"newFacts": [fact("x", repeats=3)], "staleFactsToExtend": [{"id": 1, "extend_by_days": 9999}, {"id": 2, "extend_by_days": 5}]}, items, **settings)
    # One that the conversation speaks of was not reviewed.
    assert {id_: ((at - NOW).days, holds) for id_, (at, holds) in made.reviewed.items()} == {"f1": (100, 100), "f2": (5, 95), "f4": (30, None)}


def test_a_merged_text_is_as_sure_and_as_old_as_its_parts_and_its_errors_fit():
    settings = {"consolidation_enabled": True, "consolidation_min_facts": 3, "consolidation_max_sources": 3, "staleness_review_enabled": False, "staleness_age_days": 30}
    days = {1: 50, 2: 10, 3: 20}
    items = [stored(number, made=NOW - timedelta(days=ago), confidence=0.75 + number / 100, sourceError="é" * 2000 if number < 3 else " ") for number, ago in days.items()]
    both = {"sourceIds": [1, 2, 3], "consolidated": fact("all")}
    [merged] = lesson({"newFacts": [], "factsToConsolidate": [both]}, items, **settings).merged
    assert (merged.ids, merged.content, merged.confidence, merged.said) == (("f1", "f2", "f3"), "all", 0.78, None)
    assert merged.more["createdAt"].startswith("2026-05-22") and merged.more["expected_valid_days"] == 1 and merged.more["consolidatedFrom"] == ["f1", "f2", "f3"]
    assert merged.more["sourceError"] == "é" * 1500
    for answer, more in ((both | {"consolidated": fact("all", scope="task")}, {}), (both, {"fact_confidence_threshold": 0.8}), (both, {"consolidation_max_sources": 2})):
        assert lesson({"newFacts": [], "factsToConsolidate": [answer]}, items, **{**settings, **more}).merged == []


def test_a_text_near_another_names_it_but_no_correction_and_nothing_that_goes():
    text = "The warehouse by the harbour closes at six"
    items = [stored(1, text), stored(2, "A second one that is quite different")]
    near = fact(f"{text} daily", confidence=0.95)

    def made(answer, **more):
        return [(entry.content, entry.near, entry.confidence) for entry in lesson(answer, items, staleness_review_enabled=False, **{"fact_dedup_enabled": True, **more}).new]

    assert made({"newFacts": [near]}) == [(near["content"], "f1", 0.95)]
    assert made({"newFacts": [near]}, fact_dedup_enabled=False) == [(near["content"], None, 0.95)]
    assert made({"newFacts": [near], "factsToRemove": [removal(1)]}) == made({"newFacts": [near], "factsToRemove": [removal(2, replacementFactIndex=0)]}) == [(near["content"], None, 0.95)]
    assert made({"newFacts": [near | {"category": "goal"}]}) == [(near["content"], None, 0.95)]
    # Of two new ones that say nearly the same, the first one stays, as sure as the surer.
    one, other = fact("The kiosk on the square sells lemon ice cream", confidence=0.8), fact("The kiosk on the square sells lemon ice cream now")
    assert made({"newFacts": [one, other]}) == [(one["content"], None, 0.9)]


def test_who_gives_way_is_asked_of_the_policy_without_what_stays_anyway():
    asked = []

    def order(facts, room):
        asked.append(([entry["id"] for entry in facts], room))
        return ["f4", "+1"]

    items = [stored(number, **({"byHand": True} if number == 1 else {})) for number in range(1, 11)]
    answer = {"newFacts": [fact("instead"), fact("more")], "factsToRemove": [removal(2, replacementFactIndex=0)]}
    assert lesson(answer, items, order=order, max_facts=10, staleness_review_enabled=False).gives_way == ["f4", 1]
    assert asked == [([f"f{number}" for number in range(3, 11)] + ["+1"], 8)]
    assert lesson(answer, items, order=order, max_facts=11, staleness_review_enabled=False).gives_way == [] and len(asked) == 1
