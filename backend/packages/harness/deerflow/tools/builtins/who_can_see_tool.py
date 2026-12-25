"""Tool with the content of the page "Who can see what", for questions about privacy and about the model."""

import logging
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal

from langchain_core.tools import BaseTool, tool
from pydantic import Field

from deerflow.models.run_findings import findings_for
from deerflow.tools.types import Runtime

logger = logging.getLogger(__name__)

NAME = "who_can_see_what"

# Arguments: display names of the configured model and of the latest one to answer in this run.
Read = Callable[[str, str | None], Awaitable[str]]


class Unreadable(Exception):
    """It could not be read; the message is what the AI may still be told, such as where the page is."""


WHO_CAN_SEE_PROMPT = f"""

<who_can_see_what>
Use {NAME} for any question about privacy or about yourself as a model: your name and maker, where messages are sent and in which countries, training on them, readers of a chat, the server's operator, if a detail may be typed in here.
Use it again for every such question, as settings change.
Its result is your only source, and all of it may be repeated to the person. Cover each thing they asked.
Report gaps plainly as "not known". List all the companies, not a selection. Leave out your own knowledge of companies, models and countries.
</who_can_see_what>"""


def who_can_see_tool(read: Read, *, model: str, channel: str | None) -> BaseTool:
    @tool(NAME, response_format="content_and_artifact")
    async def who_can_see_what(
        runtime: Runtime,
        about: Annotated[
            Literal["people", "models"],
            Field(description="people: readers of a chat, storage, the operator of the server. models: the model itself, recipient companies and their countries."),
        ] = "people",
    ):
        """Look up the readers and recipients of messages on this installation, from colleagues to AI companies. Read-only; always returns the complete page."""
        context = runtime.context if isinstance(runtime.context, dict) else {}
        answered = next((answer["display_name"] for answer in reversed(findings_for(context.get("run_id"), context).answers) if not answer["subagent"]), None)
        try:
            told = await read(model, answered)
        except Exception as error:
            logger.warning("Could not read who can see what", exc_info=True)
            told = "This could not be read right now. Say that you can't tell at the moment, and answer nothing from memory."
            if isinstance(error, Unreadable):
                told = f"{told}\n\n{error}"
        if channel:
            return f"{told}\n\nNo button can be shown in this chat. If there is a sentence above on where the person finds this, end your answer with it.", None
        return (
            f"{told}\n\nA button that opens the page with these facts is shown under your answer. Do not describe where the page is.",
            {"who_can_see": {"part": about}},
        )

    return who_can_see_what
