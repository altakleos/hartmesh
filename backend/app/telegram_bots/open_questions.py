"""One look, before the handlers that take typed answers, for a question that a new message may answer.

Each handler used to open a transaction of its own to find that no question of its kind waits. The look saves
the message, reads the open question once and names the handlers that are still to be asked. It decides
nothing else: a handler checks the person, the question and the message again in the transaction that acts.
"""

from copy import deepcopy
from dataclasses import dataclass

from app.telegram_bots.callbacks import CallbackRow, Prompts
from deerflow.utils.file_io import await_drained
from deerflow.utils.storable_text import without_nul

# The services that take typed answers, in the order in which they are asked. Each names the kinds of question
# that it takes in ``purposes``; a question that none of them names is put to every one.
TAKERS = ("settings_prompts", "task_changes", "work_chat", "work_text_inputs", "human_inputs")


@dataclass(frozen=True)
class Look:
    question: CallbackRow | None
    untied: bool = False  # A request in the chat may be what the message answers, without a question for typing.

    @property
    def ordinary(self) -> bool:
        return self.question is None and not self.untied


def asked(prompt, question):
    """The prompt that a handler found, unless it replaced the question that was open when the message came."""
    return prompt if question is None or prompt is None or prompt.id == question.id else None


def takers(services, look: Look | None) -> tuple[str, ...]:
    if look is None:
        return TAKERS
    if look.question is None:
        return ()
    purpose = look.question.payload.get("purpose")
    first = next((index for index, name in enumerate(TAKERS) if purpose in getattr(getattr(services, name, None), "purposes", ())), 0)
    return TAKERS[first:]


def _typed(message) -> bool:
    return (
        type(message.text) is str
        and bool(without_nul(message.text).strip())
        and message.reply_to_message is None
        and not (message.photo or message.document or message.voice or message.audio or message.video)
        and message.media_group_id is None
        and message.forward_origin is None
        and message.is_automatic_forward is not True
        and all(message.api_kwargs.get(key) is None for key in ("forward_from", "forward_from_chat", "forward_sender_name", "forward_date"))
    )


async def look(services, channel, update, *, captured_link) -> Look | None:
    """None sends the message to every handler: a reply, a forward, a file, or a message that was saved before."""
    commands, callbacks = getattr(services, "commands", None), getattr(services, "callbacks", None)
    link, message = deepcopy(captured_link), update.message
    if commands is None or callbacks is None or not _typed(message):
        return None
    guard = commands._guard(channel, link)

    async def perform():
        async with callbacks.writer(link, guard) as writer:
            origin, created = await services.outbox.inbox.accept(link, update, sanitized_input={"type": "text", "text": without_nul(message.text)}, session=writer)
            if not created:
                return None
            question = await Prompts(callbacks).current(link, origin.chat_id, origin.message_thread_id, guard=guard, session=writer)
            work = getattr(services, "work_text_inputs", None)
            untied = question is None and work is not None and await work.untied.locator.find(link, origin, guard=guard, session=writer) is not None
        return Look(question, untied)

    return await await_drained(perform())
