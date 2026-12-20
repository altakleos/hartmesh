"""A model that sends nothing: what the factory builds for an entry that a state keeps from being asked.

When every key of a row is in a state (``deerflow.config.key_states``), the
row stays a row, and its entry is its first key's. Building that entry gives
``UnansweredChatModel``: every way of calling it raises ``ModelUnanswered``
before anything is sent and before any callback runs, so no observer records
a call that was never made.

``ModelSwitchMiddleware`` finds it before the call and asks the next place at
once. Work done with a model by itself (a title, a summary, a memory, the
thread goal, an extension's call) fails the way an ordinary failed call does,
and is retried when a following message comes.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any, NoReturn

from langchain_core.language_models import BaseChatModel


class ModelUnanswered(Exception):
    """No call was made: the key, or the model through the key, is in a state. ``cls`` is that state's class."""

    # Read where a failed call is logged: a call never sent has no answer and no traceback worth printing.
    sent = False

    def __init__(self, cls: str, entry: str | None = None) -> None:
        self.cls = cls
        self.entry = entry
        super().__init__(cls)

    def __str__(self) -> str:
        return f"{self.cls} (not sent)"


class UnansweredChatModel(BaseChatModel):
    """An entry in a state, built: it raises ``ModelUnanswered`` on every call and sends nothing."""

    cls: str
    entry: str | None = None

    @property
    def _llm_type(self) -> str:
        return "unanswered"

    def _refuse(self) -> NoReturn:
        raise ModelUnanswered(self.cls, self.entry)

    # Every call form refuses before LangChain's own wrapper starts a callback.

    def invoke(self, input: Any, config: Any = None, *, stop: Any = None, **kwargs: Any) -> Any:
        self._refuse()

    async def ainvoke(self, input: Any, config: Any = None, *, stop: Any = None, **kwargs: Any) -> Any:
        self._refuse()

    def stream(self, input: Any, config: Any = None, *, stop: Any = None, **kwargs: Any) -> Iterator[Any]:
        self._refuse()
        yield  # pragma: no cover - never reached

    async def astream(self, input: Any, config: Any = None, *, stop: Any = None, **kwargs: Any) -> AsyncIterator[Any]:
        self._refuse()
        yield  # pragma: no cover - never reached

    def batch(self, inputs: Any, config: Any = None, *, return_exceptions: bool = False, **kwargs: Any) -> Any:
        self._refuse()

    async def abatch(self, inputs: Any, config: Any = None, *, return_exceptions: bool = False, **kwargs: Any) -> Any:
        self._refuse()

    def generate(self, messages: Any, stop: Any = None, callbacks: Any = None, **kwargs: Any) -> Any:
        self._refuse()

    async def agenerate(self, messages: Any, stop: Any = None, callbacks: Any = None, **kwargs: Any) -> Any:
        self._refuse()

    def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any) -> Any:
        self._refuse()

    async def _agenerate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any) -> Any:
        self._refuse()

    def bind_tools(self, tools: Any, **kwargs: Any) -> UnansweredChatModel:
        # An agent binds its tools before each call; the call still sends nothing.
        return self


def unanswered_model(model: Any) -> UnansweredChatModel | None:
    """*model* itself, or the model a binding of it wraps, when that is an ``UnansweredChatModel``."""
    seen: set[int] = set()
    while model is not None and id(model) not in seen:
        if isinstance(model, UnansweredChatModel):
            return model
        seen.add(id(model))
        model = getattr(model, "bound", None)
    return None
