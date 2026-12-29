"""Selects the content of "Who can see what" for one reader, for the page and for the assistant's tool.

Both get these very parts, so they can't say different things. Everything on
companies follows from ``where_text_goes``, the rest from ``Here``, which
``who_can_see_here`` reads. Nothing here reads anything. The words are in
``who_can_see_texts``; rules in ``backend/docs/WHERE_TEXT_GOES.md``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from babel.dates import format_date
from babel.lists import format_list

from app.gateway.who_can_see_texts import TEXTS
from deerflow.config.place_names import Language

_BABEL = {"en": "en", "zh": "zh_Hans"}
_HAN = r"[\u3400-\u9fff\uff00-\uffef\u3000-\u303f]"
# Names that are phrases of ours: at the beginning of a sentence they get a capital.
_PHRASES = ("provider_for_a_person", "provider_unnamed", "address")

MODELS, OTHERS = "models", "others"


@dataclass(frozen=True)
class Here:
    """What is switched on here, beside the models."""

    product: str
    provider: str | None = None
    synths: bool = False
    # Display names of the active chat apps; ``groups`` if any supports group chats.
    apps: tuple[str, ...] = ()
    groups: bool = False
    services: tuple[str, ...] = ()
    # Services an address was typed in for, by their names here: nobody says whose they are.
    added: tuple[str, ...] = ()
    # Whether those the reader added themselves could be read.
    added_readable: bool = True
    # Web pages can be opened, also where nothing is searched.
    opens_pages: bool = False
    # Built-in image search queries stock photo sites, for which there is no file.
    pictures: bool = False
    # Speech goes to a service of the server's, not to the browser's maker.
    listens: bool = False
    # Something the provider added can send text on, and no other row is about it.
    other_parts: bool = False
    # Runs are recorded somewhere else than on this server.
    recorded: bool = False
    # Pictures are looked for in the built-in search, whichever web search is chosen.
    pictures_built_in: bool = False
    # Chats or files are stored under an address beyond this installation.
    stored_outside: bool = False
    # A service keeps what the AI remembers, instead of this server.
    memory_service: bool = False
    # It keeps what synths remember, too.
    memory_of_synths: bool = False
    # Whether the company can add a key of its own.
    own_keys: bool = False


def tell(answer: Mapping[str, Any], here: Here, *, administrator: bool, language: Language) -> list[dict[str, Any]]:
    """The parts of the page in their order, as *answer* (``where_text_goes``, for the same reader) has the companies."""
    teller = _Page(answer, here, administrator, language)
    return teller.parts()


def in_words(parts: Iterable[Mapping[str, Any]], *, speaking: bool) -> str:
    """The same as plain text. *speaking*: whether this person can speak instead of typing."""
    lines: list[str] = []
    for part in parts:
        if all(block["kind"] == "rows" and not any(speaking or not row["speaking"] for row in block["rows"]) for block in part["blocks"]):
            continue
        lines += ["", f"# {part['title']}"]
        for block in part["blocks"]:
            kind = block["kind"]
            if kind == "text":
                lines.append("".join(piece["text"] for piece in block["pieces"]))
            elif kind == "note":
                lines.append(block["text"])
            elif kind == "handling":
                lines.append(_joined(f"{block['title']}.", block["text"]))
            elif kind == "companies":
                for company in block["companies"]:
                    lines.append(f"- {company['name']}" + (f" ({company['from']})" if company["from"] else ""))
                    lines += [f"  {label}: {text}" for label, text in company["facts"]]
            elif kind == "rows":
                lines += [f"- {row['title']}: {row['text']}" for row in block["rows"] if speaking or not row["speaking"]]
    return "\n".join(lines).strip()


def model_in_words(model: str, answered: str | None) -> str:
    """The model that is set for the chat, and the one that answers where that is another."""
    if answered and answered != model:
        return f"# The model in use\nThis chat is set to {model}. {answered} answers right now, because {model} couldn't."
    return f"# The model in use\n{model}"


def builders_in_words(builders: Mapping[str, Mapping[str, Any] | None], language: Language) -> str:
    """Who built the models, for the question about a company a model seems to be named after."""
    lines = []
    for model, builder in builders.items():
        name = "not known" if builder is None else builder["name"] or TEXTS[language]["provider_for_a_person"]
        lines.append(f"- {model}: {name}")
    return "\n".join(["# Who built the models", *lines])


def where_the_page_is(product: str, language: Language) -> str:
    """Directions to the page, for chat apps."""
    return "# Where the person finds this\n" + TEXTS[language]["on_the_web"].format(product=product)


def rules(here: Here, *, administrator: bool) -> str:
    """Instructions for the model, in English whatever the reader's language."""
    if administrator:
        details = f"What customer data may be entered is up to their company. For the gaps they can turn to {here.provider or 'the service provider'}."
    else:
        details = "For rules on customer data send them to an administrator."
    return f"""# How to answer
- Reply in the person's language, keep to the terms used above, and add nothing to them. Anything absent, for example prices, is "not known". Don't guess and don't write "probably".
- List all recipients from above, even if the question is about one model.
- Asked if some text is safe to enter, never answer yes. There is no guarantee: mention the gaps, and that messages can't be recalled once sent. Advise against entering passwords and access codes. {details}
- Retention and deletion at the recipients are not known. Removing a chat here has no effect there.
- Who built a model is only what the list of builders above says. A model's name is no evidence: companies unrelated to a model can appear in its name.
- Asked about a company in a model's name, begin with who built that model, or that this is not known, and continue with whether the company also appears as a recipient above."""


def _joined(*sentences: str | None) -> str:
    return " ".join(sentence for sentence in sentences if sentence)


class _Page:
    def __init__(self, answer: Mapping[str, Any], here: Here, administrator: bool, language: Language) -> None:
        self.answer, self.here, self.administrator, self.language = answer, here, administrator, language
        self.texts = TEXTS[language]
        self.getting = [company for company in answer["companies"] if company["gets_text"]]
        self.by_ref = {company["ref"]: company for company in self.getting}
        self.provider = here.provider or self.texts["provider_unnamed"]
        if not administrator:
            self.provider = self.texts["provider_for_a_person"]

    # ── words ─────────────────────────────────────────────────────────────────

    def say(self, key: str, **values: Any) -> str:
        return self._tidy(self.texts[key].format(**values))

    def _tidy(self, text: str) -> str:
        if self.language == "zh":
            # A name in Chinese needs no space beside it.
            return re.sub(rf"(?<={_HAN}) (?={_HAN})", "", text)
        for phrase in (self.texts[key] for key in _PHRASES):
            text = re.sub(rf"(^|[.] ){re.escape(phrase)}", lambda found: found[1] + phrase[0].upper() + phrase[1:], text)
        return text

    def together(self, *sentences: str | None) -> str:
        return ("" if self.language == "zh" else " ").join(sentence for sentence in sentences if sentence)

    def list(self, names: Iterable[str]) -> str:
        each = list(dict.fromkeys(names))
        if self.language == "zh" and len(each) > 1:
            # Babel puts no space between the last "和" and a name in Latin letters.
            *others, last = each
            before = "" if re.match(_HAN, others[-1][-1]) else " "
            after = "" if re.match(_HAN, last) else " "
            return f"{'、'.join(others)}{before}和{after}{last}"
        return format_list(each, locale=_BABEL[self.language])

    def day(self, value: str) -> str:
        return format_date(date.fromisoformat(value), "long", locale=_BABEL[self.language])

    def name(self, company: Mapping[str, Any]) -> str:
        if company["name"]:
            return company["name"]
        return self.texts["provider_for_a_person" if company["is_your_provider"] else "address"]

    def places(self, company: Mapping[str, Any]) -> list[str]:
        return [place["in_text"] for place in (company["handles_in"] or {"places": []})["places"]]

    def text(self, key: str, strong: str | None = None, **values: Any) -> dict[str, Any]:
        """One paragraph; *strong* is the name it is about."""
        if strong is None:
            return {"kind": "text", "pieces": [{"text": self.say(key, **values), "strong": False}]}
        before, after = self.texts[key].split("{company}")
        # As in ``_tidy``: a name in Chinese needs no space beside it.
        before = before.rstrip() if re.match(_HAN, strong) else before
        after = after.lstrip() if re.match(_HAN, strong[-1]) else after
        return {
            "kind": "text",
            "pieces": [
                {"text": before.format(**values), "strong": False},
                {"text": strong, "strong": True},
                {"text": after.format(**values), "strong": False},
            ],
        }

    # ── the parts ─────────────────────────────────────────────────────────────

    def parts(self) -> list[dict[str, Any]]:
        reader = "administrator" if self.administrator else "person"
        chats = self.together(self.texts[f"chats_{reader}"], self.texts["in_groups"] if self.here.groups else None)
        kept = [f"kept_{reader}", *(["kept_outside"] if self.here.stored_outside else [])]
        found = [
            self.part("chats", "chats", [self.plain(chats)]),
            self.part("kept", "kept", [self.text(key, provider=self.provider) for key in kept]),
        ]
        if self.here.synths:
            found.append(self.part("synths", "synths", [self.text(f"synths_{reader}")]))
        found.append(self.part(MODELS, "models", self.models()))
        # Where no model is on nothing that people write goes anywhere.
        if self.getting and (rows := self.rows()):
            found.append(self.part(OTHERS, "others", [{"kind": "rows", "rows": rows}]))
        return found

    def part(self, name: str, title: str, blocks: list[dict[str, Any]]) -> dict[str, Any]:
        return {"id": name, "title": self.texts[title], "blocks": blocks}

    @staticmethod
    def plain(text: str) -> dict[str, Any]:
        return {"kind": "text", "pieces": [{"text": text, "strong": False}]}

    def models(self) -> list[dict[str, Any]]:
        button = [{"kind": "open_ai_models", "text": self.texts["open_models"]}] if self.administrator else []
        if not self.getting:
            return [self.text("none_on"), *button]
        blocks = [*self.who(), self.handling()]
        known = [company for company in self.getting if company["kind"] in ("company", "provider", "address")]
        if known:
            blocks.append({"kind": "companies", "companies": [self.facts(company) for company in known]})
        if (note := self._read(known)) is not None:
            blocks.append({"kind": "note", "text": note})
        if not self.administrator:
            return [*blocks, self.text("colleague")]
        blocks.append(self.text("administrator"))
        first = self._first_of_all()
        # An address always comes with a key the customer brought.
        if first is not None and self.here.own_keys and first["kind"] != "address":
            blocks.append(self.text("through_one", company=self.name(first)))
        return [*blocks, *button]

    def _read(self, companies: Iterable[Mapping[str, Any]]) -> str | None:
        """When somebody read the facts: the oldest day, and for whom there is none. Without a file nothing was read."""
        described = [company for company in companies if company["kind"] == "company"]
        days = sorted(company["read"] for company in described if company["read"])
        undated = [self.name(company) for company in described if not company["read"]]
        if not days:
            return self.texts["read_unknown"] if undated else None
        return self.together(self.say("read", date=self.day(days[0])), self.say("read_some", companies=self.list(undated)) if undated else None)

    def who(self) -> list[dict[str, Any]]:
        """Which companies get it, and what isn't known of that."""
        product = self.here.product
        named = {self._identity(company): self.name(company) for company in self.getting if company["kind"] in ("company", "provider", "address")}
        onward = [company for company in self.getting if company["kind"] == "unknown_onward"]
        # A model or the memory of which nobody can say who gets it.
        unknown = any(company["kind"] in ("unknown", "memory") for company in self.getting)
        if len(named) == 1 and not unknown:
            [name] = named.values()
            return [self.text("one_onward" if onward else "one", strong=name, product=product)]
        blocks = [self.text("several", product=product)]
        if len(named) > 1 and self._models_on() > 1:
            blocks.append(self.text("all_of_them", n=len(named)))
        for company in self._passing_on(onward):
            blocks.append(self.text("onward", company=self.name(company)))
        if unknown:
            blocks.append(self.text("some_unknown"))
        return blocks

    def handling(self) -> dict[str, Any]:
        state = self.answer["handling"]["state"]
        # One company, and nobody behind it whom nobody can name.
        only = self.getting[0] if len({self._identity(company) for company in self.getting}) == 1 else None
        # Of a company without a file nobody read what it says.
        read = [company for company in self.getting if company["kind"] == "company"]
        if state == "anywhere":
            silent = any(not self.places(company) for company in read)
            text = None if not silent else self.say("anywhere_one", company=self.name(only)) if only else self.texts["anywhere_several"]
            return {"kind": "handling", "state": state, "title": self.texts["anywhere"], "text": self.together(text, self._ask_provider())}
        if state == "partly":
            if only is None:
                return {"kind": "handling", "state": state, "title": self.texts["partly"], "text": self.texts["partly_several"]}
            places = list(dict.fromkeys(place for company in self.getting for place in self.places(company)))
            note = next((company["handles_in"]["note"] for company in self.getting if company["handles_in"]["note"]), None)
            return {"kind": "handling", "state": state, "title": self.texts["partly"], "text": self.say("partly_one", company=self.name(only), places=self.list(places), note=note or self.texts["partly_rest"])}
        countries = self.list(place["in_text"] for place in self.answer["handling"]["places"])
        text = self.say("countries_one", company=self.name(only)) if only else self.texts["countries_several"]
        return {"kind": "handling", "state": state, "title": self.say("countries", countries=countries), "text": text}

    def _ask_provider(self) -> str | None:
        """Whom an administrator can ask: the product's provider, for the companies its own keys lead to."""
        chosen = []
        for model in self._on():
            for way in model["ways"]:
                parties = [self.by_ref[ref] for ref in dict.fromkeys([way["first"], *way["runs"]])]
                first = self.by_ref[way["first"]]
                if way["key"] is None and first["kind"] in ("company", "provider") and any(not self.places(company) for company in parties):
                    chosen.append(self.name(first))
        return self.say("ask_provider", provider=self.provider, companies=self.list(chosen)) if chosen else None

    def facts(self, company: Mapping[str, Any]) -> dict[str, Any]:
        texts, found = self.texts, []
        if company["runs"]:
            found.append((texts["runs"], self.list(model["model"] if model["one_of"] < 2 else self.say("one_of", model=model["model"], n=model["one_of"]) for model in company["runs"])))
        found.append((texts["based"], self._seat(company)))
        found.append((texts["handles"], self._handles(company["handles_in"])))
        if any(company["ref"] in other["gets_it_from"] for other in self.getting if other["kind"] == "unknown_onward"):
            found.append((texts["passes"], texts["passes_on"]))
        found.append((texts["trains"], self._trains(company)))
        sources = [self.name(self.by_ref[ref]) for ref in company["gets_it_from"]]
        return {
            "name": self.name(company),
            # Where people's text also goes to it first, that is what matters.
            "from": self.say("gets_it_from", company=self.list(sources)) if sources and not company["gets_it_first"] else None,
            "facts": found,
        }

    def _seat(self, company: Mapping[str, Any]) -> str:
        based, owner = company["based_in"], company["owner_in"]
        if based and owner:
            return self.say("seat_owner", country=based["name"], owner=owner["in_text"])
        return based["name"] if based else self.say("owner_only", owner=owner["in_text"]) if owner else self.texts["unknown"]

    def _handles(self, handles: Mapping[str, Any] | None) -> str:
        if not handles or not handles["places"]:
            fact = self.texts["facts_anywhere"]
        elif handles["mostly"]:
            fact = self.say("facts_mostly", places=self.list(place["in_text"] for place in handles["places"]))
        else:
            # The first begins a line, the others stand inside it.
            first, *others = handles["places"]
            fact = self.list([first["name"], *(place["in_text"] for place in others)])
        return self.say("and_note", fact=fact, note=handles["note"]) if handles and handles["note"] else fact

    def _trains(self, company: Mapping[str, Any]) -> str:
        if company["trains_note"]:
            return company["trains_note"]
        if company["trains"] == "no":
            return self.say("trains_no", company=self.name(company))
        return self.texts["trains_may" if company["trains"] == "may" else "unknown"]

    # ── others ────────────────────────────────────────────────────────────────

    def rows(self) -> list[dict[str, Any]]:
        found = []
        if search := self._search():
            found.append((self.texts["web_search"], search))
        elif self.here.opens_pages:
            found.append((self.texts["pages"], self.texts["site"]))
        if self.here.services:
            found.append((self.texts["services"], self.say("service", service=self.here.services[0])))
        if self.here.added or not self.here.added_readable:
            known = self.say("added_text", services=self.list(self.here.added)) if self.here.added else None
            found.append((self.texts["added"], self.together(known, None if self.here.added_readable else self.texts["added_unreadable"])))
        found += [(app, self.texts["app"]) for app in self.here.apps]
        rows = [{"title": title, "text": text, "speaking": False} for title, text in found]
        if self.here.listens:
            rows.append({"title": self.texts["speaking"], "text": self.say("listening", provider=self.provider), "speaking": False})
        else:
            # Only the browser knows whether it can listen, so the page decides on this one.
            rows.append({"title": self.texts["speaking"], "text": self.texts["speaking_text"], "speaking": True})
        if self.here.memory_service:
            told = self.say("memory_service_text", provider=self.provider)
            if self.here.synths and self.here.memory_of_synths:
                told = self.together(told, self.texts["memory_service_synths"])
            rows.append({"title": self.texts["memory_service"], "text": told, "speaking": False})
        if self.here.other_parts:
            rows.append({"title": self.texts["other_parts"], "text": self.say("other_parts_text", provider=self.provider), "speaking": False})
        if self.here.recorded:
            rows.append({"title": self.texts["recording"], "text": self.say("recording_text", provider=self.provider), "speaking": False})
        return rows

    def _search(self) -> str | None:
        searches = self.answer["web_search"]
        built_in = next((search for search in searches if search["built_in"]), None)
        chosen = next((search for search in searches if not search["built_in"]), None)
        if chosen is None:
            return self._built_in(built_in) if built_in else None
        if chosen["name"] is None and not chosen["is_your_provider"]:
            # Set in the configuration itself: nobody says who that is.
            return self.together(self.texts["words_unknown"], self.texts["site"])
        said = [self._words(chosen["companies"] or [chosen], pages=chosen["opens_pages"])]
        said += self._may_train(chosen["companies"])
        if built_in and built_in["companies"] and not self.here.pictures_built_in:
            names = list(dict.fromkeys(self.name(one) for one in built_in["companies"]))
            said.append(self.say("steps_in_one", company=names[0]) if len(names) == 1 else self.say("steps_in_several", companies=self.list(names)))
            said += self._may_train(built_in["companies"])
        elif built_in:
            # Tells of the sites, too.
            return self.together(*said, self._built_in(built_in))
        return self.together(*said, self.texts["site"] if chosen["opens_pages"] else None)

    def _built_in(self, search: Mapping[str, Any]) -> str:
        companies = search["companies"]
        words = self._words(companies) if companies else self.texts["words_unknown"]
        # Who is named must not hide who isn't.
        pictures = self.texts["pictures"] if companies and self.here.pictures else None
        return self.together(words, *self._may_train(companies), pictures, self.texts["site"])

    def _words(self, companies: Iterable[Mapping[str, Any]], *, pages: bool = False) -> str:
        names = list(dict.fromkeys(self.name(company) for company in companies))
        if len(names) == 1:
            return self.say("words_and_pages" if pages else "words_one", company=names[0])
        return self.say("words_and_pages_several" if pages else "words_several", companies=self.list(names))

    def _may_train(self, companies: Iterable[Mapping[str, Any]]) -> list[str]:
        names = list(dict.fromkeys(self.name(company) for company in companies if company["trains"] == "may"))
        return [self.say("may_train", company=self.list(names))] if names else []

    # ── what is on ────────────────────────────────────────────────────────────

    def _identity(self, company: Mapping[str, Any]) -> str:
        """The same company can stand there twice, with the facts of two ways. An address without a name is each time another."""
        if company["name"] is None and not company["is_your_provider"]:
            return f"{company['kind']}:{company['ref']}"
        return f"{company['kind']}:{company['is_your_provider']}:{company['name']}"

    def _on(self) -> list[Mapping[str, Any]]:
        return [model for model in self.answer.get("models", ()) if model["on"]]

    def _models_on(self) -> int:
        return len({model["model"] for company in self.getting for model in company["runs"]})

    def _passing_on(self, onward: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
        refs = dict.fromkeys(ref for company in onward for ref in company["gets_it_from"])
        found = {self._identity(self.by_ref[ref]): self.by_ref[ref] for ref in refs}
        return list(found.values())

    def _first_of_all(self) -> Mapping[str, Any] | None:
        """The shared first recipient of all offered models, if there is exactly one."""
        firsts = {self._identity(self.by_ref[way["first"]]): self.by_ref[way["first"]] for model in self._on() for way in model["ways"]}
        if len(firsts) != 1:
            return None
        [first] = firsts.values()
        return first if first["kind"] in ("company", "provider", "address") else None
