"""Coordinate a question with the existing word search. No database access."""

from collections.abc import Hashable, Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

from ..config import DeerMemConfig, EmbeddingConfig
from . import embedding


def question(config: EmbeddingConfig | None, texts: Sequence[str], within: float = 1.0, *, source: DeerMemConfig) -> embedding.Call | None:
    if config is None or not any(text.strip() for text in texts):
        return None
    return embedding.client(config).questions(texts, within=within, source=source)


@dataclass
class Answer:
    vectors: embedding.Vectors
    outcome: str = "not_ready"

    def result(self):
        return self.vectors


def ready(call: embedding.Call | None) -> Answer | None:
    """Resolve before reading so the store admits the latest visible facts."""
    if call is None:
        return None
    vectors = call.result()
    if not vectors:
        return None
    answer = Answer(vectors)
    call.ranking = answer
    return answer


@contextmanager
def reading(config: DeerMemConfig | None, text: str):
    """Wait without holding a database connection or settings lock."""
    deadline = embedding.monotonic() + 1
    service = config.current_embedding() if config and text.strip() else None
    if service is None:
        yield None, None
        return
    signal = config.embedding_lifetime() if config.embedding_lifetime else None
    if signal is not None:
        deadline = min(deadline, signal.started + 1)
        if signal.refused or signal.changed():
            embedding.capacity.count("full" if signal.refused else "changed")
            yield None, None
            return
    refused = embedding.capacity.enter(service, lambda: deadline - embedding.monotonic(), signal)
    if refused:
        embedding.capacity.count(refused)
        yield None, None
        return
    call = None
    try:
        with config.submitting_embedding() as current:
            if current == service and not (signal and signal.cancelled()):
                call = embedding.client(service).questions([text], source=config, deadline=deadline)
        if call is not None and signal is not None:
            signal.add_done_callback(lambda _: call.cancel())
        yield call, service.model_id if call else None
    finally:
        embedding.capacity.leave()
        ranking = getattr(call, "ranking", None)
        embedding.capacity.count(ranking.outcome if ranking else getattr(call, "reason", "changed"))


def order[K: Hashable](call: embedding.Call | Answer | None, vectors: Iterable[tuple[K, bytes | None]], words: Iterable[K], limit: int) -> list[K] | None:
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
        if isinstance(call, Answer):
            call.outcome = "invalid_vectors"
        return None
    if not matches:
        return None
    if isinstance(call, Answer):
        call.outcome = "mixed"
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
