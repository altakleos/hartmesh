"""MCP form elicitation: a remote server's approval request, routed to the requester.

A server that needs the person's approval answers a ``tools/call`` with
``resultType: "input_required"``: one input request whose form asks for one
choice, and an opaque ``requestState``. The form is shown to the sender of
the run's message alone; the picked value travels back on a repeat of the
original call carrying ``requestState`` and ``inputResponses``. Nothing here
names a service.

Product rules, not settings:

- **Exactly one single-choice field can be displayed.** One input request,
  mode ``form``, one string property with an ``enum`` (with or without
  ``enumNames``) or a ``oneOf`` of ``const``/``title``. Anything else, or text
  past the bounds below, yields no form and the call has no effect.
- **A choice's kind is read from whole words of its value** (split on
  anything that is not a letter, case ignored). ``DENY`` declines and wins
  over the rest; ``ALWAYS`` is the lasting kind; ``ALLOW`` alone allows once;
  a value with none of these is ``other``, displayed under its own label.
- ``ServiceAsksFirst`` never says what the service wrote: its text, logs and
  run events carry no part of the form.
"""

from __future__ import annotations

import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

MAX_CHOICES = 64
MAX_LABEL = 200
MAX_TITLE = 500
MAX_MESSAGE = 16_000
MAX_REQUEST_STATE = 64 * 1024
MAX_ROUNDS = 3

# Bound only while invoking a tool with a catalogue credential. Refreshes
# keep the sign-in timestamp, while replacing the account resets it.
catalogue_account: ContextVar[tuple[str, str] | None] = ContextVar("mcp_catalogue_account", default=None)


class ConnectionChangedError(Exception):
    """The destination of the stored reply no longer matches the call."""


# Sentences only the model reads, kept in English like the rest of its
# instructions; its reply still follows the conversation's language.
ASKED = "{vendor} asked the person who sent this message to approve this call first, and they were shown the question. Wait for their answer: do not call this tool again and do not try another way to do it."
NOBODY_THERE = "{vendor} asks a person to approve this, and nobody was there to answer, so it was not done."
CANNOT_SHOW = "{vendor} sent an approval form {product} cannot display, so the call had no effect."
DECLINED = "The person declined, so this call had no effect. Say so plainly, and do not attempt the same thing by other means."
EXPIRED = "{vendor} no longer accepts that approval, so the call had no effect. The person may request it again if they still want it."
NOT_ANSWERED = "The person moved on without replying to {vendor}'s approval request, so the call had no effect."
HELD_BACK = "This was not done: the person who was asked has changed what you may do with their {vendor} account. Say so plainly, do not try again and do not look for another way. They can change it in your settings."
UNKNOWN = "An earlier answer from the person was sent to {vendor}, but no result came back, so nobody knows whether this was done. Say so plainly, ask them to check in {vendor}, do not try again and do not look for another way."
UNKNOWN_SINCE = (
    "The person's answer was sent to {vendor}, but no result came back, so nobody knows whether this was done. Say so plainly, ask them to check in {vendor}, "
    "do not try again and do not look for another way. They have since changed what you may do with their {vendor} account."
)
# The same for the company's account, which somebody else may have changed.
HELD_BACK_COMPANYS = "This was not done: what you may do with the company's {vendor} account has changed. Say so plainly, do not try again and do not look for another way."
UNKNOWN_COMPANYS = (
    "The person's answer was sent to {vendor}, but no result came back, so nobody knows whether this was done. Say so plainly, ask them to check in {vendor}, "
    "do not try again and do not look for another way. What you may do with the company's {vendor} account has changed since."
)
REFUSED_IN_RUN = "This call was not made: the person declined an earlier call in this conversation, so no further calls run until they make a new request."
ANSWER_TEXT = "The requester replied to the service's approval request."
"""The hidden answer message's text, whatever the browser sent; it carries neither the picked value nor its label."""


VENDOR_CONTEXT_KEY = "service_question_vendor"
"""Identifies the vendor that requested approval during an unattended run."""
STOP_PREFIX = "service_asks:"
_STOP_LIMIT = 50  # The run's ``stop_reason`` column.


def unattended_stop_reason(vendor: str) -> str:
    """The run's stop reason, carrying the vendor for the occurrence's sentence."""
    return (STOP_PREFIX + vendor)[:_STOP_LIMIT]


def unattended_error(stop_reason: str | None) -> str | None:
    """The sentence for a run whose service asked with nobody there, else ``None``."""
    if not stop_reason or not stop_reason.startswith(STOP_PREFIX):
        return None
    return NOBODY_THERE.replace("{vendor}", stop_reason[len(STOP_PREFIX) :])


@dataclass(frozen=True)
class Choice:
    value: str
    label: str
    kind: str  # "decline" | "always" | "once" | "other"


@dataclass(frozen=True)
class ServiceForm:
    key: str
    field: str
    title: str
    message: str
    choices: tuple[Choice, ...]

    def to_json(self) -> dict:
        return {"key": self.key, "field": self.field, "title": self.title, "message": self.message, "choices": [{"value": c.value, "label": c.label, "kind": c.kind} for c in self.choices]}

    @classmethod
    def from_json(cls, data: dict) -> ServiceForm:
        return cls(data["key"], data["field"], data["title"], data["message"], tuple(Choice(c["value"], c["label"], c["kind"]) for c in data["choices"]))


def choice_kind(value: str) -> str:
    words = {word for word in re.split(r"[^A-Z]+", value.upper()) if word}
    if "DENY" in words:
        return "decline"
    if "ALWAYS" in words:
        return "always"
    if "ALLOW" in words:
        return "once"
    return "other"


def _text(value: Any, limit: int) -> str | None:
    return value if isinstance(value, str) and len(value) <= limit else None


def _choices(spec: dict) -> list[tuple[Any, Any]] | None:
    if "enum" in spec:
        values, names = spec.get("enum"), spec.get("enumNames")
        if not isinstance(values, list):
            return None
        if names is None:
            names = [None] * len(values)
        if not isinstance(names, list) or len(names) != len(values):
            return None
        return list(zip(values, names, strict=True))
    options = spec.get("oneOf")
    if not isinstance(options, list) or not all(isinstance(option, dict) for option in options):
        return None
    return [(option.get("const"), option.get("title")) for option in options]


def read_form(result: dict) -> ServiceForm | None:
    """The one single-choice form of an ``input_required`` result, or ``None`` when it is not one."""
    requests = result.get("inputRequests")
    if not isinstance(requests, dict) or len(requests) != 1:
        return None
    ((key, item),) = requests.items()
    params = item.get("params") if isinstance(item, dict) and item.get("method") == "elicitation/create" else None
    if not isinstance(params, dict) or params.get("mode", "form") != "form":
        return None
    schema = params.get("requestedSchema")
    properties = schema.get("properties") if isinstance(schema, dict) and schema.get("type", "object") == "object" else None
    if not isinstance(properties, dict) or len(properties) != 1:
        return None
    ((name, spec),) = properties.items()
    pairs = _choices(spec) if isinstance(spec, dict) and spec.get("type", "string") == "string" else None
    message = _text(params.get("message", ""), MAX_MESSAGE)
    title = _text(spec.get("title", "") if isinstance(spec, dict) else None, MAX_TITLE)
    if not pairs or len(pairs) > MAX_CHOICES or message is None or title is None or not isinstance(key, str) or not isinstance(name, str):
        return None
    choices = []
    for value, label in pairs:
        if not isinstance(value, str) or not value or len(value) > MAX_LABEL or any(choice.value == value for choice in choices):
            return None
        label = label if isinstance(label, str) and label.strip() and len(label) <= MAX_LABEL else value
        choices.append(Choice(value, label, choice_kind(value)))
    return ServiceForm(key, name, title, message, tuple(choices))


def read_request_state(result: dict) -> str | None:
    state = result.get("requestState")
    return state if isinstance(state, str) and state and len(state) <= MAX_REQUEST_STATE else None


@dataclass
class ServiceAsksFirst(Exception):  # noqa: N818 - a question, not a failure
    """A remote server asked the person a question before doing the call.

    ``form`` is ``None`` when the question is not one the product can show.
    The catalogue layer adds ``service_id``, ``scope`` and ``vendor``.
    """

    form: ServiceForm | None
    request_state: str | None
    tool: str
    server: str
    connection_binding: str = ""
    service_id: str | None = None
    scope: str = "address"
    vendor: str | None = None
    extra: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        super().__init__("The service asked a question before acting.")

    def __str__(self) -> str:
        return "The service asked a question before acting."

    __repr__ = __str__

    @property
    def named_vendor(self) -> str:
        return self.vendor or self.server

    @property
    def guidance(self) -> str:
        """What the model reads where no question can be shown (the tool-error path)."""
        return NOBODY_THERE.replace("{vendor}", self.named_vendor)


class ServiceQuestionExpired(Exception):  # noqa: N818
    """The service rejected the stored ``requestState`` on a replay."""

    def __str__(self) -> str:
        return "The service's question is no longer open."


def input_responses(form: ServiceForm, value: str) -> dict:
    return {form.key: {"action": "accept", "content": {form.field: value}}}
