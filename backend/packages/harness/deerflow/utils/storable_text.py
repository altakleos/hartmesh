"""What a stored text may hold."""


def without_nul(text: str) -> str:
    """The text as it is stored today. PostgreSQL text cannot hold a NUL; an older row can, so compare it with what is sent through this."""
    return text.replace("\x00", "")
