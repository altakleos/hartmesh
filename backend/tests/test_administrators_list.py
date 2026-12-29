"""What a company sign-in does to the administrator role and its sources."""

import asyncio
import logging
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from support.account_installation import ISSUER, PASSWORD
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from support.account_installation import patient_doors as patient_doors

from app.gateway.account_data.let_in import let_in_again
from app.gateway.auth import accounts, administrators, people_page
from app.gateway.auth.account_acts import OPERATOR, administrator
from app.gateway.auth.account_rules import SignInWays
from app.gateway.auth.models import User
from app.gateway.auth.oidc import OIDCIdentity
from app.gateway.auth.user_provisioning import get_or_provision_oidc_user
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER, OIDCProviderConfig

pytestmark = pytest.mark.asyncio
TONI, NEW, OTHER = "toni@example.com", "toni.new@example.com", "kim@example.com"
MADE, ENDED = "made_administrator", "no_longer_administrator"
CLAIM = {"access_claim": "groups", "access_values": ["boss", "staff"], "access_roles": {"boss": "admin", "staff": "user"}}


@pytest.fixture(autouse=True)
def opened(monkeypatch):
    monkeypatch.setattr(people_page, "ADMINISTRATORS_READY", True)
    monkeypatch.setattr("app.gateway.auth.account_rules.sign_in_ways", lambda: SignInWays(passwords=True, providers={"sso": ISSUER}))


async def _sign_in(installation, *, email=TONI, verified=True, groups=None, **configured):
    """Toni comes back from the company's sign-in."""
    config = OIDCProviderConfig(display_name="Company", issuer=ISSUER, client_id="one", client_secret="FAKE-CREDENTIAL-SENTINEL-NOT-A-KEY", **configured)
    claims = {"groups": groups} if groups else {}
    identity = OIDCIdentity(provider="sso", subject="sub-toni", email=email, email_verified=verified, name="Toni", claims=claims, id_token_claims=claims)
    return (await get_or_provision_oidc_user("sso", config, identity, installation.provider))["user"]


async def _toni(installation, role="user"):
    """Toni's account, signed in to before."""
    user = await installation.users.create_user(User(email=TONI, system_role=role, oauth_provider="sso", oauth_id="sub-toni", oauth_issuer=ISSUER, last_sign_in_at=datetime.now(UTC)))
    return str(user.id)


async def _ana(installation):
    """Somebody else who can administer, so that Toni is not the last."""
    return str((await installation.provider.create_user("ana@example.com", PASSWORD, system_role="admin")).id)


async def _change(installation, toni, ana, *, make):
    async with installation.sf() as session, session.begin():
        return await administrators.change(session, toni, make=make, actor=administrator(ana))


async def _kept(installation, account_id):
    (role,) = [row["system_role"] for row in await installation.rows("users") if row["id"] == account_id]
    return role, {row["source"] for row in await installation.rows("administrator_sources") if row["account_id"] == account_id}


async def _acts(installation):
    return [(row["act"], row["actor_kind"], row["actor_id"], row["issuer"], row["subject"]) for row in await installation.rows("account_acts")]


@pytest.mark.parametrize("before", ["listed earlier", "new to the list"])
@pytest.mark.parametrize("pressed", ["give", "nothing", "give, end"])
@pytest.mark.parametrize("listed", [{"admin_emails": ["Toni@Example.com"]}, {"admin_emails": [OTHER]}, {"admin_emails": []}, {}], ids=["names toni", "names kim", "no entry", "unset"])
async def test_the_list_and_the_page_keep_a_source_each(installation, listed, pressed, before):
    ana, toni = await _ana(installation), await _toni(installation)
    if pressed != "nothing":
        await _change(installation, toni, ana, make=True)
    if pressed == "give, end":
        await _change(installation, toni, ana, make=False)
    if before == "listed earlier":
        await _sign_in(installation, admin_emails=[TONI])
    sources = {name for name, is_one in (("here", pressed == "give"), ("provider", before == "listed earlier")) if is_one}
    assert await _kept(installation, toni) == ("admin" if sources else "user", sources)
    if listed.get("admin_emails"):
        sources = sources - {"provider"} | ({"provider"} if "Toni@Example.com" in listed["admin_emails"] else set())
    for _again in range(2):
        user = await _sign_in(installation, **listed)
        assert await _kept(installation, toni) == ("admin" if sources else "user", sources)
        assert user.system_role == ("admin" if sources else "user")


async def test_what_the_list_changed_is_recorded_once_as_the_operator_s(installation):
    await _ana(installation)
    await _toni(installation)
    for listed in ([TONI], [TONI], [OTHER], [OTHER]):
        await _sign_in(installation, admin_emails=listed)
    assert sorted(await _acts(installation)) == sorted([(MADE, "operator", None, ISSUER, "sub-toni"), (ENDED, "operator", None, ISSUER, "sub-toni")])


async def test_the_list_demotes_only_once_a_second_administrator_exists(installation, caplog):
    toni = await _toni(installation, "admin")
    with caplog.at_level(logging.WARNING):
        assert (await _sign_in(installation, admin_emails=[OTHER])).system_role == "admin"
    assert "it is the last administrator here" in caplog.text
    assert await _kept(installation, toni) == ("admin", {"provider"}) and await _acts(installation) == []
    await _ana(installation)
    assert (await _sign_in(installation, admin_emails=[OTHER])).system_role == "user"
    assert await _kept(installation, toni) == ("user", set())


async def test_somebody_made_here_is_no_last_one_to_be_warned_about(installation, caplog):
    """The list's source goes and the one from the page stays, so there is nothing to warn about."""
    ana, toni = await _ana(installation), await _toni(installation)
    await _change(installation, toni, ana, make=True)
    await _sign_in(installation, admin_emails=[TONI])
    await installation.write("UPDATE users SET system_role = 'user' WHERE id = :ana", ana=ana)
    with caplog.at_level(logging.WARNING):
        await _sign_in(installation, admin_emails=[OTHER])
    assert await _kept(installation, toni) == ("admin", {"here"}) and "last administrator" not in caplog.text


@pytest.mark.parametrize(
    ("asserted", "listed", "expected"),
    [
        ({"email": NEW}, NEW, (NEW, "admin")),
        ({"email": NEW}, TONI, (NEW, "user")),
        ({"email": NEW, "verified": False}, NEW, (TONI, "user")),
        ({"email": NEW, "verified": False}, TONI, (TONI, "admin")),
        ({"email": "toni@elsewhere.example", "allowed_email_domains": ["example.com"]}, "toni@elsewhere.example", (TONI, "user")),
    ],
    ids=["the new one is listed", "the old one is listed", "not verified", "not verified, the old one listed", "a foreign domain"],
)
async def test_the_address_the_account_holds_afterwards_is_looked_up(installation, asserted, listed, expected):
    await _ana(installation)
    toni = await _toni(installation)
    user = await _sign_in(installation, admin_emails=[listed], **asserted)
    assert (user.email, user.system_role) == expected
    assert await _kept(installation, toni) == (expected[1], {"provider"} if expected[1] == "admin" else set())


@pytest.mark.parametrize("listed", [TONI, NEW])
async def test_an_address_somebody_else_takes_at_the_last_moment_is_not_looked_up(installation, monkeypatch, listed):
    await _ana(installation)
    toni, write = await _toni(installation), installation.provider.record_sign_in

    async def first_casey(user, **values):
        monkeypatch.setattr(installation.provider, "record_sign_in", write)
        await installation.provider.create_user(NEW, PASSWORD)
        return await write(user, **values)

    monkeypatch.setattr(installation.provider, "record_sign_in", first_casey)
    user = await _sign_in(installation, email=NEW, admin_emails=[listed])
    expected = "admin" if listed == TONI else "user"
    assert (user.email, user.system_role) == (TONI, expected)
    assert await _kept(installation, toni) == (expected, {"provider"} if expected == "admin" else set())


@pytest.mark.parametrize("says", ["admin", "user"])
@pytest.mark.parametrize("made", [True, False])
async def test_a_claim_overrules_what_was_pressed_here(installation, made, says):
    ana, toni = await _ana(installation), await _toni(installation)
    if made:
        await _change(installation, toni, ana, make=True)
    user = await _sign_in(installation, groups=["boss" if says == "admin" else "staff"], **CLAIM)
    assert user.system_role == says
    assert await _kept(installation, toni) == ((says, {"provider", "here"} if made else {"provider"}) if says == "admin" else (says, set()))


@pytest.mark.parametrize("ready", [True, False], ids=["open", "closed"])
async def test_what_a_claim_changed_is_recorded_once_as_the_operator_s(installation, monkeypatch, ready):
    ana, toni = await _ana(installation), await _toni(installation)
    await _change(installation, toni, ana, make=True)
    monkeypatch.setattr(people_page, "ADMINISTRATORS_READY", ready)
    for says in ("staff", "staff", "boss", "boss"):
        await _sign_in(installation, groups=[says], **CLAIM)
    by_the_claim = [(ENDED, "operator", None, ISSUER, "sub-toni"), (MADE, "operator", None, ISSUER, "sub-toni")] if ready else []
    assert sorted(await _acts(installation), key=str) == sorted([(MADE, "administrator", ana, ISSUER, "sub-toni"), *by_the_claim], key=str)


async def test_a_claim_leaves_the_last_administrator_the_role_and_who_gave_it(installation, caplog):
    ana, toni = await _ana(installation), await _toni(installation)
    await _change(installation, toni, ana, make=True)
    await installation.users.disable_identity(LOCAL_ACCOUNT_ISSUER, ana, actor=OPERATOR)
    before = await _acts(installation)
    with caplog.at_level(logging.WARNING):
        assert (await _sign_in(installation, groups=["staff"], **CLAIM)).system_role == "admin"
    assert "it is the last administrator here" in caplog.text
    assert await _kept(installation, toni) == ("admin", {"here"}) and await _acts(installation) == before


@pytest.mark.parametrize("configured", [{"groups": ["boss"], **CLAIM}, {"admin_emails": [TONI]}], ids=["claim", "list"])
async def test_a_sign_in_that_finds_the_account_just_created_still_gives_the_role(installation, monkeypatch, configured):
    """Another request created it meanwhile, as an ordinary user."""
    await _ana(installation)
    create = installation.provider.create_oauth_user

    async def second(**values):
        monkeypatch.setattr(installation.provider, "create_oauth_user", create)
        await create(**{**values, "system_role": "user"})
        return await create(**values)

    monkeypatch.setattr(installation.provider, "create_oauth_user", second)
    user = await _sign_in(installation, **configured)
    assert user.system_role == "admin" and await _kept(installation, str(user.id)) == ("admin", {"provider"})


@pytest.mark.parametrize("listed", [[TONI], [OTHER], []], ids=["names toni", "names kim", "no entry"])
async def test_the_account_after_a_deleted_one_does_not_inherit_a_role_given_here(installation, listed):
    ana, old = await _ana(installation), await _toni(installation)
    await _change(installation, old, ana, make=True)
    await installation.write("UPDATE users SET released_at = created_at, email_released_from = email, email = 'released@released.example' WHERE id = :old", old=old)
    new = (await let_in_again(installation.users, old, actor=OPERATOR)).account_id
    assert await _kept(installation, new) == ("user", set())
    expected = "admin" if listed == [TONI] else "user"
    user = await _sign_in(installation, admin_emails=listed)
    assert (str(user.id), user.system_role) == (new, expected)
    assert await _kept(installation, new) == (expected, {"provider"} if listed == [TONI] else set())


#: How somebody comes in who is not on any list, and what the company said of the role: nothing, or that they have none.
WAYS_IN = {
    "no list": {},
    "a list that names others": {"admin_emails": [OTHER]},
    "a new address, no list": {"email": NEW},
    "a private address": {"email": "toni@elsewhere.example", "allowed_email_domains": ["example.com"]},
    "an address that is not verified": {"email": NEW, "verified": False, "admin_emails": [NEW]},
}


@pytest.mark.parametrize("ready", [True, False], ids=["open", "closed"])
@pytest.mark.parametrize("way", WAYS_IN)
async def test_a_sign_in_never_turns_the_stored_role_into_the_company_s(installation, monkeypatch, way, ready):
    ana, toni = await _ana(installation), await _toni(installation)
    await _change(installation, toni, ana, make=True)
    monkeypatch.setattr(people_page, "ADMINISTRATORS_READY", ready)
    for _again in range(2):
        assert (await _sign_in(installation, **WAYS_IN[way])).system_role == "admin"
    assert await _kept(installation, toni) == ("admin", {"here"})
    assert await _change(installation, toni, ana, make=False), "a company source would forbid this"
    assert await _kept(installation, toni) == ("user", set())


@pytest.mark.parametrize("ready", [True, False], ids=["open", "closed"])
@pytest.mark.parametrize("way", WAYS_IN)
async def test_a_sign_in_that_read_the_role_before_it_was_taken_back_does_not_write_it_again(installation, monkeypatch, way, ready):
    ana, toni, write = await _ana(installation), await _toni(installation), installation.provider.record_sign_in
    await _change(installation, toni, ana, make=True)
    monkeypatch.setattr(people_page, "ADMINISTRATORS_READY", ready)

    async def once_taken_back(user, **values):
        assert await _change(installation, toni, ana, make=False)
        return await write(user, **values)

    monkeypatch.setattr(installation.provider, "record_sign_in", once_taken_back)
    assert (await _sign_in(installation, **WAYS_IN[way])).system_role == "user"
    assert await _kept(installation, toni) == ("user", set())


async def test_a_list_that_changed_after_the_role_was_taken_back_gives_it_again(installation):
    ana, toni = await _ana(installation), await _toni(installation)
    await _change(installation, toni, ana, make=True)
    await _change(installation, toni, ana, make=False)
    for listed, expected in (([OTHER], ("user", set())), ([OTHER, TONI], ("admin", {"provider"})), ([OTHER], ("user", set()))):
        await _sign_in(installation, admin_emails=listed)
        assert await _kept(installation, toni) == expected


@pytest.mark.parametrize("meanwhile", ["limited", "lifted"])
async def test_a_claim_is_stored_as_it_was_said_under_the_limit_there_is_then(installation, monkeypatch, meanwhile):
    await _ana(installation)
    toni, write = await _toni(installation), installation.provider.record_sign_in
    if meanwhile == "lifted":
        await installation.users.limit_role(ISSUER, "sub-toni", "user")

    async def after_the_operator(user, **values):
        await (installation.users.limit_role(ISSUER, "sub-toni", "user") if meanwhile == "limited" else installation.users.lift_role_limit(ISSUER, "sub-toni"))
        return await write(user, **values)

    monkeypatch.setattr(installation.provider, "record_sign_in", after_the_operator)
    await _sign_in(installation, groups=["boss"], **CLAIM)
    assert await _kept(installation, toni) == (("user", set()) if meanwhile == "limited" else ("admin", {"provider"}))


async def test_signing_in_with_a_password_leaves_the_role_and_where_it_comes_from(installation):
    ana, bo = await _ana(installation), str((await installation.provider.create_user("bo@example.com", PASSWORD)).id)
    await installation.write("UPDATE users SET last_sign_in_at = created_at")
    await _change(installation, bo, ana, make=True)
    read = await installation.provider.get_user(bo)
    assert await installation.provider.record_local_sign_in(read)
    assert await _kept(installation, bo) == ("admin", {"here"})
    await _change(installation, bo, ana, make=False)
    await installation.provider.record_local_sign_in(read)
    assert await _kept(installation, bo) == ("user", set())


@pytest.mark.parametrize("made", [True, False])
async def test_when_nothing_can_be_stored_only_whom_the_list_ends_stays_out(installation, made):
    ana, toni = await _ana(installation), await _toni(installation)
    if made:
        await _change(installation, toni, ana, make=True)
    await _sign_in(installation, admin_emails=[TONI])
    before = await _kept(installation, toni)
    with installation.failing("UPDATE users") as met:
        if made:
            assert (await _sign_in(installation, admin_emails=[OTHER])).system_role == "admin"
        else:
            with pytest.raises(HTTPException) as refused:
                await _sign_in(installation, admin_emails=[OTHER])
            assert refused.value.status_code == 503
        assert (await _sign_in(installation, admin_emails=[TONI])).system_role == "admin"
    assert met and await _kept(installation, toni) == before


async def test_a_change_that_can_t_be_recorded_is_not_made(installation):
    await _ana(installation)
    toni = await _toni(installation)
    with installation.failing("INSERT INTO account_acts"):
        assert (await _sign_in(installation, admin_emails=[TONI])).system_role == "user"
    assert await _kept(installation, toni) == ("user", set())


@pytest.mark.usefixtures("patient_doors")
async def test_a_sign_in_beside_taking_the_role_back(installation):
    ana, toni = await _ana(installation), await _toni(installation)
    for turn in range(50):
        listed = [TONI] if turn % 2 else [OTHER]
        await _change(installation, toni, ana, make=True)
        first, then = _sign_in(installation, admin_emails=listed), _change(installation, toni, ana, make=False)
        answers = await asyncio.gather(*((first, then) if turn % 4 < 2 else (then, first)), return_exceptions=True)
        refused = [answer for answer in answers if isinstance(answer, Exception)]
        assert all(isinstance(answer, administrators.AdministratorRefused) and answer.code == "set_by_provider" for answer in refused), refused
        assert await _kept(installation, toni) == (("admin", {"provider", "here"} if refused else {"provider"}) if turn % 2 else ("user", set()))
        await _sign_in(installation, admin_emails=[OTHER])
        if refused:
            await _change(installation, toni, ana, make=False)
        assert await _kept(installation, toni) == ("user", set())


@pytest.mark.usefixtures("patient_doors")
async def test_a_sign_in_beside_a_limit(installation):
    await _ana(installation)
    toni = await _toni(installation)
    for turn in range(50):
        first, then = _sign_in(installation, admin_emails=[TONI]), installation.users.limit_role(ISSUER, "sub-toni", "user")
        answers = await asyncio.gather(*((first, then) if turn % 2 else (then, first)), return_exceptions=True)
        assert not [answer for answer in answers if isinstance(answer, Exception)], answers
        assert await _kept(installation, toni) == ("user", set())
        assert await installation.users.lift_role_limit(ISSUER, "sub-toni")
        assert await _kept(installation, toni) == ("user", set())


async def test_a_limit_is_recorded_as_the_operator_s_and_the_list_gives_the_role_again_after_it(installation):
    ana, toni = await _ana(installation), await _toni(installation)
    await _change(installation, toni, ana, make=True)
    await _sign_in(installation, admin_emails=[TONI])
    for _again in range(2):
        await installation.users.limit_role(ISSUER, "sub-toni", "user")
        assert (await _sign_in(installation, admin_emails=[TONI])).system_role == "user"
    await installation.users.lift_role_limit(ISSUER, "sub-toni")
    assert await _kept(installation, toni) == ("user", set())
    assert sorted(await _acts(installation), key=str) == sorted([(MADE, "administrator", ana, ISSUER, "sub-toni"), (ENDED, "operator", None, ISSUER, "sub-toni")], key=str)
    await _sign_in(installation, admin_emails=[TONI])
    assert await _kept(installation, toni) == ("admin", {"provider"}), "what was decided here does not come back"


async def test_until_it_is_opened_only_a_new_address_is_looked_up(installation, monkeypatch):
    ana, toni = await _ana(installation), await _toni(installation)
    await _change(installation, toni, ana, make=True)
    before = await _acts(installation)
    monkeypatch.setattr(people_page, "ADMINISTRATORS_READY", False)
    for listed in ([TONI], [OTHER], []):
        assert (await _sign_in(installation, admin_emails=listed)).system_role == "admin"
        assert await _kept(installation, toni) == ("admin", {"here"}), "the stored role is not taken for the list's word"
    await installation.write("DELETE FROM administrator_sources WHERE account_id = :toni", toni=toni)
    assert (await _sign_in(installation, admin_emails=[OTHER])).system_role == "admin"
    assert (await _sign_in(installation, email=NEW, admin_emails=[])).system_role == "user"
    assert (await _sign_in(installation, email=NEW, admin_emails=[NEW])).system_role == "user"
    assert (await _sign_in(installation, email=TONI, admin_emails=[TONI])).system_role == "admin"
    await installation.users.limit_role(ISSUER, "sub-toni", "user")
    assert await _acts(installation) == before


async def test_the_command_that_lifts_a_limit_says_what_gives_the_role_again(monkeypatch):
    assert "made one again" in accounts.AccountsCommand._lift_note()
    monkeypatch.setattr(people_page, "ADMINISTRATORS_READY", False)
    assert accounts.AccountsCommand._lift_note().endswith("only a sign-in that changes the account's address")
