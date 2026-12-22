"""Utilities for normalizing LLM response text before structured parsing."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator

# A word boundary also accepts punctuation in unrelated XML/HTML tag names.
# Keep the exact unfinished prefix for leading-summary cleanup.
# Accept the self-closing delimiter without treating <think/other> as reasoning.
_THINK_OPEN_PREFIX_RE = re.compile(r"<think(?=[\s>]|/>|$)", re.IGNORECASE)
_THINK_CLOSE_PREFIX_RE = re.compile(r"</think", re.IGNORECASE)


# A bare link destination ends at whitespace. Task markers need a list prefix.
_JSON_PROSE_TOKEN_RE = re.compile(
    r"^[ \t]*(?:[-+*]|[0-9]{1,9}[.)])[ \t]+\[[ xX]\](?=[ \t]|\r?$)"
    r"|\[(?:[^\[\]\r\n]|\[[^\[\]\r\n]*\])*\]\([ \t]*+"
    r"(?:<[^<>\r\n]*>|(?:[^()<>\s]|\([^()<>\s]*\))*+)"
    r"""(?:[ \t]++(?:"[^"\r\n]*"|'[^'\r\n]*'|\([^()\r\n]*\)))?[ \t]*+\)"""
    r"|(?P<container>[\[{])",
    re.MULTILINE,
)
# Quotes other than JSON's and bare keys cannot decode, but still show a second answer.
_JSON_CONTAINER_START_RE = re.compile(
    r"""\{[ \t\r\n]*+(?=["'\u201c\u2018}]|[^\W\d][\w$-]*+[ \t\r\n]*+:)"""
    r"""|\[[ \t\r\n]*+(?=[\[\]{"'\u201c\u20180-9-]|true\b|false\b|null\b|NaN\b|Infinity\b)"""
)
_MAX_EXTRA_JSON_CANDIDATE_CHECKS = 32
_NUMERIC_CITATION_RE = re.compile(r"\[[0-9]+(?:[ \t]*,[ \t]*[0-9]+)*\]")
# A half-open range such as [0, 1).
_NUMERIC_RANGE_RE = re.compile(r"\[[ \t]*-?[0-9]+(?:\.[0-9]+)?[ \t]*,[ \t]*-?[0-9]+(?:\.[0-9]+)?[ \t]*\)")
# Closed words such as [the report], but not a literal, a key or a quoted value.
_BRACKETED_WORDS_RE = re.compile(r"\[(?!(?:true|false|null|none|nan|infinity)\b)[^\W\d_][^\[\]{}\":=\r\n]*\]", re.IGNORECASE)
_BACKTICK_FENCE_LINE_RE = re.compile(r"^[ \t]*(?P<delimiter>`{3,})(?P<info>[^`\r\n]*)\r?$", re.MULTILINE)
_JSON_FENCE_BODY_RE = re.compile(r"\s*(?=[\[{])")


def _split_json_fence(text: str) -> tuple[str, tuple[str, str]] | None:
    """Split out the first complete JSON fence in one pass over delimiter lines."""
    opening: re.Match[str] | None = None
    body_start: int | None = None
    for line in _BACKTICK_FENCE_LINE_RE.finditer(text):
        info = line["info"].strip()
        if opening is not None:
            closing_width = line.end("delimiter") - line.start("delimiter")
            if info or closing_width < opening.end("delimiter") - opening.start("delimiter"):
                continue
            if body_start is not None:
                return text[body_start : line.start()], (text[: opening.start()], text[line.end() :])
            opening = None
            continue

        opening = line
        if info.casefold() in ("", "json") and line.end() < len(text):
            body = _JSON_FENCE_BODY_RE.match(text, line.end() + 1)
            if body is not None:
                body_start = body.end()
    return None


def _json_container_offsets(text: str) -> Iterator[int]:
    """Find container openers outside Markdown links and task markers."""
    for token in _JSON_PROSE_TOKEN_RE.finditer(text):
        if token["container"]:
            yield token.start()


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    # A correction must not silently replace an earlier verdict or objective.
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON member.")
    return result


def _reject_json_constant(_value: str) -> object:
    raise ValueError("Nonstandard JSON number.")


def decode_json_payload(text: str) -> object:
    """Decode a single outer container, allowing prose, citations and links.

    Reject ambiguous prose if checking the remaining container candidates
    requires too many decodes.
    """
    text = strip_think_blocks_outside_json_strings(text)
    fence = _split_json_fence(text)
    if fence is not None:
        candidate, surrounding = fence
    else:
        words_before = False
        for start in _json_container_offsets(text):
            if _NUMERIC_RANGE_RE.match(text, start):
                continue
            if _BRACKETED_WORDS_RE.match(text, start):
                words_before = True
                continue
            # A numeric bracket after prose can be a citation. A container
            # at the start of the reply still goes through caller validation.
            if start > 0 and _NUMERIC_CITATION_RE.match(text, start):
                continue
            # Before an array, bracketed words can be its first, unquoted version.
            if words_before and text[start] == "[":
                raise ValueError("Ambiguous brackets before the JSON payload.")
            candidate = text[start:]
            break
        else:
            raise ValueError("JSON payload was not found.")
        surrounding = ()

    decoder = json.JSONDecoder(object_pairs_hook=_unique_json_object, parse_constant=_reject_json_constant)
    value, end = decoder.raw_decode(candidate)
    remaining_checks = _MAX_EXTRA_JSON_CANDIDATE_CHECKS
    incomplete = False
    # Keep the closing delimiter so an inline suffix stays on the JSON line.
    for prose in (*surrounding, candidate[end - 1 :]):
        for start in _json_container_offsets(prose):
            if _NUMERIC_CITATION_RE.match(prose, start) or _NUMERIC_RANGE_RE.match(prose, start) or not _JSON_CONTAINER_START_RE.match(prose, start):
                continue
            # A failed decode may scan the full text to build its error. Cap
            # attempts across the response so ambiguous prose cannot repeat
            # that work without bound. Callers can retry a rejected payload.
            if remaining_checks == 0:
                raise ValueError("Too many ambiguous JSON payload candidates.")
            remaining_checks -= 1
            try:
                decoder.raw_decode(prose, idx=start)
            except json.JSONDecodeError:
                # A cut-off correction cannot confirm the first answer. Keep
                # the bounded scan so nested or repeated candidates count too.
                incomplete = True
                continue
            raise ValueError("More than one JSON payload was found.")
    if incomplete:
        raise ValueError("Additional JSON payload could not be decoded.")
    return value


def _find_tag_end(text: str, start: int) -> int:
    """Find the closing delimiter outside single- or double-quoted attributes."""
    quote = ""
    for index in range(start, len(text)):
        char = text[index]
        if quote:
            if char == quote:
                quote = ""
        elif char in {"'", '"'}:
            quote = char
        elif char == ">":
            return index
    return -1


def _is_self_closing_think_tag(text: str, start: int, end: int) -> bool:
    """Recognize a terminal slash only when it is outside quoted attributes."""
    if text[end - 2] != "/":
        return False
    quote = ""
    for char in text[start : end - 1]:
        if quote:
            if char == quote:
                quote = ""
        elif char in {"'", '"'}:
            quote = char
    return not quote


def ends_quoted_pair(text: str, start: int, closing: int, end: int) -> bool:
    """Whether a closing tag ends a `<think>...</think>` example in inline code.

    Reasoning can quote the whole pair. Its closing tag must not release the
    private text after it. ``start`` is where the reasoning begins.
    """
    if text[end : end + 1] != "`":
        return False
    quote = text.rfind("`", start, closing)
    body = text[quote + 1 : closing]
    return quote >= 0 and body[:7].lower() == "<think>" and "\n" not in body and "\r" not in body


def _find_think_close(text: str, start: int) -> tuple[int, int] | None:
    """Find the first closing tag, allowing whitespace before its final ``>``."""
    opening = start
    while match := _THINK_CLOSE_PREFIX_RE.search(text, start):
        end = match.end()
        while end < len(text) and text[end].isspace():
            end += 1
        if end < len(text) and text[end] == ">" and not ends_quoted_pair(text, opening, match.start(), end + 1):
            return match.start(), end + 1
        start = match.end()
    return None


def reasoning_spans(text: str, *, transcript: bool, truncate_unclosed: bool = True, cut: bool = False) -> Iterator[tuple[int, int]]:
    """Locate reasoning in a single scan, including tags split across text deltas.

    In a transcript, a bare tag after a quoted one is more of the same example,
    unless the reply was ``cut``: then it can be reasoning that never ended.
    """
    start = 0
    quoted = False
    while match := _THINK_OPEN_PREFIX_RE.search(text, start):
        if transcript and match.start() and text[match.start() - 1] == "`":
            quoted = True
            start = match.end()
            continue
        end = _find_tag_end(text, match.end())
        if end < 0:
            if transcript and truncate_unclosed:
                yield match.start(), len(text)
            return
        start = end + 1
        if not _is_self_closing_think_tag(text, match.start(), start):
            closing = _find_think_close(text, start)
            if closing is None:
                example = quoted and not cut and _THINK_CLOSE_PREFIX_RE.search(text, start) is None
                if truncate_unclosed and not example:
                    yield match.start(), len(text)
                return
            start = closing[1]
        yield match.start(), start


def strip_think_blocks(text: str, *, truncate_unclosed: bool = True, transcript: bool = False, cut: bool = False) -> str:
    """Remove inline reasoning ``<think>`` blocks from a model response.

    Complete ``<think>...</think>`` blocks are always removed. Self-closing
    ``<think/>`` tags are empty blocks and leave following text intact. A dangling,
    unclosed ``<think>`` open tag is treated as a model that was truncated
    mid-thought: when ``truncate_unclosed`` is True (the default, used by JSON
    parsers like suggestions/goal where trailing garbage must be dropped) the
    text is cut at that tag. Callers that may legitimately echo a literal
    ``<think>`` substring in their output (e.g. the input polisher rewriting a
    draft that mentions the tag) pass ``truncate_unclosed=False`` so the tag is
    preserved instead of silently discarding the rest of the text.

    For transcript evidence also suppress a truncated opening tag, but keep a
    literal example immediately after a backtick, as the page does.
    """
    parts: list[str] = []
    start = 0
    for left, right in reasoning_spans(text, transcript=transcript, truncate_unclosed=truncate_unclosed, cut=cut):
        parts.append(text[start:left])
        start = right
    parts.append(text[start:])
    return "".join(parts).strip()


def strip_leading_think_blocks(text: str) -> str:
    """Remove leading reasoning for display summaries, leaving tags in the answer intact.

    Unlike structured-response parsing, a displayed answer may explain the
    tag in prose or code. Only a leading XML-style reasoning section is
    removed; an unfinished section has no answer to summarize. Leading
    self-closing tags are removed as empty reasoning sections.
    """
    start = 0
    while True:
        whitespace_start = start
        while start < len(text) and (text[start].isspace() or text[start] == "\ufeff"):
            start += 1
        newline = text.rfind("\n", whitespace_start, start)
        indent = text[max(newline + 1, whitespace_start) : start]
        if (whitespace_start == 0 or newline >= 0) and ("\t" in indent or indent.startswith("    ")):
            break  # Root-level indented Markdown code is a literal example.
        opening = _THINK_OPEN_PREFIX_RE.match(text, start)
        if opening is None:
            break
        end = _find_tag_end(text, opening.end())
        if end >= 0 and _is_self_closing_think_tag(text, start, end + 1):
            start = end + 1
            continue
        closing = _find_think_close(text, end + 1) if end >= 0 else None
        if closing is None:
            return ""
        start = closing[1]
    return text[start:].strip()


def strip_markdown_code_fence(text: str) -> str:
    """Remove a single wrapping markdown code fence without rewriting its body."""
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines(keepends=True)
    if len(lines) >= 3 and lines[0].startswith("```") and lines[-1].startswith("```"):
        return "".join(lines[1:-1]).strip()
    return stripped


def extract_response_text(content: object) -> str:
    """Extract textual content from common chat-model response content shapes."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") in ("text", "output_text"):
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts)
    if content is None:
        return ""
    return str(content)


def strip_think_blocks_outside_json_strings(text: str) -> str:
    """Remove reasoning while preserving tags inside JSON string values.

    A response can contain citation brackets before the payload or multiple
    containers, so preserve quoted data in each container. An unclosed
    reasoning tag outside a string truncates the response.
    """
    out: list[str] = []
    quote = False
    depth = 0
    index = 0
    while index < len(text):
        char = text[index]
        if quote:
            out.append(char)
            if char == "\\" and index + 1 < len(text):
                out.append(text[index + 1])
                index += 2
                continue
            if char == '"':
                quote = False
            index += 1
            continue
        if char == '"' and depth:
            quote = True
            out.append(char)
            index += 1
            continue
        if char in "{[":
            depth += 1
            out.append(char)
            index += 1
            continue
        if char in "}]" and depth:
            depth -= 1
        if char == "<":
            opening = _THINK_OPEN_PREFIX_RE.match(text, index)
            if opening is not None:
                end = _find_tag_end(text, opening.end())
                if end >= 0:
                    if _is_self_closing_think_tag(text, index, end + 1):
                        index = end + 1
                        continue
                    closing = _find_think_close(text, end + 1)
                    if closing is not None:
                        index = closing[1]
                        continue
                    # Unclosed outside a string: truncated mid-thought, so the
                    # remainder cannot hold a payload either.
                    return "".join(out).strip()
        out.append(char)
        index += 1
    return "".join(out).strip()
