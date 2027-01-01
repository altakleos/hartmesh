"""Provider-owned paging budgets. Reload per operation, never use partial overrides."""

import json
from dataclasses import dataclass
from pathlib import Path

PACK = Path(__file__).with_suffix(".json")


@dataclass(frozen=True)
class Limits:
    page: int
    preview: int
    seconds: int
    orders: int
    positions: int
    batch: int
    group_page: int


MAXIMUM = Limits(100, 1024, 3600, 32, 250000, 512, 16)


def _unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError
    return dict(pairs)


def load():
    with PACK.open("rb") as file:
        raw = file.read(4097)
    if len(raw) > 4096:
        raise ValueError
    values = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(values, dict) or values.keys() != vars(MAXIMUM).keys():
        raise ValueError
    if any(type(n) is not int or not 1 <= n <= getattr(MAXIMUM, key) for key, n in values.items()):
        raise ValueError
    return Limits(**values)
