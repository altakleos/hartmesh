"""Coordinate a question with the existing word search. No database access."""

from collections.abc import Hashable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from threading import BoundedSemaphore

from ..config import DeerMemConfig, EmbeddingConfig
from . import embedding


def question(config: EmbeddingConfig | None, texts: Sequence[str], within: float = 1.0, *, source: DeerMemConfig) -> embedding.Call | None:
    if config is None or not any(text.strip() for text in texts):
        return None
    return embedding.client(config).questions(texts, within=within, source=source)


# Leave one of the four transport slots available for background work.
_reads = BoundedSemaphore(3)


@contextmanager
def reading(config: DeerMemConfig | None, text: str) -> Iterator[tuple[embedding.Call | None, str | None]]:
    """Limit concurrent vector reads. An occupied reader never delays a word lookup."""
    if config is None or not _reads.acquire(blocking=False):
        yield None, None
        return
    try:
        with config.submitting_embedding() as service:
            call = question(service, [text], source=config)
        yield call, service.model_id if call else None
    finally:
        _reads.release()


def order[K: Hashable](call: embedding.Call | None, vectors: Iterable[tuple[K, bytes | None]], words: Iterable[K], limit: int) -> list[K] | None:
    """Collect the answer outside the storage transaction. None restores the caller's original order."""
    if call is None:
        return None
    rows = list(vectors)
    if not any(vector for _, vector in rows) or any(vector is None for _, vector in rows):
        return None
    questions = call.result()
    if not questions:
        return None

    from .nearness import four_and_one, nearest

    try:
        matches = nearest([rows], questions, limit)
    except ValueError:
        return None
    if not matches:
        return None
    return four_and_one((key for key, _ in matches), words, limit)


def ranked(call, rows, words, limit):
    """Return the original rows so that each storage still controls disclosure."""
    if call is None:
        return words
    keys = order(call, ((r.key, r.vector) for r in rows), (r.key for r in words), limit)
    if keys is None:
        return words
    by_key = {r.key: r for r in rows}
    return [by_key[key] for key in keys]
