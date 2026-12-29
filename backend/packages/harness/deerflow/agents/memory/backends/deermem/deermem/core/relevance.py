"""Deterministic lexical relevance ranking for DeerMem retrieval.

Pure-Python and network-free helpers behind the optional relevance-aware
retrieval strategy (issue #4495):

- ``lexical_relevance`` — idf-weighted token overlap between a query and a
  fact's content, plus a containment signal so unsegmented (CJK) text stays
  usable without jieba;
- ``score_facts`` / ``rank_facts`` — combine lexical relevance with the
  existing fact confidence (``relevance_weight * relevance +
  (1 - relevance_weight) * confidence``);
- ``rank_matching_facts`` — relevance first, confidence only between equals, for
  the facts of several memories together;
- ``diversify`` — greedy MMR selection that demotes near-duplicate facts;
- ``rank_items`` and ``nearest_items`` — the ranking of ``rank_matching_facts``
  over whole texts with accents folded, for many items that arrive in slices.

All helpers treat caller-owned fact dicts as read-only; ranking returns new
lists. Token matching is case-insensitive with prefix matching for shared
stems (``database``/``databases``), mirroring the retrieval layer's
dependency-free style.
"""

from __future__ import annotations

import heapq
import math
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Iterator, Sequence
from itertools import islice
from operator import itemgetter
from typing import Any, NamedTuple, Protocol

from .common_words import is_common_word
from .word_runs import iter_word_runs

try:
    import jieba

    _jieba_available = True
except ImportError:  # pragma: no cover - exercised via the tokenizer fallback
    _jieba_available = False


#: A token pair overlaps when the tokens are equal or one is a prefix of the
#: other (minimum 4 characters so short words do not over-match).
_PREFIX_MATCH_MIN_CHARS = 4

#: Shared bound for lexical ranking and near-duplicate similarity.
_SIMILARITY_TOKEN_BUDGET = 128
_TEXT_CHAR_BUDGET = 4096


def warm_tokenizer() -> None:
    """Load the optional segmenter's dictionary off the first-request path."""
    if _jieba_available:
        jieba.initialize()


def cjk_token(part: str) -> list[str]:
    """Character-level tokens for one unsegmented CJK run.

    Single characters stay single; longer runs become character bigrams.
    Shared with the FTS5 retrieval index so both strategies agree on Chinese.
    """
    if len(part) == 1:
        return [part]
    return [part[index : index + 2] for index in range(len(part) - 1)]


def iter_fallback_tokens(text: str) -> Iterator[str]:
    """Split text into words and CJK bigrams without jieba.

    Words of any script stay whole (accented Latin, Cyrillic, Hangul, Devanagari
    with its vowel marks, ...); a change of script ends a word, so a Latin
    identifier next to kana or Hangul is still its own token.
    """
    for is_cjk, run in iter_word_runs(text):
        if is_cjk:
            yield from cjk_token(run)
        else:
            yield run


def tokenize(text: str) -> list[str]:
    """Tokenize at most 4096 characters into at most 128 relevance tokens.

    Jieba tokens without a letter or digit are dropped and do not use the 128-token budget.

    Space-free CJK text without jieba falls back to character bigrams so
    Chinese queries still produce deterministic token overlap.
    """
    if not text:
        return []
    lowered = text[:_TEXT_CHAR_BUDGET].strip().lower()
    if _jieba_available:
        # jieba emits punctuation as standalone tokens; drop them like the
        # fallback does so they neither count as matches nor eat the budget.
        tokens = (token for token in jieba.cut(lowered) if any(char.isalnum() for char in token))
        return list(islice(tokens, _SIMILARITY_TOKEN_BUDGET))
    return list(islice(iter_fallback_tokens(lowered), _SIMILARITY_TOKEN_BUDGET))


def build_idf(corpus: list[list[str]]) -> dict[str, float]:
    """Smoothed inverse document frequency over a token corpus.

    Tokens shared by every document get the smallest weight (1.0); rarer
    tokens get larger weights. Tokens absent from the corpus are handled by
    ``lexical_relevance`` with the default weight.
    """
    document_count = len(corpus)
    if document_count == 0:
        return {}
    document_frequency: dict[str, int] = {}
    for tokens in corpus:
        for token in set(tokens):
            document_frequency[token] = document_frequency.get(token, 0) + 1
    return {token: math.log((document_count + 1) / (frequency + 1)) + 1.0 for token, frequency in document_frequency.items()}


def lexical_relevance(
    query: str,
    content: str,
    *,
    idf: dict[str, float] | None = None,
) -> float:
    """IDF-weighted query coverage in ``[0, 1]``.

    A containment signal (whole query inside the content, or vice versa)
    contributes one matched unit so unsegmented text such as CJK
    content still scores above zero without a segmenter.
    """
    query_text = (query or "")[:_TEXT_CHAR_BUDGET].strip().lower()
    return _lexical_relevance(query_text, tokenize(query_text), content, idf=idf)


def _lexical_relevance(query_text: str, query_tokens: list[str], content: str, *, idf: dict[str, float] | None) -> float:
    """Score coverage of a prepared query against bounded content tokens."""
    content_text = (content or "")[:_TEXT_CHAR_BUDGET].strip().lower()
    if not query_text or not content_text:
        return 0.0

    content_tokens = tokenize(content_text)
    containment = (query_text in content_text) or (content_text in query_text)
    if not query_tokens and not containment:
        return 0.0

    weights = idf or {}
    content_set = set(content_tokens)
    prefix_buckets: dict[str, list[str]] = {}
    for content_token in content_set:
        if len(content_token) >= _PREFIX_MATCH_MIN_CHARS:
            prefix_buckets.setdefault(content_token[:_PREFIX_MATCH_MIN_CHARS], []).append(content_token)
    # Each distinct query token contributes its squared IDF at most once.
    # Compare the matched-query norm to the complete-query norm: repetition
    # cannot replace missing terms, and the result needs no clipping. The
    # norm ratio keeps useful partial matches competitive in confidence blends.
    matched_weight = total_weight = 1.0 if containment else 0.0
    for token in dict.fromkeys(query_tokens):
        weight = weights.get(token, 1.0) ** 2
        total_weight += weight
        # Sharing four characters only narrows the candidate set. Count a
        # match only when one complete token is a prefix of the other.
        if token in content_set or (len(token) >= _PREFIX_MATCH_MIN_CHARS and any(token.startswith(candidate) or candidate.startswith(token) for candidate in prefix_buckets.get(token[:_PREFIX_MATCH_MIN_CHARS], ()))):
            matched_weight += weight
    return math.sqrt(matched_weight / total_weight) if total_weight > 0.0 else 0.0


def _coerce_confidence(fact: dict[str, Any]) -> float:
    return _confidence_value(fact.get("confidence"))


def _confidence_value(confidence: Any) -> float:
    try:
        value = float(confidence)
        if not math.isfinite(value):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return min(1.0, max(0.0, value))


def score_facts(
    facts: list[dict[str, Any]],
    query: str,
    *,
    relevance_weight: float = 0.5,
    idf: dict[str, float] | None = None,
) -> list[tuple[float, dict[str, Any]]]:
    """Return ``(combined_score, fact)`` pairs sorted descending (no mutation).

    ``relevance_weight == 0`` short-circuits to the legacy confidence-only
    ordering without computing relevance.
    """
    if relevance_weight <= 0.0:
        return [
            (confidence, fact)
            for confidence, fact in sorted(
                ((_coerce_confidence(fact), fact) for fact in facts),
                key=lambda pair: pair[0],
                reverse=True,
            )
        ]

    query_text = (query or "")[:_TEXT_CHAR_BUDGET].strip().lower()
    query_tokens = tokenize(query_text)
    scored: list[tuple[float, dict[str, Any]]] = []
    for fact in facts:
        content = fact.get("content")
        relevance = _lexical_relevance(query_text, query_tokens, content, idf=idf) if isinstance(content, str) else 0.0
        confidence = _coerce_confidence(fact)
        combined = relevance_weight * relevance + (1.0 - relevance_weight) * confidence
        scored.append((combined, fact))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored


def rank_matching_facts(facts: list[tuple[Any, dict[str, Any]]], query: str) -> list[dict[str, Any]]:
    """The facts that match ``query``: the more relevant first, then the more confident.

    Each fact comes with a key that no other one has, which decides between equal
    ones. The word weights are worked out from exactly these facts.
    """
    idf = build_idf([tokenize(fact["content"]) for _, fact in facts])
    scored = [(lexical_relevance(query, fact["content"], idf=idf), _coerce_confidence(fact), key, fact) for key, fact in facts]
    matching = [entry for entry in scored if entry[0] > 0.0]
    matching.sort(key=lambda entry: (-entry[0], -entry[1], entry[2]))
    return [fact for *_, fact in matching]


def rank_facts(
    facts: list[dict[str, Any]],
    query: str,
    *,
    relevance_weight: float = 0.5,
    idf: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Convenience wrapper: ``score_facts`` without the scores."""
    return [fact for _, fact in score_facts(facts, query, relevance_weight=relevance_weight, idf=idf)]


def diversify(
    scored: list[tuple[float, dict[str, Any]]],
    *,
    similarity_weight: float,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Greedy MMR over ``(score, fact)`` pairs; returns facts (no mutation).

    ``similarity_weight == 0`` returns the score order unchanged.
    """
    ordered = iter_diversify(scored, similarity_weight=similarity_weight)
    return list(islice(ordered, max(0, limit))) if limit is not None else list(ordered)


def iter_diversify(scored: list[tuple[float, dict[str, Any]]], *, similarity_weight: float) -> Iterator[dict[str, Any]]:
    """Lazy MMR: tokenize each fact once and update penalties once per pick.

    Consumers can stop at their result or token budget without ranking the rest.
    Equal adjusted scores retain their input order.
    """
    if similarity_weight <= 0.0:
        yield from (fact for _, fact in scored)
        return
    token_sets = [set(tokenize(fact["content"])) if isinstance(fact.get("content"), str) else set() for _, fact in scored]
    remaining = list(range(len(scored)))
    penalties = [0.0] * len(scored)
    while remaining:
        best_index = 0
        best_adjusted = -math.inf
        for index, fact_index in enumerate(remaining):
            adjusted = scored[fact_index][0] - similarity_weight * penalties[fact_index]
            if adjusted > best_adjusted:
                best_adjusted = adjusted
                best_index = index
        picked_index = remaining.pop(best_index)
        yield scored[picked_index][1]
        picked_tokens = token_sets[picked_index]
        for fact_index in remaining:
            tokens = token_sets[fact_index]
            similarity = len(tokens & picked_tokens) / len(tokens | picked_tokens) if tokens and picked_tokens else 0.0
            penalties[fact_index] = max(penalties[fact_index], similarity)


def order_facts_for_query(
    facts: list[dict[str, Any]],
    query: str,
    *,
    relevance_weight: float = 0.5,
    diversity_weight: float = 0.0,
    idf: dict[str, float] | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Score by relevance+confidence, then diversify; used by search/injection."""
    scored = score_facts(facts, query, relevance_weight=relevance_weight, idf=idf)
    return diversify(scored, similarity_weight=diversity_weight, limit=limit)


# Whole texts, many items. Nothing below cuts a text short.

#: The combining accents of Latin, Greek and Cyrillic letters, a stress mark among
#: them. Not the breve and the two dots on a Cyrillic letter, nor the acute on г
#: and к: they make other letters (й, ё, ѓ, ќ). The marks of other scripts (vowel
#: signs, voicing marks) are part of the word and stay too.
_ACCENTS = re.compile("(?!(?<=[\u0400-\u052f])[\u0306\u0308])(?!(?<=[гк])\u0301)[\u0300-\u036f]")
#: How much of a text is looked up to tell whether it stands inside a query.
_PIECE = 16
_HEAD = itemgetter(slice(_PREFIX_MATCH_MIN_CHARS))


class RankItem(Protocol):
    """One item to rank. Any object with these attributes will do, a database row too."""

    #: Unique among the items of a call and orderable; it decides between equal ones.
    key: Any
    #: The whole text.
    text: str
    #: As the item has it; what is not a number counts as 0.
    confidence: Any
    #: What ``stored_words(text)`` gave, or nothing if it was not stored.
    words: str | None
    #: What ``cutter()`` said then. Words of another cutter are cut anew.
    cutter: str | None


def fold(text: str) -> str:
    """Lower case, without the accents of Latin, Greek and Cyrillic letters, stripped."""
    lowered = text.lower()
    if not lowered.isascii():
        lowered = unicodedata.normalize("NFC", _ACCENTS.sub("", unicodedata.normalize("NFKD", lowered))).lower()
    return lowered.strip()


#: Raise it with every change to what ``stored_words`` gives for a text: words stored before are then made anew.
_CUT = 1


def cutter() -> str:
    """The name and version of what cuts texts into words in this process, 16 characters at most."""
    return f"{_CUT} jieba {getattr(jieba, '__version__', '')}"[:16] if _jieba_available else f"{_CUT} pairs"


def cuts_at_once() -> bool:
    """Whether a text can be cut without loading the dictionary first, which takes about a second."""
    return not _jieba_available or getattr(getattr(jieba, "dt", None), "initialized", True)


def cut_words(text: str) -> list[str]:
    """All words of the whole text, folded, in their order and with repeats."""
    return _cut_folded(fold(text))


def _cut_folded(folded: str) -> list[str]:
    if _jieba_available:
        return [token for token in jieba.cut(folded) if any(char.isalnum() for char in token)]
    return list(iter_fallback_tokens(folded))


def stored_words(text: str) -> str:
    """The different words of ``text`` with one blank between: what an item keeps as ``words``."""
    return " ".join(dict.fromkeys(cut_words(text)))


class _Query(NamedTuple):
    text: str
    #: Its different words that count, each with its place.
    words: dict[str, int]


def _prepare_query(query: str, *, without_common: bool) -> _Query | None:
    """The query as items are compared with it, or nothing if nothing can match it."""
    text = fold(query)
    words = dict.fromkeys(_cut_folded(text))
    if without_common:
        words = [word for word in words if not is_common_word(word)]
    if not text or (without_common and not words):
        return None
    return _Query(text, {word: place for place, word in enumerate(words)})


#: So many beginnings of words are looked for one after the other.
_FEW_HEADS = 16


class _Matches(dict):
    """A word of an item to the wanted words it stands for, worked out once for each word."""

    def __init__(self, wanted: set[str], *, without_common: bool):
        super().__init__()
        self._wanted = wanted
        self._without_common = without_common
        # A wanted word of four characters or more also matches by its beginning.
        self._by_head: dict[str, list[str]] = {}
        for word in sorted(wanted):
            if len(word) >= _PREFIX_MATCH_MIN_CHARS:
                self._by_head.setdefault(_HEAD(word), []).append(word)
        self._longest = max(map(len, wanted), default=0)

    def __missing__(self, own: str) -> tuple[str, ...]:
        found = [own] if own in self._wanted else []
        if len(own) >= _PREFIX_MATCH_MIN_CHARS and not (self._without_common and is_common_word(own)):
            # Looked up, not compared one by one: thousands of words may begin alike.
            alike = self._by_head.get(_HEAD(own))
            if alike:
                beginnings = (own[:end] for end in range(_PREFIX_MATCH_MIN_CHARS, min(len(own), self._longest + 1)))
                found += [word for word in beginnings if word in self._wanted]
                # Every longer word that begins with ``own`` sorts between these two.
                found += alike[bisect_right(alike, own) : bisect_left(alike, own + "\U0010ffff")]
        self[own] = tuple(found)
        return self[own]


class _Quotes:
    """Which queries hold a text whole, and which stand whole inside it.

    A query can be as long as whatever somebody pasted, so it is not read again
    for each item: a text is first looked up among all the pieces of the queries.
    """

    def __init__(self, texts: Sequence[str]):
        self._texts = texts
        self._shortest_first = sorted(range(len(texts)), key=lambda place: len(texts[place]))
        self._lengths = [len(texts[place]) for place in self._shortest_first]
        self._pieces = sorted({text[start : start + _PIECE] for text in texts for start in range(len(text))})

    def none(self, body: str) -> bool:
        """Known without a closer look: no query holds ``body``, and none stands in it."""
        if not self._lengths or len(body) <= self._lengths[-1]:
            return False
        for text in self._texts:
            if text in body:
                return False
        return True

    def _somewhere(self, start_of: str) -> bool:
        """Whether ``start_of``, of ``_PIECE`` characters at most, stands in any query."""
        at = bisect_left(self._pieces, start_of)
        return at < len(self._pieces) and self._pieces[at].startswith(start_of)

    def holding(self, body: str) -> Sequence[int]:
        """The places of the queries that ``body`` stands in."""
        if not self._lengths or len(body) > self._lengths[-1]:
            return ()
        if not self._somewhere(body[:_PIECE]) or not self._somewhere(body[-_PIECE:]):
            return ()
        long_enough = self._shortest_first[bisect_left(self._lengths, len(body)) :]
        return [place for place in long_enough if body in self._texts[place]]

    def held_by(self, body: str) -> Sequence[int]:
        """The places of the queries that stand in ``body``."""
        short_enough = self._shortest_first[: bisect_right(self._lengths, len(body))]
        return [place for place in short_enough if self._texts[place] in body]


def _rank_each(
    slices: Iterable[Iterable[RankItem]],
    queries: Sequence[_Query],
    *,
    without_common: bool,
    limit: int | None,
    also: Callable[[RankItem], Iterable[str]] | None,
) -> Iterator[list[tuple[float, RankItem]]]:
    """``rank_items`` for several queries at once, reading ``slices`` a single time.

    The items are looked through once. After that each list is worked out when it
    is asked for: the query adds up the weights of its words over the items that
    hold them, and every item that was kept is then given its score for it.
    """
    wanted: set[str] = set().union(*(query.words for query in queries))
    matches = _Matches(wanted, without_common=without_common)
    # An item none of whose words begins like a wanted one cannot hold or share one.
    heads = {_HEAD(word) for word in wanted}
    # Few of them are found faster in all the words at once than among the words one by one.
    beginnings = [f" {head}" for head in heads] if len(heads) <= _FEW_HEADS else None

    held = dict.fromkeys(wanted, 0)
    kept: list[RankItem] = []
    #: A wanted word to the places in ``kept`` of the items it matches.
    matched_by: dict[str, list[int]] = {word: [] for word in wanted}
    #: For each query, the places of the items that hold it whole, or stand whole in it.
    quoted: list[list[int]] = [[] for _ in queries]
    current = cutter()
    quotes = _Quotes([query.text for query in queries])
    count = 0
    for part in slices:
        for item in part:
            count += 1
            texts = [item.text] if also is None else [item.text, *also(item)]
            bodies = [body for body in map(fold, texts) if body]
            if not bodies:
                continue
            inside: set[int] = set()
            for body in bodies:
                if quotes.none(body):
                    continue
                inside.update(quotes.held_by(body))
                around = quotes.holding(body)
                # A whole item inside a query, unless it is made of common words.
                if around and (not without_common or not all(map(is_common_word, _cut_folded(body)))):
                    inside.update(around)
            stored = item.words if item.cutter == current else None
            own = stored or " ".join(_cut_folded(bodies[0]))
            if not inside and beginnings is not None and len(bodies) == 1:
                in_order = f" {own}"
                for beginning in beginnings:
                    if beginning in in_order:
                        break
                else:
                    continue
            words = own.split(" ")
            for body in bodies[1:]:
                words += _cut_folded(body)
            matched: set[str] = set()
            if not heads.isdisjoint(map(_HEAD, words)):
                have = set(words)
                for word in wanted & have:
                    held[word] += 1
                matched = set().union(*map(matches.__getitem__, have))
            if not matched and not inside:
                continue
            for word in matched:
                matched_by[word].append(len(kept))
            for place in inside:
                quoted[place].append(len(kept))
            kept.append(item)

    # The weights of ``build_idf``; a word that no item holds weighs 1.
    weights = {word: (math.log((count + 1) / (frequency + 1)) + 1.0) ** 2 if frequency else 1.0 for word, frequency in held.items()}
    # Between equal scores: confidence, then key. The sort by score below keeps this order.
    order = [(-_confidence_value(item.confidence), item.key, place) for place, item in enumerate(kept)]
    order = [place for *_, place in sorted(order)]
    for query, found in zip(queries, quoted):
        sums = [0.0] * len(kept)
        for place in found:
            sums[place] = 1.0
        # Added up in the order of ``lexical_relevance``, so the scores are the same to the last bit.
        total, total_quoted = 0.0, 1.0
        for word in query.words:
            weight = weights[word]
            total += weight
            total_quoted += weight
            for place in matched_by[word]:
                sums[place] += weight
        divisor = total or 1.0  # A query without words matches only by being quoted.
        scores = [math.sqrt(part / divisor) if part else 0.0 for part in sums]
        for place in found:
            scores[place] = math.sqrt(sums[place] / total_quoted)
        matching = filter(scores.__getitem__, order)
        best = sorted(matching, key=scores.__getitem__, reverse=True) if limit is None else heapq.nlargest(limit, matching, key=scores.__getitem__)
        yield [(scores[place], kept[place]) for place in best]


def rank_items(
    slices: Iterable[Iterable[RankItem]],
    query: str,
    *,
    without_common: bool = False,
    limit: int | None = None,
) -> list[tuple[float, RankItem]]:
    """``(score, item)`` for the items that match ``query``, the best first.

    Scores and order are those of ``rank_matching_facts`` over exactly the items
    passed in (so filter by category and the like before), with whole texts and
    accents folded: relevance, then confidence, then key. Items that do not match
    are left out. ``without_common`` is for choosing items unasked, not for a
    search: words such as "the" or "的" then make nothing match. ``slices`` is
    read once and only the items that can match are kept.
    """
    prepared = _prepare_query(query, without_common=without_common)
    if prepared is None:
        return []
    return next(_rank_each(slices, [prepared], without_common=without_common, limit=limit, also=None))


def nearest_items(
    slices: Iterable[Iterable[RankItem]],
    messages: Sequence[str],
    *,
    limit: int = 150,
    also: Callable[[RankItem], Iterable[str]] | None = None,
) -> list[RankItem]:
    """At most ``limit`` items nearest by words to ``messages``, the newest of which is last.

    Each message is ranked for itself, without common words; the lists are then
    read in turns, the newest message first, so that each has its place however
    long the others are. ``also(item)`` gives further texts of an item, such as
    what it said before, which count like its text.
    """
    queries = [query for message in reversed(messages) if (query := _prepare_query(message, without_common=True))]
    if not queries:
        return []
    ranked: list[list[tuple[float, RankItem]]] = []
    firsts: dict[Any, RankItem] = {}
    for one in _rank_each(slices, queries, without_common=True, limit=limit, also=also):
        ranked.append(one)
        if one:
            firsts.setdefault(one[0][1].key, one[0][1])
            # The first turn alone fills the places: older messages cannot change it.
            if len(firsts) == limit:
                return list(firsts.values())
    nearest: dict[Any, RankItem] = {}
    for place in range(max(map(len, ranked))):
        for one in ranked:
            if place < len(one):
                item = one[place][1]
                nearest.setdefault(item.key, item)
                if len(nearest) == limit:
                    return list(nearest.values())
    return list(nearest.values())
