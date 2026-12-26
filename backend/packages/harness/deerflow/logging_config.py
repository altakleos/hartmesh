"""Logging setup helpers for DeerFlow."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from deerflow.config.app_config import apply_logging_level
from deerflow.trace_context import get_current_trace_id

DEFAULT_LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
DEFAULT_LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
TRACE_TEXT_LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - [trace_id=%(trace_id)s] - %(message)s"
_TRACE_FILTER_NAME = "deerflow_trace_context_filter"

# httpx logs ``HTTP Request: GET <full URL> HTTP/x.x <status> <duration>`` at
# INFO before any response handling runs, and urllib3 logs
# ``Redirecting <url> -> <url>`` at INFO when a redirect is followed. Inbound
# media URLs are signed — the credentials live in the query string, and the
# repo-wide inbound-media rule is that no part of a media URL beyond its host
# may reach the logs — so even successful downloads would leak unless the
# record itself is rewritten. The authority is split so userinfo (basic-auth
# ``user:pass@`` credentials, accepted by httpx for MCP/extension/community-
# tool endpoints) is blanked too, not just the path and query. ``rest`` is
# optional so an authority-only URL (``scheme://user:pass@host`` — no path)
# is still rewritten; a bare credential-free origin passes through as-is.
# ``rest`` treats a quote as a closing mark only at a boundary — followed by
# whitespace, a closing parenthesis, or end of string — so URLs wrapped in
# surrounding prose or a format's own quoting (urllib3's
# ``Incremented Retry for (url='…')``) keep their closing punctuation, while
# a quote EMBEDDED in the URL (``/path'quoted'?token=…``) is consumed and
# everything after it stays redacted.
_URL_REDACT_RE = re.compile(r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.-]*://)(?P<userinfo>[^/?#\s@]*@)?(?P<host>[^/?#\s]+)(?P<rest>[/?#](?:[^\s'\"]|['\"](?!$|\s|\)))*)?")

# urllib3's per-request DEBUG line (connectionpool.py:545 on urllib3 2.7.0)
# splits the URL across the format string:
# ``'%s://%s:%s "%s %s %s" %s %s'`` renders as
# ``scheme://host:port "GET /private/x?token=y HTTP/1.1" 200 None`` — the
# authority and the signed origin-form target are two separate args. The
# absolute-URL regex above cannot see either half: the authority is followed
# by a space (so ``rest`` never matches and the bare-origin early return
# applies) and the quoted target has no scheme. The request line therefore
# gets its own shape — authority immediately followed by a quoted
# ``METHOD target HTTP/x.x`` line — rewritten to scheme + host with the
# target collapsed to ``/<redacted>``. The method class is case-tolerant:
# HTTP methods are case-sensitive tokens, and callers may pass lowercase
# custom methods through to urllib3. The target may contain spaces for the
# same reason ``Redirecting``'s slots may: on the recursive redirect frame it
# is the raw ``Location`` field value, whose grammar admits interior spaces,
# and a whitespace-strict target class let the signed path survive. Its scan
# still stops at the closing quote, so the pass stays linear-time.
_URLLIB3_REQUEST_LINE_RE = re.compile(r'(?P<scheme>[a-zA-Z][a-zA-Z0-9+.-]*://)(?P<userinfo>[^/?#\s"@]*@)?(?P<host>[^/?#\s"]+) "(?P<method>[A-Za-z]+) (?P<target>/[^"]*) (?P<version>HTTP/[0-9.]+)"')

# urllib3's retry sites log the request target with NO scheme and NO request-
# line scaffolding, so neither pattern above can see it (installed 2.7.0):
# - ``Retry: %s`` — connectionpool.py:954, DEBUG, origin-form target.
# - ``Incremented Retry for (url='%s'): %r`` — util/retry.py:545, DEBUG via
#   the ``urllib3.util.retry`` logger; the target is origin-form on the
#   request path and absolute on the redirect path (poolmanager resolves the
#   Location before retrying). The url capture applies the same boundary
#   idea as ``rest``, narrowed to this format's fixed ``')`` closer: an
#   embedded quote is consumed, the closing quote is the one directly
#   followed by ``)``. Absolute targets are left for the generic absolute-
#   URL pass — its ``rest`` stops at the closing quote — while origin-form
#   targets collapse to ``/<redacted>``.
# - ``Retrying (%r) after connection broken by '%r': %s`` —
#   connectionpool.py:869, **WARNING**, so it passes the Gateway's INFO root
#   without DEBUG being enabled; the greedy prefix groups pin the split to
#   the final ``': `` so an error repr containing quotes cannot shift it.
# Both trailing-target shapes take a target that runs to the end of the
# message rather than to the first space, because ``url`` is the caller's raw
# request target and, on the recursive redirect frame, the raw ``Location``
# field value (connectionpool.py:923-925) — whose grammar admits interior
# spaces, exactly as ``Redirecting``'s slots do (round 13). A whitespace-strict
# target left ``Retry: /download a file.pdf?sig=...`` and the same signed
# target on the WARNING line unredacted, while the two sibling passes that
# already take a loose tail redacted it. The target still has to start with
# ``/``, so prose that merely begins with ``Retry: `` keeps passing through.
_URLLIB3_RETRY_TARGET_RE = re.compile(r"^Retry: (?P<target>/\S.*)$")
# urllib3's ``Redirecting %s -> %s`` (poolmanager.py:500 at INFO,
# connectionpool.py:922 at DEBUG) can carry an origin-form target in either
# slot: connectionpool passes the origin-form request target, and the Location
# header may itself be a relative reference (RFC 9110 allows it). The generic
# absolute-URL pass only sees scheme-bearing halves, so origin-form slots
# collapse to ``/<redacted>`` here; a slot is left for that pass only when
# the pass consumes it whole (see _url_pass_consumes_slot).
# The pattern keeps the ``^Redirecting `` prefix anchor — the urllib3-owned
# literal — because an ``-> /path`` arrow is not urllib3-owned shape:
# non-URL logs render it too (sandbox mount mappings log
# ``sandbox.mounts entry <host_path> -> <container_path>``), and a substring
# match rewrote the container path in that actionable error (CI round 11).
# The tail is deliberately loose: ``redirect_location`` is the raw Location
# header string, and interior spaces are legal field syntax a misbehaving
# server can emit — a whitespace-strict tail would void the pass entirely
# and leak the origin-form request target in the first slot (round 13). A
# space-carrying slot collapses whole whether or not it starts with ``/``:
# the generic pass stops its ``rest`` at whitespace, so an absolute
# space-carrying slot kept its signed tail (round 16). The
# first slot gets the same grammar treatment: the recursive urlopen frame
# passes the previous raw Location as its url, so t1 can carry interior
# spaces too — it is lazy, splitting at the FIRST `` -> `` the way the
# line was constructed left to right.


# ``requests`` puts urllib3's MaxRetryError into its own errors, so a traceback
# holds ``Max retries exceeded with url: <target> (Caused by ...)`` with an
# origin-form target. It may carry spaces, so it runs to the ``(Caused by``, the
# end of the line or the next such phrase; stopping there also keeps the pass
# linear. An absolute target is left to the absolute-URL pass.
_MAX_RETRIES_TARGET_RE = re.compile(r"(?P<head>Max retries exceeded with url: )/(?:(?! \(Caused by |Max retries )[^\r\n])*")


# The urllib3 line shapes below are split with string searches, not with
# patterns: a pattern that backtracks from every occurrence of its own opening
# words takes quadratic time, and these passes read whole tracebacks. Each
# whole-message shape is one line, with or without its final line break.
def _one_line(message: str) -> tuple[str, str] | None:
    line = message[:-1] if message.endswith("\n") else message
    return None if "\n" in line else (line, message[len(line) :])


def _redact_increment_retry(message: str) -> str:
    opening, closing = "Incremented Retry for (url='", "')"
    parts: list[str] = []
    last = 0
    found = message.find(opening)
    while found != -1:
        start = found + len(opening)
        end = message.find(closing, start)
        if end == -1:
            break
        # An absolute target (redirect path) is left to the absolute-URL
        # pass, whose rest stops at the closing quote.
        if not _URL_REDACT_RE.fullmatch(message, start, end):
            parts += (message[last:start], "/<redacted>")
            last = end
        found = message.find(opening, end + len(closing))
    return "".join(parts) + message[last:]


def _redact_retrying(message: str) -> str:
    opening, broken = "Retrying (", ") after connection broken by "
    split = _one_line(message)
    if split is None or not split[0].startswith(opening):
        return message
    line, ending = split
    cause = line.find(broken, len(opening))
    if cause == -1:
        return message
    # The last ``': /`` that is followed by a target.
    head_from = cause + len(broken)
    quote = line.rfind("': /", head_from)
    while quote != -1:
        target = quote + 3
        if target + 1 < len(line) and not line[target + 1].isspace():
            return line[: quote + 1] + ": /<redacted>" + ending
        quote = line.rfind("': /", head_from, quote + 3)
    return message


def _redact_redirecting(message: str) -> str:
    opening, arrow = "Redirecting ", " -> "
    split = _one_line(message)
    if split is None or not split[0].startswith(opening):
        return message
    line, ending = split
    first = len(opening)
    if len(line) <= first or line[first].isspace():
        return message
    # The first arrow with a slot on each side.
    at = line.find(arrow, first + 1)
    while at != -1:
        second = at + len(arrow)
        if second < len(line) and not line[second].isspace():
            slots = (line[first:at], line[second:])
            kept = (slot if _url_pass_consumes_slot(slot) else "/<redacted>" for slot in slots)
            return opening + arrow.join(kept) + ending
        at = line.find(arrow, at + 1)
    return message


# A Redirecting slot is kept only when the generic absolute-URL pass consumes
# it WHOLE, so the rule is asked of that pass itself rather than of an
# approximation that can drift from it. The pass leaves a tail in the clear
# whenever its match stops early: ``rest`` halts at whitespace and at a quote
# that reads as a closing mark (``https://h/a')b?sig=…`` keeps ``')b?sig=…``),
# and an empty host before the first ``/?#`` (``https:///path?sig=…``) matches
# nothing at all because ``host`` needs one character. Both are legal absolute
# URLs, so a hand-written "is it absolute and whitespace-free" test cannot see
# them. Everything the pass does not consume whole collapses.
def _url_pass_consumes_slot(slot: str) -> bool:
    match = _URL_REDACT_RE.match(slot)
    return match is not None and match.end() == len(slot)


# urllib3's header-parse warning (connection.py:575-581, WARNING, so it clears
# the Gateway's INFO root) renders "Failed to parse headers (url=%s): %s". In
# the pinned 2.7.0 the second argument stringifies as ``<defects>, unparsed
# data: <payload!r>`` (exceptions.py:324) — there is no ``headers_received``.
# The raw header block arrives through ``unparsed_data``: assert_header_parsing
# sets it to ``headers.get_payload()``, and the email parser routes everything
# after the FIRST malformed line into that payload, so the credential fields
# that leak are the ones trailing the break — repr-escaped onto ONE physical
# line whose logical breaks are the four characters ``\r\n``, not real newlines.
# A pattern that ignores that shape cannot hold: with a ``[^\r\n]*`` value class
# the first anchorable field swallowed the rest of the message, so exactly one
# field ever collapsed while a signed ``Location`` ahead of it stayed whole (its
# ``\b`` never fired at all, since the escape's literal ``n`` leaves no word
# boundary before ``Location``). So this pass splits the dump on its logical
# breaks and anchors one field per segment: every credential-bearing name
# collapses, the names stay for operator legibility, and a non-sensitive field
# keeps its value. The pass runs only on text carrying urllib3's own literals;
# _redact_credential_header_values reads every other text. ``location`` is in
# the list because that field value is the same origin-form signed target the
# Redirecting and retry passes collapse. The anchor is applied past a segment's
# obs-fold marker (see _OBS_FOLD_RE) rather than written into the pattern,
# because a folded value is one header value under RFC 7230 unfolding: a bearer
# token folded under a field this list does not name is still a bearer token.
_CREDENTIAL_FIELD_RE = re.compile(r"(?i)(?P<name>set-cookie2?|cookie|authorization|proxy-authorization|www-authenticate|proxy-authenticate|authentication-info|proxy-authentication-info|location)[ \t]*:[ \t]*(?P<value>.*)$")
# The payload's line breaks as they appear in the log: escaped inside a repr,
# and real if a future format ever stops quoting the block. The repr's opening
# quote is a break too — the dump's first field follows ``unparsed data: `` and
# its ``b?`` bytes form on the same segment as the warning's own scaffolding, so
# without it that first field would never start a segment and never be anchored.
# Every break spelling needs both forms. A bare CR is a separator to
# ``parse_headers`` even though RFC 9112 only defines CRLF, so a payload can be
# split on ``\r`` alone; in the repr that is the two characters ``\\r``, which
# ``\\r\\n`` and ``\\n`` never match. Missing it leaves the whole dump in one
# segment, so the leading field name is not at a segment start, no anchor fires,
# and every credential in the block is logged verbatim. ``\\r\\n`` must stay
# ahead of ``\\r``: alternation is leftmost-first, so leading with ``\\r`` splits
# every CRLF escape into two breaks, and the empty segment between them ends an
# obs-fold walk early — a credential folded under a ``\r\n`` break plus a
# ``\t`` continuation then leaks whole.
_DUMP_LOGICAL_BREAK_RE = re.compile(r"(\\r\\n|\\r|\\n|\r\n|\r|\n|unparsed data: b?['\"])")
_HEADER_DUMP_PREFIX = "Failed to parse headers (url="
# An RFC 5322 obs-fold continuation keeps the field's value on the next line and
# is marked by a leading SP/HTAB. This warning exists to dump malformed upstream
# bytes, so a folded credential cannot be assumed absent: the rest of a collapsed
# field's value — or the whole of it, when the field's first segment is empty —
# lives in the segments that follow its break. The marker has two spellings in
# the logged copy, because the payload reaches the record through ``!r``: a real
# tab is the two characters backslash-t, while a space is never escaped.
_OBS_FOLD_RE = re.compile(r"^(?:[ \t]|\\t)+")
# HeaderParsingError's own message, so a record's exception text — which repeats
# the dump verbatim — is recognised as the same shape rather than as free text.
_HEADER_DUMP_MARKER = "unparsed data: "


def _redact_credential_headers(message: str) -> str:
    parts = _DUMP_LOGICAL_BREAK_RE.split(message)
    # A capturing split returns [text, break, text, break, ...]; only the
    # even-indexed segments are header lines.
    for index in range(0, len(parts), 2):
        segment = parts[index]
        fold = _OBS_FOLD_RE.match(segment)
        lead = fold.group(0) if fold else ""
        match = _CREDENTIAL_FIELD_RE.match(segment, len(lead))
        if match is None:
            continue
        # An empty value hides nothing on its own line, and rewriting it would
        # claim a redaction that never happened — but the field is still the one
        # its continuation belongs to, so the walk below runs either way.
        if match.group("value"):
            parts[index] = lead + match.group("name") + ": <redacted>"
        walk = index + 2
        while walk < len(parts) and _OBS_FOLD_RE.match(parts[walk]):
            parts[walk] = "<redacted>"
            walk += 2
    return "".join(parts)


# An error's repr can quote its request's headers: aiohttp's response errors
# carry the ``RequestInfo``, and with it the key a model provider's client sent
# (``'x-goog-api-key': '...'``). This pass blanks the value of a credential
# header in any text, in these spellings: a quoted value after ``:`` or ``=``
# (a mapping's repr, JSON, bytes, a keyword), a list of quoted values, a pair
# ``('name', 'value')``, and a plain ``Name: value``. A quote may carry the
# backslashes of a repr inside a repr.
_CREDENTIAL_HEADER_RE = re.compile(
    r"(?:(?<![\w-])|(?<=\\[nrt]))"
    r"(?:(?P<set_cookie>set-cookie2?)|(?P<cookie>cookie)|(?P<location>location)"
    r"|(?P<challenge>(?:www|proxy)-authenticate)"
    r"|(?P<auth>(?:proxy-)?authorization|(?:proxy-)?authentication-info)"
    r"|(?P<key>x-(?:[a-z0-9]{1,24}-){0,4}token|(?:[a-z0-9]{1,24}-){0,4}(?:api|subscription)-key|private-token))(?![\w-])",
    re.IGNORECASE,
)
_HEADER_SEPARATOR_RE = re.compile(r"(?P<quote>\\*['\"])?[ \t]*(?P<sep>[:=,])[ \t]*")
_PAIR_OPENING_RE = re.compile(r"[(\[][bBuU]?\\*['\"]$")
_PAIR_CLOSING_RE = re.compile(r"\\*['\"]\s*[)\]]")
_VALUE_OPENING_RE = re.compile(r"[bBuU]?(?P<escape>\\*)(?P<quote>['\"])")
_VALUE_STOPS = {quote: re.compile(rf"[{quote}\n]") for quote in "'\""}
_LIST_COMMA_RE = re.compile(r"\s*,\s*")

# A plain value has no closing mark, so only what looks like a credential is
# blanked: not a single ordinary word, a number of up to three digits
# (``authorization: denied``, ``cookie: str``) or, where no scheme precedes it,
# a status such as ``permission_denied``.
_WORD_END = r"(?:[.,;:!?]*(?:[\s)\]\[('\"\\]|$))"
_ORDINARY_WORD = rf"(?:[A-Za-z]?[a-z]{{0,14}}|[A-Z]{{1,15}}|[0-9]{{1,3}}){_WORD_END}"
_STATUS_WORD = rf"(?:[a-z]{{1,15}}(?:_[a-z]{{1,15}}){{1,3}}|[A-Z]{{1,15}}(?:_[A-Z]{{1,15}}){{1,3}}){_WORD_END}"
_ORDINARY_WORD_RE = re.compile(rf"{_ORDINARY_WORD}|{_STATUS_WORD}")
_TOKEN_CHARS = r"[^\s,;'\"\\<>(){}\[\]]"
_SCHEME_TOKEN = rf"(?!{_ORDINARY_WORD})[A-Za-z0-9+/_]{_TOKEN_CHARS}*"
_PLAIN_TOKEN = rf"(?!{_STATUS_WORD}){_SCHEME_TOKEN}"
_QUOTED_PARAMETER = r"\\{0,3}\"[^\"\r\n\\]*\\{0,3}\""
_PARAMETER = rf"[\w-]{{1,40}}=(?:{_QUOTED_PARAMETER}|[^\s,;'\"\\]+)"
_AUTH_SCHEME = r"(?i:bearer|basic|digest|token|negotiate|ntlm|key|apikey|api-key|oauth|dpop|hawk|signature|googlelogin|aws4-hmac-sha256)[ \t]+"
# AWS's parameters hold semicolons.
_AWS_VALUE = r"(?i:aws4-[\w-]{1,24})[ \t]+[\w-]{1,40}=[^\s,'\"\\]+(?:,[ \t]*[\w-]{1,40}=[^\s,'\"\\]+)*"
# A scheme not listed counts by its token: 16 characters or more, a digit among them.
_OTHER_SCHEME_VALUE = rf"[A-Za-z][\w-]{{0,30}}[ \t]+(?=[A-Za-z0-9+/_.=~-]{{16}})(?=[A-Za-z+/_.=~-]{{0,128}}[0-9]){_SCHEME_TOKEN}"
_AUTH_VALUE_RE = re.compile(
    rf"{_AWS_VALUE}|{_AUTH_SCHEME}(?:{_PARAMETER}(?:[ \t]*,[ \t]*{_PARAMETER})*|(?:\\{{0,3}}['\"])?{_SCHEME_TOKEN})"
    rf"|{_OTHER_SCHEME_VALUE}|{_PARAMETER}(?:[ \t]*,[ \t]*{_PARAMETER})*|(?:\\{{0,3}}['\"])?{_PLAIN_TOKEN}"
)
# A Bearer challenge tells why a call was refused and holds no credential.
_BEARER_CHALLENGE_RE = re.compile(r"bearer[ \t]+(?:realm|error|error_description|error_uri|scope|resource_metadata)=", re.IGNORECASE)
_COOKIE_PAIR = r"[^\s=;,'\"\\]{1,128}=(?:\"[^\"\r\n\\]*\"|(?:[^\s;,'\"\\]|,(?=\S))*)"
_COOKIE_ATTRIBUTE = rf"(?:(?i:expires)=[A-Za-z]{{3,9}},?[ \t][\w \t:-]{{0,30}}?GMT|{_COOKIE_PAIR}|(?i:secure|httponly|partitioned)\b)"
_PLAIN_VALUE_RES = {
    "auth": _AUTH_VALUE_RE,
    "challenge": _AUTH_VALUE_RE,
    "key": re.compile(_PLAIN_TOKEN),
    "cookie": re.compile(rf"{_COOKIE_PAIR}(?:;[ \t]*{_COOKIE_ATTRIBUTE})*|{_PLAIN_TOKEN}"),
    # Several are joined with commas.
    "set_cookie": re.compile(rf"{_COOKIE_PAIR}(?:[;,][ \t]*{_COOKIE_ATTRIBUTE})*|{_PLAIN_TOKEN}"),
    # Only a relative address with a query: an absolute one is the address pass's.
    "location": re.compile(r"(?![A-Za-z][A-Za-z0-9+.-]{0,30}://)[^\s'\"\\?]{0,2048}\?[^\s'\"\\]+"),
}


def _quoted_value_end(text: str, start: int, escape: int, quote: str) -> int:
    """Where the quoted value from *start* ends: at its closing quote, or, cut off, at the line's end."""
    for stop in _VALUE_STOPS[quote].finditer(text, start):
        at = stop.start()
        if stop.group() == "\n":
            return at
        run = at
        while run > start and text[run - 1] == "\\":
            run -= 1
        backslashes = at - run
        if escape and backslashes <= escape:
            return run
        if not escape and backslashes % 2 == 0:
            return at
    return len(text)


def _blank_quoted_values(text: str, name: re.Match[str], separator: re.Match[str]) -> list[tuple[int, int]]:
    """The spans to blank after a header's *name*, when its value is quoted or a list of quoted values."""
    pair = separator.group("sep") == ","
    if pair and not (separator.group("quote") and _PAIR_OPENING_RE.search(text, max(0, name.start() - 12), name.start())):
        return []
    at = separator.end()
    listed = not pair and text[at : at + 1] in ("[", "(")
    if listed:
        at += 1
    spans: list[tuple[int, int]] = []
    while opening := _VALUE_OPENING_RE.match(text, at):
        escape = len(opening.group("escape"))
        start = opening.end()
        end = _quoted_value_end(text, start, escape, opening.group("quote"))
        value = text[start:end]
        if pair and (_CREDENTIAL_HEADER_RE.fullmatch(value) or not (end == len(text) or text[end] == "\n" or _PAIR_CLOSING_RE.match(text, end))):
            break  # a list of names
        if name.lastgroup == "location" and ("://" in value or "?" not in value[:-1]):
            break  # no query to hide, or an address for the address pass
        if name.lastgroup == "challenge" and _BEARER_CHALLENGE_RE.match(value):
            break
        if not separator.group("quote") and _ORDINARY_WORD_RE.fullmatch(value):
            break
        if value:
            spans.append((start, end))
        comma = _LIST_COMMA_RE.match(text, end + escape + 1) if listed else None
        if comma is None:
            break
        at = comma.end()
    return spans


# A client that refuses to send a value quotes it without its header's name, as
# for a key with a line break after it: ``Illegal header value b'Bearer ...\n'``
# (h11), ``... in header value: '...'`` (requests).
_REFUSED_VALUE_RE = re.compile(r"header value(?: surrounded by whitespace)?:?[ \t]+(?=[bBuU]?\\*['\"])", re.IGNORECASE)


def _redact_refused_header_values(text: str) -> str:
    parts: list[str] = []
    last = 0
    while phrase := _REFUSED_VALUE_RE.search(text, last):
        opening = _VALUE_OPENING_RE.match(text, phrase.end())
        end = _quoted_value_end(text, opening.end(), len(opening.group("escape")), opening.group("quote"))
        parts += (text[last : opening.end()], "<redacted>" if end > opening.end() else "")
        last = end
    return "".join(parts) + text[last:]


def _redact_credential_header_values(text: str) -> str:
    parts: list[str] = []
    last = at = 0
    while name := _CREDENTIAL_HEADER_RE.search(text, at):
        at = name.end()
        separator = _HEADER_SEPARATOR_RE.match(text, at)
        if separator is None:
            continue
        spans = _blank_quoted_values(text, name, separator)
        if not spans and not separator.group("quote") and separator.group("sep") in (":=" if name.lastgroup == "key" else ":"):
            if name.lastgroup == "challenge" and _BEARER_CHALLENGE_RE.match(text, separator.end()):
                continue
            plain = _PLAIN_VALUE_RES[name.lastgroup].match(text, separator.end())
            spans = [plain.span()] if plain else []
        for start, end in spans:
            parts += (text[last:start], "<redacted>")
            last = at = end
    return "".join(parts) + text[last:]


def _redact_header_values(text: str) -> str:
    return _redact_credential_header_values(_redact_refused_header_values(text))


def redact_header_values(text: str) -> str:
    """Blank credential headers' values in ``text`` and keep its addresses, for an error the model acts on. Never raises."""
    try:
        return _redact_header_values(text)
    except Exception:
        return "<withheld: header redaction failed>"


# The two scheme-bearing patterns start with a character class, so re.sub
# retries the match at every position of a long token — a letter run with no
# ``://`` makes each attempt walk to the end of the run, which is quadratic
# overall (a 64K-character path or error body costs seconds per record, and
# this filter runs synchronously in every root handler). Both are instead
# driven from the literal ``://`` occurrences: each one walks back over the
# scheme charset to the first letter of its maximal run, and the pattern is
# attempted only there. A regex match can only start at such a position, and
# if it fails at the run's first letter it fails identically at every other
# letter of the run (the scheme group is the only part that differs), so this
# reproduces re.sub's leftmost-non-overlapping result in linear time. The
# span-skip below is safe for the same reason: a match of either pattern
# always ends at a character outside the scheme charset (whitespace, quote,
# ``/``, ``?``, ``#``, or end of string — never a letter/digit/``+``/``-``/
# ``.``), so a scheme run — and with it a candidate start — can never
# straddle a previous match's end; re.sub likewise never re-enters a
# consumed span.
_SCHEME_TAIL_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+.-")
_SCHEME_HEAD_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")


def _scheme_starts(message: str) -> Iterator[int]:
    pos = message.find("://")
    while pos != -1:
        start = pos
        while start > 0 and message[start - 1] in _SCHEME_TAIL_CHARS:
            start -= 1
        # Leading non-letters (digits, +, -, .) are valid scheme TAIL
        # characters but cannot start the scheme, so the match starts at the
        # run's first letter; a run with none cannot start a match at all.
        while start < pos and message[start] not in _SCHEME_HEAD_CHARS:
            start += 1
        if start < pos:
            yield start
        pos = message.find("://", pos + 1)


def _redact_scheme_bearing(pattern: re.Pattern[str], rewrite, message: str) -> str:
    parts: list[str] = []
    last = 0
    for start in _scheme_starts(message):
        if start < last:  # inside the span of the previous match
            continue
        match = pattern.match(message, start)
        if match is None:
            continue
        parts.append(message[last:start])
        parts.append(rewrite(match))
        last = match.end()
    if not parts:
        return message
    parts.append(message[last:])
    return "".join(parts)


class UrlRedactionFilter(logging.Filter):
    """Redact URLs in httpx/urllib3 request log records down to scheme + host.

    The values of credential headers are blanked in any record
    (see _redact_credential_header_values).

    Path, query, fragment, and any userinfo credentials in the authority are
    replaced; the host (and port) stay for operator debuggability. urllib3
    splits or disassembles the URL across several of its own log formats, and
    the generic absolute-URL pattern only sees a scheme-bearing URL in one
    piece, so each remaining shape gets its own rewrite anchored to the
    exact urllib3 format — ``^``-anchored for whole-message lines, literal-
    prefix-anchored otherwise: the
    per-request ``scheme://host:port "METHOD target HTTP/x.x"`` line, the
    retry lines that log a bare origin-form target (``Retry: <target>``,
    ``Incremented Retry for (url='<target>')``, ``Retrying (…) after
    connection broken by '…': <target>``), and every ``Redirecting <target>
    -> <target>`` slot the generic pass would not consume whole
    (see _url_pass_consumes_slot). The record is rewritten in place
    (``msg`` set to the redacted formatted message, ``args`` cleared) so
    every downstream handler and formatter — text or JSON — sees the same
    redacted line, while the method/status/error observability is preserved.
    A formatter appends a record's traceback and stack to the output whatever
    the format string says, so ``exc_text`` (formatted here, once, and reused
    by the formatters) and ``stack_info`` go through the same passes. The
    exception object is not touched. Text that cannot be cleaned is withheld,
    not emitted, and the record is still logged.
    The scheme-bearing patterns are attempted only at ``://``-anchored
    scheme starts, so filtering a record costs linear time in its message
    length. A URL is rewritten only when it carries something to hide
    (userinfo, path, query, or fragment); a bare credential-free origin and
    records without any URL pass through untouched.
    """

    def _redact_message(self, message: str) -> str:
        def _redact(match: re.Match[str]) -> str:
            if not (match.group("userinfo") or match.group("rest")):
                return match.group(0)  # bare origin: nothing to redact
            userinfo = "<redacted>@" if match.group("userinfo") else ""
            return match.group("scheme") + userinfo + match.group("host") + "/<redacted>"

        def _redact_request_line(match: re.Match[str]) -> str:
            userinfo = "<redacted>@" if match.group("userinfo") else ""
            return match.group("scheme") + userinfo + match.group("host") + ' "' + match.group("method") + " /<redacted> " + match.group("version") + '"'

        def _redact_retry_target(match: re.Match[str]) -> str:
            return "Retry: /<redacted>"

        # A Redirecting slot stays verbatim ONLY when the generic absolute-URL
        # pass — which runs after this one — consumes it whole; that pass is
        # asked directly (see _url_pass_consumes_slot). Everything else
        # collapses: the Location field-value grammar (RFC 3986 relative-part)
        # also admits slash-less relative references (``download?sign=…``,
        # ``?sign=…``, ``#frag``), network-path references (``//host/x``, whose
        # userinfo collapses with it), and non-hierarchical schemes
        # (``data:…``) — none of which either pass could otherwise see. A
        # space-carrying slot is legal Location syntax too, and the generic
        # pass stops its ``rest`` at whitespace, so it collapses whole.

        # The urllib3 shape passes run before the absolute-URL pass: their
        # rewrites either leave scheme-bearing text for that pass to handle
        # or collapse the target before it could interact with surrounding
        # punctuation, while the reverse order would already have rewritten
        # an authority into shapes the urllib3 patterns no longer match. The
        # two scheme-bearing passes scan from ``://`` occurrences (see
        # _scheme_starts) instead of re.sub, so long letter runs in any
        # record — URL paths or URL-free error bodies — stay linear-time.
        redacted = message
        # Runs before the URL passes: the absolute-URL rewrite consumes the
        # ``): `` closer and the repr scaffolding that separate the url
        # argument from the header dump, which would blur the two together and
        # leave a value whose only boundary was the consumed closer behind.
        if message.startswith(_HEADER_DUMP_PREFIX) or _HEADER_DUMP_MARKER in message:
            # The record's own second argument, not a URL line: the response
            # header block that urllib3 echoes when it could not parse it. The
            # marker branch covers the exception text, whose last line repeats
            # that block outside the warning's prefix.
            redacted = _redact_credential_headers(redacted)
        redacted = _redact_header_values(redacted)
        redacted = _redact_scheme_bearing(_URLLIB3_REQUEST_LINE_RE, _redact_request_line, redacted)
        redacted = _redact_increment_retry(redacted)
        redacted = _URLLIB3_RETRY_TARGET_RE.sub(_redact_retry_target, redacted)
        redacted = _redact_retrying(redacted)
        redacted = _redact_redirecting(redacted)
        redacted = _MAX_RETRIES_TARGET_RE.sub(r"\g<head>/<redacted>", redacted)
        redacted = _redact_scheme_bearing(_URL_REDACT_RE, _redact, redacted)
        return redacted

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
            redacted = redact_urls(message)
        except Exception:
            # Left alone, the handler would print the arguments raw in its own
            # error report.
            message, redacted = None, _unformatted_message(record)
        if redacted != message:
            record.msg = redacted
            record.args = None
        if record.exc_info or record.exc_text:
            self._redact_exception(record)
        if record.stack_info:
            record.stack_info = redact_urls(record.stack_info)
        return True

    def _redact_exception(self, record: logging.LogRecord) -> None:
        # One filter sits on each root handler; the first one does the work.
        if record.exc_text and record.exc_text is getattr(record, "_redacted_exc_text", None):
            return
        try:
            text = record.exc_text or logging.Formatter().formatException(record.exc_info)
            record.exc_text = self._redact_message(text)
        except Exception:
            # Set it all the same: unset, the formatter would write the
            # uncleaned traceback.
            kind = getattr(record.exc_info and record.exc_info[0], "__name__", "exception")
            record.exc_text = f"<traceback withheld: {kind}>"
        record._redacted_exc_text = record.exc_text


def _unformatted_message(record: logging.LogRecord) -> str:
    """What to log for a record whose message cannot be put together."""
    try:
        message = redact_urls(str(record.msg))
    except Exception:
        message = f"<message withheld: {type(record.msg).__name__} cannot be shown>"
    if record.args:
        message += " <arguments dropped: they could not be formatted into the message>"
    return message


def redact_urls(text: str) -> str:
    """Cut every address in ``text`` down to scheme and host, and blank credential headers' values. Never raises."""
    try:
        return UrlRedactionFilter()._redact_message(text)
    except Exception:
        return "<withheld: address redaction failed>"


# The filter class is generic over the formatted message, so it serves any
# HTTP client library whose records embed full URLs. Where it must be
# ATTACHED differs per library, because a logging.Filter on a logger only
# runs for records emitted through that exact logger — it is not inherited
# by child loggers and never sees propagated records:
# - httpx and httpx2 emit via one bare logger each, so a logger filter works.
# - urllib3 emits via children (``urllib3.poolmanager`` logs
#   ``Redirecting <url> -> <url>`` at INFO, ``urllib3.connectionpool`` logs
#   redirect lines, the per-request authority/quoted-target line, and the
#   ``Retry:``/``Retrying`` lines at DEBUG/WARNING, and ``urllib3.util.retry``
#   logs ``Incremented Retry for (url=…)`` at DEBUG), so a filter on bare
#   ``urllib3`` is dead code. Handler-level filters DO see propagated
#   records, so the filter is also attached to every root handler — covering
#   urllib3 and any future library without knowing its logger names.
# The enumeration of urllib3's URL-bearing lines is closed against the
# installed source (2.7.0): every other emitter logs host:port only
# (connection establishment/reset) or an absolute URL in one piece
# (``connection.py``'s header-parse warning, whose second argument is a raw
# response header block rather than a URL, and goes through
# _redact_credential_headers). The closure is version-anchored:
# a urllib3 upgrade can change these format strings and silently reopen it —
# re-run the emitter enumeration when bumping the dependency.
# Uvicorn's ``uvicorn`` logger has its own handler and does not propagate, and
# "Exception in ASGI application" carries the traceback. Its loggers are filtered
# too, because a logger filter survives uvicorn configuring its logging after
# this ran, which replaces the handlers. Not ``uvicorn.access``: its formatter
# reads the record's arguments, which a rewrite drops.
_REDACTED_LOGGER_NAMES = ("httpx", "httpx2", "uvicorn", "uvicorn.error")


def _has_url_redaction_filter(handler: logging.Handler) -> bool:
    return any(isinstance(item, UrlRedactionFilter) for item in handler.filters)


def _install_url_redaction_filter(handler: logging.Handler) -> None:
    if not _has_url_redaction_filter(handler):
        handler.addFilter(UrlRedactionFilter())


def install_url_log_redaction() -> None:
    """Attach URL redaction to httpx and httpx2, uvicorn's error logs and every root handler.

    The httpx and httpx2 logger filters cover records at their emission point
    (each logs via its bare name); the root-handler filters cover
    propagated records from libraries that emit through child loggers, such
    as urllib3's ``urllib3.poolmanager`` / ``urllib3.connectionpool``.
    """
    for logger_name in _REDACTED_LOGGER_NAMES:
        target = logging.getLogger(logger_name)
        if not any(isinstance(item, UrlRedactionFilter) for item in target.filters):
            target.addFilter(UrlRedactionFilter())
    for handler in [*logging.root.handlers, *logging.getLogger("uvicorn").handlers]:
        _install_url_redaction_filter(handler)


class TraceContextFilter(logging.Filter):
    """Inject the current request trace id into every log record."""

    name = _TRACE_FILTER_NAME

    def filter(self, record: logging.LogRecord) -> bool:
        record.trace_id = get_current_trace_id() or "-"
        return True


class JsonTraceFormatter(logging.Formatter):
    """Small JSON formatter used when ``logging.enhance.format=json``."""

    _deerflow_trace_formatter = True

    def format(self, record: logging.LogRecord) -> str:
        if not hasattr(record, "trace_id"):
            record.trace_id = get_current_trace_id() or "-"
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "logger": record.name,
            "level": record.levelname,
            "trace_id": record.trace_id,
            "message": record.getMessage(),
        }
        # The version stamp is the journal's own (``TurnPhaseSnapshot.to_wire``),
        # so only a record this process wrote travels under that name.
        turn_phases = getattr(record, "turn_phases", None)
        if isinstance(turn_phases, dict) and isinstance(turn_phases.get("version"), int):
            payload["turn_phases"] = turn_phases
        if record.exc_info:
            # Follow logging.Formatter in caching and reusing exc_text: a filter
            # that already redacted it (UrlRedactionFilter, for urllib3's
            # header-parse warning) would otherwise be recomputed here and its
            # result discarded, re-emitting the exception's own text in full.
            if not record.exc_text:
                record.exc_text = self.formatException(record.exc_info)
            payload["exc_info"] = record.exc_text
        if record.stack_info:
            payload["stack_info"] = self.formatStack(record.stack_info)
        return json.dumps(payload, ensure_ascii=False)


class TraceTextFormatter(logging.Formatter):
    """Marker subclass so trace formatting can be reverted cleanly in tests."""

    _deerflow_trace_formatter = True


def _ensure_root_handler() -> None:
    if logging.root.handlers:
        return
    logging.basicConfig(level=logging.INFO, format=DEFAULT_LOG_FORMAT, datefmt=DEFAULT_LOG_DATE_FORMAT)


def _has_trace_filter(handler: logging.Handler) -> bool:
    return any(getattr(f, "name", None) == _TRACE_FILTER_NAME or isinstance(f, TraceContextFilter) for f in handler.filters)


def _install_trace_filter(handler: logging.Handler) -> None:
    if not _has_trace_filter(handler):
        handler.addFilter(TraceContextFilter())


def _remove_trace_filter(handler: logging.Handler) -> None:
    handler.filters = [f for f in handler.filters if not (getattr(f, "name", None) == _TRACE_FILTER_NAME or isinstance(f, TraceContextFilter))]


def _default_formatter() -> logging.Formatter:
    return logging.Formatter(DEFAULT_LOG_FORMAT, datefmt=DEFAULT_LOG_DATE_FORMAT)


def _trace_formatter(format_name: str | None) -> logging.Formatter:
    if (format_name or "text").strip().lower() == "json":
        return JsonTraceFormatter()
    return TraceTextFormatter(TRACE_TEXT_LOG_FORMAT, datefmt=DEFAULT_LOG_DATE_FORMAT)


def configure_logging(config: object) -> None:
    """Configure DeerFlow logging from an AppConfig-like object.

    With logging enhancement disabled this preserves the previous
    ``basicConfig + apply_logging_level`` behavior. With enhancement enabled,
    root handlers gain a trace-context filter and a formatter that includes
    only the additional ``trace_id`` field.
    """
    _ensure_root_handler()
    install_url_log_redaction()

    logging_config = getattr(config, "logging", None)
    enhance = getattr(logging_config, "enhance", None)
    enhanced = bool(getattr(enhance, "enabled", False))

    for handler in logging.root.handlers:
        _install_url_redaction_filter(handler)
        # URL redaction is level-agnostic and applies whether or not the
        # trace enhancement is on; handler filters see propagated records
        # from child loggers (urllib3 et al.), which logger filters cannot.
        if enhanced:
            _install_trace_filter(handler)
            handler.setFormatter(_trace_formatter(getattr(enhance, "format", "text")))
        else:
            _remove_trace_filter(handler)
            if getattr(handler.formatter, "_deerflow_trace_formatter", False):
                handler.setFormatter(_default_formatter())

    apply_logging_level(getattr(config, "log_level", None))
