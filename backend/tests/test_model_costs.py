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
    assert compared({**default, "output_per_million": 40}, default) == Compared("times", "3", True, None)


@pytest.mark.parametrize(
    "times,step,told,costly",
    [
        (0.001, "much_less", "0.1", False),
        (0.1, "much_less", "0.1", False),
        (0.149, "much_less", "0.1", False),
        (0.15, "much_less", "0.2", False),
        (0.151, "quarter", "0.2", False),
        (0.35, "quarter", "0.4", False),
        (0.351, "half", "0.4", False),
        (0.8, "half", "0.8", False),
        (0.801, "same", "0.8", False),
        (0.949, "same", "0.9", False),
        (0.95, "same", "1", False),
        (1, "same", "1", False),
        (1.049, "same", "1", False),
        (1.05, "same", "1.1", False),
        (1.249, "same", "1.2", False),
        (1.25, "times", "1.3", False),
        (1.749, "times", "1.7", False),
        (1.75, "times", "1.8", True),
        (1.949, "times", "1.9", True),
        (2.04, "times", "2", True),
        (4.45, "times", "4.5", True),
        (9.96, "times", "10", True),
        (100, "times", "100", True),
    ],
)
def test_each_step_and_each_tenth_end_exactly_where_they_should(times, step, told, costly):
    assert compared(price(times), price(1)) == Compared(step, told, costly, "2026-12-01")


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
    # Never "0", which would say that it is free of charge for whoever pays.
    assert (compared(price(0), price(1)).step, compared(price(0), price(1)).times) == ("much_less", "0.1")
    # Nothing is a number of times nothing.
    assert compared(price(1), price(0)) is None


def test_the_same_currency_written_otherwise_and_numbers_as_text():
    assert compared(price(1, currency=" aaa "), price(1)).step == "same"
    assert compared({"currency": "AAA", "input_per_million": "50", "output_per_million": "1000"}, price(1)) == Compared("times", "2", True, None)
