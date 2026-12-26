"""Price of a sample request on one model relative to another, using ``pricing``.

For administrators alone. Prices are the providers' list prices, so the answer
is a step and no number of money. Where one of the two is not known, or the
currencies differ, there is no answer.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

# Tokens of the sample request. Prices are per million.
_IN, _OUT = 20_000, 1_000

Step = Literal["much_less", "quarter", "half", "same", "times"]
# Up to and with each number of times.
_STEPS: tuple[tuple[Decimal, Step], ...] = ((Decimal("0.15"), "much_less"), (Decimal("0.35"), "quarter"), (Decimal("0.8"), "half"))
# From here on a sentence has the number itself.
_TOLD = Decimal("1.25")
# From here on making the model the default asks first.
_COSTLY = Decimal("1.75")
_TENTH = Decimal("0.1")


@dataclass(frozen=True)
class Compared:
    step: Step
    # How many times as much, to one decimal and never less than "0.1": "2" or "2.5".
    times: str
    costly: bool
    # The day of the prices, the older of the two; None where one has none.
    prices_of: str | None


def _amount(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        # Through its text: 0.15 is meant, not the nearest binary fraction.
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount >= 0 else None


def _question(pricing: Any) -> tuple[str, Decimal] | None:
    """Currency, and price of the sample request scaled by a million."""
    if not isinstance(pricing, Mapping):
        return None
    currency = pricing.get("currency")
    asked, answered = _amount(pricing.get("input_per_million")), _amount(pricing.get("output_per_million"))
    if not isinstance(currency, str) or not currency.strip() or asked is None or answered is None:
        return None
    return currency.strip().upper(), asked * _IN + answered * _OUT


def compared(pricing: Any, default: Any) -> Compared | None:
    """The cost by *pricing* beside that by *default*, the prices of the default model."""
    one, other = _question(pricing), _question(default)
    if one is None or other is None or one[0] != other[0] or not other[1]:
        return None
    ratio = one[1] / other[1]
    days = [pricing.get("listed"), default.get("listed")]
    prices_of = min(days) if all(isinstance(day, str) for day in days) else None
    step = next((step for end, step in _STEPS if ratio <= end), "same" if ratio < _TOLD else "times")
    times = max(ratio.quantize(_TENTH, ROUND_HALF_UP), _TENTH)
    return Compared(step, f"{times:f}".removesuffix(".0"), ratio >= _COSTLY, prices_of)
