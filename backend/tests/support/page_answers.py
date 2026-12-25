"""Answers of the server that the pages' own tests read, so that both sides test the same.

``contracts/where_text_goes_answers.v1.json`` holds what the routes gave in these
tests. After a change here run the tests that use it once with
``WRITE_PAGE_ANSWERS=1``, look at the difference, and run the pages' tests.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

PATH = Path(__file__).resolve().parents[3] / "contracts" / "where_text_goes_answers.v1.json"


def _plain(value: Any) -> Any:
    """The names of places come from a library, whose next version may spell them in another way."""
    if isinstance(value, list):
        return [_plain(one) for one in value]
    if not isinstance(value, dict):
        return value
    if set(value) == {"code", "name", "in_text"}:
        return {"code": value["code"], "name": f"Place {value['code']}", "in_text": f"place {value['code']}"}
    return {name: _plain(one) for name, one in value.items()}


def pages_read(name: str, answer: Any, *models: str) -> None:
    """*answer* is the one the pages' tests read as *name*; *models* stand in it as ``model-1`` and so on."""
    text = json.dumps(answer)
    for number, model in enumerate(models, 1):
        text = text.replace(json.dumps(model), f'"model-{number}"')
    told = _plain(json.loads(text))
    kept = json.loads(PATH.read_text(encoding="utf-8")) if PATH.exists() else {}
    if os.environ.get("WRITE_PAGE_ANSWERS"):
        PATH.write_text(json.dumps(dict(sorted({**kept, name: told}.items())), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return
    assert kept.get(name) == told, f"{name} differs from {PATH.name}: see support/page_answers.py"
