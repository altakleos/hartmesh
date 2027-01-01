"""Routes a remote service's approval request to its requester, beyond the model's reach.

When a call raises ``ServiceAsksFirst`` (``deerflow.mcp.service_questions``):

- **An attending requester** (``ASKER_KEY``, stamped by the Gateway alone for
  a browser-session sender or a published Telegram turn, in an interactive,
  non-subagent run): a ``service_questions`` row is written, the tool result
  becomes a card whose ``human_input`` artifact holds ids only, and the graph
  jumps to its end before another model step, like the sandbox network card.
  The model's text says the requester was shown it and it must wait.
- **No attending requester**: the tool result explains the refusal, the run
  continues, and that original tool stays refused until the run ends, across
  connections sharing a catalogue ``service_id`` or on the one server for an
  address connection. The vendor is kept for the run's stop reason, which
  fails a scheduled occurrence.
- **An unreadable form**, or a fourth round: refused, with a sentence for the
  model.

A Gateway-admitted reply keeps its row ``sending`` for the run it opened. That
run begins with a synthetic repeat of the stored tool call, executed by the
run's own tool and interceptors with the stored state and picked value set on
``replaying``. The model receives that tool result; a declining value also
blocks any later tool call of the run. When delivery fails, the row reopens,
no model step runs and the run stops. A question that ended because a choice
keeps the tool back is no failure: nothing is repeated, and the model is told
that it was not done, or that nobody knows it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from typing import Any, override
from uuid import uuid4

from langchain.agents import AgentState
from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain.agents.middleware.types import ModelCallResult, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.runtime import Runtime
from langgraph.types import Command

from deerflow.agents.interaction_policy import resolve_run_interaction_policy
from deerflow.agents.middlewares.tool_result_meta import append_notice_for_model
from deerflow.mcp import service_questions as words
from deerflow.mcp.service_answers import ServiceBlocked
from deerflow.mcp.service_questions import MAX_ROUNDS, ServiceAsksFirst, ServiceForm, ServiceQuestionExpired, input_responses
from deerflow.mcp.wire import Replay, client_identity, replaying
from deerflow.runtime.tool_sources import replay_answer
from deerflow.runtime.user_context import resolve_runtime_user_id

logger = logging.getLogger(__name__)

SOURCE = "service_question"
ASKER_KEY = "service_question_asker"
"""Server-owned run context: ``{"user_id", "origin"}`` when a person can be asked."""
VENDOR_KEY = words.VENDOR_CONTEXT_KEY
TARGET_KEY = "service_question_target"
"""Tool metadata: ``{"server", "tool", "service_id"}`` of a remote MCP tool."""
CARD_ID_PREFIX = "service-question:"
_CARDS = "_service_question_cards"
_REPLAY = "_service_question_replay"
_DECLINED = "_service_question_declined"
_REFUSED = "_service_question_refused"
_STATES = "_service_question_states"
# What the model reads in place of the call that carries an answer, once a choice has ended its question, by the row's state.
_ENDED = {"held_back": words.HELD_BACK, "unknown": words.UNKNOWN_SINCE}
# What the model reads beside a card. One still ``sending`` in another run's model step has an answer on its way; ``stopping`` is the same after
# a choice. ``unknown`` does not say whether a choice or a later message ended it.
_NOTICES = {"not_answered": words.NOT_ANSWERED, "refusing": words.DECLINED, "unknown": words.UNKNOWN, "sending": words.UNKNOWN, "held_back": words.HELD_BACK, "stopping": words.UNKNOWN_SINCE}
# In place of these where it was the company's account: the person who was asked may not have changed it.
_COMPANYS = {words.HELD_BACK: words.HELD_BACK_COMPANYS, words.UNKNOWN_SINCE: words.UNKNOWN_COMPANYS}
SERVER_OWNED_CONTEXT_KEYS = frozenset({ASKER_KEY, VENDOR_KEY, _CARDS, _REPLAY, _DECLINED, _REFUSED, _STATES})
"""Run context keys no caller may supply: the Gateway stamps the first, this middleware the rest."""


def _said(notices: Mapping[str, str], state: str | None, scope: str | None) -> str | None:
    text = notices.get(state)
    return _COMPANYS.get(text, text) if scope == "company" else text


def _repository():
    from deerflow.persistence.engine import get_session_factory
    from deerflow.persistence.service_questions import ServiceQuestionRepository

    factory = get_session_factory()
    return ServiceQuestionRepository(factory) if factory is not None else None


def _context(runtime: Any) -> dict:
    context = getattr(runtime, "context", None)
    return context if isinstance(context, dict) else {}


def asker(runtime: Any) -> dict | None:
    """Who can be asked in this run, or ``None``: an allowlist that fails closed."""
    context = _context(runtime)
    stamped = context.get(ASKER_KEY)
    if not isinstance(stamped, Mapping) or stamped.get("origin") not in {"web", "telegram"} or context.get("is_subagent"):
        return None
    try:
        if not resolve_run_interaction_policy({"context": context}).allows_clarification:
            return None
    except ValueError:
        return None
    if not stamped.get("user_id") or stamped.get("user_id") != resolve_runtime_user_id(runtime):
        return None
    return dict(stamped)


def _synth_id(context: Mapping) -> str | None:
    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY

    execution = context.get(AGENT_EXECUTION_CONTEXT_KEY)
    return execution.instance.id if execution is not None else None


def _target(request: ToolCallRequest) -> tuple[str, str, str] | None:
    meta = getattr(request.tool, "metadata", None) or {}
    target = meta.get(TARGET_KEY) if isinstance(meta, Mapping) else None
    if not isinstance(target, Mapping):
        return None
    if target.get("service_id"):
        return ("service", target["service_id"], target["tool"])
    return ("server", target["server"], target["tool"])


def _message(request: ToolCallRequest, text: str, *, artifact: dict | None = None, status: str = "error", message_id: str | None = None) -> ToolMessage:
    return ToolMessage(content=text, tool_call_id=str(request.tool_call.get("id") or ""), name=str(request.tool_call.get("name") or ""), status=status, artifact=artifact, **({"id": message_id} if message_id else {}))


def _is_card(message: Any) -> str | None:
    if not isinstance(message, ToolMessage) or not isinstance(message.artifact, Mapping):
        return None
    card = message.artifact.get("human_input")
    if isinstance(card, Mapping) and card.get("source") == SOURCE and message.id == f"{CARD_ID_PREFIX}{card.get('request_id')}":
        return card["request_id"]
    return None


def _has(message: Any, artifact: str) -> bool:
    return isinstance(message, ToolMessage) and isinstance(message.artifact, Mapping) and artifact in message.artifact


def _failed_attempt(message: Any) -> bool:
    return _has(message, "service_question_attempt")


def _without_failed_attempts(messages: list) -> list:
    """Drop only the failed exchange. A later call may reuse an earlier id."""
    kept = []
    for message in messages:
        if not _failed_attempt(message):
            kept.append(message)
            continue
        if kept and isinstance(kept[-1], AIMessage) and [call["id"] for call in kept[-1].tool_calls] == [message.tool_call_id]:
            kept.pop()
            if kept and isinstance(kept[-1], HumanMessage) and kept[-1].additional_kwargs.get("hide_from_ui"):
                kept.pop()
    return kept


class ServiceQuestionMiddleware(AgentMiddleware[AgentState]):
    """Turns a service's approval request into the requester's card, or into a refusal."""

    @override
    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], ToolMessage | Command]) -> ToolMessage | Command:
        # Remote MCP tools run async; a sync call that asks fails with the "nobody there" guidance.
        return handler(request)

    @override
    async def awrap_tool_call(self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command]]) -> ToolMessage | Command:
        context = _context(request.runtime)
        replay = context.get(_REPLAY)
        if isinstance(replay, Mapping) and not context.get("is_subagent") and replay.get("call_id") and request.tool_call.get("id") == replay["call_id"] and not replay.get("sent"):
            replay["sent"] = True
            return await self._replay(request, handler, replay["row"])
        if context.get(_DECLINED):
            return _message(request, words.REFUSED_IN_RUN)
        target = _target(request)
        if target is not None and target in context.get(_REFUSED, set()):
            return _message(request, words.NOBODY_THERE.replace("{vendor}", context.get(VENDOR_KEY) or target[1]))
        try:
            return await handler(request)
        except ServiceAsksFirst as question:
            return await self._asked(request, question, 1)

    async def _asked(self, request: ToolCallRequest, question: ServiceAsksFirst, round_: int, *, lost_at: datetime | None = None, answered: str | None = None) -> ToolMessage:
        """``answered`` is the question whose answer brought this one, ``lost_at`` when an answer before that may have arrived."""
        came_from = {"service_question_outcome": {"request_id": answered}} if answered else {}
        context = _context(request.runtime)
        vendor = question.named_vendor
        person = asker(request.runtime)
        repository = _repository() if person is not None else None
        if person is None or repository is None:
            target = _target(request) or (("service", question.service_id, question.tool) if question.service_id else ("server", question.server, question.tool))
            context.setdefault(_REFUSED, set()).add(target)
            context.setdefault(VENDOR_KEY, vendor)
            return _message(request, words.NOBODY_THERE.replace("{vendor}", vendor))
        if question.form is None or question.request_state is None or round_ > MAX_ROUNDS:
            return _message(request, await _cannot_show(vendor))
        call_id = str(request.tool_call.get("id") or "")
        request_id = await repository.create(
            synth_id=_synth_id(context),
            thread_id=str(context.get("thread_id") or ""),
            run_id=str(context.get("run_id") or ""),
            requester_id=person["user_id"],
            origin=person["origin"],
            server=question.server,
            service_id=question.service_id,
            scope=question.scope,
            connection_binding=question.connection_binding,
            vendor=vendor,
            tool=str(request.tool_call.get("name") or ""),
            remote_tool=question.tool,
            tool_call_id=call_id,
            arguments=dict(request.tool_call.get("args") or {}),
            request_state=question.request_state,
            form=question.form.to_json(),
            round=round_,
            answered_at=lost_at,
        )
        if request_id is None:
            ended = _said(_ENDED, "unknown" if lost_at else "held_back", question.scope)
            return _message(request, ended.replace("{vendor}", vendor), artifact=came_from or None)
        if lost_at:
            came_from["service_question_outcome"]["lost_before"] = True
        card = {
            "version": 1,
            "kind": "human_input_request",
            "source": SOURCE,
            "request_id": request_id,
            "tool_call_id": call_id,
            "service_id": question.service_id,
            "vendor": vendor,
            "scope": question.scope,
            "requester_id": person["user_id"],
            "round": round_,
        }
        message = _message(request, words.ASKED.replace("{vendor}", vendor), artifact={"human_input": card, **came_from}, status="success", message_id=f"{CARD_ID_PREFIX}{request_id}")
        context.setdefault(_CARDS, set()).add(message.id)
        return message

    async def _replay(self, request: ToolCallRequest, handler, row: dict) -> ToolMessage:
        from deerflow.persistence.service_questions.sql import APPROVALS

        context = _context(request.runtime)
        repository = _repository()
        run_id = str(context.get("run_id") or "")
        form = ServiceForm.from_json(row["form"])
        harmless = row["choice_kind"] == "decline" and not row["answered_at"]
        replay = Replay(row["remote_tool"], row["request_state"], input_responses(form, row["choice"]), row["connection_binding"], row["round"], harmless=harmless)
        token = replaying.set(replay)
        outcome = {"service_question_outcome": {"request_id": row["id"]}}

        def told(text: str) -> str:
            """``text`` says that nothing was done. An earlier answer that may have arrived makes that untrue."""
            return words.UNKNOWN.replace("{vendor}", row["vendor"]) if row["answered_at"] else text

        try:
            if request.tool is None:
                raise LookupError("The tool is unavailable.")
            expected = ("service", row["service_id"], row["remote_tool"]) if row["service_id"] else ("server", row["server"], row["remote_tool"])
            if _target(request) != expected:
                raise words.ConnectionChangedError
            with replay_answer(keep_block=not row["answered_at"]):
                result = await handler(request)
        except words.ConnectionChangedError:
            await repository.finish(row["id"], run_id, "not_done")
            return _message(request, told("The connection changed. Nothing was sent. Do not try again."), artifact=outcome)
        except ServiceAsksFirst as question:
            if question.form is None or question.request_state is None or row["round"] >= MAX_ROUNDS:
                await repository.finish(row["id"], run_id, "not_done")
                return _message(request, told(await _cannot_show(question.named_vendor)), artifact=outcome)
            await repository.finish(row["id"], run_id, "answered")
            return await self._asked(request, question, row["round"] + 1, lost_at=row["answered_at"], answered=row["id"])
        except ServiceQuestionExpired:
            await repository.finish(row["id"], run_id, "expired")
            return _message(request, told(words.EXPIRED.replace("{vendor}", row["vendor"])), artifact=outcome)
        except ServiceBlocked as block:
            await repository.finish(row["id"], run_id, "not_done")
            raise ServiceBlocked(told(block.guidance), block.tool_artifact["service_notice"]) from None
        except Exception as exc:  # noqa: BLE001 - nothing reached the person; the question stays open
            state = await repository.release(row["id"], run_id, sent=bool(replay.sent))
            if ended := _said(_ENDED, state, row["scope"]):
                context[_DECLINED] = row["choice_kind"] == "decline"
                return _message(request, ended.replace("{vendor}", row["vendor"]), artifact=outcome)
            logger.warning("service question: the answer could not be sent (%s)", type(exc).__name__)
            context[_REPLAY]["failed"] = True
            lost = bool(replay.sent) and row["choice_kind"] != "decline"
            return _message(request, "The answer was not sent.", artifact={"service_question_attempt": {"request_id": row["id"], "lost": lost}})
        finally:
            replaying.reset(token)
        await repository.finish(row["id"], run_id, "answered")
        notice = "" if row["choice_kind"] in APPROVALS else told(words.DECLINED if row["choice_kind"] == "decline" else "")
        context[_DECLINED] = row["choice_kind"] == "decline"
        if isinstance(result, ToolMessage):
            result = append_notice_for_model(result, _message(request, notice)) if notice else result
            result.artifact = {**(result.artifact if isinstance(result.artifact, Mapping) else {}), **outcome}
        return result

    def _pending_card(self, state: dict, runtime: Runtime) -> bool:
        cards = _context(runtime).get(_CARDS) or set()
        for message in reversed(state.get("messages", [])):
            if not isinstance(message, ToolMessage):
                break
            if message.id in cards and _is_card(message):
                return True
        return False

    @hook_config(can_jump_to=["end", "tools"])
    def before_model(self, state: dict, runtime: Runtime) -> dict | None:
        return {"jump_to": "end"} if self._pending_card(state, runtime) else None

    @hook_config(can_jump_to=["end", "tools"])
    async def abefore_model(self, state: dict, runtime: Runtime) -> dict | None:
        context = _context(runtime)
        if self._pending_card(state, runtime) or (context.get(_REPLAY) or {}).get("failed"):
            return {"jump_to": "end"}
        if _REPLAY in context or not context.get("run_id") or context.get("is_subagent"):
            return None
        repository = _repository()
        row = await repository.claimed_by(str(context["run_id"]), synth_id=_synth_id(context)) if repository is not None else None
        context[_REPLAY] = {"call_id": None}
        if row is None or row["thread_id"] != context.get("thread_id") or row["requester_id"] != resolve_runtime_user_id(runtime):
            return None
        call_id = f"call_{uuid4().hex}"
        call = AIMessage(content="", tool_calls=[{"name": row["tool"], "args": row["arguments"], "id": call_id, "type": "tool_call"}])
        if ended := _said(_ENDED, row["state"], row["scope"]):
            context[_DECLINED] = row["choice_kind"] == "decline"
            return {"messages": [call, ToolMessage(content=ended.replace("{vendor}", row["vendor"]), tool_call_id=call_id, name=row["tool"], status="error", artifact={"service_question_outcome": {"request_id": row["id"]}})]}
        if not row["form"]:
            return None
        context[_REPLAY] = {"call_id": call_id, "row": row}
        return {"messages": [call], "jump_to": "tools"}

    async def _model_view(self, request: ModelRequest) -> ModelRequest:
        """The model's copy: failed attempts left out, and a card the person wrote past says that it was not done, or that nobody knows."""
        messages = _without_failed_attempts(request.messages)
        cards = [index for index, message in enumerate(messages) if _is_card(message)]
        if cards:
            context = _context(request.runtime)
            if _STATES not in context:
                repository = _repository()
                context[_STATES] = await repository.states(str(context.get("thread_id") or "")) if repository is not None else {}
            # A copied conversation has the messages without the rows. The message with an answer's outcome says itself what was done;
            # it may be the card of the service's next question, which also says whether an earlier answer was lost.
            attempts = [message.artifact["service_question_attempt"] for message in request.messages if _failed_attempt(message)]
            outcomes = [(message, message.artifact["service_question_outcome"]) for message in messages if _has(message, "service_question_outcome")]
            lost = {attempt["request_id"]: "unknown" for attempt in attempts if attempt.get("lost", True)}
            lost |= {_is_card(message): "unknown" for message, outcome in outcomes if outcome.get("lost_before")}
            told = {outcome["request_id"]: "answered" for _message_, outcome in outcomes}
            states = {**lost, **told, **context[_STATES]}
            for index in cards:
                card = messages[index]
                notice = _said(_NOTICES, states.get(_is_card(card), "not_answered"), card.artifact["human_input"].get("scope"))
                if notice:
                    vendor = card.artifact["human_input"].get("vendor") or ""
                    messages[index] = append_notice_for_model(card, _message_for(card, notice.replace("{vendor}", vendor)))
        return request.override(messages=messages) if messages != list(request.messages) else request

    @override
    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelCallResult:
        return handler(request)

    @override
    async def awrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelCallResult:
        return await handler(await self._model_view(request))


async def _cannot_show(vendor: str) -> str:
    product = (await asyncio.to_thread(client_identity)).name
    return words.CANNOT_SHOW.replace("{vendor}", vendor).replace("{product}", product)


def _message_for(card: ToolMessage, text: str) -> ToolMessage:
    return ToolMessage(content=text, tool_call_id=card.tool_call_id, name=card.name)
