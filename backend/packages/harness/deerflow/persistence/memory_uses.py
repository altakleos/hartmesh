"""Uses of memory items that wait to be noted.

Whoever finds an item, or gives it to a run, hands the note over and goes on. One
thread writes the notes one after the other, each in a transaction of its own
(``memory_items.count_use``). A note that fails, that too many others push out, or
that still waits when the process ends is lost: the item then looks unused for a
little longer, and nothing else happens.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable

logger = logging.getLogger(__name__)

MOST_WAITING = 1000


class UseNotes:
    def __init__(self, most: int = MOST_WAITING) -> None:
        # A full one drops the oldest.
        self._waiting: deque[Callable[[], object]] = deque(maxlen=most)
        self._lock = threading.Lock()
        self._writing = False

    def put(self, write: Callable[[], object]) -> None:
        """Have *write* called on the thread. Never waits for a write."""
        with self._lock:
            self._waiting.append(write)
            if not self._writing:
                # A daemon, so that the end of the process waits for no note.
                threading.Thread(target=self._write, name="memory-uses", daemon=True).start()
                self._writing = True

    def _write(self) -> None:
        while True:
            with self._lock:
                if not self._waiting:
                    self._writing = False
                    return
                write = self._waiting.popleft()
            try:
                write()
            except Exception as error:
                # Its text could name the items.
                logger.warning("A use of a memory was not noted (%s)", type(error).__name__)


NOTES = UseNotes()
