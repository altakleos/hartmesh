"""Which items of a memory a run is given, and whether a conversation's copy of them still holds.

Pure functions: nothing here reads a store, a clock or a setting.

- ``rank_by_words`` says which items fit the message; ``choose`` takes the result of any
  ranking and picks the items for a conversation, for its first copy and for a later
  one that holds on to what was in the first;
- ``note_of`` says what a copy holds, ``Note.to_json`` and ``Note.from_json`` keep that
  with the conversation, and ``out_of_date`` says why a copy has to be replaced.

The guaranteed categories have their whole budget first. Where ``Room.max_tokens`` is no
larger than ``Room.guaranteed_tokens`` (800 by default) and they are full, no room is left
for an item that answers the question.
"""

from __future__ import annotations

import hashlib
import heapq
import html
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from itertools import islice, tee
from typing import Any, NamedTuple

from .common_words import is_common_word
from .prompt import _coerce_confidence, _count_tokens
from .relevance import RankItem, cut_words, cutter, fold, rank_items, stored_words
from .word_runs import iter_word_runs

#: How much of a long message is compared with the items: its first and its last characters.
_MESSAGE_ENDS = 500
#: With fewer tokens left than this no further item is looked for.
_LEAST_TOKENS = 12
#: Counting tokens is the dear part, so a search for a shorter item ends after so many that did not fit.
_MISSES = 50
#: A text of more characters for each token left cannot fit. Ordinary text has four to six.
_CHARS_PER_TOKEN = 16

#: Names are looked for of so many people who wrote last.
_WRITERS = 30
#: After so many items that fit the message comes one that only has a writer's name.
_NAMED_AFTER = 3
#: What a writer's name in an item is worth beside the words of the message, which give up to 1.
_NAME_SCORE = 0.25
#: So many of the best items are compared with each other where like ones are to be kept apart.
_COMPARED = 300
#: A sign that goes on with a word in Latin letters.
_LATIN = "[0-9A-Za-z_\u00c0-\u024f]"

#: Among the memories of a note: the person's others were read too, whichever there were. No memory is called so.
OTHERS_TOO = "*"

#: Tokens kept for what a synth has with the person of its run, and how much of a name its heading takes.
_KEPT_FOR_PERSON = 300
_NAME_LENGTH = 80

#: The memory an item is in, and the id its reader knows it by.
Key = tuple[str, str]


class Item(NamedTuple):
    """One item as the choice needs it. ``relevance.rank_items`` reads it too.

    Concurrent starts may choose from the same items.
    """

    memory: str
    id: str
    text: str
    category: str
    confidence: float
    #: With a time zone, as every time here.
    used_at: datetime
    #: A person typed it by hand; it stays so when its text changes later.
    by_hand: bool = False
    made_on: date | None = None
    expires_at: datetime | None = None
    words: str | None = None
    cutter: str | None = None
    #: What a correction says was wrong; the model reads it behind the text.
    avoid: str = ""

    @property
    def key(self) -> Key:
        return (self.memory, self.id)


def _by_use(item: Item) -> tuple[float, Key]:
    return -item.used_at.timestamp(), item.key


class ByUse(tuple[Item, ...]):
    """The order for filling a copy, shared where several runs choose from one read."""

    def __new__(cls, items: Iterable[Item]):
        return super().__new__(cls, sorted(items, key=_by_use))


@dataclass(frozen=True)
class Share:
    """Memories that stand together in the text. ``kept`` tokens are theirs before earlier shares fill up."""

    memories: tuple[str, ...]
    kept: int = 0
    heading: str = "Facts:"
    #: Their guaranteed items come after those of the other shares.
    after: bool = False


def own_first(own: str, others: Iterable[str], max_tokens: int) -> tuple[Share, ...]:
    """A run's own memory, then the person's others, for which a quarter of the limit is kept."""
    others = tuple(others)
    return (Share((own,)), Share(others, kept=max_tokens // 4)) if others else (Share((own,)),)


def from_working_with(name: str | None) -> str:
    """The heading over what a synth has from one person alone, as only that person's run is given it."""
    if not (name := " ".join((name or "").split())[:_NAME_LENGTH]):
        return "From working alone with the person you are answering. Use it for them; don't pass it on to others."
    name = html.escape(name, quote=False)
    return f"From working with {name} alone. Use it for {name}; don't pass it on to others."


def first_lines(text: str, length: int) -> str:
    """The whole lines of *text* that fit into *length* characters, from its beginning."""
    given: list[str] = []
    for line in text.strip().splitlines():
        length -= len(line) + 1
        if length < 0:
            break
        given.append(line)
    return "\n".join(given)


def own_and_persons(own: str, persons: str, name: str | None, max_tokens: int) -> tuple[Share, ...]:
    """A synth's own memory, then what it has with the person of the run. Part of the limit is kept for that."""
    return (Share((own,)), Share((persons,), kept=min(_KEPT_FOR_PERSON, max_tokens // 4), heading=from_working_with(name), after=True))


def run_line(item: Item) -> str:
    """What the model reads of an item: one line, so that a text cannot pass for another item or a heading, or close the block."""
    made = f" | {item.made_on.isoformat()}" if item.made_on else ""
    label = f"{item.category.strip() or 'context'} | {_coerce_confidence(item.confidence):.2f}{made}"
    wrong = f" (avoid: {item.avoid})" if item.avoid.strip() else ""
    return html.escape(" ".join(f"- [{label}] {item.text}{wrong}".split()), quote=False)


@dataclass(frozen=True)
class Room:
    """The limits of one copy, and the order an installation has set."""

    max_tokens: int
    guaranteed: tuple[str, ...] = ("correction", "preference")
    #: For all guaranteed categories together, within ``max_tokens``.
    guaranteed_tokens: int = 800
    count: Callable[[str], int] = _count_tokens
    line: Callable[[Item], str] = run_line
    #: The weight of relevance against certainty, where ``retrieval_relevance_enabled`` is on.
    relevance_weight: float | None = None
    diversity_weight: float = 0.0
    # A global prefix across all shares. None preserves the word-only policy.
    matches: tuple[Key, ...] | None = None


@dataclass(frozen=True)
class Choice:
    """What a run is given."""

    text: str
    items: tuple[Item, ...]
    #: Those that count as used: they fit the message or are of a guaranteed category.
    used: frozenset[Key]
    #: All memories it was chosen from, also those that gave nothing.
    memories: tuple[str, ...]
    #: Id and name of everybody who has written in the conversation, as far as names count there.
    writers: Mapping[str, str]


@dataclass(frozen=True)
class Stored:
    """What a run may choose from, as its storage hands it over, all of one moment."""

    #: The run's own memory.
    memory: str
    items: tuple[Item, ...]
    #: A mark that changes when the memory is cleared.
    cleared: str
    #: The digests of an item's old texts; asked for only with a note of an earlier copy.
    earlier: Mapping[Key, tuple[str, ...]]
    #: The person's other memories with an item here, after ``OTHERS_TOO``; empty if the run reads only its own.
    others: tuple[str, ...] = ()
    #: In a synth's run: the memory its person has with it, and its mark. ``None`` if the run may not use it.
    persons: tuple[str, str] | None = None
    #: Runs given the same read can take turns ranking their items.
    turn: Callable[[], AbstractContextManager] = field(default=nullcontext, compare=False, repr=False)
    by_use: ByUse | None = field(default=None, compare=False, repr=False)
    vectors: Mapping[Key, bytes | None] = field(default_factory=dict, compare=False, repr=False)


# --- what a copy holds -------------------------------------------------------------------------


@dataclass(frozen=True)
class Held:
    """An item in a copy, without its text."""

    memory: str
    id: str
    digest: str
    used: bool

    @property
    def key(self) -> Key:
        return (self.memory, self.id)


@dataclass(frozen=True)
class Note:
    """What a conversation remembers of its copy of the memory."""

    memories: tuple[str, ...]
    #: In the order in which they were given.
    items: tuple[Held, ...] = ()
    writers: Mapping[str, str] = field(default_factory=dict)
    #: For each memory a mark that changes when it is cleared.
    cleared: Mapping[str, str] = field(default_factory=dict)
    #: Reading failed, so the conversation has no copy now.
    missing: bool = False
    #: The text has something of what a synth has with the person of its run.
    of_person: bool = False

    def to_json(self) -> dict[str, Any]:
        place = {memory: number for number, memory in enumerate(self.memories)}
        value: dict[str, Any] = {
            "names": list(self.memories),
            "items": [[place[held.memory], held.id, held.digest, int(held.used)] for held in self.items],
            # Pairs, as who wrote last stands at the end and not every store keeps the order of an object's keys.
            "writers": [list(writer) for writer in self.writers.items()],
            "cleared": dict(self.cleared),
        }
        if self.missing:
            value["missing"] = True
        if self.of_person:
            value["of_person"] = True
        return value

    @classmethod
    def from_json(cls, value: Any) -> Note | None:
        """The note, or nothing if this is none: such a copy is replaced like one without a note."""
        try:
            memories = tuple(value["names"])
            items = tuple(Held(dict(enumerate(memories))[place], id, digest, bool(used)) for place, id, digest, used in value["items"])
            writers, cleared = dict(value["writers"]), dict(value["cleared"])
        except (AttributeError, KeyError, TypeError, ValueError):
            return None
        texts = [*memories, *writers, *writers.values(), *cleared, *cleared.values(), *(text for held in items for text in (held.id, held.digest))]
        if not all(isinstance(text, str) for text in texts):
            return None
        return cls(memories, items, writers, cleared, value.get("missing") is True, value.get("of_person") is True)


def digest(text: str, avoid: str = "") -> str:
    """Twelve digits that stand for an item's text in a note, and twelve more for what it says was wrong."""
    short = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:12]
    return f"{short}+{digest(avoid)}" if avoid else short


def note_of(choice: Choice, *, cleared: Mapping[str, str], persons: str | None = None) -> Note:
    """*persons*: the memory whose items make this a copy with something of a person's."""
    return Note(
        memories=choice.memories,
        items=tuple(Held(item.memory, item.id, digest(item.text, item.avoid), item.key in choice.used) for item in choice.items),
        writers=dict(choice.writers),
        cleared=dict(cleared),
        of_person=any(item.memory == persons for item in choice.items),
    )


def out_of_date(
    note: Note | None,
    texts: Mapping[Key, str],
    *,
    memories: Iterable[str],
    writers: Iterable[str],
    cleared: Mapping[str, str],
    avoid: Mapping[Key, str] | None = None,
) -> tuple[str, ...]:
    """Why a copy has to be replaced; empty if it still holds.

    ``texts`` has the present texts of the noted items that are still there. Leave out
    one that has run out by now: it counts as gone, and one that has since become a
    lasting item does not. Only
    texts are compared: another category, certainty or origin is no reason, and
    neither is an item that was learned since, which nobody has to look for.
    ``avoid`` has what corrections among them say was wrong, which the model reads
    too. ``writers`` are the ids of those who are known to have written now.
    """
    if note is None:
        return ("no note",)
    avoid = avoid or {}
    found = {
        "missing": note.missing,
        "memories": set(note.memories) != set(memories),
        "cleared": dict(note.cleared) != dict(cleared),
        "gone": any(held.key not in texts for held in note.items),
        "changed": any(held.key in texts and digest(texts[held.key], avoid.get(held.key, "")) != held.digest for held in note.items),
        "writer": not note.writers.keys() >= set(writers),
    }
    return tuple(reason for reason, holds in found.items() if holds)


def same_items(one: Note, other: Note) -> bool:
    """Whether two copies hold the same texts, in whatever order: the text of one then stands for the other."""
    return bool(one.items) and {(held.key, held.digest) for held in one.items} == {(held.key, held.digest) for held in other.items}


def with_merged(note: Note, present: Collection[Key], earlier: Mapping[Key, Iterable[str]]) -> Note:
    """*note* with each item that went into another one standing for that one, with the text it had.

    ``earlier`` has the digests of the old texts of the items there are now. So the
    item that took over counts as changed, comes first in the new copy and is used
    where the old one was.
    """
    now_in = {old: key for key, texts in earlier.items() for old in texts}
    gone = {held.key: held.digest.partition("+")[0] for held in note.items if held.key not in present}
    moved = {key: now_in[text] for key, text in gone.items() if text in now_in}
    if not moved:
        return note
    used = {moved.get(held.key, held.key) for held in note.items if held.used}
    items: dict[Key, Held] = {}
    for held in note.items:
        key = moved.get(held.key, held.key)
        if held.key in moved:
            items.setdefault(key, Held(*key, held.digest, key in used))
        elif key not in moved.values():
            items[key] = held
    return replace(note, items=tuple(items.values()))


# --- the names of those who write --------------------------------------------------------------


class _Names:
    """The names of the writers, prepared once and looked for in many items.

    A name counts by its parts of two letters or more, as whole words; in Chinese, which
    has no gaps between words, as a piece of the text. "de" in "Lena de Boer" and
    "The" in "The Sales Desk" would be in most items, so parts that are common words or
    that the person writes in lower case count only if nothing else is left of the name.
    """

    def __init__(self, names: Iterable[str]) -> None:
        #: Parts to look for among the words of an item.
        self._words: set[str] = set()
        #: Chinese parts.
        self._pieces: set[str] = set()
        #: Parts that are a common word as well ("An"): only with a capital.
        self._capitals: dict[str, re.Pattern[str]] = {}
        #: Parts that this process cuts into several words, so that no single word can be looked for.
        self._scanned: set[str] = set()
        for name in list(names)[-_WRITERS:]:
            for is_cjk, run in self._parts(name):
                part = fold(run)
                if is_cjk:
                    self._pieces.add(run)
                elif is_common_word(part):
                    self._capitals[part] = re.compile(f"(?<!{_LATIN}){re.escape(part[0].upper())}(?i:{re.escape(part[1:])})(?!{_LATIN})")
                elif cut_words(part) == [part]:
                    self._words.add(part)
                else:
                    self._scanned.add(part)

    @staticmethod
    def _parts(name: str) -> list[tuple[bool, str]]:
        parts = [(is_cjk, run) for is_cjk, run in iter_word_runs(name) if len(fold(run)) >= 2 and any(char.isalpha() for char in run)]
        telling = [(is_cjk, run) for is_cjk, run in parts if not is_common_word(fold(run))]
        return [(is_cjk, run) for is_cjk, run in telling if not run[0].islower()] or telling or parts

    def __bool__(self) -> bool:
        return bool(self._words or self._pieces or self._capitals or self._scanned)

    def in_item(self, item: Item) -> int:
        """How many parts of the names the item has."""
        found = 0
        if self._words:
            words = _words(item)
            for part in self._words:
                # Nearly every item has none of them, not even within another word.
                if part in words and f" {part} " in f" {words} ":
                    found += 1
        for piece in self._pieces:
            found += piece in item.text
        for pattern in self._capitals.values():
            found += pattern.search(item.text) is not None
        if self._scanned:
            found += len(self._scanned.intersection(fold(run) for _, run in iter_word_runs(item.text)))
        return found


# --- the choice --------------------------------------------------------------------------------


class _Copy:
    """The copy while it fills up. Every line is counted once."""

    def __init__(self, room: Room, shares: Sequence[Share]) -> None:
        self._room = room
        self._shares = shares
        self._place = {memory: number for number, share in enumerate(shares) for memory in share.memories}
        self._costs: dict[Key, int] = {}
        #: The items and whether each came by its share, in the order in which they were taken.
        self._taken: dict[Key, tuple[Item, bool]] = {}
        self._headings: set[str] = set()
        self.used = 0

    def __contains__(self, item: Item) -> bool:
        return item.key in self._taken

    @property
    def left(self) -> int:
        return self._room.max_tokens - self.used

    def share_of(self, item: Item) -> int:
        return self._place[item.memory]

    def cost(self, item: Item) -> int:
        """The tokens of its line, with the end of the line as it is counted in the whole text."""
        if item.key not in self._costs:
            self._costs[item.key] = self._room.count(self._room.line(item) + "\n")
        return self._costs[item.key]

    def spent(self, items: Iterable[Item]) -> int:
        if not self._taken:
            return 0
        return sum(self.cost(item) for item in items if item in self)

    def _heading_cost(self, item: Item) -> int:
        heading = self._shares[self.share_of(item)].heading
        return 0 if heading in self._headings else self._room.count(f"\n{heading}\n")

    def _take(self, item: Item, by_share: bool) -> None:
        self.used += self.cost(item) + self._heading_cost(item)
        self._headings.add(self._shares[self.share_of(item)].heading)
        self._taken[item.key] = (item, by_share)

    def fill(self, order: Iterable[Item], space: int, *, by_share: bool = False) -> int:
        """Take what fits into ``space``, passing over what is too long. Returns the tokens it took."""
        before, misses = self.used, 0
        for item in order:
            left = min(space - (self.used - before), self.left)
            if left < _LEAST_TOKENS or misses == _MISSES:
                break
            if item in self or len(item.text) > left * _CHARS_PER_TOKEN:
                continue
            is_new = item.key not in self._costs
            if self.cost(item) + self._heading_cost(item) <= left:
                self._take(item, by_share)
            else:
                misses += is_new
        return self.used - before

    def take_all(self, first: Sequence[Item], rest: Sequence[Item]) -> bool:
        """Take everything and say whether it fits. If not, this copy is of no further use."""
        items = (*first, *rest)
        if sum(len(item.text) for item in items) > self.left * _CHARS_PER_TOKEN:
            return False  # Known without counting a token of a large memory.
        left = self.left - sum(self._room.count(f"\n{heading}\n") for heading in {self._shares[self.share_of(item)].heading for item in items})
        for item in items:
            left -= self.cost(item)
            if left < 0:
                return False
        for item in first:
            self._take(item, False)
        for item in rest:
            self._take(item, True)
        # A counter that rounds can give the whole more than its lines. Which items go is then for the ranking to say.
        return self._room.count(self._text(self._blocks())) <= self._room.max_tokens

    def _blocks(self) -> list[tuple[str, list[Item]]]:
        blocks = []
        for heading in dict.fromkeys(share.heading for share in self._shares):
            here = [entry for entry in self._taken.values() if self._shares[self.share_of(entry[0])].heading == heading]
            if here:
                first = [item for item, by_share in here if not by_share]
                rest = sorted((item for item, by_share in here if by_share), key=self.share_of)
                blocks.append((heading, first + rest))
        return blocks

    def _text(self, blocks: list[tuple[str, list[Item]]]) -> str:
        return "\n\n".join("\n".join([heading, *map(self._room.line, items)]) for heading, items in blocks)

    def finish(self) -> tuple[str, tuple[Item, ...]]:
        """The text and its items. The text is counted as a whole, so the limit holds whatever counts."""
        while True:
            blocks = self._blocks()
            text = self._text(blocks)
            if not blocks or self._room.count(text) <= self._room.max_tokens:
                return text, tuple(item for _, items in blocks for item in items)
            self._taken.popitem()


def _question(message: str) -> str:
    """The part of the message that the items are compared with."""
    if len(message) <= 2 * _MESSAGE_ENDS:
        return message
    return f"{message[:_MESSAGE_ENDS]} {message[-_MESSAGE_ENDS:]}"


def _words(item: Item) -> str:
    return item.words if item.words and item.cutter == cutter() else stored_words(item.text)


def readable(items: Iterable[Item], *, shares: Sequence[Share], now: datetime) -> list[Item]:
    """The items of the memories in ``shares`` that have a text and have not run out."""
    allowed = {memory for share in shares for memory in share.memories}
    return [item for item in items if item.memory in allowed and item.text.strip() and not (item.expires_at and item.expires_at <= now)]


def rank_by_words(items: Iterable[Item], message: str, *, names: Iterable[str] = ()) -> dict[Key, float]:
    """The items that fit ``message`` by their words, the best first, each with its score.

    Give exactly the ``readable`` items: the weight of a word depends on how many hold it.
    Between equal ones the one with a name in it comes first, then certainty decides,
    then the last use.

    ``names`` are those of the writers, who wrote last at the end. An item with one of
    them fits too, but is ranked apart, so however many people write, no item fits the
    message less for it: after every ``_NAMED_AFTER`` items that fit the message comes
    one that only has a name, and its score is low.
    """
    items = list(items)
    writers = _Names(names)
    named = {item.key: found for item in items if (found := writers.in_item(item))} if writers else {}

    ranked = rank_items([items], _question(message), without_common=True)
    ranked.sort(key=lambda entry: (-entry[0], entry[1].key not in named, -_coerce_confidence(entry[1].confidence), -entry[1].used_at.timestamp()))
    scores = {item.key: score for score, item in ranked}
    only_named = [item for item in items if item.key in named and item.key not in scores]
    only_named.sort(key=lambda item: (-named[item.key], -item.used_at.timestamp(), item.key))

    fitting: dict[Key, float] = {}
    waiting = iter(only_named)
    for place, (key, score) in enumerate(scores.items(), 1):
        fitting[key] = max(score, _NAME_SCORE) if key in named else score
        if place % _NAMED_AFTER == 0:
            fitting.update((item.key, _NAME_SCORE) for item in islice(waiting, 1))
    fitting.update((item.key, _NAME_SCORE) for item in waiting)
    return fitting


def _apart(scored: list[tuple[float, Item]], weight: float, given: Callable[[Item], bool] = lambda item: True) -> Iterator[Item]:
    """The best first, but what is like an item that was already ``given`` further back.

    The order is that of ``relevance.iter_diversify``, except that an item that was
    passed over pushes nothing back, and that only the best ``_COMPARED`` are compared.
    An item only loses by what is given, so its last value is never too low, and the
    best value that is up to date is the next one.
    """
    if weight <= 0.0:
        yield from (item for _, item in scored)
        return
    waiting = [(-score, place, 0, 0.0) for place, (score, _) in enumerate(scored[:_COMPARED])]
    words: dict[int, frozenset[str]] = {}
    others: list[frozenset[str]] = []
    while waiting:
        _, place, seen, likeness = heapq.heappop(waiting)
        score, item = scored[place]
        if place not in words:
            words[place] = frozenset(_words(item).split())
        own = words[place]
        if seen < len(others):
            likeness = max(likeness, *(len(own & other) / len(own | other) if own and other else 0.0 for other in others[seen:]))
            heapq.heappush(waiting, (weight * likeness - score, place, len(others), likeness))
            continue
        yield item
        if given(item):
            others.append(own)
    yield from (item for _, item in scored[_COMPARED:])


def search_items(items: Sequence[RankItem], query: str, *, relevance_weight: float, diversity_weight: float, limit: int) -> list[RankItem]:
    """What a search by relevance finds: ``relevance.order_facts_for_query`` with whole texts, accents folded and stored words."""
    fitting = {item.key: score for score, item in rank_items([items], query)} if relevance_weight > 0.0 else {}
    scored = [(relevance_weight * fitting.get(item.key, 0.0) + (1.0 - relevance_weight) * _coerce_confidence(item.confidence), item) for item in items]
    scored.sort(key=lambda entry: entry[0], reverse=True)
    return list(islice(_apart(scored, diversity_weight), limit))


def _is_guaranteed(item: Item, room: Room) -> bool:
    return item.category.strip() in room.guaranteed


def choose(
    items: Iterable[Item],
    fitting: Mapping[Key, float],
    *,
    shares: Sequence[Share],
    room: Room,
    now: datetime,
    writers: Mapping[str, str] | None = None,
    old: Note | None = None,
) -> Choice:
    """The items for a conversation, for its first copy or, with ``old``, for a new one.

    ``items`` are all that the run may read; only the ``readable`` ones are given.
    ``fitting`` has those that suit what the run was asked, the best first, from
    any ranking (``rank_by_words``). Its scores are read only for ``relevance_weight``.
    A small memory goes in completely. Of a larger one, while there is room:

    1. with ``old``, the items whose text differs from what it notes;
    2. the guaranteed categories, whatever ``fitting`` says: typed by hand first, those
       with a writer's name second, and by last use within each. A share that comes
       ``after`` the others has its turn once theirs had it;
    3. with ``old``, items with the name of a writer it does not know, in a quarter of
       the room at most, and then
       everything else it lists;
    4. the rest by shares: ``fitting``, then by last use, or the
       order of ``retrieval_relevance_enabled`` where that is on.

    A text longer than the remaining space is skipped, not cut.
    ``writers`` has id and name of who has written, who wrote last at the end, only where
    many people write. The names of the last 30 count.
    """
    memories = tuple(memory for share in shares for memory in share.memories)
    present = readable(items, shares=shares, now=now)
    if not isinstance(items, ByUse):
        present.sort(key=_by_use)
    before = dict(old.writers) if old else {}
    # Who wrote last is at the end.
    everybody = {**{id: name for id, name in before.items() if id not in (writers or {})}, **(writers or {})}
    names = _Names(everybody.values())
    held = {one.key: one for one in old.items} if old else {}

    counted = fitting if room.matches is None else frozenset(room.matches[:10])

    def was_used(item: Item) -> bool:
        return _is_guaranteed(item, room) or item.key in counted or (item.key in held and held[item.key].used)

    after = {memory for share in shares if share.after for memory in share.memories}

    def guaranteed_first(item: Item) -> tuple[bool, bool, bool]:
        return (item.memory in after, not item.by_hand, not (names and names.in_item(item)))

    guaranteed: dict[str, list[Item]] = {category: [] for category in room.guaranteed}
    rest: list[Item] = []
    for item in present:
        guaranteed.get(item.category.strip(), rest).append(item)
    for group in guaranteed.values():
        group.sort(key=guaranteed_first)
    copy = _Copy(room, shares)
    first = [item for group in guaranteed.values() for item in group]
    if not copy.take_all(first, rest):
        copy = _Copy(room, shares)
        by_key = {item.key: item for item in present} if old else {}
        kept = [by_key[key] for key in held if key in by_key]
        copy.fill((item for item in kept if digest(item.text, item.avoid) != held[item.key].digest), copy.left)

        _fill_guaranteed(copy, guaranteed, min(room.guaranteed_tokens, room.max_tokens))

        if old:
            joined = _Names(name for id, name in everybody.items() if id not in before)
            if joined:
                copy.fill((item for item in present if joined.in_item(item)), room.max_tokens // 4)
            copy.fill(kept, copy.left)

        _fill_shares(copy, shares, present, fitting, room)

    text, given = copy.finish()
    return Choice(text, given, frozenset(item.key for item in given if was_used(item)), memories, everybody)


def _fill_guaranteed(copy: _Copy, guaranteed: Mapping[str, Sequence[Item]], budget: int) -> None:
    """An even part of the budget for each category; what one does not use goes to the others."""
    spent = {category: copy.spent(group) for category, group in guaranteed.items()}
    for category, group in guaranteed.items():
        spent[category] += copy.fill(group, budget // len(guaranteed) - spent[category])
    for category, group in guaranteed.items():
        spent[category] += copy.fill(group, budget - sum(spent.values()))


def _fill_shares(copy: _Copy, shares: Sequence[Share], present: Sequence[Item], fitting: Mapping[Key, float], room: Room) -> None:
    """What is left, by shares: first what is kept for some of them, then all in turn."""
    pools: list[list[Item]] = [[] for _ in shares]
    for item in present:
        pools[copy.share_of(item)].append(item)

    kept = [max(0, share.kept - copy.spent(item for item in pool if not _is_guaranteed(item, room))) if share.kept else 0 for share, pool in zip(shares, pools)]
    # In a small limit the guaranteed items leave little: half of that stays with the earlier shares.
    part = min(1.0, copy.left / 2 / sum(kept)) if sum(kept) else 0.0

    orders = [tee(_order(pool, fitting, room, copy.__contains__)) for pool in pools]
    for (order, _), tokens in zip(orders, kept):
        copy.fill(order, int(tokens * part), by_share=True)
    for _, order in orders:
        copy.fill(order, copy.left, by_share=True)


def word_order(items: Sequence[Item], fitting: Mapping[Key, float], room: Room) -> Iterable[Key]:
    """The word candidates for a mixed choice, before the budget is divided."""
    if room.relevance_weight is None:
        return fitting
    return (item.key for item in _order(sorted(items, key=_by_use), fitting, room, lambda _: True))


def _order(pool: Sequence[Item], fitting: Mapping[Key, float], room: Room, given: Callable[[Item], bool]) -> Iterator[Item]:
    """The items of one share, the first to be given first. ``pool`` has the last used first."""
    if room.matches is not None:
        matches = set(room.matches)
        here = {item.key: item for item in pool if item.key in matches}
        yield from (here[key] for key in room.matches if key in here)
        pool = [item for item in pool if item.key not in matches]
        if room.relevance_weight is None:
            yield from pool
            return
    if room.relevance_weight is None:
        here = {item.key: item for item in pool if item.key in fitting}
        yield from (here[key] for key in fitting if key in here)
        yield from (item for item in pool if item.key not in fitting)
        return
    weight = room.relevance_weight
    scored = [(weight * fitting.get(item.key, 0.0) + (1.0 - weight) * _coerce_confidence(item.confidence), item) for item in pool]
    scored.sort(key=lambda entry: entry[0], reverse=True)
    yield from _apart(scored, room.diversity_weight, given)
