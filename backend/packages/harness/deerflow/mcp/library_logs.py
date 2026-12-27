"""What the protocol library writes to the log, without its texts.

Its lines quote answers, addresses and session ids, and it writes them under
many logger names, one of them just ``client``. They are held at warnings, and
each says only where it came from and which kind of error it was about.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def _report(record: logging.LogRecord) -> None:
    if record.levelno >= logging.WARNING:
        kind = record.exc_info[0].__name__ if record.exc_info and record.exc_info[0] else "-"
        logger.log(record.levelno, "mcp: the protocol library reported a problem at %s:%d (%s)", record.module, record.lineno, kind)


class _Replacing(logging.Handler):
    def handle(self, record: logging.LogRecord) -> bool:
        _report(record)
        return True


def _replaced(record: logging.LogRecord) -> bool:
    """For the logger ``client``, a name that others may use too."""
    if "/mcp/client/" not in record.pathname.replace("\\", "/"):
        return True
    _report(record)
    return False


def replace_library_texts() -> None:
    """Safe to repeat."""
    library = logging.getLogger("mcp")
    library.setLevel(logging.WARNING)
    library.propagate = False
    if not any(isinstance(handler, _Replacing) for handler in library.handlers):
        library.addHandler(_Replacing())
    logging.getLogger("client").addFilter(_replaced)
