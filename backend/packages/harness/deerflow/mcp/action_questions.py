"""Private synchronous exchanges. Only the action owner may supply a saved round.

The owner authenticates the round, binds it to the exact prepared action and
checks the requester and deadline. It must call answer again at departure
and compare the continuation before durably releasing one exchange.
"""

import re
from dataclasses import asdict, dataclass
from inspect import iscoroutinefunction

from deerflow.mcp.draft_files import Route
from deerflow.mcp.service_questions import MAX_LABEL, MAX_REQUEST_STATE, MAX_ROUNDS, Choice, ServiceForm, input_responses, read_form, read_request_state
from deerflow.mcp.tool_descriptions import _digest, _validate_json


@dataclass(frozen=True, repr=False)
class Scope:
    """Verified meaning of one offered value, independent of its label."""

    duration: str  # once | lasting
    decision: str  # consent | refusal


@dataclass(frozen=True, repr=False)
class Exchange:
    """Original arguments and optionally one answer. Round zero is the initial call."""

    route: Route
    attempt: str
    payload: bytes
    continuation: dict | None = None
    retry: bool = False
    round_number: int = 0

    @property
    def digest(self) -> str:
        """An adapter receipt must cover this exact exchange, including any answer."""
        return _digest([asdict(self.route), self.attempt, self.payload.decode(), self.continuation, self.retry, self.round_number])


@dataclass(frozen=True, repr=False)
class Reply:
    """Trusted evidence from the receiver for the current exchange only.

    A question requires affirmative evidence of no prior effect. On a retry,
    covers_both attests the same wait for the original submission too. Expiry
    is an optional verified UTC timestamp. Ignore such claims in the form.
    """

    outcome: str
    result: dict | None = None
    expires: float | None = None
    covers_both: bool = False
    before_effect: bool = False
    exchange: str | None = None


def _synchronous(fn) -> bool:
    return callable(fn) and not iscoroutinefunction(fn) and not iscoroutinefunction(fn.__call__)


def _live(number, expires, now):
    if type(number) is not int or not 1 <= number <= MAX_ROUNDS:
        raise ValueError
    if expires is not None and (type(expires) not in (int, float) or not now < expires < 253402300800):
        raise ValueError


def _words(value: str) -> list[str]:
    # Same whole words as service_questions.choice_kind, including combinations.
    return re.split(r"[^A-Z]+", value.upper())


def _consistent(value: str, refusal: bool) -> bool:
    words = _words(value)
    if "DENY" in words:
        return refusal
    return "ALLOW" not in words or not refusal


def _validate(exchange: Exchange) -> None:
    if type(exchange.attempt) is not str or not exchange.attempt or type(exchange.payload) is not bytes or not exchange.payload:
        raise ValueError
    if type(exchange.retry) is not bool or type(exchange.round_number) is not int:
        raise ValueError
    answer = exchange.continuation
    if answer is None:
        if exchange.round_number != 0:
            raise ValueError
        return
    if exchange.retry or not 1 <= exchange.round_number <= MAX_ROUNDS:
        raise ValueError
    if type(answer) is not dict or answer.keys() != {"refusal", "requestState", "inputResponses"} or type(answer["refusal"]) is not bool or not read_request_state(answer):
        raise ValueError
    responses = answer["inputResponses"]
    if type(responses) is not dict or len(responses) != 1:
        raise ValueError
    (response,) = responses.values()
    content = response.get("content") if type(response) is dict and response.get("action") == "accept" else None
    if type(content) is not dict or len(content) != 1:
        raise ValueError
    (value,) = content.values()
    if type(value) is not str or not 0 < len(value) <= MAX_LABEL or not _consistent(value, answer["refusal"]):
        raise ValueError


class Adapter:
    """Controlled in-process doubles only. No network client or fallback.

    send(exchange) returns a Reply. declare(route, value) reads local trusted
    declarations for this operation and returns a Scope or None. Neither
    callback may retry or substitute a different operation.
    """

    def __init__(self, route: Route, send, declare, *, items=None):
        if type(route) is not Route or not _synchronous(send) or not _synchronous(declare):
            raise ValueError
        self._route, self._send, self._declare = route, send, declare
        self.items = items

    def supports(self, route: Route) -> bool:
        return type(route) is Route and route == self._route

    def _scope(self, choice: Choice) -> dict | None:
        try:
            scope = self._declare(self._route, choice.value)
        except Exception:
            return None
        if type(scope) is not Scope or scope.duration not in ("once", "lasting") or scope.decision not in ("consent", "refusal"):
            return None
        if not _consistent(choice.value, scope.decision == "refusal"):
            return None
        return asdict(scope)

    def question(self, reply: Reply, *, number: int, retry: bool, now: float) -> dict:
        """Retain only the validated form, state and adapter declarations."""
        if type(reply) is not Reply or reply.outcome != "question" or reply.before_effect is not True or (retry and reply.covers_both is not True):
            raise ValueError
        _live(number, reply.expires, now)
        result = reply.result
        if type(result) is not dict or result.get("resultType") != "input_required" or result.get("isError", False) is not False or not isinstance(result.get("content"), list | None):
            raise ValueError
        _validate_json(result)
        form, state = read_form(result), read_request_state(result)
        if not form or not state or max(len(form.key), len(form.field)) > MAX_REQUEST_STATE:
            raise ValueError
        scopes = {choice.value: self._scope(choice) for choice in form.choices}
        return dict(number=number, expires=reply.expires, route=_digest(asdict(self._route)), form=form.to_json(), state=state, scopes=scopes)

    def view(self, question: dict, *, admin: bool, company: bool, now: float) -> dict:
        """Return only current options for the authenticated requester."""
        _live(question["number"], question["expires"], now)
        if question["route"] != _digest(asdict(self._route)) or type(company) is not bool or type(admin) is not bool:
            raise ValueError
        form = ServiceForm.from_json(question["form"])
        choices = []
        for choice in form.choices:
            scope = question["scopes"].get(choice.value)
            if not scope or scope != self._scope(choice):
                continue
            # DENY has priority in choice_kind. Check ALWAYS independently.
            lasting = scope["duration"] == "lasting" or "ALWAYS" in _words(choice.value)
            if lasting and company and not admin:
                continue
            choices.append(dict(value=choice.value, label=choice.label, kind=choice.kind, duration="lasting" if lasting else "once", decision=scope["decision"]))
        return dict(title=form.title, message=form.message, choices=choices)

    def answer(self, question: dict, value: str, *, admin: bool, company: bool, now: float) -> dict:
        """Accepting a form conveys its exact value, including a refusal."""
        view = self.view(question, admin=admin, company=company, now=now)
        for choice in view["choices"]:
            if type(value) is str and value == choice["value"]:
                form = ServiceForm.from_json(question["form"])
                return dict(requestState=question["state"], inputResponses=input_responses(form, value), refusal=choice["decision"] == "refusal")
        raise ValueError

    def submit(self, exchange: Exchange, *, before_send) -> Reply:
        """Call the receiver once after the owner's durable final check or raise before departure."""
        if type(exchange) is not Exchange or not self.supports(exchange.route) or not _synchronous(before_send):
            raise ValueError
        _validate(exchange)
        refusal = exchange.continuation is not None and exchange.continuation["refusal"]
        before_send()
        try:
            reply = self._send(exchange)
        except Exception:
            return Reply("unknown")
        if type(reply) is Reply and reply.outcome == "stale" and self.items is not None and reply.before_effect is True and reply.exchange == exchange.digest:
            return reply
        if type(reply) is not Reply or reply.outcome not in ("success", "unsent", "accepted", "lost", "expired", "question", "unknown"):
            return Reply("unknown")
        if reply.outcome == "question" and refusal:
            return Reply("unsent" if reply.before_effect is True else "unknown")
        return reply
