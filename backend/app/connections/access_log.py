"""Keep private connection and directory arguments out of access records."""

import logging


class _CallbackQueryFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Uvicorn passes the request target as its third positional argument.
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            path, separator, _ = args[2].partition("?")
            if separator and path.rstrip("/").endswith(("/api/connections/callback", "/api/v1/auth/users")):
                record.args = (*args[:2], path, *args[3:])
        return True


def install_callback_log_filter() -> None:
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, _CallbackQueryFilter) for item in logger.filters):
        logger.addFilter(_CallbackQueryFilter())
