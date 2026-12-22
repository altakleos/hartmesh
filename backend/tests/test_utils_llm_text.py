"""Tests for ``deerflow.utils.llm_text``."""

from __future__ import annotations

import json
import time
from unittest.mock import Mock

import pytest

from deerflow.utils import llm_text
from deerflow.utils.llm_text import (
    decode_json_payload,
    extract_response_text,
    strip_leading_think_blocks,
    strip_markdown_code_fence,
    strip_think_blocks,
)


@pytest.mark.parametrize("language", ["json", "JSON", ""])
@pytest.mark.parametrize("line_ending", ["\n", "\r\n"])
def test_decode_json_payload_accepts_a_complete_fence_after_citations(language: str, line_ending: str) -> None:
    text = line_ending.join(("Source [1].", f"  ```{language}\t", "", '{"satisfied": true}', "  ```\t", "See [2]."))

    assert decode_json_payload(text) == {"satisfied": True}


def test_decode_json_payload_handles_many_unterminated_fences(monkeypatch: pytest.MonkeyPatch) -> None:
    fence_body_pattern = Mock(wraps=llm_text._JSON_FENCE_BODY_RE)
    monkeypatch.setattr(llm_text, "_JSON_FENCE_BODY_RE", fence_body_pattern)
    text = '["Q1"]\n' + "```json\n{\n" * 12_000

    assert decode_json_payload(text) == ["Q1"]
    assert fence_body_pattern.match.call_count == 1


@pytest.mark.parametrize(
    "text",
    [
        'The [test output](report.txt) confirms it.\n{"satisfied": true}',
        '{"satisfied": true}\nSee ["Test output"](report.txt).',
        'See ["Test output"](report(1).txt).\n{"satisfied": true}',
        'See [test output](<report final.txt>).\n{"satisfied": true}',
        '{"satisfied": true}\nSee ["Test output"](report.txt "Final report").',
    ],
)
def test_decode_json_payload_ignores_markdown_links(text: str) -> None:
    assert decode_json_payload(text) == {"satisfied": True}


@pytest.mark.parametrize(
    "text",
    [
        '- [x] Tests passed\n{"satisfied": true}',
        '{"satisfied": true}\n- [ ] File the test report',
        '```json\n{"satisfied": true}\n```\n1. [ ] File the test report',
    ],
)
def test_decode_json_payload_ignores_markdown_task_markers(text: str) -> None:
    assert decode_json_payload(text) == {"satisfied": True}


def test_decode_json_payload_preserves_standalone_empty_array() -> None:
    assert decode_json_payload("[ ]") == []


@pytest.mark.parametrize("language", ["text", ""])
def test_decode_json_payload_skips_closed_non_json_fence(language: str) -> None:
    text = f'```{language}\nTests passed\n```\n[Full report](report.txt)\n```json\n{{"satisfied": true}}\n```'

    assert decode_json_payload(text) == {"satisfied": True}


def test_decode_json_payload_keeps_shorter_fences_inside_code() -> None:
    log = "````text\n```\n[Full report](report.txt)\n````"
    text = log + '\n```json\n{"satisfied": true}\n```'

    assert decode_json_payload(text) == {"satisfied": True}


def test_decode_json_payload_preserves_array_before_parenthetical_prose() -> None:
    assert decode_json_payload('["Q1"](the answer is above)') == ["Q1"]


@pytest.mark.parametrize(
    "text",
    [
        '{"satisfied": true}\nSee ["Test output"](report.txt).\n{"satisfied": false}',
        '{"satisfied": true}\n["A second answer"](explanation follows here)',
        '{"satisfied": true} - [ ] File the test report',
    ],
)
def test_decode_json_payload_rejects_an_extra_payload(text: str) -> None:

    with pytest.raises(ValueError, match="More than one JSON payload"):
        decode_json_payload(text)


def test_decode_json_payload_skips_text_that_cannot_start_a_container(monkeypatch: pytest.MonkeyPatch) -> None:
    decoder = Mock(wraps=json.JSONDecoder())
    monkeypatch.setattr(llm_text.json, "JSONDecoder", Mock(return_value=decoder))
    text = '["Q1"]\n' + "{not-json\n" * 256

    assert decode_json_payload(text) == ["Q1"]
    assert decoder.raw_decode.call_count == 1


def test_decode_json_payload_limits_ambiguous_prose_scans(monkeypatch: pytest.MonkeyPatch) -> None:
    decoder = Mock(wraps=json.JSONDecoder())
    monkeypatch.setattr(llm_text.json, "JSONDecoder", Mock(return_value=decoder))
    text = '["Q1"]\n' + '{"key": invalid}\n' * 256

    with pytest.raises(ValueError, match="Too many ambiguous JSON payload candidates"):
        decode_json_payload(text)

    assert decoder.raw_decode.call_count == 1 + llm_text._MAX_EXTRA_JSON_CANDIDATE_CHECKS


@pytest.mark.parametrize("cleaner", [strip_think_blocks, strip_leading_think_blocks])
@pytest.mark.parametrize("tag", ['<think note=">"/>', "<think note='>'/>", '<THINK note="a > b" />'])
def test_self_closing_think_attributes_preserve_answer(cleaner, tag):
    assert cleaner(tag + '{"answer":"yes"}') == '{"answer":"yes"}'


@pytest.mark.parametrize("cleaner", [strip_think_blocks, strip_leading_think_blocks])
def test_quoted_slash_angle_is_not_a_self_closing_tag(cleaner):
    assert cleaner('<think note="/>">reasoning</think>answer') == "answer"


@pytest.mark.parametrize("cleaner", [strip_think_blocks, strip_leading_think_blocks])
def test_many_quoted_delimiters_in_empty_think_tag(cleaner):
    assert cleaner('<think note="' + ">" * 100000 + '"/>answer') == "answer"


# ---------------------------------------------------------------------------
# strip_think_blocks
# ---------------------------------------------------------------------------


def test_strip_think_blocks_removes_complete_block() -> None:
    assert strip_think_blocks("before<think>reasoning</think>after") == "beforeafter"


def test_strip_think_blocks_removes_multiline_block() -> None:
    # DOTALL: the block spans newlines and surrounding whitespace is stripped.
    text = "answer\n<think>\nmulti\nline\n</think>\n"
    assert strip_think_blocks(text) == "answer"


def test_strip_think_blocks_is_case_insensitive_and_tolerates_close_spacing() -> None:
    assert strip_think_blocks("<THINK>x</THINK >done") == "done"


def test_strip_think_blocks_handles_open_tag_attributes() -> None:
    assert strip_think_blocks('<think class="a">secret</think>visible') == "visible"


def test_strip_think_blocks_removes_multiple_blocks_non_greedy() -> None:
    # Non-greedy matching removes each block independently, not everything
    # between the first open and the last close.
    assert strip_think_blocks("a<think>1</think>b<think>2</think>c") == "abc"


def test_strip_think_blocks_response_that_is_only_reasoning_becomes_empty() -> None:
    assert strip_think_blocks("<think>only</think>") == ""


def test_strip_think_blocks_passes_plain_text_through() -> None:
    assert strip_think_blocks("just text") == "just text"


def test_strip_think_blocks_truncates_unclosed_by_default() -> None:
    # A dangling open tag means the model was truncated mid-thought; drop the
    # rest of the text so downstream JSON parsers do not choke on it.
    assert strip_think_blocks("visible answer <think>partial reasoning") == "visible answer"


def test_strip_think_blocks_keeps_unclosed_tag_when_truncation_disabled() -> None:
    text = "visible answer <think>partial reasoning"
    assert strip_think_blocks(text, truncate_unclosed=False) == text


def test_strip_think_blocks_removes_complete_then_truncates_dangling() -> None:
    assert strip_think_blocks("<think>done</think>keep<think>trunc") == "keep"


def test_strip_think_blocks_removes_complete_and_keeps_dangling_when_disabled() -> None:
    result = strip_think_blocks("<think>done</think>keep<think>trunc", truncate_unclosed=False)
    assert result == "keep<think>trunc"


def test_strip_think_blocks_does_not_treat_junk_close_prefix_as_closing_tag() -> None:
    text = "a<think>x</thinky>b"
    assert strip_think_blocks(text) == "a"
    assert strip_think_blocks(text, truncate_unclosed=False) == text


def test_strip_think_blocks_accepts_multiline_whitespace_before_close() -> None:
    assert strip_think_blocks("<THINK>x</THINK\n >ok") == "ok"


def test_strip_think_blocks_consumes_multiple_opens_through_first_close() -> None:
    assert strip_think_blocks("<think>a<think>b</think>c") == "c"


@pytest.mark.parametrize(("opener", "closer"), [("```xml", ""), ("```xml`", "```"), ("~~~~xml", "~~~"), ("text ```", "```"), ("    ```", "```"), ("~~~", "```"), ("```", "``` extra")])
def test_transcript_incomplete_or_invalid_fence_cannot_expose_reasoning(opener, closer):
    text = f"Answer.\n{opener}\n<think>private\n{closer}\n"
    assert "private" not in strip_think_blocks(text, transcript=True)


@pytest.mark.parametrize(
    ("text", "answer"),
    [
        ('<think class="a">show `<think>literal</THINK >` private</think>Done.', "Done."),
        ("<think>show `<think>one</think>` and `<think>two</think>` private", ""),
        ("- ```sh\n  ls\n  ```\n\n<think>\n```\nprivate\n```\n</think>\n\nDone.", "- ```sh\n  ls\n  ```\n\n\n\nDone."),
        ("<think>a stray ` mark</think>Use `.env` or `--flag`.", "Use `.env` or `--flag`."),
        ("<think>a stray `` mark</think>Use `run`.", "Use `run`."),
    ],
)
def test_transcript_quoted_pair_stays_in_the_reasoning_around_it(text, answer):
    assert strip_think_blocks(text, transcript=True) == answer
    if text.startswith("<think"):
        assert strip_leading_think_blocks(text) == answer


@pytest.mark.parametrize(
    "text",
    [
        "<think>" + "`a <think> " * 10_000,
        "<think>" + "`</think> b" * 10_000,
        "<think>" + "`<think" * 15_000,
        "<think>" + "`~" * 40_000,
        "<think>" + " ".join("`" * length for length in range(1, 400)) + " x" * 40_000 + " ".join("`" * length for length in range(1, 400)),
        "<think>" + "\n```py\n<" * 12_000,
        "<think>\n```py\n</think>\n" * 6_000,
        "<think>\n~~~\n</think>\n```\n" * 6_000,
        "<think>\n```\n" + "<think>" * 10_000 + "</think>" * 10_001 + "\n```\n",
        "<think>a\n```\n" + "x </think>\n```\n<think>\n```\n" * 6_000,
        "<think>" + "```</think>" * 12_000,
        "<think>" + "</think>```" * 12_000,
        "<think>\n" + "".join("`" * length + "x\n" for length in range(400, 3, -1)) + "```\n" * 15_000,
        "<think>\n```py\n</think>\n" * 6_000 + "```\n",
    ],
    ids=["openers", "closers", "partial-tags", "marks", "distinct-runs", "labelled-fences", "cut-fences", "bare-fences", "nested-tags", "long-lines", "glued-closers", "glued-fences", "shrinking-fences", "one-far-end"],
)
def test_transcript_inline_code_stays_linear_on_long_text(text):
    # CPU time, so that a busy machine cannot fail this.
    start = time.process_time()
    strip_think_blocks(text, transcript=True)
    strip_leading_think_blocks(text)
    assert time.process_time() - start < 0.5


@pytest.mark.parametrize("tag", ["<think>", "<think"])
@pytest.mark.parametrize("truncate_unclosed", [True, False])
def test_strip_think_blocks_handles_many_unclosed_tags_in_bounded_time(tag: str, truncate_unclosed: bool) -> None:
    text = "answer" + tag * 12_000
    expected = "answer" if tag.endswith(">") and truncate_unclosed else text
    start = time.perf_counter()
    assert strip_think_blocks(text, truncate_unclosed=truncate_unclosed) == expected
    assert time.perf_counter() - start < 1.0


# ---------------------------------------------------------------------------
# strip_markdown_code_fence
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("line_ending", ["\n", "\r\n", "\r"])
def test_strip_markdown_code_fence_unwraps_language_fence(line_ending: str) -> None:
    payload = '{"a": 1, "text": "first\u0085second\u2028third\u2029last"}'
    assert strip_markdown_code_fence(f"```json{line_ending}{payload}{line_ending}```") == payload


def test_strip_markdown_code_fence_unwraps_bare_fence() -> None:
    assert strip_markdown_code_fence("```\nhello\n```") == "hello"


def test_strip_markdown_code_fence_ignores_surrounding_whitespace() -> None:
    assert strip_markdown_code_fence("  ```json\n{}\n```  ") == "{}"


def test_strip_markdown_code_fence_preserves_multiline_body() -> None:
    fenced = "```python\ndef f():\n    return 1\n```"
    assert strip_markdown_code_fence(fenced) == "def f():\n    return 1"


def test_strip_markdown_code_fence_returns_plain_text_unchanged() -> None:
    assert strip_markdown_code_fence("plain text") == "plain text"


def test_strip_markdown_code_fence_ignores_inline_backticks() -> None:
    assert strip_markdown_code_fence("see `code` here") == "see `code` here"


def test_strip_markdown_code_fence_leaves_lone_fence_line_unchanged() -> None:
    # Fewer than three lines cannot be an opening + body + closing fence.
    assert strip_markdown_code_fence("```json") == "```json"


def test_strip_markdown_code_fence_leaves_unterminated_fence_unchanged() -> None:
    assert strip_markdown_code_fence("```\ncontent") == "```\ncontent"


# ---------------------------------------------------------------------------
# extract_response_text
# ---------------------------------------------------------------------------


def test_extract_response_text_passes_string_through_verbatim() -> None:
    # No stripping: the raw string content is returned unchanged.
    assert extract_response_text("  hi  ") == "  hi  "


def test_extract_response_text_joins_string_blocks() -> None:
    assert extract_response_text(["a", "b"]) == "a\nb"


def test_extract_response_text_reads_text_and_output_text_blocks() -> None:
    content = [
        {"type": "text", "text": "x"},
        {"type": "output_text", "text": "y"},
    ]
    assert extract_response_text(content) == "x\ny"


def test_extract_response_text_ignores_non_text_blocks() -> None:
    content = [
        {"type": "tool_use", "text": "ignored"},
        {"type": "text", "text": "kept"},
    ]
    assert extract_response_text(content) == "kept"


def test_extract_response_text_mixes_string_and_dict_blocks() -> None:
    content = ["intro", {"type": "text", "text": "body"}]
    assert extract_response_text(content) == "intro\nbody"


def test_extract_response_text_skips_blocks_with_non_string_text() -> None:
    content = [{"type": "text", "text": 123}, {"type": "text", "text": "ok"}]
    assert extract_response_text(content) == "ok"


@pytest.mark.parametrize("block_type", [[], {}, ["text"], {"type": "text"}, None, False, 0, "image"])
def test_extract_response_text_skips_invalid_types_and_preserves_text(block_type: object) -> None:
    content = [
        "intro",
        {"type": block_type, "text": "ignored"},
        {"type": "text", "text": "body"},
        {"type": "output_text", "text": "ending"},
    ]
    assert extract_response_text(content) == "intro\nbody\nending"


def test_extract_response_text_returns_empty_for_empty_list() -> None:
    assert extract_response_text([]) == ""


def test_extract_response_text_returns_empty_for_none() -> None:
    assert extract_response_text(None) == ""


def test_extract_response_text_stringifies_other_types() -> None:
    assert extract_response_text(123) == "123"
    assert extract_response_text({"a": 1}) == str({"a": 1})


@pytest.mark.parametrize(
    "text",
    [
        '{"objective":"first","objective":"second"}',
        '{"objective":"first","objecti\\u0076e":"second"}',
        '["a", NaN]',
        '["a", Infinity]',
        '["a", -Infinity]',
        '["a"]\nUpdated list: ["b"',
        '["a"]\nUpdated list: [true,',
    ],
)
def test_decode_json_payload_rejects_invalid_values_and_incomplete_corrections(text):
    with pytest.raises(ValueError):
        decode_json_payload(text)


def test_decode_json_payload_allows_ordinary_bracketed_words_after_a_result():
    assert decode_json_payload('["first"]\nSource [note]. See {appendix}.') == ["first"]


@pytest.mark.parametrize(
    "correction",
    [
        "{'satisfied': False}",
        "{ 'satisfied': False",
        "{satisfied: false}",
        "{\n  satisfied : false\n}",
        "{\u201csatisfied\u201d: false}",
        "['another answer']",
    ],
)
@pytest.mark.parametrize("template", ['{"satisfied": true} Actually %s', '```json\n{"satisfied": true}\n```\nActually %s'])
def test_decode_json_payload_rejects_a_correction_in_loose_notation(template, correction):
    with pytest.raises(ValueError):
        decode_json_payload(template % correction)


@pytest.mark.parametrize(
    "text",
    [
        'Checked [the report] now.\n{"satisfied": true}',
        '[Note] Checked [the team\'s report, page 2].\n{"satisfied": true}',
        'Range [0, 1) ok. {"satisfied": true}',
        '[-0.5, 1) is the range. {"satisfied": true}',
        '{"satisfied": true} for the range [0, 1).',
        'Range [0, 1) ok.\n```json\n{"satisfied": true}\n```',
    ],
)
def test_decode_json_payload_accepts_bracketed_prose_beside_an_object(text):
    assert decode_json_payload(text) == {"satisfied": True}


@pytest.mark.parametrize(
    "text",
    [
        # The first bracket can be the payload, a malformed one or a cut-off one.
        '[true] {"satisfied": true}',
        '[False, None] {"satisfied": true}',
        '[satisfied: false] {"satisfied": true}',
        '[satisfied, {"satisfied": true}]',
        '[the first answer\n{"satisfied": true}',
        '[0, 1 {"satisfied": true}',
        'Goals [write tests, fix bug] ["another goal"]',
        'Checked [the report]. {"satisfied": true} Actually {"satisfied": false}',
    ],
)
def test_decode_json_payload_rejects_an_ambiguous_leading_bracket(text):
    with pytest.raises(ValueError):
        decode_json_payload(text)
