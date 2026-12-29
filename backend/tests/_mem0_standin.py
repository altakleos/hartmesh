"""A stand-in for the mem0 service, written from its public documentation.

It sits under the real client as an HTTP transport. Pages at docs.mem0.ai:

- ``api-reference/memory/add-memories``
- ``api-reference/memory/get-memories``
- ``api-reference/memory/search-memories``
- ``api-reference/memory/delete-memories``
- ``core-concepts/memory-operations/delete``
- ``platform/features/entity-scoped-memory``
- ``platform/features/v2-memory-filters``

``install(monkeypatch)`` makes every mem0 backend built afterwards talk to it.

- It keeps one record for each message handed over, as it was. With both
  ``user_id`` and ``agent_id``, a user's message goes to ``user_id`` alone and an
  assistant's to ``agent_id`` alone; ``run_id`` and ``app_id`` are on every record.
- ``hold = True`` keeps what is handed over waiting; ``store_late()`` then stores
  it under the ids it came with, also when those were deleted in between.
- ``refuse.add(user_id)`` or ``refuse_all = True`` makes deletions fail, and
  ``down = True`` every call. ``redirect = 308`` answers every call with that
  status, an empty body and a ``Location``.
- ``omit`` names result fields the service leaves out, such as ``user_id``.
- ``calls`` records every request as ``(method, path, parameters, body)``.
- A call, filter or deletion it does not accept is answered with 400 and listed
  in ``rejected``. A backend may swallow the failure, so a test asserts that
  ``rejected`` is empty.

It accepts less than the documentation describes. It refuses, among others,
``latest_only`` and ``fields`` on a listing or search, ``custom_instructions``
and most other options of an add, filters on ``metadata``, ``created_at`` or any
field but the entity ids and ``categories``, and a deletion by ``metadata`` or
by more than one entity id (mem0 promises to honour only one of several).

A listing returns the newest record first. That order is the stand-in's own: the
documentation gives none.

As documented, a filter constrains only the fields it mentions. Three points the
documentation leaves open are decided here: with ``user_id`` alone the
assistant's facts are stored under it too; a deletion of one ``user_id`` removes
its records from every run; a result need not carry ``user_id``.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from typing import Any

import httpx

ENTITY_IDS = ("user_id", "agent_id", "app_id", "run_id")
_ADD_FIELDS = {"messages", "metadata", "infer", "expiration_date", *ENTITY_IDS}
_LIST_FIELDS = {"filters", "show_expired"}
_SEARCH_FIELDS = {"query", "filters", "top_k", "threshold", "rerank", "show_expired"}
_DELETE_PARAMS = {*ENTITY_IDS, "metadata", "org_id", "project_id"}


class _Undocumented(Exception):
    pass


def _require(condition: bool, what: str) -> None:
    if not condition:
        raise _Undocumented(what)


def _is_id(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _entity_matches(value: Any, condition: Any) -> bool:
    if condition == "*":
        return value is not None
    if isinstance(condition, str):
        _require(_is_id(condition), "a blank id in a filter")
        return value == condition
    _require(isinstance(condition, dict) and len(condition) == 1, "an entity filter")
    ((operator, operand),) = condition.items()
    if operator == "in":
        _require(isinstance(operand, list) and bool(operand) and all(_is_id(item) for item in operand), "the list of an in filter")
        return value in operand
    _require(operator in ("eq", "ne") and _is_id(operand), f"the operator {operator} on an id")
    return (value == operand) if operator == "eq" else (value != operand)


def _categories_match(categories: list[str], condition: Any) -> bool:
    _require(isinstance(condition, dict) and len(condition) == 1, "a categories filter")
    ((operator, operand),) = condition.items()
    if operator == "in":
        _require(isinstance(operand, list), "the list of an in filter")
        return any(category in operand for category in categories)
    _require(operator == "contains" and isinstance(operand, str), f"the operator {operator} on categories")
    return any(operand.lower() in category.lower() for category in categories)


def _matches(record: dict[str, Any], filters: Any) -> bool:
    """Whether ``record`` passes; every branch is checked, so a bad one is seen on any record."""
    _require(isinstance(filters, dict) and bool(filters), "an empty filter")
    _require(not ({"AND", "OR"} <= set(filters)), "AND and OR side by side")
    results = []
    for key, condition in filters.items():
        if key in ("AND", "OR"):
            _require(isinstance(condition, list) and bool(condition), f"the list of {key}")
            parts = [_matches(record, part) for part in condition]
            results.append(all(parts) if key == "AND" else any(parts))
        elif key == "NOT":
            results.append(not _matches(record, condition))
        elif key in ENTITY_IDS:
            results.append(_entity_matches(record[key], condition))
        elif key == "categories":
            results.append(_categories_match(record["categories"], condition))
        else:
            _require(False, f"the filter field {key}")
    return all(results)


def _names_an_entity(filters: Any) -> bool:
    """Whether the filter is scoped by at least one entity id, not only under NOT."""
    if not isinstance(filters, dict):
        return False
    return any(key in ENTITY_IDS or (key in ("AND", "OR") and isinstance(value, list) and any(_names_an_entity(part) for part in value)) for key, value in filters.items())


class Mem0StandIn:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        self.waiting: list[dict[str, Any]] = []
        self.calls: list[tuple[str, str, dict[str, str], Any]] = []
        self.rejected: list[str] = []
        self.refuse: set[str] = set()
        self.refuse_all = False
        self.hold = False
        self.down = False
        self.redirect: int | None = None
        self.omit: set[str] = set()
        # Called outside the lock at the start of each deletion, for tests of concurrency.
        self.on_delete: Callable[[], None] = lambda: None
        self._lock = threading.Lock()
        self._stored = 0

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def install(self, monkeypatch: Any) -> Mem0StandIn:
        from deerflow.agents.memory.backends.mem0 import client, mem0_manager

        monkeypatch.setenv("MEM0_API_KEY", "stand-in-key")
        monkeypatch.setattr(mem0_manager, "Mem0Client", lambda **kwargs: client.Mem0Client(**kwargs, transport=self.transport))
        return self

    # ── what a test looks at ─────────────────────────────────────────────
    def texts(self, user_id: str | None) -> list[str]:
        return [record["memory"] for record in self.records if record["user_id"] == user_id]

    def seed(self, memory: str, **ids: Any) -> None:
        """Put a record there as an earlier call would have left it."""
        with self._lock:
            self.records.append(self._record(memory, "user", ids))

    def store_late(self) -> None:
        with self._lock:
            self.records += self.waiting
            self.waiting = []

    def requests(self, method: str, path: str) -> list[tuple[dict[str, str], Any]]:
        return [(params, body) for called, at, params, body in self.calls if (called, at) == (method, path)]

    # ── the service ──────────────────────────────────────────────────────
    def _record(self, memory: str, role: str, ids: dict[str, Any], metadata: Any = None) -> dict[str, Any]:
        self._stored += 1
        both = ids.get("user_id") is not None and ids.get("agent_id") is not None
        return {
            "id": f"mem-{self._stored}",
            "memory": memory,
            "user_id": None if both and role == "assistant" else ids.get("user_id"),
            "agent_id": None if both and role != "assistant" else ids.get("agent_id"),
            "app_id": ids.get("app_id"),
            "run_id": ids.get("run_id"),
            "metadata": metadata,
            "categories": [],
            "created_at": f"2026-01-01T00:00:00.{self._stored:06d}Z",
            "updated_at": f"2026-01-01T00:00:00.{self._stored:06d}Z",
        }

    def _handle(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        params = dict(request.url.params)
        try:
            body = json.loads(request.content) if request.content else None
            with self._lock:
                self.calls.append((method, path, params, body))
            _require(request.headers.get("authorization", "").startswith("Token "), "a request without a token")
            if self.redirect:
                return httpx.Response(self.redirect, headers={"Location": "https://elsewhere.invalid/"})
            if self.down:
                return httpx.Response(500, json={"error": "500 Internal Server Error"})
            if (method, path) == ("DELETE", "/v1/memories/"):
                self.on_delete()
            with self._lock:
                if (method, path) == ("POST", "/v3/memories/add/"):
                    return self._add(params, body)
                if (method, path) == ("POST", "/v3/memories/"):
                    return self._list(request, params, body)
                if (method, path) == ("POST", "/v3/memories/search/"):
                    return self._search(params, body)
                if (method, path) == ("DELETE", "/v1/memories/"):
                    return self._delete(params, body)
                _require(False, "this endpoint")
        except _Undocumented as e:
            with self._lock:
                self.rejected.append(f"{method} {path}: {e}")
            return httpx.Response(400, json={"error": "400 Bad Request"})

    def _add(self, params: dict[str, str], body: Any) -> httpx.Response:
        _require(not params and isinstance(body, dict) and set(body) <= _ADD_FIELDS, "these fields of an add")
        ids = {key: body[key] for key in ENTITY_IDS if key in body}
        _require(bool(ids) and all(_is_id(value) and value != "*" for value in ids.values()), "the entity ids of an add")
        messages = body.get("messages")
        _require(isinstance(messages, list) and bool(messages), "no messages")
        for message in messages:
            _require(set(message) == {"role", "content"} and message["role"] in ("user", "assistant", "system") and isinstance(message["content"], str), "a message")
        records = [self._record(message["content"], message["role"], ids, body.get("metadata")) for message in messages]
        (self.waiting if self.hold else self.records).extend(records)
        return httpx.Response(200, json={"status": "PENDING", "event_id": f"evt-{self._stored}"})

    def _result(self, record: dict[str, Any], *, run_field: str) -> dict[str, Any]:
        result = {run_field if key == "run_id" else key: value for key, value in record.items()}
        return {key: value for key, value in result.items() if key not in self.omit}

    def _found(self, filters: Any) -> list[dict[str, Any]]:
        _require(_names_an_entity(filters), "a filter without an entity id")
        # One record that matches nothing, so the grammar is checked on an empty store too.
        _matches({**dict.fromkeys(ENTITY_IDS), "categories": []}, filters)
        return [record for record in reversed(self.records) if _matches(record, filters)]

    def _list(self, request: httpx.Request, params: dict[str, str], body: Any) -> httpx.Response:
        _require(set(params) <= {"page", "page_size"} and isinstance(body, dict) and set(body) <= _LIST_FIELDS, "these parameters of a listing")
        page, size = int(params.get("page", 1)), int(params.get("page_size", 100))
        _require(page >= 1 and 1 <= size <= 200, "this page or page size")
        found = self._found(body.get("filters"))
        more = page * size < len(found)
        return httpx.Response(
            200,
            json={
                "count": len(found),
                "next": str(request.url.copy_set_param("page", page + 1)) if more else None,
                "previous": str(request.url.copy_set_param("page", page - 1)) if page > 1 else None,
                # The listing calls the run ``session_id``; the search calls it ``run_id``.
                "results": [self._result(record, run_field="session_id") for record in found[(page - 1) * size : page * size]],
            },
        )

    def _search(self, params: dict[str, str], body: Any) -> httpx.Response:
        _require(not params and isinstance(body, dict) and set(body) <= _SEARCH_FIELDS, "these fields of a search")
        query, top_k, threshold = body.get("query"), body.get("top_k", 10), body.get("threshold", 0.1)
        _require(isinstance(query, str) and bool(query), "an empty query")
        _require(type(top_k) is int and 1 <= top_k <= 1000, "this top_k")
        _require(isinstance(threshold, int | float) and 0 <= threshold <= 1, "this threshold")
        words = query.lower().split()
        scored = [(sum(word in record["memory"].lower() for word in words) / max(len(words), 1), record) for record in self._found(body.get("filters"))]
        scored = sorted((pair for pair in scored if pair[0] >= threshold), key=lambda pair: pair[0], reverse=True)[:top_k]
        results = [self._result(record, run_field="run_id") | ({} if "score" in self.omit else {"score": score}) for score, record in scored]
        return httpx.Response(200, json={"results": results})

    def _delete(self, params: dict[str, str], body: Any) -> httpx.Response:
        _require(body is None and set(params) <= _DELETE_PARAMS, "these parameters of a deletion")
        ids = {key: value for key, value in params.items() if key in ENTITY_IDS}
        _require(len(ids) == 1 == len(params), "a deletion by anything but one entity id")
        # The service reads a blank id as every memory; its own clients never send one.
        _require(all(value.strip() for value in ids.values()), "a blank id in a deletion")
        if self.refuse_all or ids.get("user_id") in self.refuse:
            return httpx.Response(500, json={"error": "500 Internal Server Error"})

        def gone(record: dict[str, Any]) -> bool:
            return all(record[key] is not None if value == "*" else record[key] == value for key, value in ids.items())

        self.records = [record for record in self.records if not gone(record)]
        return httpx.Response(200, json={"message": "Delete in progress. This may take some time.", "event_id": f"evt-{len(self.calls)}"})
