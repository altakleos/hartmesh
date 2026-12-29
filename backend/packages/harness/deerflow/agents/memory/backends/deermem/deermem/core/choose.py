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
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from itertools import tee
from typing import Any

from .common_words import is_common_word
from .prompt import _coerce_confidence, _count_tokens
from .relevance import cutter, fold, rank_items, stored_words
from .word_runs import iter_word_runs

#: How much of a long message is compared with the items: its first and its last characters.
_MESSAGE_ENDS = 500
#: With fewer tokens left than this no further item is looked for.
_LEAST_TOKENS = 12
#: Counting tokens is the dear part, so a search for a shorter item ends after so many that did not fit.
_MISSES = 50
#: A text of more characters for each token left cannot fit. Ordinary text has four to six.
_CHARS_PER_TOKEN = 16

#: The memory an item is in and its id there.
Key = tuple[str, str]


@dataclass(frozen=True, slots=True)
class Item:
    """One item as the choice needs it. ``relevance.rank_items`` reads it too."""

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

    @property
    def key(self) -> Key:
        return (self.memory, self.id)


@dataclass(frozen=True)
class Share:
    """Memories that stand together in the text. ``kept`` tokens are theirs before earlier shares fill up."""

    memories: tuple[str, ...]
    kept: int = 0
    heading: str = "Facts:"


def own_first(own: str, others: Iterable[str], max_tokens: int) -> tuple[Share, ...]:
    """A run's own memory, then the person's others, for which a quarter of the limit is kept."""
    others = tuple(others)
    return (Share((own,)), Share(others, kept=max_tokens // 4)) if others else (Share((own,)),)


def run_line(item: Item) -> str:
    """What the model reads of an item. A text cannot close the block it stands in."""
    made = f" | {item.made_on.isoformat()}" if item.made_on else ""
    label = f"{item.category.strip() or 'context'} | {_coerce_confidence(item.confidence):.2f}{made}"
    return f"- [{html.escape(label, quote=False)}] {html.escape(item.text.strip(), quote=False)}"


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

    def to_json(self) -> dict[str, Any]:
        place = {memory: number for number, memory in enumerate(self.memories)}
        value: dict[str, Any] = {
            "names": list(self.memories),
            "items": [[place[held.memory], held.id, held.digest, int(held.used)] for held in self.items],
            "writers": dict(self.writers),
            "cleared": dict(self.cleared),
        }
        if self.missing:
            value["missing"] = True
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
        return cls(memories, items, writers, cleared, value.get("missing") is True)


def digest(text: str) -> str:
    """Twelve digits that stand for an item's text in a note."""
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:12]


def note_of(choice: Choice, *, cleared: Mapping[str, str]) -> Note:
    return Note(
        memories=choice.memories,
        items=tuple(Held(item.memory, item.id, digest(item.text), item.key in choice.used) for item in choice.items),
        writers=dict(choice.writers),
        cleared=dict(cleared),
    )


def out_of_date(
    note: Note | None,
    texts: Mapping[Key, str],
    *,
    memories: Iterable[str],
    writers: Iterable[str],
    cleared: Mapping[str, str],
) -> tuple[str, ...]:
    """Why a copy has to be replaced; empty if it still holds.

    ``texts`` has the present texts of the noted items that are still there. Leave out
    one that has run out by now: it counts as gone, and one that has since become a
    lasting item does not. Only
    texts are compared: another category, certainty or origin is no reason, and
    neither is an item that was learned since, which nobody has to look for.
    ``writers`` are the ids of those who are known to have written now.
    """
    if note is None:
        return ("no note",)
    found = {
        "missing": note.missing,
        "memories": set(note.memories) != set(memories),
        "cleared": dict(note.cleared) != dict(cleared),
        "gone": any(held.key not in texts for held in note.items),
        "changed": any(held.key in texts and digest(texts[held.key]) != held.digest for held in note.items),
        "writer": not note.writers.keys() >= set(writers),
    }
    return tuple(reason for reason, holds in found.items() if holds)


# --- the names of those who write --------------------------------------------------------------


@dataclass(frozen=True)
class _NamePart:
    #: Stands for the name in the ranking. No text holds it, and none is the beginning of another.
    mark: str
    #: It is a common word as well ("An"), so it counts only where it has a capital.
    capital: bool
    #: Chinese has no gaps between words, so a piece of the text is enough.
    piece: bool


def _name_parts(names: Iterable[str]) -> dict[str, _NamePart]:
    parts: dict[str, _NamePart] = {}
    for name in names:
        for is_cjk, run in iter_word_runs(name):
            part = fold(run)
            if len(part) >= 2 and part not in parts and any(char.isalpha() for char in part):
                parts[part] = _NamePart(f"zqx{len(parts):05d}", is_common_word(part), is_cjk)
    return parts


def _named_in(text: str, parts: Mapping[str, _NamePart]) -> set[str]:
    """Which of the names ``text`` has, as whole words."""
    folded = fold(text)
    near = {part for part in parts if part in folded}
    found = {part for part in near if parts[part].piece and not parts[part].capital}
    if near - found:
        for _, run in iter_word_runs(text):
            part = fold(run)
            if part in near and (run[0].isupper() or not parts[part].capital):
                found.add(part)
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


def _question(message: str, parts: Mapping[str, _NamePart]) -> str:
    """What the items are compared with: the message, and the names of those who write."""
    if len(message) > 2 * _MESSAGE_ENDS:
        message = f"{message[:_MESSAGE_ENDS]} {message[-_MESSAGE_ENDS:]}"
    return " ".join([message, *(part.mark for part in parts.values())])


def _words(item: Item) -> str:
    return item.words if item.words and item.cutter == cutter() else stored_words(item.text)


def _with_marks(item: Item, parts: Mapping[str, _NamePart]) -> Item:
    """The item with the marks of the names in it among its words."""
    named = _named_in(item.text, parts) if parts else ()
    if not named:
        return item
    return replace(item, words=" ".join([_words(item), *(parts[part].mark for part in named)]), cutter=cutter())


def readable(items: Iterable[Item], *, shares: Sequence[Share], now: datetime) -> list[Item]:
    """The items of the memories in ``shares`` that have a text and have not run out."""
    allowed = {memory for share in shares for memory in share.memories}
    return [item for item in items if item.memory in allowed and item.text.strip() and not (item.expires_at and item.expires_at <= now)]


def rank_by_words(items: Iterable[Item], message: str, *, names: Iterable[str] = ()) -> dict[Key, float]:
    """The items that fit ``message`` by their words, the best first, each with its score.

    Give exactly the ``readable`` items: the weight of a word depends on how many hold it.
    ``names`` (of the writers) are compared like words of the message.
    Between equal ones certainty decides, then the last use.
    """
    parts = _name_parts(names)
    ranked = rank_items([[_with_marks(item, parts) for item in items]], _question(message, parts), without_common=True)
    ranked.sort(key=lambda entry: (-entry[0], -_coerce_confidence(entry[1].confidence), -entry[1].used_at.timestamp()))
    return {item.key: score for score, item in ranked}


def _apart(scored: list[tuple[float, Item]], weight: float) -> Iterator[Item]:
    """``relevance.iter_diversify`` for many items: it looks only at those whose turn may have come.

    ``scored`` has the best first. An item only loses by what is picked, so its last
    value is never too low, and the best value that is up to date is the next pick.
    """
    if weight <= 0.0:
        yield from (item for _, item in scored)
        return
    waiting = [(-score, place, 0, 0.0) for place, (score, _) in enumerate(scored)]
    words: dict[int, frozenset[str]] = {}
    picked: list[frozenset[str]] = []
    while waiting:
        _, place, seen, likeness = heapq.heappop(waiting)
        score, item = scored[place]
        if place not in words:
            words[place] = frozenset(_words(item).split())
        own = words[place]
        if seen < len(picked):
            likeness = max(likeness, *(len(own & other) / len(own | other) if own and other else 0.0 for other in picked[seen:]))
            heapq.heappush(waiting, (weight * likeness - score, place, len(picked), likeness))
            continue
        picked.append(own)
        yield item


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
       with a writer's name second, and by last use within each;
    3. with ``old``, items with the name of a writer it does not know, and then
       everything else it lists;
    4. the rest by shares: ``fitting``, then by last use, or the
       order of ``retrieval_relevance_enabled`` where that is on.

    A text longer than the remaining space is skipped, not cut.
    ``writers`` has id and name of who has written, only where many people write.
    """
    memories = tuple(memory for share in shares for memory in share.memories)
    present = readable(items, shares=shares, now=now)
    present.sort(key=lambda item: (-item.used_at.timestamp(), item.key))
    before = dict(old.writers) if old else {}
    everybody = {**before, **(writers or {})}
    parts = _name_parts(everybody.values())
    held = {one.key: one for one in old.items} if old else {}

    def was_used(item: Item) -> bool:
        return _is_guaranteed(item, room) or item.key in fitting or (item.key in held and held[item.key].used)

    def guaranteed_first(item: Item) -> tuple[bool, bool]:
        return (not item.by_hand, not (parts and _named_in(item.text, parts)))

    guaranteed = {category: sorted((item for item in present if item.category.strip() == category), key=guaranteed_first) for category in dict.fromkeys(room.guaranteed)}
    copy = _Copy(room, shares)
    first = [item for group in guaranteed.values() for item in group]
    if not copy.take_all(first, [item for item in present if not _is_guaranteed(item, room)]):
        copy = _Copy(room, shares)
        by_key = {item.key: item for item in present} if old else {}
        kept = [by_key[key] for key in held if key in by_key]
        copy.fill((item for item in kept if digest(item.text) != held[item.key].digest), copy.left)

        _fill_guaranteed(copy, guaranteed, min(room.guaranteed_tokens, room.max_tokens))

        if old:
            joined = _name_parts(name for id, name in everybody.items() if id not in before)
            if joined:
                copy.fill((item for item in present if _named_in(item.text, joined)), copy.left)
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

    kept = [max(0, share.kept - copy.spent(item for item in pool if not _is_guaranteed(item, room))) for share, pool in zip(shares, pools)]
    # In a small limit the guaranteed items leave little: half of that stays with the earlier shares.
    part = min(1.0, copy.left / 2 / sum(kept)) if sum(kept) else 0.0

    orders = [tee(_order(pool, fitting, room)) for pool in pools]
    for (order, _), tokens in zip(orders, kept):
        copy.fill(order, int(tokens * part), by_share=True)
    for _, order in orders:
        copy.fill(order, copy.left, by_share=True)


def _order(pool: Sequence[Item], fitting: Mapping[Key, float], room: Room) -> Iterator[Item]:
    """The items of one share, the first to be given first. ``pool`` has the last used first."""
    if room.relevance_weight is None:
        here = {item.key: item for item in pool if item.key in fitting}
        yield from (here[key] for key in fitting if key in here)
        yield from (item for item in pool if item.key not in fitting)
        return
    weight = room.relevance_weight
    scored = [(weight * fitting.get(item.key, 0.0) + (1.0 - weight) * _coerce_confidence(item.confidence), item) for item in pool]
    scored.sort(key=lambda entry: entry[0], reverse=True)
    yield from _apart(scored, room.diversity_weight)
