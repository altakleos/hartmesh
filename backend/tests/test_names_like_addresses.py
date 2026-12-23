"""A name that reads as an address passes for nobody: people without a name are shown by theirs."""

import pytest
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_account_export import _Deployment, _manifest
from test_links_for_people import _add, _code, _everything, _rename, _row
from test_people_routes import _signed_in
from test_people_routes import casey as casey
from test_people_routes import page as page
from test_service_question_admission import _question, _request

from app.channels.reply_locale import ReplyLocaleResolver
from app.gateway.auth import people as directory
from app.gateway.auth.models import User
from app.gateway.routers import ai_models, company_model_keys, service_questions
from deerflow.persistence import engine
from deerflow.persistence.service_questions import ServiceQuestionRepository
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.directory import reads_as_address, shown_name

ADDRESSES = [
    "kim@example.com",
    "Kim@Example",
    "Kim <kim@example.com>",
    "kim @ example.com",
    "kim\u2009@\u2009example.com",
    "kim\uff20example.com",
    "kim\ufe6bexample.com",
    "kim\u200d@\u200dexample.com",
    "kim\u200e @ example.com",
    "kim\u3164@\u3164example.com",
    "kim@\u0301example.com",
    "ким@пример.рф",
]
NAMES = ["Kim Example", "Kim (@kim)", "@kim", "Kim @ Sales", "Kim @", "Dr. Kim, M.A.", "example.com", "李 小龙", "7"]


@pytest.mark.parametrize("name", ADDRESSES)
def test_what_reads_as_an_address(name):
    assert reads_as_address(name)
    assert shown_name(name, "ana@example.com") is None


@pytest.mark.parametrize("name", NAMES)
def test_what_does_not(name):
    assert not reads_as_address(name)
    assert shown_name(name, "ana@example.com") == name


def test_the_own_address_passes_for_nobody_else():
    assert shown_name("Kim@Example.com", "kim@example.com") == "Kim@Example.com"
    assert shown_name(None, "kim@example.com") is None


@pytest.mark.asyncio
async def test_nobody_types_such_a_name(page, casey):
    account = await _signed_in(page, "ana")
    before = await _everything(page)
    for name in ("kim@example.com", "kim\u200d\uff20example.com", "ana@example.com"):
        for refused in (await _add(casey, name=name), await _rename(casey, account, name)):
            assert _code(refused) == (422, "not_understood"), refused.text
            assert "example.com" not in refused.text
    assert await _everything(page) == before
    assert (await _rename(casey, account, "Ana @ Sales")).json()["person"]["name"] == "Ana @ Sales"


@pytest.mark.asyncio
async def test_a_stored_one_is_kept_but_not_shown(page, casey):
    """It came with the company's sign-in, which goes on; nothing is taken from the account."""
    page.config.auth.local.allow_registration = False
    account = await _signed_in(page, "ana")

    async def shown(name):
        await page.installation.write("UPDATE users SET display_name = :name, display_name_search = :search WHERE id = :id", name=name, search=name.lower(), id=account)
        (found,) = await directory.lookup_people(query=None, ids=[account], limit=5)
        assert (await page.person(casey, account))["name"] == found["name"]
        return found["name"]

    assert await shown("kim@example.com") is None
    (searched,) = await directory.lookup_people(query="ana@", ids=None, limit=5)
    assert (searched["email"], searched["name"]) == ("ana@example.com", None)
    user = await page.installation.users.get_user_by_id(account)
    await page.installation.users.update_user(user)
    assert (await _row(page, account))["display_name"] == "kim@example.com"
    async with page.browser() as browser:
        await page.session_of(browser, account)
        assert (await browser.get("/api/v1/auth/me")).status_code == 200
    assert await shown("ANA@example.com") == "ANA@example.com"
    assert await shown("Ana Example") == "Ana Example"


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["former@example.com", "ana.example@company", "Ana <ana@example.com>", "Ana Example"])
async def test_the_own_export_has_the_name_as_it_is_stored(installation, tmp_path, monkeypatch, name):
    """Nobody else reads it, and it is theirs."""
    ana = await installation.users.get_user_by_id(str((await _named(installation, name)).id))
    said = _manifest(await _Deployment(tmp_path, monkeypatch).export(ana))["person"]
    assert said == {"id": str(ana.id), "email": "ana@example.com", "name": name, "display_name_search": name.lower()}


#: What others see of ana@example.com under each stored name.
SHOWN = [("Ana Example", "Ana Example"), ("kim@example.com", "ana@example.com"), ("kim\uff20example.com", "ana@example.com"), (None, "ana@example.com")]


async def _named(installation, name):
    return await installation.users.create_user(User(email="ana@example.com", password_hash="x", system_role="admin", display_name=name))


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "shown"), SHOWN)
async def test_whom_a_question_waits_for(installation, monkeypatch, name, shown):
    ana = await _named(installation, name)
    monkeypatch.setattr(engine, "_session_factory", installation.sf)
    async with installation.sf() as session, session.begin():
        session.add(ThreadMetaRow(thread_id="chat", incarnation="incarnation-1"))
    questions = ServiceQuestionRepository(installation.sf)
    question = await _question(questions)
    await installation.write("UPDATE service_questions SET requester_id = :id", id=str(ana.id))
    answer = await service_questions.read_service_question.__wrapped__("chat", question, _request(user="ben"))
    assert answer == {"state": "waiting", "vendor": "Sample Mail", "waiting_for": shown}


@pytest.mark.asyncio
@pytest.mark.parametrize("routes", [ai_models, company_model_keys])
@pytest.mark.parametrize(("name", "shown"), SHOWN)
async def test_which_administrator_changed_the_models(installation, monkeypatch, routes, name, shown):
    ana = await _named(installation, name)

    async def signed_in(_request, detail):
        return await installation.users.get_user_by_id(str(ana.id))

    monkeypatch.setattr(routes, "require_admin_user", signed_in)
    assert [(actor.id, actor.label) async for actor in routes._admin(None)] == [(str(ana.id), shown)]


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "shown"), SHOWN)
async def test_as_whom_a_chat_app_now_writes(installation, name, shown):
    ana = await _named(installation, name)
    resolver = ReplyLocaleResolver(session_factory=installation.sf)
    assert await resolver.maker(str(ana.id), direct=True) == shown
    assert await resolver.maker(str(ana.id)) == (shown if shown == name else None), "no address where everybody reads it"


@pytest.mark.asyncio
async def test_a_chat_app_posts_not_even_the_own_address_where_everybody_reads_it(installation):
    ana = await _named(installation, "Ana@example.com")
    assert await ReplyLocaleResolver(session_factory=installation.sf).maker(str(ana.id)) is None
