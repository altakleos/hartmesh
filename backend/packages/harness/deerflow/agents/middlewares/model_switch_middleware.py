"""The product's model handler: DeerFlow's, reading each failed call by its model provider's signs.

``ModelSwitchMiddleware`` is ``LLMErrorHandlingMiddleware`` with the methods
its two call loops call overridden, and neither loop copied, so a sync of
DeerFlow's file keeps its loops:

- ``_bounded_model_call_sync`` / ``_bounded_model_call`` match each failed
  call against its model provider's entry (``deerflow.models.call_failures``),
  log one line scrubbed of the call's key, and raise ``ModelCallFailed`` in
  place of the client's error;
- ``_classify_error`` gives a sign a reason that moves straight to the next
  entry, and an unsigned refusal a reason that ends the call. A
  rejection (400, 413, 422) is the asked model's and ends the call when an
  asked row's key at that row's listed provider made it; any other entry's
  rejection, a different company's key joined by ``same_as`` included,
  asks the next;
- ``_max_attempts_for`` keeps DeerFlow's attempts for the original error;
- ``_can_fallback`` lets those reasons switch;
- the fallback notices emit nothing: an answer through a row's other key is
  the row's answer;
- every failed message says one of three sentences and carries a public
  class, never the model provider's words.

``wrap_model_call`` / ``awrap_model_call`` only open a record of what one call
meets along its line (``_Line``), which picks a stand-in rejection's sentence,
then run DeerFlow's loop.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from langchain.agents.middleware.types import ModelCallResult, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage
from langgraph.errors import GraphBubbleUp

from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware, _extract_status_code
from deerflow.config.app_config import AppConfig
from deerflow.models.call_failures import (
    CALLED_PROVIDER,
    CLASSES,
    ERROR_MODEL_KEY,
    ERROR_TYPE,
    REJECTED_STATUSES,
    UNANSWERED,
    ModelCallFailed,
    describe,
    headers_of,
    is_provider_failure,
    log_line_for,
    provider_named,
    public_class,
    read_failure,
    refused_by_status,
    row_facts,
    row_provider,
    secrets_of,
    sentence,
    silence_alone,
    traceback_for,
)
from deerflow.models.response_errors import EmptyModelResponseError

logger = logging.getLogger(__name__)

# A sign says the key or the model cannot answer: the next entry is asked without DeerFlow's retries.
_SWITCH_AT_ONCE = frozenset({"limit_reached", "key_refused", "no_longer_offered"})
_REJECTED_BY_STAND_IN = "rejected_by_stand_in"
# An unsigned refusal: the next entry may share the refused key, so the call ends there.
_REFUSED_NO_SIGN = "refused_no_sign"
_SWITCHES = frozenset({"transient", "burst_rate", "empty_response", *_SWITCH_AT_ONCE, _REJECTED_BY_STAND_IN})


@dataclass
class _Line:
    """What the call in progress has met along its line of entries.

    A stand-in's rejection names its model only when every place before it in
    the line was asked in this call and rejected too: then the first
    rejection's sentence is told. Once a place failed otherwise (no answer, a
    sign, a refusal, an empty answer), or was passed over (its breaker open,
    or a stand-in the run had already moved to), no model could answer, and
    the message carries the class of the asked model's own last failure: what
    the line moved on from, or ``did_not_answer`` when the line holds none.
    """

    # The model the first rejection came from, once one did: the rejection told when every place rejected.
    first: str | None = None
    rejected: bool = False
    otherwise: bool = False
    # The position last read; the asked entry is -1, so a first read past it shows a place passed over.
    last: int = -2
    asked: str | None = None


_LINE: ContextVar[_Line | None] = ContextVar("model_switch_line", default=None)


class ModelSwitchMiddleware(LLMErrorHandlingMiddleware):
    """DeerFlow's model handler, reading failed calls by signs and telling people one of three sentences."""

    def __init__(self, *, app_config: AppConfig, primary_model_name: str | None = None, fallback_models: Sequence[Any] = (), asked_model: str | None = None, **kwargs: Any) -> None:
        super().__init__(app_config=app_config, primary_model_name=primary_model_name, fallback_models=fallback_models, **kwargs)
        # The row the run asked for, named in a sentence. Kept apart from ``primary_model_name``,
        # which DeerFlow reads for its breaker and for the fallback chain alone.
        self.asked_model = asked_model or primary_model_name
        self._switch_app_config = app_config
        # For each entry this handler can call: its model provider, the name a person knows its row by, and its row.
        names = [self.asked_model, *(getattr(fallback, "name", None) for fallback in self.fallback_models)]
        self._switch_rows = {name: row_facts(app_config, name) for name in names if isinstance(name, str) and name}
        # Each row's listed provider, read when a call through the row fails.
        self._switch_owners: dict[str, str | None] = {}

    def ask(self, model: str) -> None:
        """Name the row the run asked for, when its builder was not told it.

        DeerFlow's lead agent tells the builder its model only with a chain;
        the product's lead agent names it here after building, so DeerFlow's
        builder keeps its arguments.
        """
        self.asked_model = model
        if model not in self._switch_rows:
            self._switch_rows[model] = row_facts(self._switch_app_config, model)

    # --- One call ------------------------------------------------------------

    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelCallResult:
        token = _LINE.set(_Line())
        try:
            return super().wrap_model_call(request, handler)
        finally:
            _LINE.reset(token)

    async def awrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelCallResult:
        token = _LINE.set(_Line())
        try:
            return await super().awrap_model_call(request, handler)
        finally:
            _LINE.reset(token)

    def _bounded_model_call_sync(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
        # The run's journal reads a failed attempt by the called entry's signs.
        token = CALLED_PROVIDER.set(self._switch_row(self._switch_called(request)[1])[0])
        try:
            return super()._bounded_model_call_sync(request, handler)
        except GraphBubbleUp:
            raise
        except Exception as exc:
            failed = self._switch_read(request, exc)
        finally:
            CALLED_PROVIDER.reset(token)
        # Raised outside the except block, so the client's error is neither its cause nor its context;
        # from None, so no error a caller is handling (another provider's answer, say) prints with it.
        raise failed from None

    async def _bounded_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse:
        token = CALLED_PROVIDER.set(self._switch_row(self._switch_called(request)[1])[0])
        try:
            return await super()._bounded_model_call(request, handler)
        except GraphBubbleUp:
            raise
        except Exception as exc:
            failed = self._switch_read(request, exc)
        finally:
            CALLED_PROVIDER.reset(token)
        raise failed from None

    # --- What DeerFlow's loops decide with ---------------------------------------

    def _classify_error(self, exc: BaseException) -> tuple[bool, str]:
        if not isinstance(exc, ModelCallFailed):
            # Raised by DeerFlow's loop itself, such as an empty answer: a place that failed otherwise.
            if (line := _LINE.get()) is not None:
                line.otherwise = True
            return super()._classify_error(exc)
        failure = exc.failure
        if failure.sign in _SWITCH_AT_ONCE:
            return False, failure.sign
        if failure.status in REJECTED_STATUSES:
            return False, "rejected_request" if exc.asked else _REJECTED_BY_STAND_IN
        retriable, reason = exc.deerflow
        if not retriable and (reason in {"auth", "quota"} or refused_by_status(failure, reason)):
            return False, _REFUSED_NO_SIGN
        return retriable, reason

    def _max_attempts_for(self, exc: BaseException, reason: str = "transient") -> int:
        if isinstance(exc, ModelCallFailed):
            # DeerFlow's budget for the client's own error, read before it was dropped.
            return exc.attempts
        return super()._max_attempts_for(exc, reason)

    @staticmethod
    def _can_fallback(reason: str) -> bool:
        return reason in _SWITCHES

    def _emit_fallback_event(self, request: ModelRequest, to_model: str, reason: str, *, from_model: str | None = None) -> None:
        return None

    async def _aemit_fallback_event(self, request: ModelRequest, to_model: str, reason: str, *, from_model: str | None = None) -> None:
        return None

    # --- What a person reads --------------------------------------------------

    def _build_circuit_breaker_message(self) -> str:
        return UNANSWERED

    def _build_user_fallback_message(self, exc: BaseException, reason: str) -> AIMessage:
        if isinstance(exc, ModelCallFailed):
            cls, named, text = exc.told_class, exc.told_model, exc.sentence
        else:
            # Raised by DeerFlow's loop itself, such as an empty answer: no model provider spoke.
            retriable, _ = super()._classify_error(exc)
            cls = public_class(read_failure(exc, None), (retriable, reason))
            named = self._switch_display_name(self.asked_model) if cls == "rejected_request" else None
            cls = cls if named or cls != "rejected_request" else "did_not_answer"
            text = sentence(cls, named)
        message = self._build_error_fallback_message(
            text,
            error_type=ERROR_TYPE,
            reason=cls,
            detail=text,
            response_message=exc.response_message if isinstance(exc, EmptyModelResponseError) else None,
        )
        if named:
            # The model the sentence names, for readers that tell it in their own words (a chat app).
            message.additional_kwargs[ERROR_MODEL_KEY] = named
        return message

    def _build_error_fallback_message(self, content: str, *, error_type: str, reason: str, detail: str, response_message: AIMessage | None = None) -> AIMessage:
        if reason not in CLASSES:
            # DeerFlow's own paths, such as an open circuit: the model did not answer.
            reason, content = "did_not_answer", UNANSWERED
        return super()._build_error_fallback_message(content, error_type=ERROR_TYPE, reason=reason, detail=content, response_message=response_message)

    # --- The product's own ----------------------------------------------------

    def _switch_read(self, request: ModelRequest, exc: BaseException) -> ModelCallFailed:
        """Read one failed call, log it once without the key, and return the error raised in its place."""
        called = getattr(request, "model", None)
        position, entry = self._switch_called(request)
        asked_entry = self.asked_model or self.primary_model_name
        provider_id, model, row = self._switch_row(entry)
        # Only the asked row's entries whose key is at the row's listed provider make the asked model's
        # call, whose rejection ends the message. ``same_as`` can join a different company's key to the
        # row; that company's rules for a message are its own, so its call is a stand-in's wherever it
        # comes in the line.
        if row is None:
            asked = position is None
        else:
            asked = row == self._switch_row(asked_entry)[2] and provider_id == self._switch_own_provider(row)
        secrets = secrets_of(called)
        failure = read_failure(exc, provider_named(provider_id), secrets=secrets)
        deerflow = super()._classify_error(exc)
        left = len(self.fallback_models) > (0 if position is None else position + 1)
        if is_provider_failure(failure):
            told, frames = describe(failure), ""
            if silence_alone(failure):
                # Silence is read from the type's name, which an error of the code around the call can
                # share: its type and frames are logged too, without any error's text.
                told, frames = f"{told}, {type(exc).__name__}", "\n" + traceback_for(exc, None, *secrets)
            logger.warning(
                "Model call to %s failed (%s; stand-in left: %s). The model provider said: %s%s",
                entry or "the model asked",
                told,
                "yes" if left else "no",
                failure.message or "nothing",
                frames,
            )
        else:
            # No status, no body, no silence: an error of the code around the call. Its traceback is
            # logged as text with the call's key removed, or its frames alone when a provider's answer
            # is inside it, whose text the traceback would print. The text is an argument, never part
            # of the format: its source lines can hold a ``%``.
            told, printable = log_line_for(exc)
            logger.warning(
                "Model call to %s failed (%s; stand-in left: %s)\n%s",
                entry or "the model asked",
                told,
                "yes" if left else "no",
                traceback_for(exc, printable, *secrets),
            )
        told = self._switch_told(position, asked, public_class(failure, deerflow), model)
        return ModelCallFailed(
            entry=entry,
            asked=asked,
            model=model,
            failure=failure,
            deerflow=deerflow,
            attempts=super()._max_attempts_for(exc, deerflow[1]),
            # DeerFlow reads its retry wait and its shared 429 wait from these, as from the client's error.
            headers=headers_of(exc),
            status_code=_extract_status_code(exc),
            stand_in_left=left,
            told=told,
        )

    @staticmethod
    def _switch_told(position: int | None, asked: bool, cls: str, model: str | None) -> tuple[str, str | None] | None:
        """The class and the model this failure's message tells in place of its own, or None to tell its own.

        Both follow what the call's line met before this failure.
        """
        line = _LINE.get()
        if line is None:
            return None
        place = -1 if position is None else position
        if place > line.last + 1:
            line.otherwise = True
        line.last = place
        if cls != "rejected_request":
            line.otherwise = True
            if asked:
                line.asked = cls
            return None
        if asked:
            # The asked model's own rejection names it, whatever came before.
            return None
        if not line.rejected:
            line.rejected, line.first = True, model
        if line.otherwise:
            # No model can answer: a rejection's class would say the message was at fault.
            return line.asked or "did_not_answer", None
        return "rejected_request", line.first

    def _switch_called(self, request: ModelRequest) -> tuple[int | None, str | None]:
        """The stand-in a request calls (its position) and the entry, else no position and the entry asked.

        The call is known by its model: DeerFlow rebinds the request to a stand-in's own model object.
        """
        called = getattr(request, "model", None)
        position = next((index for index, fallback in enumerate(self.fallback_models) if called is getattr(fallback, "model", None)), None)
        if position is None:
            return None, self.asked_model or self.primary_model_name
        return position, getattr(self.fallback_models[position], "name", None)

    def _switch_row(self, entry: str | None) -> tuple[str | None, str | None, str | None]:
        """The model provider an entry names, its row's display name, and its row."""
        if not entry:
            return None, None, None
        return self._switch_rows.get(entry, (None, entry, entry))

    def _switch_own_provider(self, row: str) -> str | None:
        """The row's listed provider (``row_provider``), read once per row."""
        if row not in self._switch_owners:
            self._switch_owners[row] = row_provider(self._switch_app_config, row)
        return self._switch_owners[row]

    def _switch_display_name(self, entry: str | None) -> str | None:
        """The display name of the row an entry belongs to, or the row's name."""
        return self._switch_row(entry)[1]
