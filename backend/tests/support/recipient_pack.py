"""Builds a pack of invented model providers and recipients."""

from __future__ import annotations

import json
from pathlib import Path

PROVIDER = {
    "format": 1,
    "verified": "2026-01-01",
    "use": "langchain_openai:ChatOpenAI",
    "address_field": "base_url",
    "key_field": "api_key",
    "entry": {},
    "list": {"path": "/models", "key_in": "bearer", "ids": "data[].id"},
    "signs": {},
    "same_as": {},
}


def provider(root: Path, name: str, /, *models, passes_on=False, **fields) -> None:
    """Write a model provider; each of *models* is an identifier, or a whole model."""
    record = {
        **PROVIDER,
        "id": name,
        "name": name.replace("-", " ").title(),
        "address": f"https://{name}.test/v1",
        "key": {"settings": [f"{name.replace('-', '_').upper()}_KEY"], "starts_with": []},
        "passes_on": passes_on,
        "models": [model if isinstance(model, dict) else {"id": model, "name": model.title(), "entry": {}} for model in models],
        **fields,
    }
    put(root, f"providers/{name}.json", record)


def company(root: Path, name: str, /, **fields) -> None:
    put(root, f"companies/{name}.json", {"format": 1, "id": name, "name": name.replace("-", " ").title(), **fields})


def put(root: Path, name: str, value) -> None:
    path = root / "models" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")
