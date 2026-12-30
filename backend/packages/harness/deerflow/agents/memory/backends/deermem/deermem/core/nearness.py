"""Score packed item vectors and combine two independently ranked streams."""

from collections.abc import Hashable, Iterable, Sequence
from heapq import nlargest
from itertools import batched, chain
from operator import itemgetter

import numpy as np


def _scaled(vector: Sequence[float]) -> np.ndarray:
    values = np.asarray(vector, dtype=np.float64)
    if values.ndim != 1 or not values.size:
        raise ValueError("Expected a nonempty vector")
    peak = np.abs(values).max()
    if not np.isfinite(peak) or peak == 0:
        raise ValueError("Expected a finite vector with a direction")
    return values / peak


def pack(vector: Sequence[float]) -> bytes:
    """Store one signed byte per component. Cosine doesn't need the original scale."""
    return np.rint(_scaled(vector) * 127).astype(np.int8).tobytes()


def _scores(vectors: Sequence[bytes], questions: np.ndarray) -> list[float]:
    width = questions.shape[1]
    if any(len(vector) != width for vector in vectors):
        raise ValueError("Item and question dimensions differ")
    rows = np.frombuffer(b"".join(vectors), dtype=np.int8).reshape(-1, width).astype(np.float64)
    lengths = np.sqrt(np.einsum("ij,ij->i", rows, rows))
    if not lengths.all():
        raise ValueError("Stored vector has no direction")
    # Each question is already normalized, so divide only the winning dot product.
    best = np.einsum("ij,kj->ik", rows, questions).max(axis=1)
    return np.clip(best / lengths, -1, 1).tolist()


def nearest[K](
    slices: Iterable[Iterable[tuple[K, bytes | None]]],
    questions: Sequence[Sequence[float]],
    limit: int = 150,
) -> list[tuple[K, float]]:
    """Keep the highest cosine per item across questions. Earlier items win ties.

    Missing and refused vectors have no score. Invalid data raises ValueError
    so callers can use the word ranking for the entire request.
    """
    if limit <= 0:
        return []
    unit = np.stack([_scaled(question) for question in questions])
    unit /= np.linalg.norm(unit, axis=1, keepdims=True)
    best: list[tuple[K, float]] = []
    available = ((key, vector) for key, vector in chain.from_iterable(slices) if vector)
    for batch in batched(available, 1000):
        keys, vectors = zip(*batch, strict=True)
        scored = zip(keys, _scores(vectors, unit), strict=True)
        best = nlargest(limit, chain(best, scored), key=itemgetter(1))
    return best


def four_and_one[K: Hashable](by_meaning: Iterable[K], by_words: Iterable[K], limit: int) -> list[K]:
    """Reserve every fifth position for a word hit while both orders have unseen items."""
    seen: set[K] = set()
    result: list[K] = []
    meaning = (key for key in by_meaning if key not in seen)
    words = (key for key in by_words if key not in seen)
    for place in range(1, limit + 1):
        first, second = (words, meaning) if place % 5 == 0 else (meaning, words)
        try:
            key = next(chain(first, second))
        except StopIteration:
            break
        seen.add(key)
        result.append(key)
    return result
