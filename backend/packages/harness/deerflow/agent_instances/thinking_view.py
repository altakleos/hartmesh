"""What a person is shown of a message in a synth's conversation: everything but the model's thinking.

A synth's thinking repeats what it was given, its memory included, so nobody reads it, the owner
neither. Only what is read out changes: checkpoints and run events keep what the model sent.
Thinking is found by where it stands (a field, a kind of content block, a ``<think>`` element in an
assistant's text), never by what it says.

Complete messages go through :func:`message_without_thinking`, which ``without_hidden_context`` calls
for every message it walks. A ``<think>`` element can arrive split over many pieces of a live answer,
which no single piece shows, so the run notes for each piece what may be shown of it (:class:`LiveThinking`).
"""

from __future__ import annotations

from typing import Any

from deerflow.utils.visible_message import _split_inline_reasoning

#: Metadata of a live message frame: the text of the piece without inline thinking.
LIVE_CONTENT_KEY = "deerflow_content_without_thinking"

_THINKING_KWARGS = frozenset({"reasoning_content", "reasoning", "reasoning_details", "thinking", "shown_thinking"})
_THINKING_BLOCKS = frozenset({"thinking", "redacted_thinking", "reasoning", "reasoning_content"})
_AI_TYPES = frozenset({"ai", "assistant", "AIMessageChunk"})
_OPEN = "<think>"
_CLOSE = "</think>"


def is_assistant_message(value: dict) -> bool:
    kind = value.get("type")
    return ("content" in value or "additional_kwargs" in value) and (isinstance(kind, str) and kind in _AI_TYPES or value.get("role") == "assistant")


def without_inline_thinking(text: str) -> str:
    """``text`` as the page reads it beside its thinking; unchanged where there is none."""
    return _split_inline_reasoning(text)[0] if _OPEN in text else text


def message_without_thinking(message: dict, *, inline: bool = True) -> dict:
    """A serialized assistant message without thinking; ``message`` itself when it held none.

    A live piece (``AIMessageChunk``) keeps its text: it can hold half an element, and what may be
    shown of it was noted beside it. ``inline=False`` keeps the text of a complete message too.
    """
    update: dict[str, Any] = {}
    kwargs = message.get("additional_kwargs")
    if isinstance(kwargs, dict) and not _THINKING_KWARGS.isdisjoint(kwargs):
        update["additional_kwargs"] = {key: item for key, item in kwargs.items() if key not in _THINKING_KWARGS}
    content = message.get("content")
    if isinstance(content, str):
        if inline and message.get("type") != "AIMessageChunk" and (text := without_inline_thinking(content)) != content:
            update["content"] = text
    elif isinstance(content, list):
        blocks = [block for item in content if (block := _block_without_thinking(item)) is not None]
        if len(blocks) != len(content) or any(left is not right for left, right in zip(blocks, content, strict=True)):
            update["content"] = blocks
    return {**message, **update} if update else message


def _block_without_thinking(block: Any) -> Any:
    if not isinstance(block, dict):
        return block
    kind = block.get("type")
    if isinstance(kind, str) and kind in _THINKING_BLOCKS:
        return None
    if kind == "non_standard" and isinstance(value := block.get("value"), dict):
        kept = _block_without_thinking(value)
        return None if kept is None else block if kept is value else {**block, "value": kept}
    # The page reads a ``thinking`` field of the first block, whatever its type.
    return {key: item for key, item in block.items() if key != "thinking"} if "thinking" in block else block


class LiveThinking:
    """Which of each live piece is not inline thinking, for one run.

    Holds one small state per message id. A tag split between pieces is held back until
    the next piece tells what it is, so nothing of an element is ever let through.
    """

    def __init__(self) -> None:
        self._messages: dict[str, _Scan] = {}

    def note(self, payload: Any) -> Any:
        """A serialized ``[piece, metadata]`` frame, with the text to show noted when it differs."""
        if not isinstance(payload, list) or len(payload) != 2:
            return payload
        message, metadata = payload
        if not isinstance(message, dict) or message.get("type") != "AIMessageChunk" or not isinstance(content := message.get("content"), str) or not content:
            return payload
        scan = self._messages.get(key := str(message.get("id")))
        if scan is None:
            scan = self._messages[key] = _Scan()
        shown = scan.feed(content)
        if shown == content or not isinstance(metadata, dict):
            return payload
        return [message, {**metadata, LIVE_CONTENT_KEY: shown}]


class _Scan:
    """The page's reading of ``<think>`` elements (``splitInlineReasoning``), a piece at a time."""

    __slots__ = ("inside", "held", "before", "quoted")

    def __init__(self) -> None:
        self.inside = False
        self.held = ""
        #: The character before what is read next: a tag right after a backtick is quoted.
        self.before = ""
        #: Inside an element, what followed its last backtick on the same line: the closer of a
        #: pair quoted there ends nothing.
        self.quoted = ""

    def feed(self, piece: str) -> str:
        if not self.inside and not self.held and "<" not in piece:
            self.before = piece[-1]
            return piece
        text, self.held = self.held + piece, ""
        shown: list[str] = []
        while text:
            tag = _CLOSE if self.inside else _OPEN
            found = text.find(tag)
            if found < 0:
                keep = next((size for size in range(min(len(tag) - 1, len(text)), 0, -1) if tag.startswith(text[-size:])), 0)
                passed, self.held = text[: len(text) - keep], text[len(text) - keep :]
                self._pass(passed, shown)
                break
            end = found + len(tag)
            if not self.inside:
                self._pass(text[:found], shown)
                if self.before == "`":
                    shown.append(tag)
                    self.before = ">"
                else:
                    self.inside, self.quoted = True, ""
            else:
                self._pass(text[:found], shown)
                body = self.quoted[1:]
                if body[:7].lower() == _OPEN:
                    if end == len(text):
                        # Whether a backtick follows decides it.
                        self.held = tag
                        break
                    if text[end] == "`":
                        self._pass(tag, shown)
                        text = text[end:]
                        continue
                self.inside, self.before = False, ">"
            text = text[end:]
        return "".join(shown)

    def _pass(self, text: str, shown: list[str]) -> None:
        """Take ``text``, which holds no tag to act on."""
        if not text:
            return
        if not self.inside:
            shown.append(text)
            self.before = text[-1]
            return
        tick = text.rfind("`")
        if tick >= 0:
            self.quoted = text[tick:]
        elif self.quoted:
            self.quoted += text
        if "\n" in self.quoted or "\r" in self.quoted:
            self.quoted = ""
