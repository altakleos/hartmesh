"""Reading a failed model call, and the words a person is given for it.

A model call fails with whatever its client raised. ``read_failure`` reads it
once, into a ``Failure``: the HTTP status and code, the sign it matches in its
model provider's entry (``model_provider_catalog.classify``, under which, with
no sign, a 401 counts as a refused key and a 404 as a retired model), whether
the call met silence, and the model provider's own message, scrubbed of the
call's key. That message is for one log line and for nothing else.

``public_class`` gives the class a person and the run's record see, one of
``CLASSES``; ``sentence`` gives the words. Nothing here names a model
provider: the status and code that tell of a limit or of a key refused are
data in each entry's signs, in the pack.
"""

from __future__ import annotations

import inspect
import logging
import re
import traceback as tracebacks
from collections.abc import Callable, Iterable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from functools import lru_cache
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
from pydantic import SecretStr

from deerflow.models.response_view import is_tool_input, person_view_of_message

if TYPE_CHECKING:
    # Imported where used: the catalogue's own imports reach the modules that log failed calls through this one.
    from deerflow.config.model_provider_catalog import Provider

CLASSES = ("did_not_answer", "limit_reached", "key_refused", "no_longer_offered", "rejected_request")
SHOWN = {
    "did_not_answer": "did not answer",
    "limit_reached": "limit reached",
    "key_refused": "key refused",
    "no_longer_offered": "no longer offered",
    "rejected_request": "rejected the request",
}
UNANSWERED = "No AI model can answer right now. Your message is kept here. Ask an administrator."
# Unused for now: it waits until DeerFlow reports an over-long conversation as its own reason.
TOO_LONG = "This conversation is too long for {model} to go on. Start a new chat."
NOT_ACCEPTED = "{model} did not accept this message. Change it, choose another model, or start a new chat."
# The wording of earlier releases, which stored runs and tasks still hold.
_EARLIER_NOT_ACCEPTED = "{model} did not accept this message. Change it and send it again."
# ``error_type`` on every marked message: one word, never the exception's class name.
ERROR_TYPE = "model_failure"
# On a marked message whose sentence names a model: that model's display name.
ERROR_MODEL_KEY = "error_model"
# ``error_type`` of a ``run.error`` event whose content is a failed model call's class.
RUN_ERROR_TYPE = "ModelCallFailed"
# A status that rejects the message itself rather than the key or the account.
REJECTED_STATUSES = frozenset({400, 413, 422})
# The 4xx statuses DeerFlow retries (its ``_RETRIABLE_STATUS_CODES``): a client that wraps one in an
# error of its own (some clients wrap every error) has it read as ``generic``, and it still refuses nothing.
RETRIED_4XX = frozenset({408, 409, 425, 429})
# The model provider of the entry the product's handler is calling, set around each attempt, so the
# run's journal reads a failed call by that entry's signs. Kept in the process: model metadata
# would ride the messages stream and tell a person which key's provider answered.
CALLED_ROW: ContextVar[tuple[str, str] | None] = ContextVar("deerflow_called_row", default=None)
CALLED_PROVIDER: ContextVar[str | None] = ContextVar("deerflow_called_model_provider", default=None)
# Set beside it while the next place in line after the called one is another of that model's keys,
# for any model of the line: given the call's failure, whether the call moves on (to that key) rather
# than ending there. A failure that moves on is marked for administrators alone (the journal's
# ``administrators_only``): when that next key answers, the reply is that model's own and the person
# reads nothing of the key before it. One that ends the call is the message's own, and stays shown.
SAME_MODEL_NEXT: ContextVar[Callable[[BaseException], bool] | None] = ContextVar("deerflow_same_model_next", default=None)

_SIGN_CLASSES = {"limit_reached": "limit_reached", "key_refused": "key_refused", "model_gone": "no_longer_offered"}
_REMOVED = "[key removed]"
# A key some model providers quote masked: key-like characters around a run of four or more asterisks.
_MASKED_KEY = re.compile(r"[A-Za-z0-9_\-]*\*{4,}[A-Za-z0-9_\-]*")
# Attribute names, without their leading underscores, under which a client keeps a credential as text.
_SECRET_NAMES = ("api_key", "token", "secret")
# The shortest text that counts as a credential, under such a name or as a secret field: a short value
# (a stop token, or a local model's placeholder key such as ``EMPTY``) is no key, and removing it
# would cut words out of every log line.
_NAMED_SECRET_CHARS = 8
_CHAIN = 8
# How many errors of one traceback are looked at for a model provider's answer; past it the traceback is withheld.
_TRACEBACK_ERRORS = 256
_MESSAGE_CHARS = 500
# A provider's code goes into log lines as it came: past this length it is cut.
_CODE_CHARS = 64


@dataclass(frozen=True, slots=True)
class Failure:
    """One failed call, read. ``message`` is the model provider's own, with the key removed; never shown."""

    status: int | None = None
    code: str | None = None
    sign: str | None = None
    of: str | None = None
    silent: bool = False
    message: str = field(default="", repr=False)


class ModelCallFailed(Exception):
    """A failed model call, as the product's handler raises it in place of the client's own error.

    It carries what DeerFlow's loop and the product's hooks read, and nothing
    of the original exception: not its text, not a reference to it.
    ``status_code`` and ``response`` (which holds the headers alone) are the
    client's own error's, as DeerFlow reads that error, so its wait before a
    retry and the 429 wait it shares with request admission are as before;
    ``failure`` holds the handler's reading.
    """

    def __init__(
        self,
        *,
        entry: str | None,
        asked: bool,
        model: str | None,
        failure: Failure,
        deerflow: tuple[bool, str],
        attempts: int,
        overflow_counts: tuple[int | None, int | None, int | None] | None = None,
        headers: Mapping[str, str] | None = None,
        status_code: int | None = None,
        stand_in_left: bool = False,
        told: tuple[str, str | None] | None = None,
    ) -> None:
        self.entry = entry
        self.asked = asked
        self.model = model
        self.failure = replace(failure, message="")
        self.deerflow = deerflow
        self.attempts = attempts
        self.overflow_counts = overflow_counts
        self.status_code = status_code
        self.response = SimpleNamespace(headers=httpx.Headers(dict(headers or {})))
        self.stand_in_left = stand_in_left
        self.cls = public_class(failure, deerflow)
        # *told*, when given, is what the message tells instead of this failure's own, its class and
        # the model it names: what the call's line met decides it. Run events keep ``cls``.
        told_class, told_model = told if told is not None else (self.cls, model)
        if told_class != "rejected_request":
            told_model = None
        elif not told_model:
            # A rejection is told only with its model's name: without one, no model can answer.
            told_class = "did_not_answer"
        self.told_class, self.told_model = told_class, told_model
        self.sentence = sentence(told_class, told_model)
        super().__init__(f"{self.cls} ({_status_text(self.failure)})")

    def __str__(self) -> str:
        return f"{self.cls} ({_status_text(self.failure)})"


def sentence(cls: str, model: str | None) -> str:
    """The words a person reads for a failure of class *cls* from the row named *model*."""
    if cls == "rejected_request" and model:
        return NOT_ACCEPTED.format(model=model)
    return UNANSWERED


_REJECTED = re.compile("|".join("[^\n]{1,200}".join(re.escape(part) for part in wording.split("{model}")) for wording in (NOT_ACCEPTED, _EARLIER_NOT_ACCEPTED)))


def is_sentence(text: object) -> bool:
    """Whether *text* is one of the sentences ``sentence`` writes, or wrote in an earlier release."""
    return isinstance(text, str) and (text == UNANSWERED or bool(_REJECTED.fullmatch(text)))


def public_class(failure: Failure, deerflow: tuple[bool, str]) -> str:
    """The class of a failure, from its sign or, without one, from its status and DeerFlow's reading."""
    if failure.sign:
        return failure.sign
    if deerflow[1] == "context_overflow" or failure.status in REJECTED_STATUSES:
        return "rejected_request"
    _, reason = deerflow
    if reason == "quota":
        return "limit_reached"
    if reason == "auth" or refused_by_status(failure, reason):
        return "key_refused"
    return "did_not_answer"


def refused_by_status(failure: Failure, reason: str) -> bool:
    """Whether a 4xx DeerFlow reads as ``generic`` refuses the key: a 200, a 5xx or a 4xx it retries does not."""
    return reason == "generic" and failure.status is not None and 400 <= failure.status < 500 and failure.status not in RETRIED_4XX


def refused_without_sign(failure: Failure, reading: tuple[bool, str]) -> bool:
    """Whether a failed call refused the key and no sign of the provider's says why.

    *reading* is DeerFlow's ``(retriable, reason)``. A signed failure and a
    rejected request (400, 413, 422) are never such a refusal. The model
    handler ends a message on it, and the probe reads its own failure by it.
    """
    if failure.sign is not None or failure.status in REJECTED_STATUSES:
        return False
    retriable, reason = reading
    return not retriable and (reason in {"auth", "quota"} or refused_by_status(failure, reason))


def read_failure(exc: BaseException, provider: Provider | None, *, secrets: Iterable[str] = (), on_model: bool = True) -> Failure:
    """Read *exc* once: matched against *provider*'s signs when there is an entry, else by the general rules.

    *on_model* false: the call asked for no model (a listing), so no sign of a gone model applies.
    """
    from deerflow.config.model_provider_catalog import classify

    source = _provider_error(exc)
    status = _status(source)
    body = _body(source)
    message = scrub(_message(body), *secrets)
    sign = of = None
    if status is not None:
        found = classify(provider, status, body if body is not None else {}, message, on_model=on_model)
        if found is not None:
            sign, of = _SIGN_CLASSES.get(found[0]), found[1]
    code = _code(source, body)
    return Failure(
        status=status,
        # Removed before the cut, so no key is left half there for the scrub to miss.
        code=scrub(code, *secrets)[:_CODE_CHARS] if code else None,
        sign=sign,
        of=of,
        silent=status is None and _timed_out(exc),
        message=message[:_MESSAGE_CHARS],
    )


def describe(failure: Failure) -> str:
    """A failure's status and code, for a log line."""
    return f"{_status_text(failure)}, {'code ' + failure.code if failure.code else 'no code'}"


def scrub(text: str, *secrets: str | None) -> str:
    """*text* with each of *secrets* removed, exactly as it appears, and any masked key."""
    for secret in sorted((value for value in secrets if value), key=len, reverse=True):
        text = text.replace(secret, _REMOVED)
    return _MASKED_KEY.sub(_REMOVED, text)


def secrets_of(model: Any) -> tuple[str, ...]:
    """The keys a built model sends: its secret fields, private ones included, and those of any model it wraps."""
    found: list[str] = []
    seen: set[int] = set()
    current = model
    while current is not None and id(current) not in seen and len(seen) < _CHAIN:
        seen.add(id(current))
        for values in (getattr(current, "__dict__", None), getattr(current, "__pydantic_private__", None)):
            if not isinstance(values, dict):
                continue
            for name, value in values.items():
                if isinstance(value, SecretStr):
                    if len(value.get_secret_value()) >= _NAMED_SECRET_CHARS:
                        found.append(value.get_secret_value())
                elif isinstance(value, str) and name.lstrip("_").endswith(_SECRET_NAMES) and len(value) >= _NAMED_SECRET_CHARS:
                    found.append(value)
        current = getattr(current, "bound", None)
    return tuple(value for value in found if value)


def headers_of(exc: BaseException) -> dict[str, str]:
    """The response headers of the client's own error, copied, or none: what DeerFlow reads ``Retry-After`` from."""
    headers = getattr(getattr(exc, "response", None), "headers", None)
    try:
        return dict(headers.items()) if headers is not None else {}
    except Exception:
        return {}


def catalogue() -> Mapping[str, Provider]:
    """The model providers' entries the Gateway holds, else the release's own."""
    from deerflow.config import company_keys

    return company_keys.held().providers or _release_catalogue()


def provider_named(provider_id: str | None) -> Provider | None:
    """The held entry of the model provider *provider_id*, if there is one."""
    return catalogue().get(provider_id) if provider_id else None


def row_facts(app_config: Any, entry: str) -> tuple[str | None, str, str]:
    """For an entry of the configuration: the model provider it names, its row's display name, and its row."""
    try:
        config = app_config.get_model_config(entry)
        provider_id = (config.model_extra or {}).get("model_provider") if config is not None else None
        row = app_config.row_of(entry) or entry
        row_config = app_config.get_model_config(row)
        display = (row_config.display_name if row_config is not None else None) or row
    except AttributeError:
        # A stand-in configuration without these readings (DeerFlow's own tests build the handler
        # with one): the general rules, and the entry's own name for both. Any other error is the
        # configuration's and is raised.
        return None, entry, entry
    return (provider_id if isinstance(provider_id, str) else None), display, row


def row_provider(app_config: Any, row: str) -> str | None:
    """A row's listed provider: the model provider set on the row's entry in the model lists.

    When no list names the row, its entries are company keys alone, and the
    key asked first, which carries the row's name, gives it.
    """
    try:
        listed = next((model for model in app_config.listed_models() if model.name == row), None)
        config = listed if listed is not None else app_config.get_model_config(row)
    except AttributeError:
        # A stand-in configuration without these readings, as in ``row_facts``.
        return None
    provider_id = (config.model_extra or {}).get("model_provider") if config is not None else None
    return provider_id if isinstance(provider_id, str) else None


def deerflow_reading(exc: BaseException) -> tuple[bool, str]:
    """The ``(retriable, reason)`` pair DeerFlow's handler gives an exception."""
    from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware

    return LLMErrorHandlingMiddleware._classify_error(_deerflow_reader(), exc)


def failure_class(exc: BaseException, provider: Provider | None = None) -> tuple[str, int | None]:
    """A failed call's class and status: by *provider*'s signs when given, else by the general rules alone."""
    if isinstance(exc, ModelCallFailed):
        return exc.cls, exc.failure.status
    failure = read_failure(exc, provider)
    return public_class(failure, deerflow_reading(exc)), failure.status


def _visible_reason(reason: Any) -> str:
    # Preserve the distinctions that change the next action in chat.
    return reason if reason in ("no_longer_offered", "rejected_request") else "did_not_answer"


def _visible_switch(change: Any) -> Any:
    if not isinstance(change, dict):
        return change
    return {key: _visible_reason(value) if key in ("reason", "default_reason") else value for key, value in change.items()}


def visible_model_record(record: dict | None) -> dict | None:
    if not record or not isinstance(record.get("stand_ins"), list):
        return record
    return {**record, "stand_ins": [_visible_switch(change) for change in record["stand_ins"]]}


def without_opaque_run_messages(event: Any) -> Any:
    """Omit SQL and JSONL string copies of messages from a root graph's outputs.

    An opaque rendering can include a memory lookup that even an administrator
    may not read. Only structured messages can go through the message filters.
    """
    if isinstance(event, dict) and event.get("event_type") == "run.end":
        content = event.get("content")
        if isinstance(content, dict) and isinstance(content.get("messages"), list):
            return {**event, "content": {**content, "messages": [msg for msg in content["messages"] if not isinstance(msg, str)]}}
    return event


def person_view_of_run_events(events: Iterable[Any], app_config: Any) -> list[Any]:
    """Run events as a session other than an administrator's reads them; the stored events are unchanged.

    A failed call's ``llm.error`` drops ``provider``, which says where the call was sent, and its
    ``model`` becomes the name of the row whose entries (its own and each key's, in *app_config*'s
    ``models``) call the model under that id, in place of the id itself; dropped too when no
    single row does. Its ``error_type``, the client's exception class, whose name can name a company,
    becomes ``ERROR_TYPE``; content that is not one of ``CLASSES`` (an older row stored the error's own
    text, which can quote the key) becomes ``did_not_answer``, the class the journal records for a
    failure it cannot read. One marked ``administrators_only`` (the call moved on to another of that
    model's keys) is left out: when that key answers, the reply is the model's own. A subagent's
    ``subagent.end`` keeps its error as ``person_view_of_subagent_error`` reads it, and a
    ``subagent.step`` that is DeerFlow's failed-call message (``_unclassified_step``) reads as the
    product's sentence. Messages embedded in events use the normal reader
    projection, even when the event is a snapshot of the final state.
    """
    names: dict[str, set[str]] = {}
    for entry in getattr(app_config, "models", None) or ():
        model, name = getattr(entry, "model", None), getattr(entry, "name", None)
        row = app_config.row_of(name) if isinstance(name, str) else None
        if isinstance(model, str) and isinstance(row, str):
            names.setdefault(model, set()).add(row)
    viewed = []
    for event in events:
        if isinstance(event, dict) and event.get("event_type") == "run.error":
            event = _person_view_of_run_error(event)
        kind, content = (event.get("event_type"), event.get("content")) if isinstance(event, dict) else (None, None)
        if kind == "llm.stand_in":
            event = {**event, "content": _visible_switch(content)}
        if kind == "run.end":
            event = without_opaque_run_messages(event)
        if kind == "subagent.end" and isinstance(content, dict) and content.get("error") is not None:
            event = {**event, "content": {**content, "error": person_view_of_subagent_error(content["error"], content.get("status"))}}
        if kind == "subagent.step" and _unclassified_step(content):
            event = {**event, "content": {**content, "text": UNANSWERED}}
        if isinstance(event, dict) and event.get("event_type") == "llm.error":
            event = {**event, "content": _visible_reason(content)}
            stored = event.get("metadata")
            if isinstance(stored, dict):
                if stored.get("administrators_only") is True:
                    continue
                metadata = {key: value for key, value in stored.items() if key not in {"provider", "model", "status_code", "class_from"}}
                if "error_type" in metadata:
                    metadata["error_type"] = ERROR_TYPE
                offered = names.get(stored.get("model")) if isinstance(stored.get("model"), str) else None
                if offered is not None and len(offered) == 1:
                    metadata["model"] = next(iter(offered))
                event["metadata"] = metadata
        # Trace rows can also contain message snapshots, including the
        # final state of a run. Apply the same view to filtered pages too.
        viewed.append(person_view_of_messages(event))
    return viewed


# What a person reads of a run's error that the model handler did not write.
RUN_FAILED = "run_failed"
RUN_FAILURE_TYPE = "run_failure"


def _person_view_of_run_error(event: dict) -> dict:
    """A ``run.error`` as a person reads it: the model handler's own row as written, any other by fixed words.

    The handler's row holds a class and the model its sentence names (``RUN_ERROR_TYPE``).
    Connection diagnostics collapse to the same outcome as a missing reply. Any
    other holds ``str(error)`` and the error's class: a model error an earlier release let escape
    the run kept the provider's words there, and an error of the code around a run still does.
    """
    stored = event.get("metadata")
    if isinstance(stored, dict) and stored.get("error_type") == RUN_ERROR_TYPE and event.get("content") in CLASSES:
        return {**event, "content": _visible_reason(event["content"])}
    return {**event, "content": RUN_FAILED, "metadata": {"error_type": RUN_FAILURE_TYPE}}


# DeerFlow's own handler wrote a failure it could not classify as this, then the error's text.
_UNCLASSIFIED_PREFIX = "LLM request failed:"
# What a failed call's message carried of the error itself: the client's class and its text.
_ERROR_OWN_FIELDS = frozenset({"error_detail", "error_type"})


def _public_failure_fields(extra: dict) -> dict:
    fields = {key: item for key, item in extra.items() if key not in _ERROR_OWN_FIELDS}
    if extra.get("error_type") == ERROR_TYPE:
        fields["error_type"] = ERROR_TYPE
    if "error_reason" in fields:
        fields["error_reason"] = _visible_reason(fields["error_reason"])
    return fields


def person_view_of_messages(value: Any, *, custom_event: bool = False, _attributed: bool = False) -> Any:
    """*value* (a message, a page of them, a state, wherever in it) as a person reads it; the stored rows are unchanged.

    A marked failure loses ``error_detail``. Only the fixed application marker survives in
    ``error_type``. An earlier release stored the error's own text, which can quote a masked
    key, and the client's class, which can name a company. Keep the mark and the
    user action, omitting diagnostic distinctions. A text of the form "LLM request failed: "
    and the error's text, becomes the sentence of a call that did not answer, as the product
    writes it now. A task's tool message for a subagent that did not complete, and the task
    tool's progress event for one, keep the subagent's error as ``person_view_of_subagent_error``
    reads it. Serialized messages, ``BaseMessage`` objects and the rows of a message page are
    read; anything else is returned as it is.
    """
    if isinstance(value, list):
        return [person_view_of_messages(item) for item in value]
    if not _attributed:
        value = person_view_of_message(value)
    if isinstance(value, dict):
        extra = value.get("additional_kwargs")
        if isinstance(extra, dict) and extra.get("deerflow_error_fallback") is True:
            kept = _public_failure_fields(extra)
            return {**value, "additional_kwargs": kept, "content": without_unclassified_text(value.get("content"))}
        if isinstance(extra, dict) and value.get("type") == "tool" and extra.get(_SUBAGENT_ERROR) is not None:
            return {**value, **_person_view_of_task_result(extra)}
        kind = value.get("type")
        if custom_event and kind == "llm.stand_in":
            value = _visible_switch(value)
        if custom_event and isinstance(kind, str) and kind in _TASK_EVENT_STATUS and value.get("error") is not None:
            value = {**value, "error": person_view_of_subagent_error(value["error"], _TASK_EVENT_STATUS[kind])}
        # The event projection has already attributed its immediate message.
        attributed = value.get("event_type") == "llm.ai.response"
        return {key: item if is_tool_input(value, key) else person_view_of_messages(item, _attributed=attributed and key == "content") for key, item in value.items()}
    extra = getattr(value, "additional_kwargs", None)
    if isinstance(extra, dict) and extra.get("deerflow_error_fallback") is True and hasattr(value, "model_copy"):
        kept = _public_failure_fields(extra)
        return value.model_copy(update={"additional_kwargs": kept, "content": without_unclassified_text(value.content)})
    if isinstance(extra, dict) and getattr(value, "type", None) == "tool" and extra.get(_SUBAGENT_ERROR) is not None and hasattr(value, "model_copy"):
        return value.model_copy(update=_person_view_of_task_result(extra))
    return value


# ``status_contract.SUBAGENT_ERROR_KEY``; the task tool's progress events of a subagent that did not complete.
_SUBAGENT_ERROR = "subagent_error"
_TASK_EVENT_STATUS = {"task_failed": "failed", "task_cancelled": "cancelled", "task_timed_out": "timed_out"}


def person_view_of_subagent_error(error: Any, status: Any = "failed") -> Any:
    """A subagent's *error* as a person reads it: a sentence the product writes for a failed call as
    written, any other text as the task tool's fixed words for *status* ("Task failed.").

    The error is the subagent's own: its failed call's message (DeerFlow's unclassified form, the
    provider's words in it, in an earlier release) or any other error's text, which the lead model
    reads as stored.
    """
    if error is None or is_sentence(error):
        return error
    from deerflow.subagents.status_contract import format_subagent_result_message

    return format_subagent_result_message(status if isinstance(status, str) else "failed", error=None)[1]


def _person_view_of_task_result(extra: dict) -> dict:
    """The content and ``additional_kwargs`` of a task's tool message, its error as a person reads it."""
    from deerflow.subagents.status_contract import SUBAGENT_ERROR_KEY, SUBAGENT_STATUS_KEY, SUBAGENT_STOP_REASON_KEY, format_subagent_result_message

    status = extra.get(SUBAGENT_STATUS_KEY)
    error = person_view_of_subagent_error(extra[SUBAGENT_ERROR_KEY], status)
    content, _ = format_subagent_result_message(status if isinstance(status, str) else "failed", error=error, stop_reason=extra.get(SUBAGENT_STOP_REASON_KEY))
    return {"additional_kwargs": {**extra, SUBAGENT_ERROR_KEY: error}, "content": content}


def _unclassified_step(step: Any) -> bool:
    """Whether a subagent's step is the message DeerFlow's handler wrote for a failed call it could not classify.

    A stored step lacks the failure flag. The diagnostic can span lines or be
    clipped. An exact leading quotation without tool calls is indistinguishable
    from a real failure, even when only one step is fetched.
    """
    if not isinstance(step, dict) or step.get("kind") != "ai" or step.get("tool_calls"):
        return False
    text = step.get("text")
    return isinstance(text, str) and text.startswith(_UNCLASSIFIED_PREFIX + " ")


def without_unclassified_text(content: Any) -> Any:
    """*content* of a message marked as a failed call's, DeerFlow's unclassified form read as the product's sentence."""
    if isinstance(content, str):
        return UNANSWERED if content.lstrip().startswith(_UNCLASSIFIED_PREFIX) else content
    if isinstance(content, list):
        # A text block in DeerFlow's unclassified form; other blocks are the model's own.
        return [{**block, "text": UNANSWERED} if isinstance(block, dict) and isinstance(block.get("text"), str) and block["text"].lstrip().startswith(_UNCLASSIFIED_PREFIX) else block for block in content]
    return content


def model_call_failed_in(exc: BaseException) -> ModelCallFailed | None:
    """The product handler's error for a failed call, if *exc* is or wraps one."""
    return next((error for error in _chain(exc) if isinstance(error, ModelCallFailed)), None)


def is_provider_failure(failure: Failure) -> bool:
    """Whether a model provider answered or fell silent, as opposed to an error of the code around the call.

    A code and a message are read only from a model provider's answer (``_code``, ``_message``).
    """
    return failure.status is not None or failure.silent or bool(failure.code) or bool(failure.message)


def silence_alone(failure: Failure) -> bool:
    """Whether a failure was read as silence and nothing else: no status, code or words.

    Silence is known by the error's type, whose name an error of the code
    around the call can share (a database pool's ``TimeoutError``, say), so
    such a failure is logged with its type and frames too.
    """
    return failure.silent and failure.status is None and not failure.code and not failure.message


def provider_answer_in(exc: BaseException) -> BaseException | None:
    """The first model provider's answer anywhere a traceback of *exc* would print, for its status and code."""
    return _search_traceback(exc)[0]


def log_line_for(exc: BaseException) -> tuple[str, BaseException | None]:
    """For an error of the code around a call: what to log beside it, and the error whose traceback may be logged.

    A failure is classed by the error and its direct cause alone (``_read``),
    but a traceback prints every cause, every error handled when another was
    raised, and the members of an exception group. When a model provider's
    answer is among them, no traceback is logged, as it would print that
    answer's text: its status and code are told instead, and ``traceback_for``
    gives the frames alone.
    """
    within, complete = _search_traceback(exc)
    if within is not None:
        return f"{type(exc).__name__}, over a model provider's error: {describe(read_failure(within, None))}", None
    if not complete:
        return f"{type(exc).__name__}, traceback withheld: too many errors inside it to look through", None
    return type(exc).__name__, exc


def traceback_for(exc: BaseException, printable: BaseException | None, *secrets: str | None) -> str:
    """The traceback of an error of the code around a call, as text to log after ``log_line_for``'s words.

    With *printable*, its whole traceback, with each of *secrets* and any masked key removed: a client
    can raise an error of its own that quotes the answer, key included (a ``ValueError`` of the error
    object an HTTP 200 carried, say). Without, only the frames where *exc* was
    raised, with no error's text, so the bug can still be found. Both are scrubbed, as a frame
    prints its source line.
    """
    if printable is None:
        frames = "Traceback (most recent call last), the errors' text withheld:\n" + "".join(tracebacks.format_tb(exc.__traceback__))
        return scrub(frames, *secrets).rstrip()
    return scrub("".join(tracebacks.format_exception(printable)), *secrets).rstrip()


def _search_traceback(exc: BaseException) -> tuple[BaseException | None, bool]:
    """The first model provider's answer a traceback of *exc* would print, and whether every error in it was looked at."""
    pending: list[BaseException] = [exc]
    seen: set[int] = set()
    while pending:
        error = pending.pop()
        if id(error) in seen:
            continue
        if len(seen) >= _TRACEBACK_ERRORS:
            return None, False
        seen.add(id(error))
        if _answers(error):
            return error, True
        if isinstance(error, BaseExceptionGroup):
            pending.extend(error.exceptions)
        if error.__cause__ is not None:
            pending.append(error.__cause__)
        if error.__context__ is not None:
            pending.append(error.__context__)
    return None, True


def log_failed_call(log: logging.Logger, level: int, what: str, exc: BaseException, *args: object, traceback: bool = True) -> None:
    """Log a failed call made outside the handler: its status and code, never its text, nor a traceback holding it.

    *what* is a format string for *args*. For an error of the code around the
    call, its type is logged, with its traceback unless *traceback* is false;
    when a model provider's answer is inside it (``log_line_for``), the frames
    alone. So is a failure read as silence alone (``silence_alone``), after its
    status. The traceback is text in the line, never ``exc_info``, so a masked
    key inside it is removed (``traceback_for``). A call that was never sent
    (``models.unanswered.ModelUnanswered``) is one line with its class.
    """
    if getattr(exc, "sent", True) is False:
        log.log(level, f"{what} (%s)", *args, f"{type(exc).__name__}: {exc}")
        return
    failure = read_failure(exc, None)
    if silence_alone(failure):
        told, printable = f"{describe(failure)}, {type(exc).__name__}", None
    elif is_provider_failure(failure):
        log.log(level, f"{what} (%s)", *args, describe(failure))
        return
    else:
        told, printable = log_line_for(exc)
    if not traceback:
        log.log(level, f"{what} (%s)", *args, told)
    else:
        # The traceback is an argument, never part of the format: its source lines can hold a ``%``.
        log.log(level, f"{what} (%s)\n%s", *args, told, traceback_for(exc, printable))


def _status_text(failure: Failure) -> str:
    if failure.status is not None:
        return f"HTTP {failure.status}"
    return "no answer" if failure.silent else "no HTTP status"


def _chain(exc: BaseException):
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen and len(seen) < _CHAIN:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def _read(exc: BaseException) -> tuple[BaseException, ...]:
    """The errors a failure is read from: *exc* and its direct cause.

    DeerFlow reads the outer error alone. Its direct cause is read too, for a
    client that wraps the provider's answer in an error raised from it; an
    error merely raised while another was handled (``__context__``) is not.
    """
    cause = exc.__cause__
    return (exc,) if cause is None or cause is exc else (exc, cause)


def _provider_error(exc: BaseException) -> BaseException:
    """The error that carries the model provider's answer, else *exc* itself."""
    for error in _read(exc):
        if _answers(error):
            return error
    return exc


def _answers(error: BaseException) -> bool:
    """Whether *error* carries a model provider's answer: a status, or a body of its own."""
    return _status(error) is not None or _carried_body(error) is not None


def _integer(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _status(error: BaseException) -> int | None:
    for name in ("status_code", "status"):
        if (value := _integer(getattr(error, name, None))) is not None:
            return value
    response = getattr(error, "response", None)
    # ``status`` is an aiohttp response's, which some clients use for their async calls.
    for name in ("status_code", "status"):
        if (value := _integer(getattr(response, name, None))) is not None:
            return value
    # A client error that keeps the status as an integer ``code``, beside the body it parsed.
    code = _integer(getattr(error, "code", None))
    return code if code is not None and 400 <= code <= 599 and _carried_body(error) is not None else None


def _carried_body(error: BaseException) -> dict | None:
    """The body an error carries itself, read without its response.

    Its ``body``, of which some clients keep only the ``error`` object; a
    ``details`` dict in a provider body's shape; or the one dict a client
    raised a ``ValueError`` of, as for an HTTP 200 carrying an error object.
    """
    body = getattr(error, "body", None)
    if isinstance(body, dict):
        return body if "error" in body else {"error": body}
    details = getattr(error, "details", None)
    if isinstance(details, dict) and isinstance(details.get("error"), dict):
        return details
    if isinstance(error, ValueError) and len(error.args) == 1 and isinstance(error.args[0], dict):
        carried = error.args[0]
        return carried if "error" in carried else {"error": carried}
    return None


def _body(error: BaseException) -> dict | None:
    """The whole body the model provider sent, which is where a sign looks."""
    reader = getattr(getattr(error, "response", None), "json", None)
    parsed = None
    # An async response reads its body with a coroutine, which nothing here could await: the
    # body the error carries is read instead.
    if callable(reader) and not inspect.iscoroutinefunction(reader):
        try:
            parsed = reader()
        except Exception:
            parsed = None
        if inspect.iscoroutine(parsed):
            parsed.close()
            parsed = None
    if isinstance(parsed, dict):
        return parsed
    return _carried_body(error)


def _message(body: dict | None) -> str:
    if not isinstance(body, dict):
        return ""
    error = body.get("error")
    for holder in (error, body):
        if isinstance(holder, dict) and isinstance(holder.get("message"), str):
            return holder["message"]
    return error if isinstance(error, str) else ""


def _code(error: BaseException, body: dict | None) -> str | None:
    """The code of a model provider's answer: from its body, else from the error that carries it.

    An error with no status and no body carries no answer, so its own ``code`` is not one: every
    SQLAlchemy error has a code, and a database error around the call must keep its type and traceback.
    """
    if body is None and _status(error) is None:
        return None
    inner = body.get("error") if isinstance(body, dict) else None
    for holder in (inner, body):
        if isinstance(holder, dict):
            for name in ("code", "type"):
                value = holder.get(name)
                if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value).strip():
                    return str(value).strip()
    value = getattr(error, "code", None)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _timed_out(exc: BaseException) -> bool:
    for error in _read(exc):
        if isinstance(error, (TimeoutError, httpx.TimeoutException)):
            return True
        if any("Timeout" in kind.__name__ for kind in type(error).__mro__):
            return True
    return False


@lru_cache(maxsize=1)
def _release_catalogue() -> Mapping[str, Provider]:
    from deerflow.config.model_provider_catalog import load_providers

    return load_providers(None).providers


@lru_cache(maxsize=1)
def _deerflow_reader():
    from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware

    # Its reading needs none of the handler's settings.
    return object.__new__(LLMErrorHandlingMiddleware)
