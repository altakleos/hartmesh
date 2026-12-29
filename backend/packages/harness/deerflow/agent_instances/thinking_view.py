"""What a person is shown of a model's words in a synth's conversation: everything but its thinking.

A synth's thinking repeats what it was given, its memory included, so nobody reads it, the owner
neither. Only what is read out changes: checkpoints and run events keep what the model sent.

What thinking is stands in one place, :mod:`deerflow.utils.thinking`, which also decides what a
model is no longer given. Complete messages go through :func:`message_without_thinking`, which
``without_hidden_context`` calls for every message it walks. A ``<think>`` element can arrive split
over many pieces of a live answer, which no single piece shows, so the run cleans each piece as it
publishes it (:class:`LiveThinking`).
"""

from __future__ import annotations

from typing import Any

from deerflow.utils.llm_text import reasoning_spans
from deerflow.utils.thinking import THINKING_GONE_KEY, has_unopened_thinking, is_assistant_message, without_thinking

#: Says of a message that thinking was left out of it, so the page can tell it from an empty one.
THINKING_HIDDEN_KEY = "thinking_hidden"
#: Set on a tool result whose thinking was left out before it was made, so people may read it.
THINKING_CUT_KEY = "thinking_cut"
#: What may still become an opening tag, so it waits for the next piece.
_OPENINGS = ("<think", "<think/")


def message_without_thinking(message: dict, *, inline: bool = True) -> dict:
    """A serialized message without thinking; ``message`` itself when it holds none or is not the model's.

    ``inline=False`` is for a live piece, whose text the run has already cleaned.
    """
    if not is_assistant_message(message):
        return message
    cleaned = without_thinking(message, inline=inline)
    if cleaned is message:
        return message
    before = message.get("additional_kwargs") or {}
    kwargs = {key: item for key, item in cleaned["additional_kwargs"].items() if key != THINKING_GONE_KEY or key in before}
    return {**cleaned, "additional_kwargs": {**kwargs, THINKING_HIDDEN_KEY: True}}


class LiveThinking:
    """Each live piece of one run without its inline thinking, the run's answer text only.

    Holds one small state per message. A tag split between pieces is held back until the next piece
    tells what it is, so nothing of an element is ever let through, and white space until a word
    follows it: a chat app shows these pieces, then publishes :func:`~deerflow.utils.thinking.answer_text`.
    """

    def __init__(self) -> None:
        self._answers: dict[Any, _Scan] = {}
        self._withdrawn: list[str] = []

    def clean(self, payload: Any) -> Any:
        """A serialized ``[piece, metadata]`` frame as it may be published; ``payload`` itself if it may as it is."""
        if not isinstance(payload, list) or len(payload) != 2:
            return payload
        message, metadata = payload
        if not isinstance(message, dict) or message.get("type") != "AIMessageChunk":
            return payload
        content = message.get("content")
        if not content or not isinstance(content, (str, list)):
            return payload
        identity = message.get("id")
        scan = self._answers.get(identity)
        if scan is None:
            scan = self._answers[identity] = _Scan()
        shown = scan.feed(content) if isinstance(content, str) else [self._block(scan, block) for block in content]
        if not scan.unopened and ">" in str(content) and "</" in scan.raw and has_unopened_thinking(scan.raw):
            scan.unopened = True
            if identity:
                self._withdrawn.append(identity)
        if shown == content:
            return payload
        if scan.removed:
            message = {**message, "additional_kwargs": {**(message.get("additional_kwargs") or {}), THINKING_HIDDEN_KEY: True}}
        return [{**message, "content": shown}, metadata]

    def taken_back(self, payload: Any) -> bool:
        """Whether what a chat app showed of this piece's message turned out to be thinking."""
        if not isinstance(payload, list) or not payload or not isinstance(payload[0], dict):
            return False
        scan = self._answers.get(payload[0].get("id"))
        return scan is not None and scan.unopened

    def withdrawals(self) -> list[str]:
        """The messages newly found to have shown thinking, each once."""
        found, self._withdrawn = self._withdrawn, []
        return found

    def _block(self, scan: _Scan, block: Any) -> Any:
        if isinstance(block, str):
            return scan.feed(block)
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(text := block.get("text"), str):
            return {**block, "text": scan.feed(text)}
        return block


class _Scan:
    """``reasoning_spans``, the reading a complete answer gets, over a text that is still growing."""

    __slots__ = ("raw", "sent", "held", "open", "ended", "removed", "spoke", "space", "unopened")

    def __init__(self) -> None:
        self.raw = ""
        #: How much of the text outside thinking has been let through.
        self.sent = 0
        #: Whether an end of the text waits to be told apart from a tag.
        self.held = False
        #: Whether the text ends inside an element that is still open.
        self.open = False
        #: Whether the text ends with a closing tag, which a backtick next would make a quoted one.
        self.ended = False
        self.removed = False
        self.spoke = False
        #: White space that no word has followed yet.
        self.space = ""
        self.unopened = False

    def feed(self, piece: str) -> str:
        text = self._outside(piece)
        if not self.spoke:
            text = text.lstrip()
        text = self.space + text
        shown = text.rstrip()
        self.space = text[len(shown) :]
        self.spoke = self.spoke or bool(shown)
        return shown

    def _outside(self, piece: str) -> str:
        """What ``piece`` adds to the text outside thinking."""
        if not piece:
            return piece
        self.raw += piece
        if self.open and ">" not in piece:
            return ""
        if not (self.open or self.held or "<" in piece or (self.ended and piece.startswith("`"))):
            self.ended = False
            self.sent += len(piece)
            return piece
        spans = list(reasoning_spans(self.raw, transcript=True, cut=True))
        parts, start = [], 0
        for left, right in spans:
            parts.append(self.raw[start:left])
            start = right
        parts.append(self.raw[start:])
        outside = "".join(parts)
        reaches_end = bool(spans) and spans[-1][1] == len(self.raw)
        # Only an element that is still open takes more text with it.
        self.open = reaches_end and list(reasoning_spans(self.raw + " ", transcript=True, cut=True))[-1][1] > len(self.raw)
        self.ended = reaches_end and not self.open
        self.removed = self.removed or bool(spans)
        end = len(outside)
        self.held = False
        if not reaches_end and (tag := outside.rfind("<")) >= 0 and any(opening.startswith(outside[tag:].lower()) for opening in _OPENINGS):
            end, self.held = tag, True
        shown = outside[self.sent : end]
        self.sent = max(self.sent, end)
        return shown
