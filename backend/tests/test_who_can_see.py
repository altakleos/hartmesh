"""The parts of the privacy page for varying models, packs and services."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from support.page_answers import pages_read
from support.recipient_pack import company, provider, put
from test_ai_models_routes import _person, admin, app, gateway, rows  # noqa: F401 - fixtures
from test_company_model_keys import catalogue as catalogue
from test_company_model_keys import remote as remote
from test_model_list_marks import row
from test_recipients import ELSEWHERE, HERE, Pack, pack  # noqa: F401 - fixture

from app.gateway.where_text_goes import Search, builders, for_a_person, for_an_administrator
from app.gateway.who_can_see import Here, builders_in_words, in_words, rules, tell
from app.gateway.who_can_see_texts import EN, TEXTS, ZH
from deerflow.config import where_text_goes
from deerflow.config.app_config import AppConfig, set_app_config
from deerflow.config.place_names import place_in_text, place_name

PATH = "/api/who-can-see"
HERE_NOW = Here(product="Quill", provider="Hostwell", own_keys=True)
BUILT_IN = Search()
NAMED = {name: place_in_text(name, "en") for name in ("HM", "BV", "AQ", "150")}


def page(pack, *searches, here=HERE_NOW, administrator=False, language="en"):  # noqa: F811
    answer = for_an_administrator if administrator else for_a_person
    told = answer(pack.config(), pack.catalog, searches, language=language, provider=here.provider)
    return {part["id"]: part["blocks"] for part in tell(told, here, administrator=administrator, language=language)}


def said(blocks) -> list[str]:
    return ["".join(piece["text"] for piece in block["pieces"]) for block in blocks if block["kind"] == "text"]


def box(blocks) -> tuple[str, str]:
    [found] = [block for block in blocks if block["kind"] == "handling"]
    return found["title"], found["text"]


def facts(blocks) -> dict[str, dict[str, str]]:
    return {company["name"]: {"from": company["from"], **dict(company["facts"])} for block in blocks if block["kind"] == "companies" for company in block["companies"]}


def others(parts) -> dict[str, str]:
    return {row["title"]: row["text"] for block in parts.get("others", ()) for row in block["rows"]}


def only(pack, *names):  # noqa: F811
    pack.off = {model["name"] for model in pack.models} - set(names)
    return pack


# ── the AI models ─────────────────────────────────────────────────────────────


def test_one_company_that_names_every_country(pack):  # noqa: F811
    found = page(only(pack, "own"))["models"]
    [first, last] = said(found)
    assert first == "To answer, Quill sends the conversation, its files and what it remembers about you to Rillgate Works, the company that runs the AI models here."
    assert [piece["text"] for piece in found[0]["pieces"] if piece["strong"]] == ["Rillgate Works"]
    assert last.startswith("If you don't want that, ask an administrator.")
    assert box(found) == (f"It is handled in {NAMED['HM']}", "That is what Rillgate Works says.")
    assert facts(found) == {"Rillgate Works": {"from": None, "Runs": "Own", "Based in": place_name("HM", "en"), "Handles it in": place_name("HM", "en"), "Trains AI with it": "Rillgate Works says no"}}
    assert [block["text"] for block in found if block["kind"] == "note"] == ["From what the companies themselves publish, read on December 1, 2026."]


def test_a_company_that_two_others_follow(pack):  # noqa: F811
    found = page(only(pack, "own", "several"))["models"]
    assert said(found)[:2] == [
        "To answer, Quill sends the conversation, its files and what it remembers about you to the companies that run the AI models here.",
        "Whichever model you choose, what you write can reach all 3 companies below: when one model can't answer, another does.",
    ]
    assert box(found) == ("It could be handled in any country", "Not all of them say in which one.")
    known = facts(found)
    assert list(known) == ["Rillgate Works", "Fallowmere", "Oakrun"]
    assert (known["Rillgate Works"]["from"], known["Fallowmere"]["from"]) == (None, "gets the text from Rillgate Works")
    # It is one of them, and nobody can say which.
    assert known["Fallowmere"]["Runs"] == known["Oakrun"]["Runs"] == "Several (one of 2 companies)"
    assert known["Fallowmere"]["Based in"] == f"{place_name('BV', 'en')}, but its owner is in {NAMED['AQ']}"
    assert known["Oakrun"]["Handles it in"] == "Not known. It could be any country" and known["Oakrun"]["Trains AI with it"] == "Not known"


def test_one_company_s_day_stands_for_no_other(pack):  # noqa: F811
    def note(*names, language="en"):
        return [block["text"] for block in page(only(pack, *names), language=language)["models"] if block["kind"] == "note"]

    dated = "From what the companies themselves publish, read on December 1, 2026."
    assert note("own") == [dated]
    assert note("own", "several") == [f"{dated} For Fallowmere and Oakrun, it isn't known when that was read."]
    assert note("own", "several", language="zh") == ["依据各公司自行公布的信息，查阅日期：2026年12月1日。Fallowmere 和 Oakrun 的信息何时查阅，尚不清楚。"]
    # Nothing was read of a company without a file.
    assert note("own", "alone") == [dated] and note("alone") == []
    company(pack.root, "rillgate-works", model_providers=["relay"], runs=["relay:own"], facts=HERE)
    assert note("own") == ["From what the companies themselves publish. It isn't known when that was read."]
    assert note("own", language="zh") == ["依据各公司自行公布的信息，何时查阅尚不清楚。"]


@pytest.mark.parametrize("administrator", [False, True])
def test_the_page_lists_each_of_several_recipients(pack, administrator):  # noqa: F811
    company(pack.root, "larkspur", model_providers=["direct"], runs=["direct:alone"], facts=HERE)
    found = page(pack, administrator=administrator)["models"]
    assert "Whichever model you choose, what you write can reach all 4 companies below: when one model can't answer, another does." in said(found)
    assert box(found)[0] == "It could be handled in any country"
    known = facts(found)
    assert list(known) == ["Rillgate Works", "Fallowmere", "Oakrun", "Larkspur"]
    assert "Alone" in known["Larkspur"]["Runs"]


@pytest.mark.parametrize("administrator", [False, True])
def test_the_page_without_any_company_descriptions(tmp_path, administrator):
    provider(tmp_path, "relay", "own", passes_on=True)
    provider(tmp_path, "direct", "alone")
    pack = Pack(tmp_path)  # noqa: F811
    pack.models = [row("own"), row("alone", model_provider="direct", api_key="$DIRECT_KEY")]
    found = page(pack, administrator=administrator)["models"]
    # With no company file, each entry carries what its provider is called.
    known = facts(found)
    assert list(known) == ["Relay", "Direct"]
    for company_facts in known.values():
        assert {company_facts[label] for label in ("Based in", "Trains AI with it")} == {"Not known"}
        assert company_facts["Handles it in"] == "Not known. It could be any country"
    assert box(found)[0] == "It could be handled in any country"
    assert not [block for block in found if block["kind"] == "note"]


def test_nothing_steps_in_where_one_model_is_on(pack):  # noqa: F811
    assert not any("when one model can't answer" in text for text in said(page(only(pack, "passed"))["models"]))


def test_companies_nobody_can_name_are_said_to_be_there(pack):  # noqa: F811
    onward = page(only(pack, "nobody"))["models"]
    assert said(onward)[0].endswith("about you to Rillgate Works. It passes it on to other companies. It isn't known which ones.")
    assert box(onward)[0] == "It could be handled in any country"
    assert facts(onward)["Rillgate Works"]["Passes it on"] == "Yes, to other companies. Which ones can change"
    both = page(only(pack, "nobody", "passed"))["models"]
    assert "Rillgate Works passes it on to other companies. It isn't known which ones." in said(both)
    pack.extra = {"memory": {"manager_class": "mem0"}}
    unknown = page(only(pack, "own"))["models"]
    assert "For some models it isn't known which companies get what you write." in said(unknown)
    assert "the company that runs" not in said(unknown)[0]


def test_a_company_without_a_file_is_not_said_to_be_silent(pack):  # noqa: F811
    assert box(page(only(pack, "alone"))["models"]) == ("It could be handled in any country", "")


@pytest.mark.parametrize(
    ("handles", "title", "text"),
    [
        ({"places": ["HM", "150"]}, "Not every country is known", "Rillgate Works names {HM} and {150}. It doesn't name the others."),
        ({"places": ["150"], "note": {"en": "Ask them.", "zh": "请询问。"}}, "Not every country is known", "Rillgate Works names {150}. Ask them."),
        ({"note": {"en": "Ask them.", "zh": "请询问。"}}, "It could be handled in any country", "Rillgate Works doesn't say in which one."),
    ],
)
def test_the_box_says_how_much_is_known_of_the_countries(pack, handles, title, text):  # noqa: F811
    company(pack.root, "rillgate-works", model_providers=["relay"], runs=["relay:own"], facts={"handles_in": handles})
    places = {f"{{{code}}}": name for code, name in NAMED.items()}
    assert box(page(only(pack, "own"))["models"]) == (title, re.sub(r"\{\w+\}", lambda found: places[found[0]], text))


def test_no_model_on_means_that_nothing_goes_anywhere(pack):  # noqa: F811
    for administrator in (False, True):
        found = page(only(pack), BUILT_IN, here=Here("Quill", "Hostwell", apps=("Slate",), recorded=True), administrator=administrator)
        assert said(found["models"]) == ["No AI model is switched on here, so nothing you write is sent to an AI."]
        assert [block["kind"] for block in found["models"]] == ["text", *(["open_ai_models"] if administrator else [])]
        assert "others" not in found


def test_what_a_reader_can_do_about_it(pack):  # noqa: F811
    found = page(only(pack, "own", "passed"), administrator=True)["models"]
    assert said(found)[-1].startswith("Every model that is on goes through Rillgate Works. To do without Rillgate Works, your company needs its own account")
    assert found[-1] == {"kind": "open_ai_models", "text": "Open AI models"}
    without = Here("Quill", "Hostwell", own_keys=False)
    assert not any("its own account" in text for text in said(page(pack, here=without, administrator=True)["models"]))
    assert not any("goes through" in text for text in said(page(only(pack, "own", "alone"), administrator=True)["models"]))
    colleague = page(pack)["models"]
    assert colleague[-1]["kind"] == "text" and not any("You choose" in text for text in said(colleague))


def test_an_administrator_is_told_whom_to_ask_about_a_company_the_provider_chose(pack):  # noqa: F811
    title, text = box(page(only(pack, "alone"), administrator=True)["models"])
    assert text == "If you or your customers need to know, ask Hostwell. Hostwell chose Direct and can ask there."
    unnamed = Here("Quill")
    assert "ask your service provider. Your service provider chose Direct" in box(page(pack, here=unnamed, administrator=True)["models"])[1]
    assert "Hostwell" not in in_words(tell(for_a_person(pack.config(), pack.catalog, [], language="en", provider="Hostwell"), HERE_NOW, administrator=False, language="en"), speaking=True)
    # A company's own key was nobody else's choice.
    pack.models = [model for model in pack.models if model["name"] != "alone"]
    pack.key("alone", provider="direct")
    only(pack)
    assert "Hostwell" not in box(page(pack, administrator=True)["models"])[1]


def test_the_providers_own_name_is_an_administrators_to_read(pack):  # noqa: F811
    here = Here("Quill", "Rillgate Works")
    colleague = page(only(pack, "own"), here=here)
    assert "about you to the IT company that runs your company's server, the company" in said(colleague["models"])[0]
    assert box(colleague["models"])[1] == "That is what the IT company that runs your company's server says."
    assert "Rillgate Works" not in str(colleague) and "Rillgate Works" in str(page(pack, here=here, administrator=True))
    zh = page(pack, here=here, language="zh")
    assert "发送给运行你公司服务器的 IT 公司，也就是" in said(zh["models"])[0]


# ── the rest ──────────────────────────────────────────────────────────────────


def test_your_chats_and_where_they_are_kept(pack):  # noqa: F811
    colleague, administrator = page(pack), page(pack, administrator=True)
    assert list(colleague) == list(administrator) == ["chats", "kept", "models", "others"]
    assert "not even an administrator" in said(colleague["chats"])[0] and "you can't open other people's" in said(administrator["chats"])[0]
    assert said(administrator["kept"]) == ["On a server that Hostwell runs for your company alone. Hostwell can read what is kept there, chats included."]
    assert said(page(pack, here=Here("Quill", groups=True))["chats"])[0].endswith("open a copy. If you talk to the AI in a group of a chat app, everyone in that group reads what you write and the answers.")
    assert "synths" in page(pack, here=Here("Quill", synths=True))


def test_rows_of_other_receivers_follow_the_services(pack):  # noqa: F811
    assert list(others(page(pack))) == ["Speaking"]
    everything = Here("Quill", "Hostwell", apps=("Slate", "Chatter"), services=("Mailbox", "Ledger"), recorded=True)
    found = others(page(pack, BUILT_IN, here=everything))
    assert list(found) == ["Web search", "Services you connect", "Slate", "Chatter", "Speaking", "A record for finding faults"]
    assert found["Services you connect"] == "Mailbox, for example, gets what you have the AI do there."
    assert found["Slate"] == found["Chatter"] == "It carries what you write to the AI there, and the answers."
    assert found["A record for finding faults"].startswith("The IT company that runs your company's server has switched on a record")
    assert others(page(pack, here=everything, administrator=True))["A record for finding faults"].startswith("Hostwell has switched on")


def test_what_nobody_can_name_is_said_to_be_there(pack):  # noqa: F811
    found = others(page(pack, here=Here("Quill", "Hostwell", added=("crm", "stock"), opens_pages=True, listens=True, other_parts=True)))
    assert found == {
        "Web pages": "A site it opens can tell that somebody visited it.",
        "Services added by address": "crm and stock can get what you have the AI do there. It isn't known who runs them.",
        "Speaking": "When you speak instead of typing, the recording goes to a service that the IT company that runs your company's server chose, which turns it into text. It isn't known here which company that is.",
        "Other additions": "The IT company that runs your company's server has added something that can send on what you write. It isn't known here which companies get it.",
    }


def test_a_service_that_keeps_the_memory_has_a_row_and_the_names_go_there_with_synths(pack):  # noqa: F811
    def told(**here):
        return others(page(pack, here=Here("Quill", "Hostwell", **here))).get("What the AI remembers")

    service = "The IT company that runs your company's server has chosen a service that keeps it. The service gets what you write and the answers. It isn't known here which company runs it."
    assert told() is None and told(synths=True, memory_of_synths=True) is None
    assert told(memory_service=True) == told(memory_service=True, synths=True) == told(memory_service=True, memory_of_synths=True) == service
    assert told(memory_service=True, synths=True, memory_of_synths=True) == service + " It gets your conversations with synths, too, with the name of each person who writes."


@pytest.mark.parametrize(
    ("memory", "service", "synths"),
    [
        ({}, False, False),
        ({"manager_class": "noop"}, False, False),
        ({"manager_class": "deerflow.agents.memory.backends.deermem.deer_mem:DeerMem"}, False, False),
        ({"manager_class": "mem0", "enabled": False}, False, True),
        ({"manager_class": "mem0"}, True, True),
        ({"manager_class": "honcho"}, True, False),
        ({"manager_class": "_named_memory_backend:NamedMemoryBackend"}, True, True),
        ({"manager_class": "nobody_has:This"}, True, False),
    ],
)
@pytest.mark.asyncio
async def test_which_memories_are_kept_by_a_service(memory, service, synths):
    from app.gateway import who_can_see_here

    config = configured(memory=memory)
    set_app_config(config)
    here = await who_can_see_here.read(SimpleNamespace(state=SimpleNamespace()), config)  # noqa: F811
    assert (here.memory_service, here.memory_of_synths) == (service, synths)


def test_a_heading_over_nothing_is_left_out(pack):  # noqa: F811
    told = for_a_person(pack.config(), pack.catalog, (), language="en", provider="Hostwell")
    parts = tell(told, HERE_NOW, administrator=False, language="en")
    # Only the browser knows whether it can listen, and where it can't nothing is left.
    assert [row["speaking"] for row in parts[-1]["blocks"][0]["rows"]] == [True]
    assert "Others who get something" in in_words(parts, speaking=True)
    assert "Others who get something" not in in_words(parts, speaking=False)


def test_the_way_out_is_not_said_of_an_address_of_the_companys_own(tmp_path):
    own = Pack(tmp_path)
    own.key("ledger", provider=None, address="https://models.elsewhere.test/v1")
    paragraphs = " ".join(said(page(own, administrator=True)["models"]))
    assert "to models.elsewhere.test," in paragraphs and "To do without" not in paragraphs


def test_the_companies_that_get_the_words_of_a_search(pack):  # noqa: F811
    site = "A site it opens can tell that somebody visited it."
    unknown = f"The search engines it asks get the words it searches for, but not who asked. {site}"

    def words(*searches, **here):
        return others(page(pack, *searches, here=Here("Quill", **here)))["Web search"]

    assert words(BUILT_IN) == words(Search(described=False)) == unknown
    chosen = Search("seek", "Seek")
    # Who steps in isn't known, and is said to be there all the same.
    assert words(chosen, BUILT_IN) == f"Seek gets the words it searches for, but not who asked. {unknown}"
    company(pack.root, "fallowmere", web_search=["built-in"], facts={"trains": "may"})
    assert words(BUILT_IN) == f"Fallowmere gets the words it searches for, but not who asked. Fallowmere may train AI with them. {site}"
    company(pack.root, "oakrun", web_search=["built-in"])
    company(pack.root, "seekers", web_search=["seek"], facts={"trains": "may"})
    built_in = f"Fallowmere and Oakrun get the words it searches for, but not who asked. Fallowmere may train AI with them. {site}"
    assert words(BUILT_IN) == built_in
    pages = Search("seek", "Seek", opens_pages=True)
    assert words(pages, BUILT_IN) == (
        f"Seekers gets the words it searches for and the addresses of the pages it opens, but not who asked. Seekers may train AI with them. If it can't answer, Fallowmere and Oakrun get the words. Fallowmere may train AI with them. {site}"
    )
    company(pack.root, "seekers-too", name="Seekers Too", web_search=["seek"])
    assert words(chosen) == "Seekers and Seekers Too get the words it searches for, but not who asked. Seekers may train AI with them."
    assert words(pages).startswith("Seekers and Seekers Too get the words it searches for and the addresses of the pages it opens, but not who asked.")
    assert words(pages).endswith(site) and site not in words(chosen)
    assert words(pages, BUILT_IN, pictures_built_in=True).count(site) == 1
    company(pack.root, "seekers-too", name="Seekers Too")
    # The photo libraries are in no company file, so they are said to be there where others are named.
    assert words(BUILT_IN, pictures=True) == built_in.replace(f" {site}", f" Photo libraries get the words for pictures. {site}")
    # Pictures are always looked for there, not only when the other can't answer.
    assert words(chosen, BUILT_IN, pictures_built_in=True).endswith(f"Seekers may train AI with them. {built_in}")


DB = "postgresql://quill:secret@"


@pytest.mark.parametrize(
    ("more", "outside"),
    [
        ({}, False),
        ({"database": {"backend": "sqlite"}}, False),
        ({"database": {"backend": "sqlite", "postgres_url": f"{DB}db.hosting.test/quill"}}, False),
        ({"database": {"backend": "postgres", "postgres_url": f"{DB}postgres:5432/quill"}}, False),
        ({"database": {"backend": "postgres", "postgres_url": f"{DB}localhost/quill"}}, False),
        ({"database": {"backend": "postgres", "postgres_url": f"{DB}[::1]:5432/quill"}}, False),
        ({"database": {"backend": "postgres", "postgres_url": f"{DB}/quill?host=/run/postgresql"}}, False),
        ({"database": {"backend": "postgres", "postgres_url": f"{DB}db.quill.svc.cluster.local/quill"}}, False),
        ({"database": {"backend": "postgres", "postgres_url": f"{DB}/quill?host=127.0.0.1:5432"}}, False),
        ({"database": {"backend": "postgres", "postgres_url": f"{DB}db.hosting.test:5432/quill"}}, True),
        ({"database": {"backend": "postgres", "postgres_url": f"{DB}10.0.0.7/quill"}}, True),
        ({"database": {"backend": "postgres", "postgres_url": f"{DB}/quill?host=postgres&host=db.hosting.test"}}, True),
        # An address nobody can read isn't taken for one that stays here.
        ({"database": {"backend": "postgres", "postgres_url": "not an address"}}, True),
        ({"checkpointer": {"type": "postgres", "connection_string": f"{DB}db.hosting.test/quill"}}, True),
        ({"checkpointer": {"type": "postgres", "connection_string": f"{DB}postgres/quill"}}, False),
        ({"blob_storage": {"enabled": True}}, False),
        ({"blob_storage": {"enabled": True, "backend": "acme_files:Store"}}, True),
        ({"blob_storage": {"enabled": False, "backend": "acme_files:Store"}}, False),
    ],
)
def test_which_storage_addresses_are_outside(more, outside):
    from app.gateway.who_can_see_here import _stored_outside

    assert _stored_outside(configured(**more)) is outside


def test_storage_outside_is_told_to_everybody_and_named_to_administrators(pack):  # noqa: F811
    here = Here("Quill", "Hostwell", stored_outside=True)
    assert said(page(pack, here=here, administrator=True)["kept"])[1:] == ["Part of it may be kept by another company that Hostwell uses."]
    assert said(page(pack, here=here, administrator=False)["kept"])[1:] == ["Part of it may be kept by another company that the IT company that runs your company's server uses."]
    assert len(said(page(pack)["kept"])) == 1


def test_a_list_in_chinese_has_spaces_around_names_in_latin_letters():
    from app.gateway.who_can_see import _Page

    lister = _Page({"companies": []}, HERE_NOW, True, "zh")
    assert [lister.list(names) for names in (["Slate"], ["Slate", "Chatter"], ["Slate", "石板", "Chatter"], ["石板", "黏土"])] == ["Slate", "Slate 和 Chatter", "Slate、石板和 Chatter", "石板和黏土"]


def test_both_languages_have_every_sentence_and_the_same_names():
    names = {key: set(re.findall(r"\{(\w+)\}", text)) for key, text in EN.items()}
    assert names == {key: set(re.findall(r"\{(\w+)\}", text)) for key, text in ZH.items()}


def test_the_sentences_of_the_page_before_are_the_same():
    """Until the page is told by the server alone, both have to say the same."""
    folder = Path(__file__).parents[2] / "frontend-hm/src/core/i18n/locales"
    for language, texts in TEXTS.items():
        written = (folder / f"company-setup-{language}.ts").read_text(encoding="utf-8")
        for key in ("chats_administrator", "chats_person", "in_groups", "kept_person", "synths_administrator", "synths_person", "chats", "kept", "synths", "models"):
            assert f'"{texts[key]}"' in written, (language, key)
        facts = (folder / f"model-companies-{language}.ts").read_text(encoding="utf-8")
        for key in ("gets_it_from", "based", "handles", "passes", "trains", "unknown", "seat_owner", "owner_only", "facts_anywhere", "facts_mostly", "passes_on", "trains_no", "trains_may", "read"):
            assert f'"{texts[key]}"' in facts, (language, key)


def test_in_words_the_ai_reads_what_the_page_shows(pack):  # noqa: F811
    told = for_a_person(pack.config(), pack.catalog, [BUILT_IN], language="en", provider=None)
    parts = tell(told, HERE_NOW, administrator=False, language="en")
    text = in_words(parts, speaking=False)
    for block in (block for part in parts for block in part["blocks"]):
        for piece in block.get("pieces", ()):
            assert piece["text"] in text
        for entry in block.get("companies", ()):
            assert all(f"{label}: {fact}" in text for label, fact in entry["facts"]) and entry["name"] in text
    assert "Speaking" not in text and "- Speaking: " in in_words(parts, speaking=True)


def test_who_built_a_model_is_never_taken_from_its_name(tmp_path):
    put(tmp_path, "makers/orchard.json", {"format": 1, "id": "orchard", "name": "Orchard", "models": ["relay:own", "relay:quiet"]})
    provider(tmp_path, "relay", "own", "passed", "quiet")
    company(tmp_path, "newcomer", runs=["relay:own"])
    company(tmp_path, "orchard-works", makers=["orchard"])
    pack = Pack(tmp_path)  # noqa: F811
    # Two of them bear the name of a company that has a file and built neither.
    pack.models = [row("own", display_name="Newcomer Large"), row("passed", display_name="Newcomer Small"), row("quiet", display_name="Quiet")]
    pack.off = {"quiet"}

    def told(administrator=False, language="en", own=None):
        return builders(pack.config(), pack.catalog, administrator=administrator, language=language, provider=own)

    assert {model: named and named["name"] for model, named in told().items()} == {"Newcomer Large": "Orchard Works", "Newcomer Small": None}
    assert builders_in_words(told(), "en") == "# Who built the models\n- Newcomer Large: Orchard Works\n- Newcomer Small: not known"
    for administrator in (True, False):
        text = rules(HERE_NOW, administrator=administrator)
        assert "A model's name is no evidence" in text and "named after a company, that company built it" not in text
    # The product's provider stays unnamed for everybody else here, too.
    own = "Orchard Works"
    assert own in builders_in_words(told(True, own=own), "en")
    for language in ("en", "zh"):
        words = builders_in_words(told(language=language, own=own), language)
        assert own not in words and TEXTS[language]["provider_for_a_person"] in words


def test_two_models_of_one_name_are_told_no_builder_unless_it_is_the_same(tmp_path):
    put(tmp_path, "makers/orchard.json", {"format": 1, "id": "orchard", "name": "Orchard", "models": ["relay:own", "relay:quiet"]})
    provider(tmp_path, "relay", "own", "passed", "quiet")
    pack = Pack(tmp_path)  # noqa: F811

    def of(*names):
        pack.models = [row(name, display_name="Twin") for name in names]
        return builders(pack.config(), pack.catalog, administrator=False, language="en", provider=None)

    assert of("own", "quiet") == {"Twin": {"name": "Orchard", "is_your_provider": False}}
    assert of("own", "passed") == of("passed", "own") == {"Twin": None}


def test_the_page_reads_these_very_answers(pack):  # noqa: F811
    """With each kind of block, and each of the three boxes."""
    here = Here("Quill", "Hostwell", synths=True, apps=("Slate",), services=("Mailbox",), recorded=True, own_keys=True)

    def answer(administrator, *names) -> dict:
        found = for_an_administrator if administrator else for_a_person
        told = found(only(pack, *names).config(), pack.catalog, [BUILT_IN], language="en", provider="Hostwell")
        text = json.dumps({"parts": tell(told, here, administrator=administrator, language="en")})
        # As in ``pages_read``: how a place is spelled is the library's.
        for code in NAMED:
            text = text.replace(place_in_text(code, "en"), f"place {code}").replace(place_name(code, "en"), f"Place {code}")
        return json.loads(text)

    pages_read("who_administrator", answer(True, "own", "several", "nobody"))
    pages_read("who_person", answer(False, "own"))


# ── the route, and what is in use here ────────────────────────────────────────


def test_the_route_is_there_once_open_and_tells_each_reader_their_own(app, admin, monkeypatch):  # noqa: F811
    person = _person(app)
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", False)
    assert person.get(PATH).status_code == 404
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)
    first, second = person.get(PATH), admin.get(PATH + "?language=zh-CN")
    assert first.status_code == second.status_code == 200, first.text + second.text
    assert "no-store" in first.headers["cache-control"]
    assert [part["title"] for part in first.json()["parts"]][:2] == ["Your chats", "Where it is kept"]
    assert second.json()["parts"][0]["title"] == "你的对话"
    assert "open_ai_models" in second.text and "open_ai_models" not in first.text


def test_the_description_of_the_features_names_them_once_open(monkeypatch):
    from app.gateway.routers.features import FeaturesResponse

    named = {"where_text_goes", "chat_model_choice"}
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", False)
    assert not named & set(FeaturesResponse.model_json_schema()["properties"])
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)
    assert named <= set(FeaturesResponse.model_json_schema()["properties"])


def test_responses_are_never_stale(app, admin, monkeypatch):  # noqa: F811
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)
    person, last = _person(app), rows(admin)[-1]
    label = next(model for model in admin.get("/api/models").json()["models"] if model["name"] == last)
    name = label.get("display_name") or last
    runs = lambda: str([dict(entry["facts"]).get("Runs") for part in person.get(PATH).json()["parts"] for block in part["blocks"] for entry in block.get("companies", ())])  # noqa: E731
    assert name in runs()
    assert admin.put("/api/ai-models/switch", json={"name": last, "on": False}).status_code == 200
    assert name not in runs()


@pytest.mark.parametrize(
    ("environ", "leaves"),
    [
        ({}, False),
        ({"MONOCLE_TRACING": "true"}, False),
        ({"MONOCLE_TRACING": "true", "MONOCLE_EXPORTERS": "file, console"}, False),
        ({"MONOCLE_TRACING": "true", "MONOCLE_EXPORTERS": "file,s3"}, True),
        ({"MONOCLE_EXPORTERS": "s3"}, False),
        ({"LANGFUSE_TRACING": "true"}, False),
        ({"LANGFUSE_TRACING": "true", "LANGFUSE_PUBLIC_KEY": "stand-in", "LANGFUSE_SECRET_KEY": "stand-in"}, True),
    ],
)
def test_a_record_of_runs_counts_where_it_leaves_the_server(monkeypatch, environ, leaves):
    from deerflow.config import tracing_config

    for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING", "LANGFUSE_TRACING", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "MONOCLE_TRACING", "MONOCLE_EXPORTERS"):
        monkeypatch.delenv(name, raising=False)
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(tracing_config, "_tracing_config", None)
    assert tracing_config.get_tracing_config().leaves_the_server is leaves


def test_pictures_go_to_the_built_in_search_unless_the_chosen_one_finds_them():
    from app.gateway.who_can_see_here import _pictures_built_in

    def state(*tools):
        return SimpleNamespace(state=SimpleNamespace(search_service=SimpleNamespace(selected=SimpleNamespace(entry=SimpleNamespace(tools=[SimpleNamespace(name=name) for name in tools])))))

    config = SimpleNamespace(get_builtin_search_tool=lambda name: name)
    assert _pictures_built_in(state("web_search"), config) is True
    assert _pictures_built_in(state("web_search", "image_search"), config) is False
    assert _pictures_built_in(SimpleNamespace(state=SimpleNamespace()), config) is False


def configured(**more):
    from deerflow.config.app_config import AppConfig

    return AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, **more})


TOOL = {"name": "knowledge_search", "group": "web"}


@pytest.mark.parametrize(
    ("more", "in_configuration", "there"),
    [
        ({}, False, False),
        ({"tools": [{"name": "ls", "group": "web", "use": "deerflow.sandbox.tools:ls_tool"}]}, False, False),
        ({"tools": [{**TOOL, "use": "deerflow.community.ragflow.tools:knowledge_search_tool"}]}, False, True),
        ({"tools": [{**TOOL, "use": "acme_tools:something"}]}, False, True),
        # The chosen search has its row; a reader of pages or a search for pictures beside it has none.
        ({"tools": [{"name": "web_search", "group": "web", "use": "deerflow.community.exa.tools:web_search_tool"}]}, False, False),
        ({"tools": [{"name": "web_fetch", "group": "web", "use": "deerflow.community.jina_ai.tools:web_fetch_tool"}]}, False, True),
        ({"tools": [{"name": "image_search", "group": "web", "use": "deerflow.community.serper.tools:image_search_tool"}]}, False, True),
        ({"tools": [{"name": "web_fetch", "group": "web", "use": "deerflow.community.jina_ai.tools:web_fetch_tool"}]}, True, True),
        ({"tools": [{"name": "web_search", "group": "web", "use": "deerflow.community.tavily.tools:web_search_tool"}]}, True, False),
        ({"sandbox": {"use": "deerflow.community.tenki:TenkiSandboxProvider"}}, False, True),
        ({"plugins": [{"name": "report", "package": "hartmesh-legacy-report", "use": "hartmesh_legacy_report:install"}]}, False, False),
        ({"plugins": [{"name": "acme", "package": "acme", "use": "acme:install"}]}, False, True),
        ({"plugins": [{"name": "acme", "package": "acme", "use": "acme:install", "enabled": False}]}, False, False),
        ({"guardrails": {"enabled": True, "provider": {"use": "deerflow.guardrails.builtin:AllowlistProvider"}}}, False, False),
        ({"guardrails": {"enabled": True, "provider": {"use": "deerflow.guardrails.typesafe:TypeSafeGuardrailProvider"}}}, False, True),
        ({"memory": {"prescreen": {"mode": "shadow", "use": "acme:Screen"}}}, False, True),
        ({"acp_agents": {"helper": {"command": "helper", "description": "Another program"}}}, False, True),
    ],
)
def test_a_part_nobody_looked_at_is_said_to_be_there(more, in_configuration, there):
    from app.gateway.who_can_see_here import _other_parts

    chosen = SimpleNamespace(entry=SimpleNamespace(tools=[SimpleNamespace(name="web_search", use="deerflow.community.exa.tools:web_search_tool")]))
    app = SimpleNamespace(state=SimpleNamespace(search_in_configuration=in_configuration, search_service=SimpleNamespace(selected=chosen)))  # noqa: F811
    assert _other_parts(app, configured(**more)) is there


def test_the_tools_and_parts_of_the_released_profile_need_no_such_row():
    import yaml

    from app.gateway.who_can_see_here import _other_parts

    profile = yaml.safe_load((Path(__file__).parents[2] / "deploy/compose/config.yaml").read_text(encoding="utf-8"))
    kept = {name: profile[name] for name in ("sandbox", "tools", "plugins") if name in profile}
    assert _other_parts(SimpleNamespace(state=SimpleNamespace()), configured(**{**kept, "sandbox": {"use": profile["sandbox"]["use"]}})) is False


def test_services_added_by_address_are_the_companys_and_the_readers_own(app, admin, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)
    from deerflow.config.extensions_config import ExtensionsConfig
    from deerflow.integrations import lark_cli
    from deerflow.mcp import user_config

    def server(enabled=True):
        return {"type": "http", "url": "https://crm.test/mcp", "enabled": enabled}

    here = ExtensionsConfig.model_validate({"mcpServers": {"crm": server(), "old": server(False)}})
    monkeypatch.setattr(ExtensionsConfig, "from_file", classmethod(lambda cls, *args: here))
    readers = []
    monkeypatch.setattr(user_config, "read_user_mcp_config", lambda user: readers.append(user) or {"mcpServers": {"mine": server(), "off": server(False)}})
    monkeypatch.setattr(lark_cli, "lark_skills_installed", lambda *args: False)
    rows = [row for part in admin.get(PATH).json()["parts"] for block in part["blocks"] if block["kind"] == "rows" for row in block["rows"]]
    [added] = [row["text"] for row in rows if row["title"] == "Services added by address"]
    assert added.startswith("crm and mine can get")
    assert len(readers) == 1 and readers[0]

    def broken(user):
        raise ValueError("not JSON")

    # Their own file is broken: only this row says so, and the page stands.
    monkeypatch.setattr(user_config, "read_user_mcp_config", broken)
    answer = admin.get(PATH)
    assert answer.status_code == 200 and "not JSON" not in answer.text
    assert "crm can get what you have the AI do there. It isn't known who runs them. It isn't known right now which ones you added yourself." in answer.text


OPTIONAL = [name for name, field in AppConfig.model_fields.items() if not field.is_required()]


@pytest.mark.asyncio
@pytest.mark.parametrize("administrator", [False, True])
@pytest.mark.parametrize("missing", ["nothing", "everything", *OPTIONAL, "model_policy"])
async def test_the_page_stands_without_any_optional_part_of_the_configuration(pack, missing, administrator):  # noqa: F811
    from app.gateway import who_can_see_here

    document = pack.config().model_dump(exclude_unset=True)
    document = {"sandbox": document["sandbox"]} if missing == "everything" else {name: part for name, part in document.items() if name != missing}
    config = AppConfig.model_validate(document)
    assert missing in OPTIONAL or not hasattr(config, "model_policy") or missing == "nothing"
    set_app_config(config)
    # Nor does the Gateway have any of the parts it starts only where they are set up.
    app = SimpleNamespace(state=SimpleNamespace())  # noqa: F811
    parts = await who_can_see_here.parts(app, administrator=administrator, language="en", user_id="ann", listens=False)
    assert [part["title"] for part in parts][:2] == ["Your chats", "Where it is kept"]
