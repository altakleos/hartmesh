"""Tell the model what a new chat asked, while it reads the reply to it.

A reply to an asking row carries the row's id in
``additional_kwargs["starter"]``. The id only picks among the product's own
rows: the question comes from that list and the instruction from here, so an
invented one has no effect. The note exists in the model request only,
for as long as that message is the newest one a person wrote. It is never a
state update, so no checkpoint, title, memory, share or export holds it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import override

from deerflow_extension_api import ContentKind, provenance_kwargs
from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ModelCallResult, ModelRequest, ModelResponse
from langchain_core.messages import HumanMessage

from deerflow.agents.language import ui_locale
from deerflow.agents.middlewares.message_utils import latest_genuine_user_message
from deerflow.config.starter_catalog import load_starters
from deerflow.config.ui_config import product_name

STARTER_KEY = "starter"

_INSTRUCTION = """<opening_question>
The next message answers a question this product put to the person on an empty new chat: "{question}"
How to reply:
- Use their language.
- A request in their words comes first: carry it out.
- After that, pick two or three concrete jobs you could take on from what they told you, each with the thing they would have to hand you.
- Promise nothing beyond what your available tools, skills and connected services really do. Where something is out of reach, say so.
- Close with a proposal to start on one of those jobs right away.
- When there is too little to go on, put a single question to them instead.
- Be brief. No catalogue of abilities.
</opening_question>"""


class StarterQuestionMiddleware(AgentMiddleware):
    """For the main assistant only: the rows are on its new chat."""

    def __init__(self, app_config):
        super().__init__()
        self._app_config = app_config
        # What each run was first told, so that an edit of the list during it changes nothing.
        self._told: dict[tuple, str | None] = {}

    def _question(self, row_id: str, locale: str | None, run_id: object) -> str | None:
        asked = (run_id, row_id, locale)
        if asked not in self._told:
            self._told[asked] = self._listed(row_id, locale)
        return self._told[asked]

    def _listed(self, row_id: str, locale: str | None) -> str | None:
        config = self._app_config
        rows = load_starters(config.product_pack.path, config.tenant_bundle.path, product=product_name(config)).rows
        language = "zh" if locale == "zh-CN" else "en"
        return next((row.question[language] for row in rows if row.id == row_id and row.does == "ask"), None)

    @staticmethod
    def _asked(request: ModelRequest) -> tuple[HumanMessage, str] | None:
        message = latest_genuine_user_message(request.messages)
        if message is not None:
            # A goal that goes on by itself is no reply to the person.
            later = request.messages[next(index for index, item in enumerate(request.messages) if item is message) + 1 :]
            if any(item.additional_kwargs.get("deerflow_goal_continuation") for item in later):
                return None
        row_id = message.additional_kwargs.get(STARTER_KEY) if message is not None else None
        return (message, row_id) if isinstance(row_id, str) and row_id else None

    @staticmethod
    def _with(request: ModelRequest, message: HumanMessage, question: str | None) -> ModelRequest:
        if question is None:
            return request
        note = HumanMessage(
            content=_INSTRUCTION.format(question=question),
            additional_kwargs={"hide_from_ui": True, **provenance_kwargs(ContentKind.MIDDLEWARE_INJECTION, "starter_question")},
        )
        index = next(position for position, item in enumerate(request.messages) if item is message)
        return request.override(messages=[*request.messages[:index], note, *request.messages[index:]])

    @staticmethod
    def _locale(request: ModelRequest) -> str | None:
        return ui_locale(getattr(request.runtime, "context", None))

    @staticmethod
    def _run(request: ModelRequest) -> object:
        context = getattr(request.runtime, "context", None)
        return context.get("run_id") if isinstance(context, dict) else None

    @override
    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelCallResult:
        if asked := self._asked(request):
            request = self._with(request, asked[0], self._question(asked[1], self._locale(request), self._run(request)))
        return handler(request)

    @override
    async def awrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelCallResult:
        if asked := self._asked(request):
            # The list is read from disk.
            request = self._with(request, asked[0], await asyncio.to_thread(self._question, asked[1], self._locale(request), self._run(request)))
        return await handler(request)
