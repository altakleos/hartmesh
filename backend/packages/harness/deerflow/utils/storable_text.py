"""What a stored text may hold."""

_DATABASES = frozenset({"sqlalchemy", "sqlite3", "aiosqlite", "psycopg", "psycopg_pool", "asyncpg"})


def without_nul(text: str) -> str:
    """The text as it is stored today. PostgreSQL text cannot hold a NUL; an older row can, so compare it with what is sent through this."""
    return text.replace("\x00", "")


def error_text(error: BaseException) -> str:
    """What may be kept and shown of an error. A database's own words hold the statement and what people wrote."""
    if any(kind.__module__.partition(".")[0] in _DATABASES for kind in type(error).__mro__):
        return "The database could not complete this."
    return str(error)
