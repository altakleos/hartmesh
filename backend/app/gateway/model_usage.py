"""Attribute batch usage when a counter has only the model label."""

import asyncio
from collections import defaultdict


async def batch_rows(get_config) -> dict[str, str]:
    """Batch counters can use either the configured entry or its model ID.

    A collision with a second row makes that counter unattributable. The
    item still contributes to the total when the mapping is unavailable.
    """
    try:
        config = await asyncio.to_thread(get_config)
    except Exception:
        return {}
    candidates = defaultdict(set)
    for entry in config.models:
        if row := config.row_of(entry.name):
            for label in (entry.name, entry.model):
                if label:
                    candidates[label].add(row)
    return {label: next(iter(rows)) for label, rows in candidates.items() if len(rows) == 1}
