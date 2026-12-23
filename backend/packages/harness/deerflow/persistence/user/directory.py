"""People's names: how they are kept, and the keys they are found by."""

from unicodedata import category, combining, normalize

#: Embeddings, overrides and isolates turn the direction of the text around a name.
_TURNS_DIRECTION = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
#: Letters and symbols by their category, and blank: the Hangul fillers and the empty Braille pattern.
_BLANK = frozenset("\u115f\u1160\u3164\uffa0\u2800")


def _cleaned(letter: str) -> str:
    if letter in _TURNS_DIRECTION:
        return ""
    if category(letter) in {"Cc", "Zl", "Zp"}:
        return " " if letter.isspace() else ""
    return letter


def _visible(letter: str) -> bool:
    kind = category(letter)
    return kind[0] not in "MZ" and kind not in {"Cc", "Cf", "Cn"} and letter not in _BLANK


def clean_display_name(value: object) -> str | None:
    """A name as it is kept, or None without one that can be seen.

    Half a surrogate and control characters go, for SQL text cannot hold them
    all, and so does what turns the direction of the text around the name; one
    that separates words or lines leaves a space. Joiners and plain direction
    marks stay, for emoji and many scripts need them.
    """
    if not isinstance(value, str):
        return None
    text = "".join(map(_cleaned, value.encode("utf-8", "ignore").decode("utf-8"))).strip()[:200].rstrip()
    return text if any(map(_visible, text)) else None


def folded_text(value: str) -> str:
    """Lowercase and remove combining accents, without transliterating letters."""
    return "".join(letter for letter in normalize("NFD", value.lower()) if not combining(letter))


def normalize_display_name(value: str) -> str:
    """Use one space between words, regardless of how they were separated."""
    return " ".join(folded_text(value).replace("-", " ").split())
