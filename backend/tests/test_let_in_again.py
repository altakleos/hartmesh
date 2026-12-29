"""The sign-in of a deleted company account opens another account, once an administrator says so."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from support.account_installation import ISSUER, PASSWORD
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from support.account_installation import patient_doors as patient_doors

from app.gateway.account_data.delete import delete_account
from app.gateway.account_data.let_in import Refused, let_in_again
from app.gateway.account_data.register import Gone
from app.gateway.account_data.selection import statements
from app.gateway.auth import account_acts, account_rules, account_work, password_links
from app.gateway.auth.accounts import AccountsCommand, CommandError, released_email_for
from app.gateway.auth.models import User
from app.gateway.auth.oidc import OIDCIdentity
from app.gateway.auth.repositories.sqlite import ReleasedAccount
from app.gateway.auth.user_provisioning import get_or_provision_oidc_user
from deerflow.agent_instances import ownership
from deerflow.agent_instances.contract import DefinitionSnapshot
from deerflow.config.auth_config import OIDCProviderConfig
from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceRow
from deerflow.persistence.scheduled_task_details import NewTaskDetails, ScheduledTaskDetailsRepository
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import SYNTH_CONTEXT_MODE
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.user.access import given_up_subject

ADDRESS, SUBJECT, IDENTITY = "toni@example.com", "sub-toni", (ISSUER, "sub-toni")
CASEY = account_acts.administrator("casey")


def _config(**values):
    return OIDCProviderConfig(display_name="Company", issuer=ISSUER, client_id="client", client_secret="FAKE-CREDENTIAL-SENTINEL-NOT-A-KEY", **values)


async def _sign_in(installation, *, email=ADDRESS, provider="sso", verified=True, claims=None, subject=SUBJECT, **config):
    claims = claims or {}
    said = OIDCIdentity(provider=provider, subject=subject, email=email, email_verified=verified, name="Toni Example", claims=claims, id_token_claims=claims, userinfo_claims={})
    return (await get_or_provision_oidc_user(provider, _config(**config), said, installation.provider))["user"]


def _command(installation):
    return AccountsCommand(installation.users, tokens=None, schedules=None, wait_seconds=0)


async def _delete(installation, account_id):
    command = _command(installation)
    for act in ("disable", "release-seat"):
        assert "error" not in await command.run(act, account_id=str(account_id)), act


async def _deleted(installation, **sign_in):
    account = await _sign_in(installation, **sign_in)
    await _delete(installation, account.id)
    return str(account.id)


def _let_in(installation, account_id, *, act_id=None, admit=None):
    asked = account_acts.Asked(act_id, str(account_id)) if act_id else None
    return let_in_again(installation.users, str(account_id), actor=CASEY, admit=admit, asked=asked)


async def _link_for(installation, account_id, kind=password_links.NEW):
    async with installation.sf.begin() as session:
        return await password_links.make(session, account_id, kind=kind, actor=CASEY, today=datetime.now(UTC).date())


async def _refused(work):
    with pytest.raises((Refused, HTTPException)) as refused:
        await work
    return refused.value.code if isinstance(refused.value, Refused) else getattr(refused.value, "redirect_code", None) or refused.value.status_code


async def _row(installation, account_id):
    return next(row for row in await installation.rows("users") if row["id"] == str(account_id))


async def _refusals(installation):
    return {(row["issuer"], row["subject"]) for row in await installation.rows("disabled_identities")}


async def _everything(installation):
    return [sorted(map(str, await installation.rows(table))) for table in ("users", "disabled_identities", "account_acts", "account_work")]


@pytest.mark.asyncio
async def test_the_sign_in_opens_the_new_account_and_the_deleted_row_stays_as_it_was(installation):
    old = await _deleted(installation)
    await installation.write("UPDATE users SET released_name = 'Toni Example'")
    assert await _refused(_sign_in(installation)) == "sso_access_off"

    done = await _let_in(installation, old)

    assert done.acted and done.account_id != old
    new = await _row(installation, done.account_id)
    assert (new["oauth_provider"], new["oauth_id"], new["oauth_issuer"], new["email"], new["system_role"]) == ("sso", SUBJECT, ISSUER, ADDRESS, "user")
    assert new["sign_ins_recorded"] and new["last_sign_in_at"] is None and new["released_at"] is None and new["password_hash"] is None
    assert (new["display_name"], new["display_name_search"]) == ("Toni Example", "toni example"), "as the list of the deleted named them"
    before = await _row(installation, old)
    assert before["oauth_id"] == given_up_subject(old) == f"released:{old}"
    assert before["released_at"] is not None and before["email"] == released_email_for(old)
    assert (before["released_name"], before["email_released_from"]) == (None, None)
    assert await _refusals(installation) == {(ISSUER, f"released:{old}")}
    assert await installation.users.count_seated_users() == 1
    # The person comes in to the new one.
    assert str((await _sign_in(installation)).id) == done.account_id


@pytest.mark.asyncio
async def test_the_old_account_is_still_off_and_released_for_whoever_reads_it(installation):
    old = await _deleted(installation)
    done = await _let_in(installation, old)
    users, command = installation.users, _command(installation)

    stored = await users.get_user_by_id(old)
    assert stored.disabled_at is not None and stored.released_at is not None
    assert await users.list_refused_user_ids() == {old}
    assert not await account_work.still_off(users.sessions, [done.account_id]) and await account_work.still_off(users.sessions, [old])
    with pytest.raises(ReleasedAccount):
        await users.record_sign_in(old, system_role="user", oauth_issuer=ISSUER, last_sign_in_at=stored.released_at, email=ADDRESS)
    assert (await command.run("enable", account_id=old))["error"] == "released"
    said = await command.run("release-email", account_id=old)
    assert (said["verdict"], said["released"], said["note"]) == ("already_released", None, "this account gave up its address already; which one is no longer recorded")
    assert await _refused(_sign_in(installation, subject=f"released:{old}")) == "sso_access_off"
    # It has no password, and is not mistaken for an account that has one.
    with pytest.raises(CommandError):
        await command.run("disable", email=ADDRESS.replace("toni", "nobody"))
    assert (await users.get_user_by_identity(*IDENTITY)).id == (await users.get_user_by_id(done.account_id)).id

    listed = {row["id"]: row for row in (await command.run("list"))["accounts"]}
    assert [row["id"] for row in listed.values() if row["subject"] == SUBJECT] == [done.account_id]
    assert (listed[old]["released"], listed[old]["released_from"], listed[old]["disabled"]) == (True, None, True)
    assert (listed[done.account_id]["released"], listed[done.account_id]["disabled"]) == (False, False)
    assert (await command.run("list"))["disabled_without_account"] == []


@pytest.mark.asyncio
async def test_it_is_recorded_for_both_accounts_with_who_did_it(installation):
    old = await _deleted(installation)
    act_id = str(uuid4())
    done = await _let_in(installation, old, act_id=act_id)

    acts = {row["account_id"]: row for row in await installation.rows("account_acts") if row["act"] == "let_in"}
    assert set(acts) == {old, done.account_id} and acts[old]["id"] == act_id != acts[done.account_id]["id"]
    assert {(row["actor_kind"], row["actor_id"], row["issuer"], row["subject"], row["at"]) for row in acts.values()} == {("administrator", "casey", *IDENTITY, acts[old]["at"])}


@pytest.mark.asyncio
async def test_without_a_free_seat_nothing_changes(installation):
    old = await _deleted(installation)
    await installation.users.create_user(User(email="casey@example.com", password_hash="x"))

    async def one(_session):
        return 1

    installation.users.seats_allowed = one
    before = await _everything(installation)
    assert await _refused(_let_in(installation, old)) == "no_seat"
    assert await _everything(installation) == before


@pytest.mark.asyncio
async def test_an_address_in_use_is_refused(installation):
    old = await _deleted(installation)
    await installation.users.create_user(User(email=ADDRESS, password_hash="x"))
    before = await _everything(installation)
    assert await _refused(_let_in(installation, old)) == "address_taken"
    assert await _everything(installation) == before


@pytest.mark.asyncio
async def test_neither_account_has_a_link_to_choose_a_password(installation):
    old = await _deleted(installation)
    new = (await _let_in(installation, old)).account_id
    before = await _everything(installation)
    for account, why in ((old, "not_found"), (new, "company_account")):
        with pytest.raises(password_links.LinkRefused) as refused:
            await _link_for(installation, account)
        assert refused.value.code == why
    assert await _everything(installation) == before and await installation.rows("password_links") == []
    async with installation.sf() as session:
        assert await password_links.standing(session) == {}, "without a password, and yet nobody waits for a link"


@pytest.mark.asyncio
async def test_who_waits_with_a_link_keeps_the_address_and_the_link(installation):
    old = await _deleted(installation)
    waiting = str((await installation.users.create_user(User(email=ADDRESS))).id)
    key = (await _link_for(installation, waiting, kind=password_links.FIRST)).key
    before = [await _everything(installation), await installation.rows("password_links")]
    assert await _refused(_let_in(installation, old)) == "address_taken"
    assert [await _everything(installation), await installation.rows("password_links")] == before
    async with installation.sf() as session:
        assert (await password_links.find(session, key)).address == ADDRESS

    # Changed to it at the company, before the first sign-in: they are told of an account with a password to come.
    await installation.write("UPDATE users SET email = 'before@example.com' WHERE id = :id", id=waiting)
    new = (await _let_in(installation, old)).account_id
    await installation.write("UPDATE users SET email = 'other@example.com' WHERE id = :id", id=new)
    await installation.write("UPDATE users SET email = :address WHERE id = :id", address=ADDRESS, id=waiting)
    assert await _refused(_sign_in(installation)) == 409
    assert (await _row(installation, new))["last_sign_in_at"] is None


@pytest.mark.asyncio
async def test_deleted_again_before_the_first_sign_in(installation):
    first = await _deleted(installation)
    second = (await _let_in(installation, first)).account_id
    await _delete(installation, second)

    assert await _refused(_sign_in(installation)) == "sso_access_off"
    assert [row["id"] for row in await installation.rows("users") if row["released_at"] and row["oauth_id"] != given_up_subject(row["id"])] == [second]
    assert await _refused(_let_in(installation, first)) == "not_found"

    third = (await _let_in(installation, second)).account_id
    assert str((await _sign_in(installation)).id) == third
    assert await installation.users.list_refused_user_ids() == {first, second}


@pytest.mark.asyncio
async def test_removing_what_is_left_once_more_does_not_touch_the_new_account(installation):
    old = await _deleted(installation)
    new = (await _let_in(installation, old)).account_id
    before = await _row(installation, new), await _refusals(installation)
    assert (await delete_account(installation.users, old, actor=account_acts.OPERATOR, again=True)).acted
    assert (await _row(installation, new), await _refusals(installation)) == before
    row = await _row(installation, old)
    assert (row["email_released_from"], row["released_name"]) == (None, None), "not among the deleted a second time"
    assert str((await _sign_in(installation)).id) == new


@pytest.mark.asyncio
async def test_only_a_deleted_company_account_can_be_let_in(installation):
    on = await _sign_in(installation)
    local = await installation.provider.create_user("casey@example.com", PASSWORD)
    await _delete(installation, local.id)
    for account_id in (on.id, local.id, uuid4()):
        assert await _refused(_let_in(installation, account_id)) == "not_found"


@pytest.mark.asyncio
async def test_twice_at_once_makes_one_account(installation):
    old = await _deleted(installation)
    outcomes = await asyncio.gather(*(_let_in(installation, old, act_id=str(uuid4())) for _ in range(4)), return_exceptions=True)
    assert sorted(getattr(outcome, "code", "done") for outcome in outcomes) == ["done", "not_found", "not_found", "not_found"], outcomes
    assert await installation.users.count_seated_users() == 1


@pytest.mark.asyncio
async def test_the_same_press_sent_twice_acts_once(installation):
    old, act_id = await _deleted(installation), str(uuid4())
    one, other = await asyncio.gather(*(_let_in(installation, old, act_id=act_id) for _ in range(2)))
    assert sorted((one.acted, other.acted)) == [False, True]
    assert (one.account_id, one.at) == (other.account_id, other.at)
    assert await installation.users.count_seated_users() == 1

    # Also when the new account was deleted and let in since.
    second = (await _let_in(installation, (await _delete(installation, one.account_id)) or one.account_id)).account_id
    again = await _let_in(installation, old, act_id=act_id)
    assert (again.acted, again.account_id) == (False, one.account_id) and second != one.account_id


@pytest.mark.asyncio
async def test_a_press_that_belongs_to_something_else_is_refused(installation):
    old, act_id = await _deleted(installation), str(uuid4())
    done = await _let_in(installation, old, act_id=act_id)
    await _delete(installation, done.account_id)
    others = await _deleted(installation, subject="sub-casey", email="casey@example.com")
    assert await _refused(_let_in(installation, done.account_id, act_id=act_id)) == "act_id_used"
    assert await _refused(_let_in(installation, others, act_id=act_id)) == "act_id_used"
    somebody = let_in_again(installation.users, old, actor=account_acts.administrator("sam"), asked=account_acts.Asked(act_id, old))
    assert await _refused(somebody) == "act_id_used"
    used = next(row["id"] for row in await installation.rows("account_acts") if row["act"] == "deleted")
    assert await _refused(_let_in(installation, others, act_id=used)) == "act_id_used"


@pytest.mark.asyncio
async def test_whoever_asks_is_asked_again_under_the_lock_before_anything_changes(installation):
    old = await _deleted(installation)
    before = await _everything(installation)

    async def admit(session):
        assert session.in_transaction()
        raise HTTPException(403)

    assert await _refused(_let_in(installation, old, admit=admit)) == 403
    assert await _everything(installation) == before


@pytest.mark.asyncio
async def test_nothing_is_left_half_done_when_the_database_refuses(installation):
    old = await _deleted(installation)
    before = await _everything(installation)
    with installation.failing("INSERT INTO account_acts") as met, pytest.raises(sa.exc.OperationalError):
        await _let_in(installation, old)
    assert met and await _everything(installation) == before


@pytest.mark.asyncio
async def test_an_account_from_before_its_issuer_and_its_acts_were_recorded(installation):
    old = await _deleted(installation)
    await installation.write("UPDATE users SET oauth_issuer = NULL, sign_ins_recorded = false, display_name = NULL")
    await installation.write("DELETE FROM account_acts")
    await installation.write("DELETE FROM account_work")

    done = await _let_in(installation, old)
    assert (await _row(installation, done.account_id))["oauth_issuer"] == ISSUER
    assert (await installation.users.get_user_by_id(old)).disabled_at is not None
    assert str((await _sign_in(installation)).id) == done.account_id


@pytest.mark.asyncio
async def test_the_accounts_that_two_providers_made_for_one_person_go_together(installation):
    one = await _sign_in(installation)
    other = await _sign_in(installation, provider="second", email="toni.second@example.com")
    command = _command(installation)
    await _delete(installation, one.id)
    # The other account is off, not deleted: letting this one in would turn that one on.
    assert await _refused(_let_in(installation, one.id)) == "not_found"

    await command.run("release-seat", account_id=str(other.id))
    done = await _let_in(installation, one.id)
    assert {(await _row(installation, account.id))["oauth_id"] for account in (one, other)} == {given_up_subject(one.id), given_up_subject(other.id)}
    assert await _refusals(installation) == {(ISSUER, given_up_subject(one.id)), (ISSUER, given_up_subject(other.id))}
    assert await _refused(_let_in(installation, other.id)) == "not_found"
    assert await installation.users.list_refused_user_ids() == {str(one.id), str(other.id)}
    assert (await _row(installation, done.account_id))["oauth_provider"] == "sso"
    # By the second provider they are somebody new, as before.
    assert str((await _sign_in(installation, provider="second", email="toni.second@example.com")).id) not in {str(one.id), str(other.id), done.account_id}


OTHER = "https://id.example/realms/two"


async def _refused_there_too(installation):
    """Another person, with the same subject at another issuer, who is turned off."""
    await installation.users.disable_identity(OTHER, SUBJECT, actor=account_acts.OPERATOR)


@pytest.mark.asyncio
async def test_without_an_issuer_two_refusals_could_be_meant_so_none_is_taken(installation):
    old = await _deleted(installation)
    await _refused_there_too(installation)
    await installation.write("UPDATE users SET oauth_issuer = NULL")
    before = await _everything(installation)
    assert await _refused(_let_in(installation, old)) == "not_found"
    assert await _everything(installation) == before
    # With its issuer on record there is no doubt, and the other person stays out.
    await installation.write("UPDATE users SET oauth_issuer = :issuer", issuer=ISSUER)
    await _let_in(installation, old)
    assert await _refusals(installation) == {(OTHER, SUBJECT), (ISSUER, given_up_subject(old))}


@pytest.mark.asyncio
async def test_a_deleted_account_that_may_be_somebody_elses_keeps_its_identity(installation):
    old = await _deleted(installation)
    other = await installation.users.create_user(User(email="sam@example.com", oauth_provider="second", oauth_id=SUBJECT, oauth_issuer=OTHER))
    await _delete(installation, other.id)
    await installation.write("UPDATE users SET oauth_issuer = NULL WHERE id = :id", id=str(other.id))
    kept = await _row(installation, other.id)

    await _let_in(installation, old)

    assert await _row(installation, other.id) == kept
    assert (await installation.users.get_user_by_id(str(other.id))).disabled_at is not None
    done = await _let_in(installation, other.id)
    assert (await _row(installation, done.account_id))["oauth_issuer"] == OTHER


@pytest.mark.asyncio
@pytest.mark.parametrize("address", ["the account", "the identity"])
async def test_a_deleted_account_with_the_same_subject_stands_in_nobodys_way(installation, address):
    old = await _deleted(installation)
    other = await installation.users.create_user(User(email="sam@example.com", oauth_provider="second", oauth_id=SUBJECT, oauth_issuer=OTHER))
    await _delete(installation, other.id)
    await installation.write("UPDATE users SET oauth_issuer = NULL WHERE id = :id", id=str(other.id))
    new = (await _let_in(installation, old)).account_id
    async with installation.sf.begin() as session:
        await account_work.begin(session, [str(other.id)], account_work.DELETING)

    async def of_the_other():
        return [[row for row in await installation.rows(table) if str(other.id) in (row.get("id"), row.get("account_id"))] for table in ("users", "account_acts", "account_work")]

    before, command = await of_the_other(), _command(installation)
    selected = {"account_id": new} if address == "the account" else {"issuer": ISSUER, "subject": SUBJECT}
    for act, verdict in (("disable", "disabled"), ("enable", "enabled")):
        document = await command.run(act, **selected)
        assert (document.get("verdict"), document.get("error")) == (verdict, None)
        assert document["account"]["id"] == new
        assert ((await installation.users.get_user_by_id(new)).disabled_at is None) == (act == "enable")
        assert await of_the_other() == before, "its removal goes on, and nobody turned it off or on"
    assert str((await _sign_in(installation)).id) == new

    await command.run("disable", **selected)
    for _ in range(2):
        assert (await command.run("release-seat", **selected))["released"] == new, "also when it is repeated"
    assert (await command.run("enable", **selected))["error"] == "released"
    assert await of_the_other() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("address", ["the account", "the identity"])
async def test_the_command_says_plainly_that_somebody_was_let_in_meanwhile(installation, monkeypatch, address):
    old, let_in = await _deleted(installation), []
    selected = {"account_id": old} if address == "the account" else {"issuer": ISSUER, "subject": SUBJECT}
    holds = installation.users.list_holds

    async def meanwhile(*identity):
        let_in.append((await _let_in(installation, old)).account_id)
        return await holds(*identity)

    monkeypatch.setattr(installation.users, "list_holds", meanwhile)
    with pytest.raises(CommandError, match="accounts of this person changed"):
        await _command(installation).run("enable", **selected)
    assert let_in and not [row for row in await installation.rows("account_acts") if row["act"] == account_acts.TURNED_ON]


@pytest.mark.asyncio
async def test_an_old_access_token_opens_neither_account(installation):
    from app.gateway.auth.pat import generate_pat_token, pat_token_digest
    from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository

    account, raw = await _sign_in(installation), generate_pat_token()
    installation.app.state.pat_repo = PersonalAccessTokenRepository(installation.sf)
    await installation.app.state.pat_repo.create(user_id=str(account.id), name="mail", scopes=["threads:read"], token_digest=pat_token_digest(raw))
    async with installation.browser() as browser:
        browser.headers["Authorization"] = f"Bearer {raw}"

        async def asked():
            return (await browser.get("/api/threads/no-such-chat")).status_code

        assert await asked() == 503, "past the sign-in; this installation keeps no chats"
        await _delete(installation, account.id)
        done = await _let_in(installation, account.id)
        assert await asked() == 401
        await _sign_in(installation)
        assert await asked() == 401
    assert await installation.app.state.pat_repo.list_for_user(done.account_id) == []


@pytest.mark.asyncio
async def test_the_record_of_what_the_refusal_stopped_goes_away(installation):
    old = await _deleted(installation)
    await installation.write("INSERT INTO identity_holds (issuer, subject, kind, target_id, user_id, held_at) VALUES (:issuer, :subject, 'schedule', 'weekly', :account, CURRENT_TIMESTAMP)", issuer=ISSUER, subject=SUBJECT, account=old)
    done = await _let_in(installation, old)
    assert await installation.rows("identity_holds") == []
    change = await installation.users.enable_identity(*IDENTITY, actor=CASEY, account_id=done.account_id, restore_held=True)
    assert not change.changed and change.work == ()


@pytest.mark.asyncio
async def test_a_role_that_was_limited_is_limited_in_the_new_account_too(installation):
    old = await _deleted(installation)
    await installation.users.limit_role(*IDENTITY, "user")
    done = await _let_in(installation, old)
    user = await _sign_in(installation, admin_emails=[ADDRESS])
    assert (str(user.id), user.system_role, (await _row(installation, user.id))["system_role"]) == (done.account_id, "user", "user")


# -- The first sign-in is somebody new's -----------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("by_password", [True, False], ids=["by a password account", "by a company account"])
@pytest.mark.parametrize("listed", [ADDRESS, "toni.new@example.com"], ids=["the old address is an administrator's", "the new one is"])
async def test_an_address_lost_at_the_last_moment_refuses_the_first_sign_in_and_gives_no_role(installation, monkeypatch, listed, by_password):
    done = await _let_in(installation, await _deleted(installation))
    record, new = installation.users.record_sign_in, "toni.new@example.com"

    async def beaten(*args, **values):
        monkeypatch.setattr(installation.users, "record_sign_in", record)
        somebody = {"password_hash": "x"} if by_password else {"oauth_provider": "sso", "oauth_id": "sub-sam", "oauth_issuer": ISSUER}
        await installation.users.create_user(User(email=new, **somebody))
        return await record(*args, **values)

    waiting = await _row(installation, done.account_id)
    monkeypatch.setattr(installation.users, "record_sign_in", beaten)
    refused = await _refused(_sign_in(installation, email=new, admin_emails=[listed]))
    assert refused == (409 if by_password else "sso_email_taken")
    assert await _row(installation, done.account_id) == waiting, "as if nobody had come"


@pytest.mark.asyncio
async def test_whoever_the_list_names_is_an_administrator_once_they_came(installation):
    old = await _deleted(installation)
    done = await _let_in(installation, old)
    user = await _sign_in(installation, admin_emails=[ADDRESS], auto_create_users=False)
    assert (str(user.id), user.system_role, user.display_name) == (done.account_id, "admin", "Toni Example")
    stored = await _row(installation, done.account_id)
    assert stored["last_sign_in_at"] is not None and stored["system_role"] == "admin"
    # From then on the list of administrators counts only when the address changes.
    assert (await _sign_in(installation)).system_role == "admin"


@pytest.mark.asyncio
async def test_a_new_address_is_taken_over_at_the_first_sign_in(installation):
    done = await _let_in(installation, await _deleted(installation))
    user = await _sign_in(installation, email="toni.new@example.com")
    assert (str(user.id), (await _row(installation, user.id))["email"]) == (done.account_id, "toni.new@example.com")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("said", "code"),
    [
        ({"allowed_email_domains": ["company.example"]}, "sso_wrong_account"),
        ({"verified": False}, 403),
        ({"access_claim": "groups", "access_values": ["staff"]}, "sso_wrong_account"),
        ({"email": ""}, "sso_email_unusable"),
        ({"email": "no address"}, "sso_email_unusable"),
        ({"email": "casey@example.com"}, 409),
    ],
    ids=["domain", "unverified", "claim", "no address", "unusable address", "address of a password account"],
)
async def test_the_first_sign_in_is_refused_where_somebody_new_would_be(installation, said, code):
    done = await _let_in(installation, await _deleted(installation))
    await installation.provider.create_user("casey@example.com", PASSWORD)
    assert await _refused(_sign_in(installation, **said)) == code
    assert (await _row(installation, done.account_id))["last_sign_in_at"] is None


@pytest.mark.asyncio
async def test_somebody_who_signed_in_before_is_still_let_in_with_the_address_they_have(installation):
    user = await _sign_in(installation)
    assert str((await _sign_in(installation, verified=False)).id) == str(user.id)
    # From before sign-ins were recorded: nobody knows that they never signed in.
    await installation.write("UPDATE users SET sign_ins_recorded = false, last_sign_in_at = NULL")
    assert str((await _sign_in(installation, verified=False)).id) == str(user.id)


@pytest.mark.asyncio
@pytest.mark.usefixtures("patient_doors")
async def test_signing_in_while_an_administrator_makes_the_account(installation):
    account = await _deleted(installation)
    for _ in range(6):
        outcomes = await asyncio.gather(_sign_in(installation), _let_in(installation, account), _sign_in(installation), return_exceptions=True)
        done = outcomes[1]
        for came in (outcomes[0], outcomes[2]):
            assert getattr(came, "redirect_code", None) == "sso_access_off" or str(came.id) == done.account_id, outcomes
        assert str((await _sign_in(installation)).id) == done.account_id
        assert await installation.users.count_seated_users() == 1
        await _delete(installation, account := done.account_id)


# -- The rest of the old account is removed later ---------------------------------


@pytest.mark.asyncio
async def test_cleaning_up_after_a_deletion_leaves_the_new_account_alone(installation):
    old = await _deleted(installation)
    done = await _let_in(installation, old)
    await _sign_in(installation)

    async def of_the_new_one():
        return [row for table in ("users", "account_acts", "disabled_identities", "account_work") for row in await installation.rows(table) if done.account_id in map(str, row.values())]

    before, given_up = await of_the_new_one(), await _row(installation, old)
    assert (await _command(installation).run("release-seat", account_id=old))["released"] == old
    async with installation.sf() as session, session.begin():
        await installation.users.serialize_accounts(session)
        for table, statement in statements(Gone(old), session.get_bind().dialect.name):
            if table == "users":
                await session.execute(statement)
    assert await of_the_new_one() == before
    after = await _row(installation, old)
    assert {key: after[key] for key in ("oauth_id", "email", "email_released_from", "released_name", "released_at")} == {key: given_up[key] for key in ("oauth_id", "email", "email_released_from", "released_name", "released_at")}
    assert str((await _sign_in(installation)).id) == done.account_id
    # Asked for by the identity it had, the command finds the new account, which is on.
    assert (await _command(installation).run("release-seat", issuer=ISSUER, subject=SUBJECT))["error"] == "not_disabled"


@pytest.mark.asyncio
async def test_the_new_account_gets_no_task_of_the_old_one_by_itself(installation):
    """A shared synth kept its task. It is this person's again only when somebody makes them the owner, and even then it starts paused."""
    account, now = await _sign_in(installation), datetime.now(UTC)
    revision = DefinitionSnapshot.capture(owner_id=str(account.id), config={"name": "planner"}, soul="")
    whose = {"owner_id": str(account.id), "creator_id": str(account.id), "owner_since": now, "owner_set_how": "created", "owner_seen_at": now}
    synth = {"id": "s", "principal_id": "agent:s", "name": "Planner", "definition_revision": revision.revision, "home_id": "h", "status": "active", "generation": 1, "creation_id": "c", "creation_request": {}, "sharing": "shared"}
    async with installation.sf.begin() as session:
        session.add(SpaceRow(id="h", backing_handle="b", name="Home", custody_kind="company", mode="native"))
        session.add(AgentDefinitionRevisionRow(revision=revision.revision, owner_id=revision.owner_id, config=revision.config, soul=revision.soul))
        await session.flush()
        session.add(AgentInstanceRow(**synth, **whose))
    tasks = ScheduledTaskRepository(installation.sf)
    clock = {"schedule_type": "cron", "schedule_spec": {"cron": "0 9 * * 1"}, "timezone": "UTC", "next_run_at": now}
    given = NewTaskDetails(given_by=str(account.id), instance_id="s")
    await tasks.create(task_id="weekly", user_id=str(account.id), thread_id=None, context_mode=SYNTH_CONTEXT_MODE, assistant_id=None, title="Weekly", prompt="Write the report", details=given, **clock)
    await _delete(installation, account.id)

    new = (await _let_in(installation, account.id)).account_id
    await _sign_in(installation)

    assert await tasks.list_by_user_with_synths(new) == []
    assert (await tasks.get_internal("weekly"))["user_id"] == "synth:s"
    async with installation.sf.begin() as session:
        await ownership.set_owner(session, await ownership.lock_synth(session, "s"), new, how="assigned", by="casey", seen=None, now=now)
    (task,) = await tasks.list_by_user_with_synths(new)
    details = await ScheduledTaskDetailsRepository(installation.sf).get("weekly")
    assert (task["id"], task["status"], details["off_reason"], details["previous_owner"], details["given_by"]) == ("weekly", "paused", "new_owner", None, None)


@pytest.mark.asyncio
async def test_letting_in_makes_nobody_an_administrator(installation, monkeypatch):
    monkeypatch.setattr(account_rules, "sign_in_ways", lambda: account_rules.SignInWays())
    account = await _sign_in(installation, admin_emails=[ADDRESS])
    await installation.provider.create_user("casey@example.com", PASSWORD, system_role="admin")
    await _delete(installation, account.id)
    done = await _let_in(installation, account.id)
    async with installation.sf() as session:
        able = [row.email for row in await account_rules.able_administrators(session)]
    assert able == ["casey@example.com"] and (await _row(installation, done.account_id))["system_role"] == "user"


@pytest.mark.asyncio
async def test_a_first_sign_in_gives_the_account_its_space(installation, monkeypatch):
    from app.gateway import storage_spaces

    given, app = [], SimpleNamespace()

    async def assign(_app, account):
        given.append((_app, str(account.id)))

    monkeypatch.setattr(storage_spaces, "assign_created_account", assign)
    done = await _let_in(installation, await _deleted(installation))
    said = OIDCIdentity(provider="sso", subject=SUBJECT, email=ADDRESS, email_verified=True, name=None, claims={}, id_token_claims={}, userinfo_claims={})
    for _ in range(2):
        await get_or_provision_oidc_user("sso", _config(), said, installation.provider, app=app)
    assert given == [(app, done.account_id)]
