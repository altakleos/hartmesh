"""The product's model handler: DeerFlow's, reading each failed call by its model provider's signs.

``ModelSwitchMiddleware`` is ``LLMErrorHandlingMiddleware`` with the methods
its two call loops call overridden, and neither loop copied, so a sync of
DeerFlow's file keeps its loops:

- ``_bounded_model_call_sync`` / ``_bounded_model_call`` match each failed
  call against its model provider's entry (``deerflow.models.call_failures``),
  log one line scrubbed of the call's key, and raise ``ModelCallFailed`` in
  place of the client's error. A place ruled out by the run's findings is
  not called. At an address that went silent, and while a place is left
  after it, a call has ``FIRST_PIECE_SECONDS`` from its pacing slot to send a
  piece with content (``_FirstPiece``); without one it is cut off, and after
  it the row's own time limit is the only one;
- ``_classify_error`` gives a sign a reason that moves straight to the next
  entry, and an unsigned refusal a reason that ends the call. A
  rejection (400, 413, 422) is the asked model's and ends the call when an
  asked row's key at that row's listed provider made it; any other entry's
  rejection, a different company's key joined by ``same_as`` included,
  asks the next;
- ``_max_attempts_for`` keeps DeerFlow's attempts for the original error,
  fewer when another place is left to ask (see ``_switch_attempts``);
- ``_build_retry_delay_ms`` waits at most ``LAST_WAIT_MS`` when nothing else can answer;
- ``_can_fallback`` lets those reasons switch;
- ``_activate_next_fallback`` counts the place that last failed and passes
  over those the findings rule out;
- DeerFlow's fallback notices emit nothing. When another model answered, the
  product's own event (``LLM_STAND_IN_EVENT``) names both models by the names
  people know, why, and the id of the reply's message;
  an answer through a row's other key is the row's answer and tells nothing;
- every failed message says one of three sentences and carries a public
  class, never the model provider's words.

``wrap_model_call`` / ``awrap_model_call`` omit saved failure notices from
model prompts and open a record of what one call
meets along its line (``_Line``), which picks a stand-in rejection's sentence,
and keep the place that answered where the hooks can find it, keep the run's
findings from being dropped while the call lasts, run DeerFlow's loop, then
emit the event.

What a run found (``deerflow.models.run_findings``) lasts the whole run, its
subagents included, and is released by the worker when the run ends.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import threading
import uuid
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from langchain.agents.middleware.types import ModelCallResult, ModelRequest, ModelResponse
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, BaseCallbackHandler, BaseCallbackManager
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables.config import var_child_runnable_config
from langgraph.errors import GraphBubbleUp

from deerflow.agents.memory.lookups import run_lookups
from deerflow.agents.middlewares.context_window import provider_token_counts
from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware, _extract_error_code, _extract_error_detail, _extract_retry_after_ms, _extract_status_code, _is_transport_error
from deerflow.agents.middlewares.model_content_compatibility_middleware import PICTURES_LEFT_OUT
from deerflow.agents.middlewares.model_response import last_ai_message
from deerflow.config import key_states
from deerflow.config.app_config import AppConfig
from deerflow.config.company_keys import KeyRef
from deerflow.config.key_states import STATE_OF_CLASS, CheckTarget
from deerflow.models import answer_caption
from deerflow.models.call_failures import (
    CALLED_PROVIDER,
    CALLED_ROW,
    CLASSES,
    ERROR_MODEL_KEY,
    ERROR_TYPE,
    REJECTED_STATUSES,
    SAME_MODEL_NEXT,
    UNANSWERED,
    Failure,
    ModelCallFailed,
    describe,
    headers_of,
    is_provider_failure,
    log_line_for,
    provider_named,
    public_class,
    read_failure,
    refused_without_sign,
    row_facts,
    row_provider,
    secrets_of,
    sentence,
    silence_alone,
    traceback_for,
)
from deerflow.models.request_admission import RequestAdmission, slot_taken
from deerflow.models.response_errors import EmptyModelResponseError
from deerflow.models.run_findings import RunFindings, findings_for, reading, was_released
from deerflow.models.unanswered import ModelUnanswered, unanswered_model
from deerflow.runtime.events.catalog import LLM_STAND_IN_EVENT
from deerflow.subagents.provider_failures import ProviderFailure, ProviderObservation, classify_provider_failure
from deerflow.utils.custom_events import aemit_custom_event, emit_custom_event
from deerflow.utils.messages import is_failure_notice

logger = logging.getLogger(__name__)

# A sign says the key or the model cannot answer: the next entry is asked without DeerFlow's retries.
_SWITCH_AT_ONCE = frozenset({"limit_reached", "key_refused", "no_longer_offered"})
_REJECTED_BY_STAND_IN = "rejected_by_stand_in"
# An unsigned refusal: the next entry may share the refused key, so the call ends there.
_REFUSED_NO_SIGN = "refused_no_sign"
# A call never made: its key, or its model through the key, is in a state (``models.unanswered``).
_NOT_SENT = "not_sent"
_SWITCHES = frozenset({"transient", "burst_rate", "empty_response", *_SWITCH_AT_ONCE, _REJECTED_BY_STAND_IN, _NOT_SENT})
# DeerFlow's reasons for a call that brought no answer back.
_NOT_ANSWERED = frozenset({"transient", "burst_rate", "empty_response"})

# Once an address went silent, a later call there with a place behind it is cut off unless a piece
# with content (text, reasoning or a tool call) comes within this many seconds of its pacing slot.
FIRST_PIECE_SECONDS = 30.0
# With another place left, a model that asks to be waited for longer than this is not waited for.
LONG_WAIT_MS = 10_000
# With no place left, DeerFlow's wait before trying again is at most this.
LAST_WAIT_MS = 30_000
# How many rows an address may lose to no answer before each further row there is tried once.
CROWDED_ADDRESS = 2
# Sync calls cut off but still running in their threads: past this many, sync calls are not watched.
MAX_CUT_SYNC_CALLS = 4
# The most characters of a choice not offered that an event names (admission refuses longer ones).
MAX_ASKED = 255


@dataclass
class _Line:
    """What the call in progress has met along its line of entries.

    A stand-in's rejection names its model only when every place before it in
    the line was asked in this call and rejected too: then the first
    rejection's sentence is told. Once a place failed otherwise (no answer, a
    sign, a refusal, an empty answer), or was passed over (its breaker open,
    or a stand-in the run had already moved to), no model could answer, and
    the message carries the class of the asked model's own last failure: what
    the line moved on from; when the line holds none, what the asked model
    left the run with in an earlier call; else ``did_not_answer``.
    """

    # The model the first rejection came from, once one did: the rejection told when every place rejected.
    first: str | None = None
    rejected: bool = False
    otherwise: bool = False
    # The position last read; the asked entry is -1, so a first read past it shows a place passed over.
    last: int = -2
    asked: str | None = None
    current_failure: ProviderFailure | None = None
    asked_failure: ProviderFailure | None = None
    observation: ProviderObservation | None = None


_LINE: ContextVar[_Line | None] = ContextVar("model_switch_line", default=None)
# The places whose call returned in the call in progress (position, entry), the last one the answer given.
_ANSWERED: ContextVar[list[tuple[int | None, str | None]] | None] = ContextVar("model_switch_answered", default=None)
# The place whose call failed last in the call in progress, its row and its entry, taken once by
# ``_activate_next_fallback``: DeerFlow also moves past stand-ins whose circuit is open, which were never called.
_LAST_FAILED: ContextVar[list[tuple[_Place, str, str]] | None] = ContextVar("model_switch_last_failed", default=None)
# What the call in progress found, for a run with no run id and a context that cannot hold it.
_CALL_FINDINGS: ContextVar[RunFindings | None] = ContextVar("model_switch_call_findings", default=None)
# Sync calls cut off whose threads still run; guarded by ``_CUT_LOCK``.
_cut_sync_calls = 0
_CUT_LOCK = threading.Lock()


@dataclass(frozen=True)
class _Place:
    """What the run's findings are kept by, for one entry the handler may call."""

    key: Any
    address: str
    model: str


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
        # And the key it calls through, its address and its model, for what the run finds.
        self._switch_places = {name: _place_of(app_config, name) for name in self._switch_rows}
        self._direct_findings = RunFindings()
        # While a state applies: the line the asked row has with no state, which identifies the run in its place.
        self._switch_identity = getattr(fallback_models, "identity", None)
        # The run's choice that is not offered, and the name a person knows it by (``not_offered``).
        self._switch_not_offered: tuple[str, str | None] | None = None

    def release_policy_parameters(self) -> dict[str, object]:
        parameters = super().release_policy_parameters()
        if self._switch_identity is not None:
            # States reshape the line in force; the fingerprint keeps the stateless chain.
            parameters.pop("fallback_chain", None)
            if self._switch_identity:
                parameters["fallback_chain"] = [self._fallback_policy_entry(fallback) for fallback in self._switch_identity]
        return parameters

    def ask(self, model: str) -> None:
        """Name the row the run asked for, when its builder was not told it.

        DeerFlow's lead agent tells the builder its model only with a chain;
        the product's lead agent names it here after building, so DeerFlow's
        builder keeps its arguments.
        """
        self.asked_model = model
        if model not in self._switch_rows:
            self._switch_rows[model] = row_facts(self._switch_app_config, model)
            self._switch_places[model] = _place_of(self._switch_app_config, model)

    def not_offered(self, name: str) -> None:
        """The run chose *name*, which is not offered: the asked row (``ask``) answers for it, and every answer says so.

        Prefer the configuration label. A retired choice can recover its
        label from an earlier successful call at admission.
        """
        name = name[:MAX_ASKED]
        shown = next((info.display_name or info.name for info in self._switch_app_config.row_infos() if info.name == name), None)
        self._switch_not_offered = (name, shown)

    # --- One call ------------------------------------------------------------

    @staticmethod
    def _switch_prompt(request: ModelRequest) -> ModelRequest:
        history = getattr(request, "messages", None)
        if history and any(is_failure_notice(m) for m in history):
            return request.override(messages=[m for m in history if not is_failure_notice(m)])
        return request

    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelCallResult:
        answered: list[tuple[int | None, str | None]] = []
        pictures = [False]
        with self._switch_call(request, answered, pictures):
            result = super().wrap_model_call(self._switch_prompt(request), handler)
        payload = self._switch_stand_in_event(request, result, answered[-1] if answered else None, pictures_left_out=pictures[0])
        if payload is not None:
            try:
                from langgraph.config import get_stream_writer

                emit_custom_event(payload, writer=get_stream_writer())
            except GraphBubbleUp:
                raise
            except Exception:
                logger.debug("Could not emit the event that another model answered", exc_info=True)
        return result

    async def awrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelCallResult:
        answered: list[tuple[int | None, str | None]] = []
        pictures = [False]
        with self._switch_call(request, answered, pictures):
            result = await super().awrap_model_call(self._switch_prompt(request), handler)
        payload = self._switch_stand_in_event(request, result, answered[-1] if answered else None, pictures_left_out=pictures[0])
        if payload is not None:
            try:
                from langgraph.config import get_stream_writer

                await aemit_custom_event(payload, writer=get_stream_writer())
            except GraphBubbleUp:
                raise
            except Exception:
                logger.debug("Could not emit the event that another model answered", exc_info=True)
        return result

    @contextmanager
    def _switch_call(self, request: ModelRequest, answered: list[tuple[int | None, str | None]], pictures: list[bool]) -> Iterator[None]:
        """What one model call keeps for its hooks, the run's findings pinned while it lasts."""
        line = _Line()
        context = getattr(getattr(request, "runtime", None), "context", None)
        observation = getattr(context, "_provider_observation", None)
        if isinstance(observation, ProviderObservation):
            observation.begin_call()
            line.observation = observation
        tokens = (
            (answer_caption.streamed, answer_caption.streamed.set(None if self._switch_subagent(request) else set())),
            (_LINE, _LINE.set(line)),
            (_ANSWERED, _ANSWERED.set(answered)),
            (PICTURES_LEFT_OUT, PICTURES_LEFT_OUT.set(pictures)),
            (_LAST_FAILED, _LAST_FAILED.set([])),
            (_CALL_FINDINGS, _CALL_FINDINGS.set(RunFindings())),
        )
        try:
            with reading(self._switch_run_id(request)):
                if not self._switch_subagent(request):
                    name, label = self._switch_requested(request)
                    if name:
                        self._switch_findings(request).requested(name, label)
                yield
        finally:
            for var, token in reversed(tokens):
                var.reset(token)

    def _bounded_model_call_sync(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
        passed = self._switch_passed_over(request)
        if passed is not None:
            raise passed from None
        if self._switch_watched(request, async_api=False):
            # The clock starts inside DeerFlow's admission and after the pacing slot: neither wait is silence.
            handler = _first_piece_sync(handler, FIRST_PIECE_SECONDS)
        # The run's journal reads a failed attempt by the called entry's signs, and whom to show it.
        provider, display, row = self._switch_row(self._switch_called(request)[1])
        token = CALLED_PROVIDER.set(provider)
        choice = CALLED_ROW.set((row, display) if row and display else None)
        same = SAME_MODEL_NEXT.set(self._switch_same_model_next(request))
        try:
            response = super()._bounded_model_call_sync(request, handler)
        except GraphBubbleUp:
            raise
        except Exception as exc:
            failed = self._switch_read(request, exc)
        else:
            self._switch_answered(request)
            return response
        finally:
            SAME_MODEL_NEXT.reset(same)
            CALLED_ROW.reset(choice)
            CALLED_PROVIDER.reset(token)
        # Raised outside the except block, so the client's error is neither its cause nor its context;
        # from None, so no error a caller is handling (another provider's answer, say) prints with it.
        raise failed from None

    async def _bounded_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse:
        passed = self._switch_passed_over(request)
        if passed is not None:
            raise passed from None
        if self._switch_watched(request, async_api=True):
            handler = _first_piece_async(handler, FIRST_PIECE_SECONDS)
        provider, display, row = self._switch_row(self._switch_called(request)[1])
        token = CALLED_PROVIDER.set(provider)
        choice = CALLED_ROW.set((row, display) if row and display else None)
        same = SAME_MODEL_NEXT.set(self._switch_same_model_next(request))
        try:
            response = await super()._bounded_model_call(request, handler)
        except GraphBubbleUp:
            raise
        except Exception as exc:
            failed = self._switch_read(request, exc)
        else:
            self._switch_answered(request)
            return response
        finally:
            SAME_MODEL_NEXT.reset(same)
            CALLED_ROW.reset(choice)
            CALLED_PROVIDER.reset(token)
        raise failed from None

    # --- What DeerFlow's loops decide with ---------------------------------------

    def _classify_error(self, exc: BaseException) -> tuple[bool, str]:
        if not isinstance(exc, ModelCallFailed):
            # Raised by DeerFlow's loop itself, such as an empty answer: a place that failed otherwise.
            if (line := _LINE.get()) is not None:
                line.otherwise = True
            return super()._classify_error(exc)
        reason = _switch_reason(exc.failure, exc.asked, exc.deerflow)
        return exc.deerflow if reason is None else (False, reason)

    def _reason_after_trimming(self, exc: BaseException, reason: str) -> str:
        return _after_trimming(reason, exc.asked) if isinstance(exc, ModelCallFailed) else reason

    def _max_attempts_for(self, exc: BaseException, reason: str = "transient") -> int:
        if isinstance(exc, ModelCallFailed):
            # DeerFlow's budget for the client's own error, read before it was dropped (see ``_switch_attempts``).
            return exc.attempts
        return super()._max_attempts_for(exc, reason)

    def _build_retry_delay_ms(self, prev_delay_ms: int | None, exc: BaseException, reason: str = "transient") -> int:
        delay = super()._build_retry_delay_ms(prev_delay_ms, exc, reason)
        if isinstance(exc, ModelCallFailed) and not exc.stand_in_left:
            # Nothing else can answer: wait, but not for longer than a person waits.
            return min(delay, LAST_WAIT_MS)
        return delay

    @staticmethod
    def _can_fallback(reason: str) -> bool:
        return reason in _SWITCHES

    def _activate_next_fallback(self, request: ModelRequest, state: Any, *, reason: str) -> tuple[ModelRequest, str] | None:
        findings = self._switch_findings(request)
        # The place whose call failed, taken once: when DeerFlow moves on again past an open circuit,
        # ``state.active`` names a place never called.
        holder = _LAST_FAILED.get()
        failed = holder.pop() if holder else None
        if failed is not None and reason in _NOT_ANSWERED:
            findings.gave_up(failed[0].address, failed[1])
            # DeerFlow stopped retrying this model: a probe settles whether other runs should skip it too.
            self._switch_confirm(failed[0], failed[2], failed[1], "not_answering")
        for fallback in self.fallback_models:
            name = getattr(fallback, "name", None)
            if isinstance(name, str) and name not in state.tried and self._switch_ruled_out(findings, name) is not None:
                logger.info("%s is not asked: what it calls through was found unable to answer earlier in this run.", name)
                state.tried.add(name)
        return super()._activate_next_fallback(request, state, reason=reason)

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
        line = _LINE.get()
        if line and line.observation and isinstance(exc, ModelCallFailed) and cls == "did_not_answer":
            # If a stand-in rejected the request after the asked model failed,
            # follow the same precedence as the sentence. An earlier run's
            # public class alone cannot establish an outage in this attempt.
            if reason == _REJECTED_BY_STAND_IN:
                line.observation.failure = line.asked_failure
            elif exc.deerflow[0]:
                line.observation.failure = line.current_failure
            line.observation.fallback = message
        if named:
            # The model the sentence names, for readers that tell it in their own words (a chat app).
            message.additional_kwargs[ERROR_MODEL_KEY] = named
        return message

    def _build_error_fallback_message(self, content: str, *, error_type: str, reason: str, detail: str, response_message: AIMessage | None = None) -> AIMessage:
        circuit_open = reason == "circuit_open"
        if reason not in CLASSES:
            # DeerFlow's own paths, such as an open circuit: the model did not answer.
            reason, content = "did_not_answer", UNANSWERED
        message = super()._build_error_fallback_message(content, error_type=ERROR_TYPE, reason=reason, detail=content, response_message=response_message)
        message.id = f"lc_run--{uuid.uuid4()}"
        if circuit_open and (line := _LINE.get()) and line.observation:
            line.observation.fallback = message
            line.observation.failure = ProviderFailure.OUTAGE
        return message

    # --- The product's own ----------------------------------------------------

    def _switch_read(self, request: ModelRequest, exc: BaseException) -> ModelCallFailed:
        """Read one failed call, record what it shows, log it once without the key, and return the error raised in its place."""
        answer_caption.withdraw()
        if isinstance(exc, ModelUnanswered):
            # A model in a state reached by a way ``_switch_passed_over`` did not see: still nothing was sent.
            return self._switch_unsent(request, exc.cls)
        called = getattr(request, "model", None)
        position, entry = self._switch_called(request)
        provider_id, model, row = self._switch_row(entry)
        asked = self._switch_is_asked(position, entry)
        secrets = secrets_of(called)
        failure = read_failure(exc, provider_named(provider_id), secrets=secrets)
        deerflow = super()._classify_error(exc)
        findings = self._switch_findings(request)
        place = self._switch_places.get(entry) if entry else None
        if place is not None:
            self._switch_record(findings, place, failure)
            if (kind := _state_signed(failure)) is not None:
                # This run moves on immediately; a probe settles whether other runs should skip the key too.
                self._switch_confirm(place, entry, row, kind)
            elif refused_without_sign(failure, deerflow):
                # The message ends here; a probe tells a refusal of the key from one of this message.
                self._switch_confirm(place, entry, row, None)
        holder = _LAST_FAILED.get()
        if holder is not None:
            holder[:] = [(place, row, entry)] if place is not None and row is not None and entry is not None else []
        if self._switch_same_row(position, entry):
            findings.left(row, public_class(failure, deerflow))
        if asked:
            # The asked model's own call, its listed provider's; a same_as key is treated like another model.
            findings.asked_failed(row, public_class(failure, deerflow))
        if (line := _LINE.get()) and line.observation:
            line.current_failure = classify_provider_failure(
                reason=deerflow[1],
                status=failure.status,
                codes=(failure.code, _extract_error_code(exc)),
                transport_error=_is_transport_error(exc),
            )
            if asked:
                line.asked_failure = line.current_failure
        left = self._switch_left(findings, position)
        # An error's text can quote the request, which has what the run looked up in its memory, and one
        # raised while an answer is read can quote the question in it.
        lookups = run_lookups(getattr(request, "runtime", None))
        offered = lookups is not None and lookups.offered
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
                "(left out)" if offered and (lookups.apart or failure.status is None) else failure.message or "nothing",
                frames,
            )
        else:
            # No status, no body, no silence: an error of the code around the call. Its traceback is
            # logged as text with the call's key removed, or its frames alone when a provider's answer
            # is inside it, whose text the traceback would print. The text is an argument, never part
            # of the format: its source lines can hold a ``%``.
            told, printable = log_line_for(exc)
            if offered:
                printable = None
            logger.warning(
                "Model call to %s failed (%s; stand-in left: %s)\n%s",
                entry or "the model asked",
                told,
                "yes" if left else "no",
                traceback_for(exc, printable, *secrets),
            )
        # What the asked model left the run with in an earlier call, through a key at its own provider as
        # ``_Line.asked`` counts it, for a line that holds none of its failures.
        left_with = findings.asked_class(self._switch_row(self.asked_model or self.primary_model_name)[2])
        told = self._switch_told(position, asked, public_class(failure, deerflow), model, left_with=left_with)
        return ModelCallFailed(
            entry=entry,
            asked=asked,
            model=model,
            failure=failure,
            deerflow=deerflow,
            overflow_counts=provider_token_counts(exc, _extract_error_detail(exc)) if deerflow[1] == "context_overflow" else None,
            attempts=self._switch_attempts(exc, failure, deerflow, place, findings, left=left),
            # DeerFlow reads its retry wait and its shared 429 wait from these, as from the client's error.
            headers=headers_of(exc),
            status_code=_extract_status_code(exc),
            stand_in_left=left,
            told=told,
        )

    @staticmethod
    def _switch_told(position: int | None, asked: bool, cls: str, model: str | None, *, left_with: str | None = None) -> tuple[str, str | None] | None:
        """The class and the model this failure's message tells in place of its own, or None to tell its own.

        Both follow what the call's line met before this failure. When the line holds no failure of
        the asked model (the run moved to a stand-in in an earlier call), *left_with* is its class.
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
            return line.asked or left_with or "did_not_answer", None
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

    def _switch_same_row(self, position: int | None, entry: str | None) -> bool:
        """Whether the entry calls through the asked row: its answer is that row's, and its failure that row's reason."""
        row = self._switch_row(entry)[2]
        return position is None or (row is not None and row == self._switch_row(self.asked_model or self.primary_model_name)[2])

    def _switch_is_asked(self, position: int | None, entry: str | None) -> bool:
        """Whether the entry makes the asked model's call, whose rejection ends the message."""
        provider_id, _, row = self._switch_row(entry)
        # Only the asked row's entries whose key is at the row's listed provider make the asked model's
        # call, whose rejection ends the message. ``same_as`` can join a different company's key to the
        # row; that company's rules for a message are its own, so its call is a stand-in's wherever it
        # comes in the line.
        if row is None:
            return position is None
        return row == self._switch_row(self.asked_model or self.primary_model_name)[2] and provider_id == self._switch_own_provider(row)

    def _switch_attempts(self, exc: BaseException, failure: Failure, deerflow: tuple[bool, str], place: _Place | None, findings: RunFindings, *, left: bool) -> int:
        """How many attempts the failed entry gets: DeerFlow's, or one when waiting longer is not worth it.

        One when another place is left and the call went silent, or the model
        provider asks to be waited for longer than ``LONG_WAIT_MS``; and one
        when two models at the entry's address were already given up.
        """
        if left and (failure.silent or (_extract_retry_after_ms(exc) or 0) > LONG_WAIT_MS):
            return 1
        if place is not None and findings.no_answer[place.address] >= CROWDED_ADDRESS:
            return 1
        return super()._max_attempts_for(exc, deerflow[1])

    def _switch_record(self, findings: RunFindings, place: _Place, failure: Failure) -> None:
        """Keep what a failed call shows about its key, its model and its address, for the rest of the run."""
        if failure.of == "key" and failure.sign in ("limit_reached", "key_refused"):
            findings.found_key(place.key, failure.sign)
        elif failure.sign in _SWITCH_AT_ONCE and failure.of == "model":
            findings.found_model(place.key, place.model, failure.sign)
        if failure.silent:
            findings.found_silent(place.address)

    def _switch_passed_over(self, request: ModelRequest) -> ModelCallFailed | None:
        """The error raised in place of a call the run's findings or a state rule out, or None to make the call."""
        unanswered = unanswered_model(getattr(request, "model", None))
        if unanswered is not None:
            return self._switch_unsent(request, unanswered.cls)
        position, entry = self._switch_called(request)
        findings = self._switch_findings(request)
        cls = self._switch_ruled_out(findings, entry)
        if cls is None:
            return None
        holder = _LAST_FAILED.get()
        if holder:
            # Not called: no earlier failure is this one.
            holder.clear()
        asked = self._switch_is_asked(position, entry)
        if self._switch_same_row(position, entry):
            findings.left(self._switch_row(entry)[2], cls)
        if asked:
            findings.asked_failed(self._switch_row(entry)[2], cls)
        logger.info("%s is not asked: what it calls through was found unable to answer earlier in this run (%s).", entry, cls)
        return ModelCallFailed(
            entry=entry,
            asked=asked,
            model=self._switch_display_name(entry),
            failure=Failure(sign=cls, of="key"),
            deerflow=(False, cls),
            attempts=1,
            stand_in_left=self._switch_left(findings, position),
        )

    def _switch_unsent(self, request: ModelRequest, cls: str) -> ModelCallFailed:
        """The error raised in place of a call to a model that sends nothing: the next place is asked at once.

        Nothing was sent, so nothing is retried, counted against a breaker or
        given up, and nothing here begins or changes a state.
        """
        position, entry = self._switch_called(request)
        findings = self._switch_findings(request)
        if self._switch_same_row(position, entry):
            findings.left(self._switch_row(entry)[2], cls)
        logger.info("%s is not asked: its key, or its model through the key, is in a state (%s).", entry, cls)
        return ModelCallFailed(
            entry=entry,
            asked=self._switch_is_asked(position, entry),
            model=self._switch_display_name(entry),
            failure=Failure(sign=cls, of="model" if cls in ("did_not_answer", "no_longer_offered") else "key"),
            deerflow=(False, _NOT_SENT),
            attempts=1,
            stand_in_left=self._switch_left(findings, position),
        )

    def _switch_confirm(self, place: _Place, entry: str, row: str | None, kind: str | None) -> None:
        """Request a probe of *place* without awaiting it; a *kind* entry opens only on an identical failure.

        With *kind* None the failure was a refusal no sign explains: the probe
        can only note the key (``UNSIGNED_CHECK_EVERY`` apart per key). Nothing
        is requested when no sender is installed, for an entry the merge never
        named (its key has no reference to store), or when the held entries
        already keep that key and model from calls for *kind*.
        """
        if not key_states.checking() or not isinstance(place.key, KeyRef):
            return
        if kind is None:
            key_states.request_check(CheckTarget(key=place.key, model=place.model, entry=entry, row=row or entry, purpose="unsigned", config=self._switch_app_config))
            return
        held = key_states.blocking(key_states.held_states(), place.key, place.model)
        if held is not None and held.kind == kind:
            return
        key_states.request_check(CheckTarget(key=place.key, model=place.model, entry=entry, row=row or entry, purpose="confirm", kind=kind, config=self._switch_app_config))

    def _switch_ruled_out(self, findings: RunFindings, entry: str | None) -> str | None:
        place = self._switch_places.get(entry) if entry else None
        return findings.ruled_out(place.key, place.model) if place is not None else None

    def _switch_left(self, findings: RunFindings, position: int | None) -> bool:
        """Whether a place is left to ask after the one at *position*: one the run's findings do not rule out."""
        rest = self.fallback_models if position is None else self.fallback_models[position + 1 :]
        return any(self._switch_ruled_out(findings, getattr(fallback, "name", None)) is None for fallback in rest)

    def _switch_same_model_next(self, request: ModelRequest) -> Callable[[BaseException], bool] | None:
        """While the next place left after the called one is another of the called row's keys, for any
        row: whether a failure of this call moves on to it (``_switch_moves_on``); else None.

        The next place is found before the call; whether the failure moves on is read from the
        failure itself, as the journal writes it: an answer through that next key is that row's
        own, and the person then reads nothing of the key before it. A failure that ends the call
        (the asked model's own rejection, a refusal no sign explains) is the message's, and is shown.
        """
        position, entry = self._switch_called(request)
        row = self._switch_row(entry)[2]
        if row is None:
            return None
        findings = self._switch_findings(request)
        start = 0 if position is None else position + 1
        for index in range(start, len(self.fallback_models)):
            name = getattr(self.fallback_models[index], "name", None)
            if self._switch_ruled_out(findings, name) is None:
                if self._switch_row(name)[2] != row:
                    return None
                return lambda exc: self._switch_moves_on(request, position, entry, exc)
        return None

    def _switch_moves_on(self, request: ModelRequest, position: int | None, entry: str | None, exc: BaseException) -> bool:
        """Whether DeerFlow's loop moves on past the failure *exc* of the call to *entry*, rather than ending the call there."""
        provider_id = self._switch_row(entry)[0]
        failure = read_failure(exc, provider_named(provider_id), secrets=secrets_of(getattr(request, "model", None)))
        deerflow = LLMErrorHandlingMiddleware._classify_error(self, exc)
        asked = self._switch_is_asked(position, entry)
        reason = _switch_reason(failure, asked, deerflow)
        return self._can_fallback(_after_trimming(deerflow[1] if reason is None else reason, asked))

    def _switch_answered(self, request: ModelRequest) -> None:
        """Note the place whose call returned, for the event after DeerFlow's loop."""
        called = self._switch_called(request)
        answered = _ANSWERED.get()
        if answered is not None:
            answered.append(called)
        place = self._switch_places.get(called[1]) if called[1] else None
        if place is not None and isinstance(place.key, KeyRef):
            # A key noted as refusing for no known reason answered: its note ends.
            key_states.answered(place.key)

    def _switch_watched(self, request: ModelRequest, *, async_api: bool) -> bool:
        """Whether the call must send its first piece within the limit.

        Only at an address that went silent in this run, and only while a
        place is left after this one: with none left, cutting the call would
        leave the person nothing, so only the row's own time limit applies.
        The model asked as well as a stand-in. A client that cannot stream
        sends its whole answer at once, so it is never watched; nor is a sync
        call while ``MAX_CUT_SYNC_CALLS`` calls cut off still run in their
        threads.
        """
        position, entry = self._switch_called(request)
        place = self._switch_places.get(entry or "")
        findings = self._switch_findings(request)
        if place is None or place.address not in findings.silent or not self._switch_left(findings, position):
            return False
        if not async_api and _cut_sync_calls >= MAX_CUT_SYNC_CALLS:
            logger.info("%s is given its own time limit: %d calls cut off earlier are still running.", entry, _cut_sync_calls)
            return False
        return _streams(getattr(request, "model", None), tools=bool(getattr(request, "tools", None)), async_api=async_api)

    def _switch_run_id(self, request: ModelRequest) -> str | None:
        context = getattr(getattr(request, "runtime", None), "context", None)
        run_id = context.get("run_id") if isinstance(context, dict) else getattr(context, "run_id", None)
        return run_id if isinstance(run_id, str) and run_id else None

    def _switch_findings(self, request: ModelRequest) -> RunFindings:
        runtime = getattr(request, "runtime", None)
        if runtime is None:
            return self._direct_findings
        context = getattr(runtime, "context", None)
        kept = context if isinstance(context, dict) else None
        run_id = self._switch_run_id(request)
        if kept is None and (run_id is None or was_released(run_id)):
            # Nowhere to keep them for the run: they last this model call.
            return _CALL_FINDINGS.get() or RunFindings()
        return findings_for(run_id, kept)

    @staticmethod
    def _switch_subagent(request: ModelRequest) -> bool:
        context = getattr(getattr(request, "runtime", None), "context", None)
        return isinstance(context, dict) and context.get("is_subagent") is True

    def _switch_requested(self, request: ModelRequest) -> tuple[str | None, str | None]:
        if self._switch_not_offered is not None:
            name, shown = self._switch_not_offered
            previous = self._switch_findings(request).previous_model
            if not shown and previous and previous[0] == name:
                shown = previous[1]
            return name, shown
        _, label, row = self._switch_row(self.asked_model or self.primary_model_name)
        return row, label

    def _switch_display_name(self, entry: str | None) -> str | None:
        """The display name of the row an entry belongs to, or the row's name."""
        return self._switch_row(entry)[1]

    def _switch_stand_in_event(self, request: ModelRequest, result: ModelCallResult, answered: tuple[int | None, str | None] | None, *, pictures_left_out: bool = False) -> dict[str, Any] | None:
        """The event that another model answered, or None: the row asked answered, or nothing did.

        *answered* is the place whose call returned last, as ``_switch_called`` gives it. When the
        run's choice is not offered (``not_offered``), every answer has the event: the asked row is
        then the one that answers when nothing is chosen, named as ``default``; ``default_reason``
        is its failure when another row answered.
        """
        if answered is None:
            return None
        position, entry = answered
        own = self._switch_same_row(position, entry)
        if entry is None:
            return None
        message = last_ai_message(result)
        if message is None or (message.additional_kwargs or {}).get("deerflow_error_fallback"):
            return None
        if not message.id:
            message.id = f"lc_run--{uuid.uuid4()}"
        findings = self._switch_findings(request)
        provider, display, row = self._switch_row(entry)
        subagent = self._switch_subagent(request)
        place = self._switch_places.get(entry)
        kind = place.key.kind if place and isinstance(place.key, KeyRef) else "provider"
        findings.answered_by(message_id=message.id, row=row, display_name=display, model_provider=provider, key_kind=kind, subagent=subagent)
        if own and self._switch_not_offered is None:
            return None
        asked = self.asked_model or self.primary_model_name
        left = findings.reason_left(self._switch_row(asked)[2]) or "did_not_answer"
        event: dict[str, Any] = {"type": LLM_STAND_IN_EVENT.event_type, "answered": self._switch_display_name(entry), "message_id": message.id}
        if self._switch_not_offered is None:
            event.update(asked=self._switch_display_name(asked), asked_row=self._switch_row(asked)[2], reason=left)
        else:
            chosen, shown = self._switch_requested(request)
            event.update(asked=shown, asked_row=chosen, not_offered=True, reason="no_longer_offered", default=self._switch_display_name(asked), default_row=self._switch_row(asked)[2])
            if not own:
                event["default_reason"] = left
        if pictures_left_out:
            event["pictures_left_out"] = True
        if not subagent:
            (answer_caption.current.get() or findings.caption).attach(event)
        findings.stood_in(
            event["asked_row"], row, event["reason"], not_offered=self._switch_not_offered is not None, subagent=subagent, default=event.get("default_row"), default_label=event.get("default"), pictures_left_out=pictures_left_out
        )
        return event


def _switch_reason(failure: Failure, asked: bool, deerflow: tuple[bool, str]) -> str | None:
    """The handler's own reason for a failed call, or None where DeerFlow's reading (*deerflow*) stands.

    A sign moves straight to the next place; a rejection (400, 413, 422) ends the call when *asked*
    (the asked model's own call) and asks the next otherwise; a refusal no sign explains ends it.
    """
    if failure.sign in _SWITCH_AT_ONCE:
        return failure.sign
    if deerflow[1] == "context_overflow":
        return None
    if failure.status in REJECTED_STATUSES:
        return "rejected_request" if asked else _REJECTED_BY_STAND_IN
    if refused_without_sign(failure, deerflow):
        return _REFUSED_NO_SIGN
    return None


def _after_trimming(reason: str, asked: bool) -> str:
    """A stand-in that no smaller request could satisfy has rejected it: the next may have a larger window."""
    return _REJECTED_BY_STAND_IN if reason == "context_overflow" and not asked else reason


def _state_signed(failure: Failure) -> str | None:
    """Which entry a signed failure would open, should a probe confirm it.

    Quota and key-rejection signs map to key-wide kinds; a withdrawn-model
    sign maps to a per-model kind. Quota or rejection signed against a single
    model maps to nothing, since those kinds only exist key-wide.
    """
    if failure.sign in ("limit_reached", "key_refused"):
        return None if failure.of == "model" else STATE_OF_CLASS[failure.sign]
    if failure.sign == "no_longer_offered":
        return "gone"
    return None


def _place_of(app_config: Any, name: str) -> _Place:
    """The key, address and model of the entry *name*, from the merged configuration."""
    key_ref_of = getattr(app_config, "key_ref_of", None)
    address_of = getattr(app_config, "address_of", None)
    model_id_of = getattr(app_config, "model_id_of", None)
    # An entry the merge did not see is its own key: what is found through it holds for it alone.
    key = (key_ref_of(name) if callable(key_ref_of) else None) or ("entry", name)
    address = address_of(name) if callable(address_of) else name
    model = model_id_of(name) if callable(model_id_of) else name
    return _Place(key=key, address=address, model=model)


# --- Watching for a first piece ---------------------------------------------------


class FirstPieceMissing(TimeoutError):
    """A call at an address that went silent sent no piece of its answer within the limit: it is read as silence."""


def _streams(model: Any, *, tools: bool, async_api: bool) -> bool:
    """Whether *model* sends its answer in pieces when a streaming handler watches it, as LangChain decides it."""
    if not isinstance(model, BaseChatModel):
        return False
    kind = type(model)
    sync = kind._stream is not BaseChatModel._stream
    if not (sync or (async_api and kind._astream is not BaseChatModel._astream)):
        return False
    disabled = getattr(model, "disable_streaming", False)
    if disabled is True or (disabled == "tool_calling" and tools):
        return False
    return not ("streaming" in model.model_fields_set and getattr(model, "streaming", None) is False)


class _FirstPiece(BaseCallbackHandler):
    """Watches one model call until its answer's first piece arrives.

    Having ``tap_output_iter`` and ``tap_output_aiter`` makes it a streaming
    handler, so LangChain asks the model for its answer in pieces whatever the
    caller asked. First among the call's handlers: once the call is cut off,
    its next piece raises here (``raise_error``), which ends the call before
    any other handler, such as the run's stream, sees that piece.
    """

    run_inline = True
    raise_error = True

    def __init__(self, on_first: Callable[[], None]) -> None:
        self._on_first = on_first
        self._lock = threading.Lock()
        self.arrived = False
        self._cut = False
        # The model call's run id and its parent's, so a call cut off can still be closed in the run's records.
        self.call: tuple[Any, Any] | None = None

    def on_chat_model_start(self, serialized: Any, messages: Any, *, run_id: Any, parent_run_id: Any = None, **kwargs: Any) -> None:
        self.call = (run_id, parent_run_id)

    def on_llm_start(self, serialized: Any, prompts: Any, *, run_id: Any, parent_run_id: Any = None, **kwargs: Any) -> None:
        self.call = (run_id, parent_run_id)

    def tap_output_iter(self, run_id: Any, output: Iterator[Any]) -> Iterator[Any]:
        return output

    def tap_output_aiter(self, run_id: Any, output: Any) -> Any:
        return output

    def cut_off(self) -> bool:
        """End the call at its next chunk; False when a piece came first."""
        with self._lock:
            if self.arrived:
                return False
            self._cut = True
            return True

    def _chunk(self, carries_content: bool) -> None:
        """A chunk of the answer arrived: once cut off, any chunk ends the call; only one with content is a start."""
        with self._lock:
            if self._cut:
                raise FirstPieceMissing("the call was cut off before its first piece")
            if not carries_content:
                return
            first, self.arrived = not self.arrived, True
        if first:
            self._on_first()

    def on_llm_new_token(self, token: str, *, chunk: Any = None, **kwargs: Any) -> None:
        self._chunk(bool(token) or _carries_content(chunk))

    def on_stream_event(self, event: Any, **kwargs: Any) -> None:
        self._chunk(_carries_content(event))


# Fields of a content block or a stream delta that say what it is, not what it holds.
_BLOCK_LABELS = frozenset({"type", "index", "id", "encoding", "extras"})


def _filled(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value)
    if isinstance(value, Mapping):
        return any(_filled(item) for name, item in value.items() if name not in _BLOCK_LABELS)
    if isinstance(value, (list, tuple)):
        return any(_filled(item) for item in value)
    return value is not None and value is not False


def _carries_content(piece: Any) -> bool:
    """Whether a streamed chunk holds text, reasoning or a tool call's piece, not only a role or a block's opening.

    *piece* is the chunk ``on_llm_new_token`` is given (a generation chunk or
    a message chunk), or the event ``on_stream_event`` is given.
    """
    if piece is None:
        return False
    if isinstance(piece, Mapping):
        kind = piece.get("event")
        if kind == "content-block-delta":
            return _filled(piece.get("delta"))
        if kind in ("content-block-start", "content-block-finish"):
            return _filled(piece.get("content"))
        return False
    message = getattr(piece, "message", piece)
    if _filled(getattr(message, "content", None)) or getattr(message, "tool_call_chunks", None) or getattr(message, "tool_calls", None):
        return True
    extra = getattr(message, "additional_kwargs", None) or {}
    return any(_filled(extra.get(name)) for name in ("reasoning_content", "reasoning", "thinking", "function_call", "tool_calls"))


@contextmanager
def _watching(watcher: _FirstPiece) -> Iterator[list[Any]]:
    """Put *watcher* first among the callbacks the model call inherits from the node it runs in; yield the others."""
    config = var_child_runnable_config.get() or {}
    callbacks = config.get("callbacks")
    if isinstance(callbacks, BaseCallbackManager):
        manager: Any = callbacks.copy()
        others = list(manager.handlers)
        manager.handlers = [watcher, *manager.handlers]
        manager.inheritable_handlers = [watcher, *manager.inheritable_handlers]
    else:
        others = list(callbacks or ())
        manager = [watcher, *others]
    token = var_child_runnable_config.set({**config, "callbacks": manager})
    try:
        yield others
    finally:
        var_child_runnable_config.reset(token)


async def _close_cut_call(watcher: _FirstPiece, handlers: list[Any], error: BaseException) -> None:
    """Tell the run's handlers that the call cut off failed: a cancelled call tells them nothing itself."""
    if watcher.call is None:
        return
    run_id, parent_run_id = watcher.call
    try:
        await AsyncCallbackManagerForLLMRun(run_id=run_id, handlers=handlers, inheritable_handlers=[], parent_run_id=parent_run_id).on_llm_error(error)
    except Exception:
        logger.debug("Could not record the call cut off before its first piece", exc_info=True)


def _pacing_of(request: ModelRequest) -> RequestAdmission | None:
    """The pacing the model of *request* waits on inside its call, when it has one."""
    pacing = getattr(getattr(request, "model", None), "rate_limiter", None)
    return pacing if isinstance(pacing, RequestAdmission) else None


def _first_piece_async(handler: Callable[[ModelRequest], Awaitable[ModelResponse]], seconds: float) -> Callable[[ModelRequest], Awaitable[ModelResponse]]:
    """*handler*, cancelled unless the answer's first piece comes within *seconds* of its pacing slot; after it, no limit of its own."""

    async def call(request: ModelRequest) -> ModelResponse:
        pacing = _pacing_of(request)
        if pacing is None:
            return await timed(request)
        # The slot first, then the clock: the model's own acquire inside the call uses this slot.
        await pacing.aacquire(blocking=True)
        with slot_taken(pacing):
            return await timed(request)

    async def timed(request: ModelRequest) -> ModelResponse:
        loop = asyncio.get_running_loop()
        limit = asyncio.timeout(seconds)
        inside = False

        def lift() -> None:
            # Too late once the limit fired or the call returned: nothing to lift.
            if inside and not limit.expired():
                limit.reschedule(None)

        def on_first() -> None:
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is loop:
                lift()
            else:
                loop.call_soon_threadsafe(lift)

        watcher = _FirstPiece(on_first)
        others: list[Any] = []
        try:
            async with limit:
                inside = True
                try:
                    with _watching(watcher) as others:
                        return await handler(request)
                finally:
                    inside = False
        except TimeoutError:
            if limit.expired() and not watcher.arrived:
                missing = FirstPieceMissing(f"no piece of the answer within {seconds}s")
                await _close_cut_call(watcher, others, missing)
                raise missing from None
            raise

    return call


def _first_piece_sync(handler: Callable[[ModelRequest], ModelResponse], seconds: float) -> Callable[[ModelRequest], ModelResponse]:
    """*handler* in a thread, given up unless the answer's first piece comes within *seconds* of its pacing slot.

    A synchronous call cannot be cancelled: one given up keeps running on its
    own thread; its next chunk ends it (``_FirstPiece.cut_off``), or else its
    client's own time limit does. It holds no slot of DeerFlow's process limit
    meanwhile; ``_cut_sync_calls`` counts such threads, and past
    ``MAX_CUT_SYNC_CALLS`` sync calls are not watched.
    """

    def call(request: ModelRequest) -> ModelResponse:
        pacing = _pacing_of(request)
        if pacing is None:
            return timed(request)
        # The slot first, then the clock; set before the thread copies the context, so its call uses this slot.
        pacing.acquire(blocking=True)
        with slot_taken(pacing):
            return timed(request)

    def timed(request: ModelRequest) -> ModelResponse:
        global _cut_sync_calls
        woken = threading.Event()
        finished = threading.Event()
        outcome: dict[str, Any] = {}
        watcher = _FirstPiece(woken.set)
        context = contextvars.copy_context()
        abandoned = threading.Event()

        def attempt() -> ModelResponse:
            with _watching(watcher):
                return handler(request)

        def run() -> None:
            global _cut_sync_calls
            try:
                outcome["response"] = context.run(attempt)
            except BaseException as exc:  # noqa: BLE001 - handed back to the caller's thread
                outcome["error"] = exc
            finally:
                with _CUT_LOCK:
                    finished.set()
                    if abandoned.is_set():
                        _cut_sync_calls -= 1
                woken.set()

        threading.Thread(target=run, name="model-call-first-piece", daemon=True).start()
        woken.wait(seconds)
        if not finished.is_set() and watcher.cut_off():
            with _CUT_LOCK:
                if not finished.is_set():
                    abandoned.set()
                    _cut_sync_calls += 1
            raise FirstPieceMissing(f"no piece of the answer within {seconds}s")
        finished.wait()
        if "error" in outcome:
            raise outcome["error"]
        return outcome["response"]

    return call
