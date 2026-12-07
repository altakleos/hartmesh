"""Normalization for persisted directory search keys."""

from unicodedata import combining, normalize


def folded_text(value: str) -> str:
    """Lowercase and remove combining accents, without transliterating letters."""
    return "".join(letter for letter in normalize("NFD", value.lower()) if not combining(letter))


def normalize_display_name(value: str) -> str:
    """Use one space between words, regardless of how they were separated."""
    return " ".join(folded_text(value).replace("-", " ").split())
