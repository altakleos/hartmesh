"""SQL statement diagnostics must leave account and workspace data out."""

import logging


class _PrivateValues(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # The async SQLite driver logs partials containing bound values.
        if record.name == "aiosqlite":
            return record.levelno > logging.DEBUG
        # SQLAlchemy's hide_parameters does not cover DEBUG result rows.
        return record.msg != "Row %r"


def protect_database_logs() -> None:
    for name in ("aiosqlite", "sqlalchemy.engine.Engine"):
        logger = logging.getLogger(name)
        if not any(isinstance(item, _PrivateValues) for item in logger.filters):
            logger.addFilter(_PrivateValues())
