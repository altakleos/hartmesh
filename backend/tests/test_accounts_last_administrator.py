"""The last administrator who can sign in here stays one, whoever would take that away."""

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from support.account_installation import ISSUER, PASSWORD, set_up, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway.auth import account_acts, account_rules, accounts, local_accounts, password_links
from app.gateway.auth.accounts import AccountsCommand, CommandError
from app.gateway.auth.models import User

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def _administrator(name, provider="sso", **values):
    values = {"system_role": "admin", "oauth_provider": provider, "oauth_id": f"sub-{name}", "oauth_issuer": ISSUER, **values}
    return User(email=f"{name}@example.com", **values)


async def _add(installation, name, **values):
    return await installation.users.create_user(_administrator(name, **values))


async def _run(installation, command, name, **options):
    return await AccountsCommand(installation.users, tokens=None, schedules=None, wait_seconds=0).run(command, issuer=ISSUER, subject=f"sub-{name}", **options)


async def _facts(installation):
    return [await installation.rows(table) for table in ("users", "disabled_identities", "role_limits", "account_acts")]


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["disable", "limit-role"])
async def test_a_command_stops_at_the_last_one_and_changes_nothing(installation, command):
    await _add(installation, "ana")
    await _add(installation, "bo")
    assert (await _run(installation, command, "ana"))["returncode"] == 0, "bo is still there"
    before = await _facts(installation)
    with pytest.raises(CommandError) as refused:
        await _run(installation, command, "bo")
    assert str(refused.value) == "last_administrator" and "--allow-no-administrator" in refused.value.note
    assert await _facts(installation) == before
    sessions = (await installation.users.get_user_by_email("bo@example.com")).token_version
    done = await _run(installation, command, "bo", allow_no_administrator=True)
    assert done["returncode"] == 0 and done["verdict"] in ("disabled", "limited")
    bo = await installation.users.get_user_by_email("bo@example.com")
    assert bo.token_version > sessions and (bo.disabled_at is not None if command == "disable" else bo.system_role == "user")


@pytest.mark.asyncio
async def test_a_command_for_everybody_leaves_one_and_says_so(installation):
    for name in ("ana", "bo", "cy"):
        await _add(installation, name)
    for command, off in (("disable", "disabled"), ("limit-role", "limited")):
        everybody = AccountsCommand(installation.users, tokens=None, schedules=None, wait_seconds=0)
        document = await everybody.run(command, issuer=ISSUER, subjects=["sub-ana", "sub-bo", "sub-cy"])
        assert document["returncode"] == 1 and document["totals"]["subjects_refused"] == ["sub-cy"]
        last = document["identities"][-1]
        assert (last["error"], last["verdict"], last["returncode"]) == ("last_administrator", "refused", 1) and last["note"]
        assert document["totals"]["verdicts"][off] == 2


@pytest.mark.asyncio
async def test_who_is_off_is_limited_only_with_the_flag_while_nobody_else_could_administer(installation):
    await _add(installation, "ana")
    await _add(installation, "bo")
    await _run(installation, "disable", "ana")
    assert (await _run(installation, "limit-role", "ana"))["verdict"] == "limited", "bo is still there"
    await _run(installation, "disable", "bo", allow_no_administrator=True)
    before = await _facts(installation)
    with pytest.raises(CommandError, match="^last_administrator$"):
        await _run(installation, "limit-role", "bo")
    assert await _facts(installation) == before
    assert (await _run(installation, "limit-role", "bo", allow_no_administrator=True))["verdict"] == "limited"
    assert (await _run(installation, "limit-role", "bo"))["returncode"] == 0, "the same limit again takes nothing more"


@pytest.mark.asyncio
async def test_the_seat_of_somebody_already_off_is_released_only_with_the_flag_when_no_administrator_is_left(installation):
    await _add(installation, "ana")
    await _add(installation, "bo")
    await _run(installation, "disable", "ana")
    assert (await _run(installation, "release-seat", "ana"))["released"]
    await _run(installation, "disable", "bo", allow_no_administrator=True)
    before = await _facts(installation)
    with pytest.raises(CommandError, match="^last_administrator$"):
        await _run(installation, "release-seat", "bo")
    assert await _facts(installation) == before
    assert (await _run(installation, "release-seat", "bo", allow_no_administrator=True))["released"]
    assert (await _run(installation, "release-seat", "bo"))["released"], "a repeated release only finishes the clean-up"


UNABLE = {
    "off": lambda users, other: users.disable_identity(ISSUER, other.oauth_id, actor=account_acts.OPERATOR),
    "limited": lambda users, other: users.limit_role(ISSUER, other.oauth_id, "user"),
    "waiting for a password": lambda users, other: users.replace_password(str(other.id), "x", needs_setup=True),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("why", UNABLE)
async def test_an_administrator_who_could_not_act_is_no_other_administrator(installation, why):
    await _add(installation, "ana")
    await UNABLE[why](installation.users, await _add(installation, "bo"))
    with pytest.raises(CommandError, match="^last_administrator$"):
        await _run(installation, "disable", "ana")


@pytest.mark.asyncio
async def test_an_administrator_who_has_yet_to_choose_a_password_with_a_link_does_not_count(installation):
    ana = await _add(installation, "ana")
    lou = await installation.provider.create_user("lou@example.com", PASSWORD, system_role="admin")
    async with installation.sf() as session, session.begin():
        key = (await password_links.make(session, str(lou.id), kind="new", actor=account_acts.OPERATOR, today=datetime.now(UTC).date())).key
        assert [row.id for row in await account_rules.able_administrators(session)] == [str(ana.id)]
    before = await _facts(installation)
    for command in ("disable", "limit-role"):
        with pytest.raises(CommandError, match="^last_administrator$"):
            await _run(installation, command, "ana")
    assert await _facts(installation) == before
    await _run(installation, "disable", "ana", allow_no_administrator=True)
    before = await _facts(installation)
    with pytest.raises(CommandError, match="^last_administrator$"):
        await _run(installation, "release-seat", "ana")
    with pytest.raises(account_rules.LastAdministrator):
        await installation.users.disable_identity(*account_acts.local_identity(lou.id), actor=account_acts.OPERATOR)
    assert await _facts(installation) == before
    assert await password_links.choose(installation.users, key, PASSWORD)
    assert (await _run(installation, "release-seat", "ana"))["released"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ways", "alone"),
    [
        (account_rules.SignInWays(passwords=False, providers={"sso": ISSUER}), "a password that is not used here"),
        (account_rules.SignInWays(passwords=True, providers={"sso": ISSUER + "/"}), None),
        (account_rules.SignInWays(passwords=True, providers={"other": ISSUER}), "a provider that is not configured here"),
        (account_rules.SignInWays(passwords=True, providers={"sso": "https://elsewhere.example"}), "another issuer"),
    ],
)
async def test_only_who_can_sign_in_here_counts(installation, monkeypatch, ways, alone):
    company = await _add(installation, "ana")
    local = await installation.provider.create_user("lou@example.com", PASSWORD, system_role="admin")
    monkeypatch.setattr(account_rules, "sign_in_ways", lambda: ways)
    if alone == "a password that is not used here":
        last, other = (ISSUER, company.oauth_id), (account_acts.local_identity(local.id))
    else:
        last, other = (account_acts.local_identity(local.id)), (ISSUER, company.oauth_id)
    if alone is not None:
        with pytest.raises(account_rules.LastAdministrator):
            await installation.users.disable_identity(*last, actor=account_acts.OPERATOR)
        assert await installation.users.disable_identity(*other, actor=account_acts.OPERATOR), "who could not act anyway may go"
    else:
        assert await installation.users.disable_identity(*other, actor=account_acts.OPERATOR)


@pytest.mark.asyncio
async def test_a_person_who_is_both_administrators_and_one_who_is_none(installation):
    await _add(installation, "ana")
    await installation.users.create_user(_administrator("ana", provider="other").model_copy(update={"email": "ana.two@example.com"}))
    with pytest.raises(account_rules.LastAdministrator):
        await installation.users.disable_identity(ISSUER, "sub-ana", actor=account_acts.OPERATOR)
    await _add(installation, "dee", system_role="user")
    for subject in ("sub-dee", "sub-nobody-yet"):
        assert await installation.users.disable_identity(ISSUER, subject, actor=account_acts.OPERATOR)
        assert (await installation.users.limit_role(ISSUER, subject, "user"))[0]


@pytest.mark.asyncio
async def test_a_sign_in_whose_claim_says_less_keeps_the_last_administrator_until_there_is_another(installation, caplog):
    ana = await _add(installation, "ana")
    for _ in range(2):
        await installation.users.record_sign_in(str(ana.id), system_role="user", oauth_issuer=ISSUER, last_sign_in_at=NOW)
    kept = await installation.users.get_user_by_id(str(ana.id))
    assert (kept.system_role, kept.last_sign_in_at) == ("admin", NOW), "the sign-in itself is recorded as always"
    assert "ana@example.com" not in caplog.text and "last administrator" in caplog.text
    await _add(installation, "bo")
    await installation.users.record_sign_in(str(ana.id), system_role="user", oauth_issuer=ISSUER, last_sign_in_at=NOW)
    assert (await installation.users.get_user_by_id(str(ana.id))).system_role == "user"


@pytest.mark.asyncio
async def test_the_page_hears_the_role_the_sign_in_really_left(installation):
    from app.gateway.auth.oidc import OIDCIdentity
    from app.gateway.auth.user_provisioning import get_or_provision_oidc_user
    from deerflow.config.auth_config import OIDCProviderConfig

    ana = await _add(installation, "ana")
    config = OIDCProviderConfig(display_name="Company", issuer=ISSUER, client_id="x", access_claim="groups", access_values=["admins", "staff"], access_roles={"admins": "admin", "staff": "user"})
    identity = OIDCIdentity(provider="sso", subject=ana.oauth_id, email=ana.email, email_verified=True, name=None, claims={}, id_token_claims={"groups": ["staff"]}, userinfo_claims={})
    assert (await get_or_provision_oidc_user("sso", config, identity, installation.provider))["user"].system_role == "admin"
    await _add(installation, "bo")
    assert (await get_or_provision_oidc_user("sso", config, identity, installation.provider))["user"].system_role == "user"


@pytest.mark.asyncio
async def test_the_only_administrator_stays_while_a_reset_password_waits_for_them(installation):
    """``reset_admin`` leaves the only one with a set-up to finish; nobody else is left all the same."""
    ana, bo = [await installation.provider.create_user(f"{name}@example.com", PASSWORD, system_role="admin", needs_setup=True) for name in ("ana", "bo")]
    command = AccountsCommand(installation.users, tokens=None, schedules=None, wait_seconds=0)
    assert (await command.run("disable", email=ana.email))["returncode"] == 0, "bo waits too, and can still become able"
    before = await _facts(installation)
    with pytest.raises(CommandError, match="^last_administrator$"):
        await command.run("disable", email=bo.email)
    assert await _facts(installation) == before
    assert (await command.run("disable", email=bo.email, allow_no_administrator=True))["returncode"] == 0


@pytest.mark.asyncio
async def test_nobody_turns_off_themselves(installation):
    ana = await _add(installation, "ana")
    await _add(installation, "bo")
    before = await _facts(installation)
    with pytest.raises(account_rules.OwnAccount):
        await installation.users.disable_identity(ISSUER, "sub-ana", actor=account_acts.administrator(ana.id))
    assert await _facts(installation) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["turned off", "limited", "signed out everywhere"])
async def test_an_administrator_who_lost_the_right_a_moment_ago_adds_nobody(installation, monkeypatch, change):
    """The request was let in while they still had it; the transaction asks again."""
    provider = installation.provider
    async with installation.browser() as browser:
        await set_up(browser)
        owner = await installation.users.get_user_by_email("owner@example.com")
        await provider.create_user("other@example.com", PASSWORD, system_role="admin")
        add = local_accounts.add_with_link

        async def meanwhile(*args, **values):
            if change == "turned off":
                await installation.users.disable_identity(*account_acts.local_identity(owner.id), actor=account_acts.OPERATOR)
            elif change == "limited":
                await installation.write("UPDATE users SET system_role = 'user' WHERE id = :id", id=str(owner.id))
            else:
                await installation.users.end_sessions(str(owner.id))
            return await add(*args, **values)

        monkeypatch.setattr(local_accounts, "add_with_link", meanwhile)
        await browser.get("/api/v1/auth/me")
        answer = await browser.post("/api/v1/auth/users", json={"email": "new@example.com", "today": str(datetime.now(UTC).date())}, headers={"X-CSRF-Token": browser.cookies["csrf_token"]})
    assert answer.status_code == (403 if change == "limited" else 401), answer.text
    assert await installation.users.get_user_by_email("new@example.com") is None


@pytest.mark.asyncio
async def test_a_token_and_a_person_without_the_role_are_no_acting_administrator(installation):
    async with installation.browser() as browser:
        await set_up(browser)
        await installation.provider.create_user("dee@example.com", PASSWORD)
        cookies = {"owner": dict(browser.cookies)}
        await sign_in(browser, "dee@example.com")
        cookies["dee"] = dict(browser.cookies)
    for who, source, code in (("owner", "session", None), ("owner", "pat", 403), ("dee", "session", 403), (None, "session", 401)):
        request = SimpleNamespace(cookies=cookies.get(who, {}), state=SimpleNamespace(auth_source=source), scope={"path": "/api/v1/auth/users"}, url=SimpleNamespace(path="/api/v1/auth/users"))
        async with installation.sf() as session:
            if code is None:
                assert (await account_rules.require_acting_administrator(request, session)).email == "owner@example.com"
            else:
                with pytest.raises(HTTPException) as refused:
                    await account_rules.require_acting_administrator(request, session)
                assert refused.value.status_code == code


@pytest.mark.parametrize("command", ["enable", "list", "end-sessions", "lift-role-limit", "release-email"])
def test_the_flag_belongs_to_what_can_take_an_administrator_away(capsys, command):
    assert accounts.main([command, "--email", "ana@example.com", "--allow-no-administrator"]) == 1
    assert "--allow-no-administrator belongs to" in json.loads(capsys.readouterr().out)["error"]


@pytest.mark.parametrize("command", ["disable", "limit-role", "release-seat"])
def test_the_command_line_answers_with_the_word_and_exit_1(monkeypatch, capsys, command):
    given = {}

    async def refuse(_command, **values):
        given.update(values)
        raise accounts.LastAdministratorStays()

    monkeypatch.setattr(accounts, "_run", refuse)
    assert accounts.main([command, "--email", "ana@example.com"]) == 1
    answer = json.loads(capsys.readouterr().out)
    assert (answer["command"], answer["error"], given["allow_no_administrator"]) == (command, "last_administrator", False) and answer["note"]
    accounts.main([command, "--email", "ana@example.com", "--allow-no-administrator"])
    assert given["allow_no_administrator"] is True
