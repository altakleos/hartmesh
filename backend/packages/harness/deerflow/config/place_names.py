"""The names of countries and parts of the world in the reader's language.

The one source of them: whoever shows a place takes the name from the server's
answer, so no two screens call it differently. The names are Unicode's (CLDR,
through ``babel``); none stands in this code.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from babel import Locale

Language = Literal["en", "zh"]
_LOCALES: dict[str, str] = {"en": "en", "zh": "zh_Hans"}

# The codes whose English name takes "the" inside a sentence, which the data don't say.
_WITH_ARTICLE = frozenset("AE AX BQ BS CC CF CK DO FK FO GB GM IM IO KM KY MH MP MV NL PH PN PS SB TC TF UM US VG VI 019 029 057".split())


def language_of(value: str | None) -> Language:
    """The language for what a browser or a person calls theirs; English for everything unknown."""
    return "zh" if (value or "").lower().replace("_", "-").split("-")[0] == "zh" else "en"


@lru_cache(maxsize=2)
def _names(language: Language) -> dict[str, str]:
    return dict(Locale.parse(_LOCALES[language]).territories)


def place_name(code: str, language: Language) -> str:
    """The name on its own; the code itself where the data have none."""
    return _names(language).get(code, code)


def place_in_text(code: str, language: Language) -> str:
    """The name inside a sentence, after a word such as "in"."""
    name = place_name(code, language)
    return f"the {name}" if language == "en" and code in _WITH_ARTICLE else name
