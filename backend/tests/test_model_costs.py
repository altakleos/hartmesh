"""What a usual question costs beside the default, in the steps an administrator reads."""

from __future__ import annotations

import pytest

from deerflow.config.model_costs import Compared, compared


def price(once: float, currency="AAA", **more) -> dict:
    """Pricing that makes the sample request cost *once*."""
    return {"currency": currency, "input_per_million": once * 25, "output_per_million": once * 500, "listed": "2026-12-01", **more}


def test_a_usual_question_is_twenty_thousand_in_and_one_thousand_out():
    default = {"currency": "AAA", "input_per_million": 1, "output_per_million": 0}
    # 0.02 for the default. Two for each million out are 0.002 more, 40 are 0.04 more.
    assert compared({**default, "output_per_million": 2}, default).step == "same"
    assert compared({**default, "output_per_million": 40}, default) == Compared("times", "3", None)


@pytest.mark.parametrize(
    "times,step,told",
    [
        (0.1, "much_less", None),
        (0.15, "much_less", None),
        (0.151, "quarter", None),
        (0.35, "quarter", None),
        (0.351, "half", None),
        (0.8, "half", None),
        (0.801, "same", None),
        (1.25, "same", None),
        (1.251, "half_more", None),
        (1.749, "half_more", None),
        (1.75, "times", "2"),
        (2.24, "times", "2"),
        (2.25, "times", "2.5"),
        (2.74, "times", "2.5"),
        (2.75, "times", "3"),
        (9.9, "times", "10"),
        (100, "times", "100"),
    ],
)
def test_each_step_ends_exactly_where_it_should(times, step, told):
    assert compared(price(times), price(1)) == Compared(step, told, "2026-12-01")


def test_the_day_is_the_older_one_and_absent_where_one_is():
    old, new = "2026-01-02", "2026-12-01"
    assert compared(price(1, listed=new), price(1, listed=old)).prices_of == old
    assert compared(price(1, listed=old), price(1, listed=new)).prices_of == old
    assert compared(price(1, listed=None), price(1)).prices_of is None


@pytest.mark.parametrize(
    "broken",
    [
        None,
        "cheap",
        {},
        price(1, currency="BBB"),
        price(1, currency=None),
        price(1, currency=" "),
        price(1, input_per_million=None),
        price(1, output_per_million="a lot"),
        price(1, output_per_million=True),
        price(1, output_per_million=-1),
        price(1, input_per_million=float("nan")),
        price(1, input_per_million=float("inf")),
    ],
)
def test_nothing_is_said_where_one_of_the_two_is_not_known(broken):
    assert compared(broken, price(1)) is None
    assert compared(price(1), broken) is None


def test_a_model_that_costs_nothing():
    assert compared(price(0), price(1)).step == "much_less"
    # Nothing is a number of times nothing.
    assert compared(price(1), price(0)) is None


def test_the_same_currency_written_otherwise_and_numbers_as_text():
    assert compared(price(1, currency=" aaa "), price(1)).step == "same"
    assert compared({"currency": "AAA", "input_per_million": "50", "output_per_million": "1000"}, price(1)) == Compared("times", "2", None)
