"""Run the early steer check inside a hook that is already in the graph.

Each ``after_model`` hook is a graph step and counts against
``recursion_limit``, once per model call. The lead agent therefore gives the
check of ``RunInputReplanMiddleware`` to the next hook outside the token and
finish-reason guards instead of adding a hook for it.
"""

from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Any

from langchain.agents.middleware import hook_config

AfterModel = Callable[[Any, Any, Any], Awaitable[dict | None]]


def checks_steer_first(after_model: AfterModel) -> AfterModel:
    """Let the instance's ``steer_replan``, when set, answer before its own hook."""

    @hook_config(can_jump_to=["model"])
    @wraps(after_model)
    async def aafter_model(self, state, runtime):
        replan = getattr(self, "steer_replan", None)
        if replan is not None and (update := await replan(state, runtime)) is not None:
            return update
        return await after_model(self, state, runtime)

    return aafter_model
