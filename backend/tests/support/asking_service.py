"""A scripted MCP tool that asks the person first, for ``EndpointStub.tool_answers``.

The first call (no ``requestState``) answers ``resultType: "input_required"``
with a form of one listed-values field, if the call's ``_meta`` carries the
elicitation capability; otherwise it answers JSON-RPC ``-32021``. A replay must repeat the
first call's name and arguments and carry the last ``requestState``; it then
answers as ``then`` says: ``"complete"``, ``"ask"`` (another round),
``"ask_unshowable"`` (another round with a number field),
``"expire"`` (``-32602``), ``"error"`` (an error result) or ``"drop"`` (the
connection closes without an answer). Every call's ``params`` is kept.
Values and words are synthetic.
"""

from __future__ import annotations

import copy
from typing import Any

CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
MARKER = "zq-unique-form-marker-7731"
TWO = [("ALLOW_ONCE", "Allow once"), ("DENY", "Don't allow")]
FOUR = [("ALLOW_ONCE", "Allow once"), ("ALLOW_ALWAYS_TOOL", "Always allow this tool"), ("ALLOW_ALWAYS_ALL", "Always allow every tool"), ("DENY", "Don't allow")]


def form(choices=TWO, *, style: str = "enum", message: str | None = None, title: str = "Send the reply to the supplier?") -> dict:
    spec: dict[str, Any] = {"type": "string", "title": title}
    if style == "enum":
        spec["enum"] = [value for value, _ in choices]
        spec["enumNames"] = [label for _, label in choices]
    else:
        spec["oneOf"] = [{"const": value, "title": label} for value, label in choices]
    return {
        "method": "elicitation/create",
        "params": {"mode": "form", "message": message if message is not None else f"**Lindenfeld Supply** will receive the reply. {MARKER}", "requestedSchema": {"type": "object", "required": ["decision"], "properties": {"decision": spec}}},
    }


class AskingService:
    def __init__(self, choices=TWO, *, then: str | list[str] = "complete", style: str = "enum", input_requests: dict | None = None) -> None:
        self.choices = choices
        self.then = [then] if isinstance(then, str) else list(then)
        self.style = style
        self.input_requests = input_requests
        self.calls: list[dict[str, Any]] = []
        self.first: tuple[str, Any] | None = None
        self.state: str | None = None
        self.rounds = 0
        self.mismatches: list[str] = []

    def _ask(self) -> dict:
        self.rounds += 1
        self.state = f"opaque-state-{self.rounds}"
        requests = self.input_requests if self.input_requests is not None else {"approval": form(self.choices, style=self.style)}
        return {"result": {"resultType": "input_required", "inputRequests": copy.deepcopy(requests), "requestState": self.state}}

    def __call__(self, params: dict[str, Any]) -> dict:
        self.calls.append(copy.deepcopy(params))
        if CAPABILITIES_KEY not in (params.get("_meta") or {}):
            return {"error": {"code": -32021, "message": "MissingRequiredClientCapability"}}
        if "requestState" not in params:
            self.first = (params.get("name"), params.get("arguments"))
            return self._ask()
        if (params.get("name"), params.get("arguments")) != self.first:
            self.mismatches.append("call")
        if params.get("requestState") != self.state or "requestState" in (params.get("_meta") or {}):
            self.mismatches.append("state")
        step = self.then.pop(0) if len(self.then) > 1 else self.then[0]
        if step == "ask":
            return self._ask()
        if step == "ask_unshowable":
            self.input_requests = {"approval": {"method": "elicitation/create", "params": {"mode": "form", "message": MARKER, "requestedSchema": {"type": "object", "properties": {"count": {"type": "number"}}}}}}
            return self._ask()
        if step == "expire":
            return {"error": {"code": -32602, "message": "Invalid request state"}}
        if step == "error":
            return {"result": {"content": [{"type": "text", "text": "Something failed."}], "isError": True}}
        if step == "drop":
            raise ConnectionAbortedError("closed without an answer")
        response = next(iter(params["inputResponses"].values()))
        chosen = (response.get("content") or {}).get("decision", response.get("action"))
        return {"result": {"content": [{"type": "text", "text": f"done:{chosen}"}], "isError": False}}

    @property
    def replays(self) -> list[dict[str, Any]]:
        return [call for call in self.calls if "requestState" in call]
