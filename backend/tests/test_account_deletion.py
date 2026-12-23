"""When an account may be deleted, who may do it, and what happens when two things come at once."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError
from support.account_installation import ISSUER, PASSWORD, set_up, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_bound_batch_lifecycle import seed_source

from app.gateway.account_data import delete
from app.gateway.account_data.delete import EVERYTHING, NOTHING, Refused, delete_account, delete_loses
from app.gateway.auth import account_acts, account_rules, account_work, password_links
from app.gateway.auth.accounts import AccountsCommand
from app.gateway.auth.login_throttle import MemoryLoginThrottleStore, ThrottlePolicy
from app.gateway.auth.models import User
from app.gateway.auth.repositories.sqlite import ReleasedAccount
from deerflow.persistence.mcp_tasks import McpTaskRepository
from deerflow.persistence.projects.model import ProjectRow
from deerflow.persistence.run import RunRepository
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.subagent_batches import SubagentBatchRepository
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio
NOW = datetime(2026, 12, 1, tzinfo=UTC)
TABLES = ("users", "disabled_identities", "role_limits", "account_acts", "account_work")


@pytest.fixture(autouse=True)
def data_folder(tmp_path, monkeypatch):
    from deerflow.config.paths import Paths

    monkeypatch.setattr(delete, "get_paths", lambda: Paths(tmp_path))
    return tmp_path


async def _company(installation, name, **values):
    values = {"system_role": "user", "oauth_provider": "sso", "oauth_id": f"sub-{name}", "oauth_issuer": ISSUER, "display_name": name.title(), **values}
    return str((await installation.users.create_user(User(email=f"{name}@example.com", **values))).id)


async def _local(installation, name, **values):
    return str((await installation.provider.create_user(f"{name}@example.com", PASSWORD, **values)).id)


async def _administrators(installation):
    return [await _company(installation, name, system_role="admin") for name in ("ana", "bo")]


async def _off(installation, name):
    await installation.users.disable_identity(ISSUER, f"sub-{name}", actor=account_acts.OPERATOR)


async def _facts(installation):
    return [await installation.rows(table) for table in TABLES]


async def _user(installation, account_id):
    return next(row for row in await installation.rows("users") if row["id"] == account_id)


async def _refused(installation, account_id, why, **options):
    """It is refused with this word and changes nothing; ``why`` may be an exception instead."""
    before = await _facts(installation)
    options = {"actor": account_acts.OPERATOR, **options}
    with pytest.raises(Refused if isinstance(why, str) else why) as refused:
        await delete_account(installation.users, account_id, **options)
    assert not isinstance(why, str) or refused.value.code == why
    assert await _facts(installation) == before


async def _loses(installation, account_id):
    async with installation.sf() as session:
        return await delete_loses(session, await session.get(UserRow, account_id))


@pytest.mark.parametrize("one_step", [False, True])
async def test_an_account_that_is_on_stays(installation, one_step):
    await _administrators(installation)
    dee, lou = await _company(installation, "dee", last_sign_in_at=NOW), await _local(installation, "lou")
    await installation.write("UPDATE users SET last_sign_in_at = created_at WHERE id = :id", id=lou)
    for person in (dee, lou):
        assert await _loses(installation, person) is None
        await _refused(installation, person, "not_off", one_step=one_step)


async def test_an_account_from_before_sign_ins_were_recorded_says_nothing_of_never(installation):
    await _administrators(installation)
    dee = await _company(installation, "dee")
    assert await _loses(installation, dee) == NOTHING
    await installation.write("UPDATE users SET sign_ins_recorded = :no WHERE id = :id", no=False, id=dee)
    assert await _loses(installation, dee) is None
    await _refused(installation, dee, "not_off", one_step=True)


async def test_nobody_has_signed_in_so_one_step_is_enough_and_the_identity_stays_out(installation):
    ana, _bo = await _administrators(installation)
    dee = await _company(installation, "dee")
    await _refused(installation, dee, "not_off")
    done = await delete_account(installation.users, dee, actor=account_acts.administrator(ana), one_step=True)
    row = await _user(installation, dee)
    assert done.acted and row["released_at"] and (row["released_name"], row["email_released_from"], row["display_name"]) == ("Dee", "dee@example.com", None)
    assert [(out["issuer"], out["subject"]) for out in await installation.rows("disabled_identities")] == [(ISSUER, "sub-dee")]
    assert [work["kind"] for work in await installation.rows("account_work")] == [account_work.DELETING]
    acts = [act for act in await installation.rows("account_acts") if act["act"] == account_acts.DELETED]
    assert [(act["account_id"], act["actor_id"]) for act in acts] == [(dee, ana)]


async def test_an_account_whose_issuer_was_never_recorded_goes_once_it_is_off(installation):
    await _administrators(installation)
    toni = await _company(installation, "toni", oauth_issuer=None, last_sign_in_at=NOW)
    await _refused(installation, toni, "not_off")
    await _off(installation, "toni")
    assert (await delete_account(installation.users, toni, actor=account_acts.OPERATOR)).identity == (ISSUER, "sub-toni")
    assert (await _user(installation, toni))["released_at"]


async def test_whoever_was_added_with_a_link_and_never_came_goes_with_it(installation):
    ana, _bo = await _administrators(installation)
    people = [str((await installation.users.create_user(User(email=f"{name}@example.com"))).id) for name in ("casey", "toni")]
    async with installation.sf.begin() as session:
        keys = [(await password_links.make(session, person, kind=password_links.FIRST, actor=account_acts.administrator(ana), today=datetime.now(UTC).date())).key for person in people]
    assert await _loses(installation, people[0]) == NOTHING
    await delete_account(installation.users, people[0], actor=account_acts.administrator(ana), one_step=True)
    assert [link["account_id"] for link in await installation.rows("password_links")] == [people[1]]
    async with installation.sf() as session:
        assert [bool(await password_links.find(session, key)) for key in keys] == [False, True]


@pytest.mark.parametrize("what", ["chat", "conversation", "project", "file"])
async def test_what_somebody_made_is_not_deleted_in_one_step(installation, data_folder, what):
    await _administrators(installation)
    dee = await _company(installation, "dee")
    (data_folder / "users" / dee / "files").mkdir(parents=True)
    assert await _loses(installation, dee) == NOTHING, "an empty folder is nothing"
    made = {
        "chat": ThreadMetaRow(thread_id="t-1", user_id=dee),
        "project": ProjectRow(id="p-1", user_id=dee, name="Trip"),
    }
    if what == "file":
        (data_folder / "users" / dee / "files" / "plan.txt").write_text("mine")
    elif what == "conversation":
        # In a conversation with a synth that somebody else began.
        await seed_source(SubagentBatchRepository(installation.sf))
        await installation.write("INSERT INTO agent_conversation_participants (thread_id, user_id, added_by, added_at, pinned, archived) VALUES ('thread', :dee, :dee, :at, false, false)", dee=dee, at=_time(installation))
    else:
        async with installation.sf.begin() as session:
            session.add(made[what])
    assert await _loses(installation, dee) is None
    await _refused(installation, dee, "has_data", one_step=True)
    await _off(installation, "dee")
    assert await _loses(installation, dee) == EVERYTHING
    assert (await delete_account(installation.users, dee, actor=account_acts.OPERATOR)).acted


def _time(installation):
    return NOW if installation.engine.dialect.name == "postgresql" else NOW.isoformat(" ")


async def test_a_password_account_that_can_not_sign_in_here_goes_in_one_step(installation, monkeypatch):
    await _administrators(installation)
    lou = await _local(installation, "lou")
    await installation.write("UPDATE users SET last_sign_in_at = created_at WHERE id = :id", id=lou)
    monkeypatch.setattr(delete, "sign_on_only", lambda: True)
    assert await _loses(installation, lou) == EVERYTHING
    await delete_account(installation.users, lou, actor=account_acts.OPERATOR, one_step=True)
    row = await _user(installation, lou)
    assert row["released_at"] and (row["released_name"], row["email_released_from"], row["password_hash"]) == (None, None, None)
    assert "lou@example.com" not in str(await _facts(installation))
    assert await _local(installation, "lou") != lou, "the address is free"


async def test_nobody_deletes_themselves_or_somebody_who_is_not_there(installation):
    ana, _bo = await _administrators(installation)
    await _refused(installation, ana, account_rules.OwnAccount, actor=account_acts.administrator(ana), one_step=True)
    await _refused(installation, str(uuid4()), "not_found")
    dee = await _company(installation, "dee")
    await delete_account(installation.users, dee, actor=account_acts.OPERATOR, one_step=True)
    assert await _loses(installation, dee) is None
    await _refused(installation, dee, "not_found")


async def test_the_last_administrator_stays_also_when_nobody_ever_signed_in(installation):
    ana, bo = await _administrators(installation)
    await delete_account(installation.users, ana, actor=account_acts.OPERATOR, one_step=True)
    await _refused(installation, bo, account_rules.LastAdministrator, one_step=True)
    await installation.users.disable_identity(ISSUER, "sub-bo", actor=account_acts.OPERATOR, allow_no_administrator=True)
    await _refused(installation, bo, account_rules.LastAdministrator)


async def test_two_administrators_deleted_at_the_same_moment_leave_one(installation):
    people = await _administrators(installation)
    results = await asyncio.gather(*(delete_account(installation.users, person, actor=account_acts.OPERATOR, one_step=True) for person in people), return_exceptions=True)
    assert sorted(type(result) for result in results if isinstance(result, Exception)) == [account_rules.LastAdministrator], results
    assert [bool(row["released_at"]) for row in await installation.rows("users")].count(False) == 1


async def test_two_administrators_who_delete_each_other_leave_one(installation):
    ana, bo = await _administrators(installation)

    def asks(actor):
        async def admit(session):
            row = await session.get(UserRow, actor, populate_existing=True)
            if row.released_at is not None:
                raise HTTPException(status_code=401)

        return admit

    results = await asyncio.gather(*(delete_account(installation.users, gone, actor=account_acts.administrator(by), admit=asks(by), one_step=True) for by, gone in ((ana, bo), (bo, ana))), return_exceptions=True)
    assert sum(isinstance(result, delete.Deletion) for result in results) == 1, results
    assert [bool(row["released_at"]) for row in await installation.rows("users")].count(False) == 1


async def test_who_lost_the_right_a_moment_ago_deletes_nobody(installation):
    async with installation.browser() as browser:
        await set_up(browser)
        owner = await installation.users.get_user_by_email("owner@example.com")
        await _administrators(installation)
        dee = await _company(installation, "dee")
        request = SimpleNamespace(cookies=dict(browser.cookies), state=SimpleNamespace(auth_source="session"), scope={"path": "/x"}, url=SimpleNamespace(path="/x"))

        async def admit(session):
            await account_rules.require_acting_administrator(request, session)

        # The request was let in; meanwhile somebody turned its sender off.
        await installation.users.disable_identity(*account_acts.local_identity(owner.id), actor=account_acts.OPERATOR)
        await _refused(installation, dee, HTTPException, actor=account_acts.administrator(owner.id), admit=admit, one_step=True)


async def test_the_same_act_sent_twice_deletes_once(installation):
    ana, _bo = await _administrators(installation)
    dee, eve, act = await _company(installation, "dee"), await _company(installation, "eve"), str(uuid4())
    options = {"actor": account_acts.administrator(ana), "asked": account_acts.Asked(act, dee), "one_step": True}
    first, second = await asyncio.gather(*(delete_account(installation.users, dee, **options) for _ in range(2)))
    assert sorted([first.acted, second.acted]) == [False, True]
    assert len([row for row in await installation.rows("account_acts") if row["act"] == account_acts.DELETED]) == 1
    await _refused(installation, eve, "act_id_used", **options)
    await _refused(installation, dee, "act_id_used", **{**options, "actor": account_acts.OPERATOR})


async def test_somebody_signs_in_while_their_account_is_deleted_in_one_step(installation, monkeypatch):
    """Whoever comes first wins: a session never opens on a deleted account, and an account in use is never deleted."""
    await _administrators(installation)
    for first in ("sign-in", "deletion"):
        lou, held, go_on = await _local(installation, f"lou-{first}"), asyncio.Event(), asyncio.Event()
        has_data = delete.has_data

        async def waits(*args):
            held.set()
            await go_on.wait()
            return await has_data(*args)

        async def enter():
            async with installation.browser() as browser:
                return (await sign_in(browser, f"lou-{first}@example.com")).status_code

        monkeypatch.setattr(delete, "has_data", waits)
        if first == "sign-in":
            assert await enter() == 200
            go_on.set()
            await _refused(installation, lou, "not_off", one_step=True)
        else:
            deleting = asyncio.create_task(delete_account(installation.users, lou, actor=account_acts.OPERATOR, one_step=True))
            await asyncio.wait_for(held.wait(), 10)
            entering = asyncio.create_task(enter())
            await asyncio.sleep(0.3)
            go_on.set()
            assert (await deleting).acted
            assert await entering in (401, 403, 503), "no session for an account that is gone"
            assert (await _user(installation, lou))["last_sign_in_at"] is None
        monkeypatch.setattr(delete, "has_data", has_data)


async def test_a_company_sign_in_during_the_deletion_brings_nothing_back(installation):
    await _administrators(installation)
    dee = await _company(installation, "dee")
    results = await asyncio.gather(
        delete_account(installation.users, dee, actor=account_acts.OPERATOR, one_step=True),
        installation.users.record_sign_in(dee, system_role="user", oauth_issuer=ISSUER, last_sign_in_at=NOW, email="dee@example.com", display_name="Dee"),
        return_exceptions=True,
    )
    row = await _user(installation, dee)
    if row["released_at"]:
        assert isinstance(results[0], delete.Deletion) and isinstance(results[1], Exception)
        assert row["display_name"] is None and row["email"] != "dee@example.com"
    else:
        assert isinstance(results[0], Refused) and results[0].code == "not_off" and row["last_sign_in_at"]


async def test_another_account_with_the_same_sign_in_is_not_locked_out_with_it(installation):
    await _administrators(installation)
    one = await _company(installation, "dee")
    await installation.users.create_user(User(email="dee.two@example.com", system_role="user", oauth_provider="other", oauth_id="sub-dee", oauth_issuer=ISSUER))
    await _refused(installation, one, "not_off", one_step=True)


async def test_the_first_set_up_stays_closed_after_the_last_administrator(installation):
    async with installation.browser() as browser:
        assert (await set_up(browser)).status_code == 201
        owner = await installation.users.get_user_by_email("owner@example.com")
        await installation.users.disable_identity(*account_acts.local_identity(owner.id), actor=account_acts.OPERATOR, allow_no_administrator=True)
        await delete_account(installation.users, str(owner.id), actor=account_acts.OPERATOR, allow_no_administrator=True)
    async with installation.browser() as stranger:
        for address in ("owner@example.com", "stranger@example.com"):
            assert (await set_up(stranger, address)).status_code == 409
        assert (await stranger.get("/api/v1/auth/setup-status")).json()["needs_setup"] is False
    assert [row["system_role"] for row in await installation.rows("users") if not row["released_at"]] == []


async def test_two_first_set_ups_during_the_deletion_of_the_last_administrator(installation):
    async with installation.browser() as browser, installation.browser() as stranger:
        await set_up(browser)
        owner = await installation.users.get_user_by_email("owner@example.com")
        await installation.users.disable_identity(*account_acts.local_identity(owner.id), actor=account_acts.OPERATOR, allow_no_administrator=True)
        _done, *answers = await asyncio.gather(delete_account(installation.users, str(owner.id), actor=account_acts.OPERATOR, allow_no_administrator=True), *(set_up(stranger, f"stranger{number}@example.com") for number in range(3)))
    assert {answer.status_code for answer in answers} == {409}


async def test_the_operator_runs_it_again_and_sees_in_the_list_what_is_left(installation):
    await _administrators(installation)
    dee = await _company(installation, "dee")
    command = AccountsCommand(installation.users, tokens=None, schedules=None, wait_seconds=0)
    assert (await command.run("release-seat", issuer=ISSUER, subject="sub-dee"))["error"] == "not_disabled"
    await _off(installation, "dee")
    assert (await command.run("release-seat", issuer=ISSUER, subject="sub-dee"))["released"] == dee

    async def listed():
        return next(row for row in (await command.run("list"))["accounts"] if row["id"] == dee)

    entry = await listed()
    assert entry["released"] and set(entry["removing"]) == {"since", "left", "because", "conversations"}
    await installation.write("DELETE FROM account_work")
    assert (await listed())["removing"] is None
    # One that an earlier release has let go keeps what it had; again removes that too.
    await installation.write("UPDATE users SET display_name = 'Dee', password_hash = 'x', released_name = NULL WHERE id = :id", id=dee)
    assert (await command.run("release-seat", issuer=ISSUER, subject="sub-dee"))["released"] == dee
    row = await _user(installation, dee)
    assert (row["display_name"], row["password_hash"], row["email_released_from"]) == (None, None, "dee@example.com")
    assert len(await installation.rows("account_work")) == 1
    assert len([act for act in await installation.rows("account_acts") if act["act"] == account_acts.DELETED]) == 1


async def test_nothing_that_is_done_to_a_deleted_account_ends_its_removal(installation):
    ana, _bo = await _administrators(installation)
    dee = await _company(installation, "dee")
    await delete_account(installation.users, dee, actor=account_acts.OPERATOR, one_step=True)
    command = AccountsCommand(installation.users, tokens=None, schedules=None, wait_seconds=0)
    before = await installation.rows("account_work")
    users, by = installation.users, account_acts.administrator(ana)

    async def runs(name):
        return await command.run(name, issuer=ISSUER, subject="sub-dee")

    async def works_as(kind):
        async with installation.sf.begin() as session:
            return await account_work.begin(session, [dee], kind, holder="somebody")

    for name, act in {
        "the page turns it off": lambda: users.disable_identity(ISSUER, "sub-dee", actor=by),
        "a command turns it off": lambda: users.disable_identity(ISSUER, "sub-dee", actor=account_acts.OPERATOR, holder="somebody"),
        "disable": lambda: runs("disable"),
        "the page turns it on": lambda: users.enable_identity(ISSUER, "sub-dee", actor=by, restore_held=True),
        "enable": lambda: runs("enable"),
        "it is held again": lambda: users.hold_again(ISSUER, "sub-dee"),
        "somebody signs in": lambda: users.record_sign_in(dee, system_role="user", oauth_issuer=ISSUER, last_sign_in_at=NOW, email="dee@example.com"),
        "stopping": lambda: works_as(account_work.STOPPING),
        "restoring": lambda: works_as(account_work.RESTORING),
    }.items():
        try:
            await act()
        except (ReleasedAccount, HTTPException):
            pass
        [row] = await installation.rows("account_work")
        assert (row["account_id"], row["kind"], row["act_id"]) == (dee, account_work.DELETING, before[0]["act_id"]), name
    await runs("release-seat")
    [row] = await installation.rows("account_work")
    assert (row["kind"], row["act_id"]) == (account_work.DELETING, before[0]["act_id"])


async def test_without_anybody_to_remove_what_is_left_the_work_never_ends(installation):
    await _administrators(installation)
    dee, sf = await _company(installation, "dee"), installation.sf
    server = account_work.AccountWork(account_work.Reach(sf=sf, users=installation.users, runs=RunRepository(sf), schedules=ScheduledTaskRepository(sf), batches=SubagentBatchRepository(sf), tasks=McpTaskRepository(sf), connections=None))
    await delete_account(installation.users, dee, actor=account_acts.OPERATOR, one_step=True)
    for _ in range(2):
        await installation.write("UPDATE account_work SET lease_expires_at = 0, asked_at = 1")
        await server.look()
    assert [row["kind"] for row in await installation.rows("account_work")] == [account_work.DELETING]


@pytest.mark.parametrize("again", [False, True], ids=["nobody has the address", "somebody has it"])
async def test_wrong_passwords_for_the_address_are_forgotten_with_the_account(installation, monkeypatch, again):
    store = MemoryLoginThrottleStore()
    monkeypatch.setattr(delete, "login_throttle_store", lambda: store)
    policy = ThrottlePolicy(account_max_attempts=1, account_lockout_seconds=600, source_window_seconds=60, source_max_distinct_accounts=9, source_max_failures=9, source_lockout_seconds=60)
    await _administrators(installation)
    lou = await _local(installation, "lou")
    await installation.write("UPDATE users SET last_sign_in_at = NULL, sign_ins_recorded = :yes WHERE id = :id", yes=True, id=lou)
    for address in ("lou@example.com", "ann@example.com"):
        await store.record_account_failure(address, policy)
    if again:
        forget = delete._forget_tries

        async def somebody_comes(*args):
            await _local(installation, "lou")
            return await forget(*args)

        monkeypatch.setattr(delete, "_forget_tries", somebody_comes)
    await delete_account(installation.users, lou, actor=account_acts.OPERATOR, one_step=True)
    assert await store.account_locked("lou@example.com", policy) is again
    assert await store.account_locked("ann@example.com", policy)


async def test_an_administrator_at_the_page_does_not_wait_for_ever(installation, monkeypatch):
    """Somebody else holds the accounts. The press is refused in time, and nothing was changed."""
    monkeypatch.setattr("app.gateway.auth.repositories.sqlite.ASKED_WAIT_MS", 200)
    ana, _bo = await _administrators(installation)
    dee = await _company(installation, "dee")
    before = await _facts(installation)
    press = {"actor": account_acts.administrator(ana), "asked": account_acts.Asked(str(uuid4()), dee), "one_step": True}
    async with installation.sf() as holds:
        await installation.users.serialize_accounts(holds)
        with pytest.raises(DBAPIError):
            await asyncio.wait_for(delete_account(installation.users, dee, **press), 5)
        await holds.rollback()
    assert await _facts(installation) == before
    assert (await delete_account(installation.users, dee, **press)).acted
