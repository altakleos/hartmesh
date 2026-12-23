"""Each change between the company's own Slack app and the provider's is one step: all of it, or nothing."""

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Event

import pytest
import sqlalchemy as sa
from support.slack_app_company import KEPT, OWN, bot
from support.slack_app_company import company as company
from test_channel_runtime_config_db_store import TOMBSTONE

from app.channels import slack_app_changes as changes
from app.channels.runtime_config_store import ChannelRuntimeConfigEncryptionUnavailable
from app.channels.slack_app import SlackApp, running_block
from app.connections.authority import lock_company_administrator
from deerflow.persistence.channel_app_tokens import ChannelAppTokenRow
from deerflow.persistence.channel_connections import sql as connections_sql
from deerflow.persistence.channel_connections.model import ChannelConnectionRow, ChannelCredentialRow
from deerflow.persistence.channel_runtime_configs.model import ChannelRuntimeConfigRow
from deerflow.persistence.channel_runtime_configs.switches import hold_app
from deerflow.persistence.user.access import RoleLimitRow
from deerflow.persistence.user.model import UserRow


def _own_in_use(here, *accounts):
    here.store.set_provider_config("slack", OWN | {"allowed_users": ["U1"]})
    here.switch(True)
    for name in accounts:
        here.account(name)


def _asked(here, number=1):
    """The company's own app is used in T1, and dora came back from T2."""
    _own_in_use(here, "ana")
    held = changes.add(here.store, bot("T2", number), "dora")
    assert held.outcome == "other-workspace"
    return held.held_id


def _app(here):
    return SlackApp.of(here.block)


# --- adding ------------------------------------------------------------------


def test_the_first_app_is_stored_and_switched_on(company):
    assert changes.add(company.store, bot(), "dora") == changes.Added("added")
    block = company.block
    added = block.pop("added")
    assert len(added) == 32
    assert block == {"enabled": True, "app": "provider", "bot_token": bot().token, "team_id": "T1", "team_name": "Workspace T1", "bot_user_id": "BT1"}
    assert (company.version, company.switched_on, company.choice, company.tokens) == (1, (True, "dora"), ("provider", "dora"), [])


def test_it_takes_over_from_the_companys_own_app_and_keeps_its_keys_accounts_and_settings(company):
    _own_in_use(company, "ana", "ben")
    company.switch(False)  # Its pause is not the new app's business.
    before = company.version
    assert changes.add(company.store, bot(), "dora").outcome == "added"
    app = _app(company)
    assert (app.origin, app.team_id, app.kept, app.works) == ("provider", "T1", True, True)
    assert (company.block["kept"], company.block["allowed_users"]) == (KEPT | {"team_id": "T1"}, ["U1"])
    assert "app_token" not in company.block
    assert company.version == before + 1
    assert (company.accounts, company.switched_on) == ({"ana", "ben"}, (False, "dan"))


def test_keys_from_the_configuration_file_are_kept_too_and_never_reach_the_new_app(company):
    company.switch(False)
    configured = OWN | {"allowed_users": ["U1"]}
    changes.add(company.store, bot(), "dora", configured=configured)
    assert company.block["kept"] == KEPT and company.switched_on == (False, "dan")
    running = running_block(configured, company.block)
    assert running == {name: value for name, value in company.block.items() if name != "kept"} | {"allowed_users": ["U1"]}
    changes.mark_removed(company.store, company.block["added"])
    assert not set(KEPT) & set(running_block(configured, company.block))


def test_after_a_disconnect_the_file_counts_for_nothing(company):
    company.store.set_provider_disconnected("slack")
    company.switch(False)
    changes.add(company.store, bot(), "dora", configured=OWN)
    assert not _app(company).kept and company.switched_on == (True, "dora")
    assert not set(TOMBSTONE) - {"enabled"} & set(company.block)


def test_half_a_set_of_keys_is_not_kept(company):
    company.store.set_provider_config("slack", {"enabled": True, "bot_token": OWN["bot_token"]})
    company.switch(False)
    changes.add(company.store, bot(), "dora")
    assert "kept" not in company.block and company.switched_on == (True, "dora")


def test_the_same_workspace_again_replaces_the_token_and_asks_nothing(company):
    _own_in_use(company, "ana")
    changes.add(company.store, bot(), "dora")
    first = company.block["added"]
    company.account("ben", "T9")  # However it came here, it does not stand in the way.
    assert changes.add(company.store, bot(number=2), "dan").outcome == "added"
    assert company.block["bot_token"] == bot(number=2).token and company.block["added"] != first
    assert company.tokens == [] and _app(company).kept


def test_another_workspace_without_accounts_lets_the_app_leave_the_first(company):
    changes.add(company.store, bot(), "dora")
    changes.add(company.store, bot("T2"), "dan")
    assert company.tokens == [("leaving", "T1", bot().token)]
    # The first is wanted after all: nothing may take it out any more.
    changes.add(company.store, bot(number=2), "dan")
    assert company.tokens == [("leaving", "T2", bot("T2").token)]


def test_removed_in_slack_and_added_again_everybody_is_back(company):
    _own_in_use(company, "ana")
    changes.add(company.store, bot(), "dora")
    first = company.block["added"]
    assert changes.mark_removed(company.store, first) is True
    app = _app(company)
    assert (app.removed, app.works, app.set_up, app.kept) == (True, False, True, True)
    assert "bot_token" not in company.block and company.accounts == {"ana"}
    version = company.version
    assert changes.mark_removed(company.store, first) is False and company.version == version
    company.switch(False)
    changes.add(company.store, bot(number=2), "dora")
    assert _app(company).works and not _app(company).removed and company.accounts == {"ana"}
    assert company.switched_on == (True, "dora") and company.tokens == []
    # A late word about the first time does not take the second away.
    assert changes.mark_removed(company.store, first) is False and _app(company).works


# --- the question about another workspace -------------------------------------


@pytest.mark.parametrize("status", ["connected", "held"])
def test_accounts_of_another_workspace_ask_first_and_change_nothing(company, status):
    """But for codes nobody has used: one that is confirmed later could not be asked about."""
    _own_in_use(company)
    company.account("ana", status=status)
    company.account("old", "T7", status="revoked")
    before = company.contents()
    held = changes.add(company.store, bot("T2"), "dora")
    after = company.contents()
    assert held.outcome == "other-workspace" and company.tokens == [("asked", "T2", bot("T2").token)]
    assert after.pop("channel_app_tokens") and not before.pop("channel_app_tokens")
    assert after == before


@pytest.mark.parametrize("accounts", [[("old", "T7", "revoked")], [("ana", "T2", "connected")]], ids=["revoked", "of the new workspace"])
def test_other_accounts_ask_nothing(company, accounts):
    _own_in_use(company)
    for name, team, status in accounts:
        company.account(name, team, status=status)
    company.account("on-discord", "T7", provider="discord")
    assert changes.add(company.store, bot("T2"), "dora").outcome == "added"


def test_use_changes_the_app_and_ends_the_accounts_and_codes_of_the_other_workspace(company):
    held = _asked(company)
    company.account("ben", "T2")
    company.account("on-discord", "T1", provider="discord")
    company.put(ChannelCredentialRow(connection_id="ana", version=1))
    company.code("ana", "one")
    company.code("ben", "two", provider="discord")
    changes.use_held(company.store, held, "dora")
    assert (_app(company).team_id, company.block["bot_token"], company.block["kept"]) == ("T2", bot("T2").token, KEPT | {"team_id": "T2"})
    assert company.accounts == {"ben", "on-discord"} and company.codes == {"ben"} and company.tokens == []
    assert company.choice == ("provider", "dora")
    with company.sessions() as session:
        assert session.get(ChannelCredentialRow, "ana") is None
    with company.refused("app-changed"):
        changes.use_held(company.store, held, "dora")


def test_use_lets_the_provider_app_leave_the_workspace_it_was_in(company):
    changes.add(company.store, bot(), "dora")
    company.account("ana")
    held = changes.add(company.store, bot("T2"), "dora").held_id
    assert _app(company).team_id == "T1"
    changes.use_held(company.store, held, "dora")
    assert company.tokens == [("leaving", "T1", bot().token)]


def test_cancel_leaves_the_app_as_it_is_and_the_new_one_leaves(company):
    held, before, version = _asked(company), company.block, company.version
    changes.cancel_held(company.store, held, "dora")
    assert (company.block, company.version, company.accounts) == (before, version, {"ana"})
    assert company.tokens == [("leaving", "T2", bot("T2").token)]
    with company.sessions() as session:
        [row] = session.scalars(sa.select(ChannelAppTokenRow))
        until = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=UTC)
        assert timedelta(days=29) < until - datetime.now(UTC) <= timedelta(days=30)
    with company.refused("app-changed"):
        changes.cancel_held(company.store, held, "dora")


@pytest.mark.parametrize("answer", [changes.use_held, changes.cancel_held])
def test_only_the_person_who_came_back_answers(company, answer):
    held = _asked(company)
    before = company.contents()
    with company.refused("app-changed"):
        answer(company.store, held, "dan")
    assert company.contents() == before


def test_the_question_is_open_for_one_hour(company):
    held = _asked(company)
    with company.sessions() as session:
        [row] = session.scalars(sa.select(ChannelAppTokenRow))
        assert row.expires_at - row.created_at == timedelta(hours=1)
    company.change(ChannelAppTokenRow, expires_at=datetime.now(UTC) - timedelta(seconds=1))
    before = company.contents()
    with company.refused("app-changed"):
        changes.use_held(company.store, held, "dora")
    assert company.contents() == before
    changes.cancel_held(company.store, held, "dora")
    assert company.tokens == [("leaving", "T2", bot("T2").token)]


def test_a_newer_return_replaces_the_question(company):
    first = _asked(company)
    second = changes.add(company.store, bot("T3"), "dan").held_id
    assert company.tokens == [("asked", "T3", bot("T3").token), ("leaving", "T2", bot("T2").token)]
    with company.refused("app-changed"):
        changes.use_held(company.store, first, "dora")
    # The workspace that was to be left is asked about again, so its app must stay there.
    third = changes.add(company.store, bot("T2", 2), "dora").held_id
    assert company.tokens == [("asked", "T2", bot("T2", 2).token), ("leaving", "T3", bot("T3").token)]
    assert len({first, second, third}) == 3


def test_adding_the_first_workspace_ends_an_open_question(company):
    _asked(company)
    assert changes.add(company.store, bot(), "dora").outcome == "added"
    assert company.tokens == [("leaving", "T2", bot("T2").token)] and company.accounts == {"ana"}


# --- back to the company's own app --------------------------------------------


def test_switching_back_brings_the_old_block_and_lets_the_provider_app_leave(company):
    _own_in_use(company, "ana")
    before = company.block
    changes.add(company.store, bot(), "dora")
    changes.use_own(company.store, "dan")
    assert running_block({}, company.block) == before and company.accounts == {"ana"}
    assert company.tokens == [("leaving", "T1", bot().token)] and company.choice == ("own", "dan")
    with company.refused("app-changed"):
        changes.use_own(company.store, "dan")


def _moved_to_t2(company):
    held = changes.add(company.store, bot("T2"), "dora").held_id
    changes.use_held(company.store, held, "dora")


def _told_to_stay(company):
    with company.sessions() as session:
        return changes.back_keeps_accounts(session, _app(company))


def _stay(company):
    """What the pages are told, and whom going back really leaves connected."""
    told = _told_to_stay(company)
    before = company.accounts
    changes.use_own(company.store, "dora")
    assert told is (company.accounts == before), "What is told is what happens."
    return company.accounts


def test_going_back_ends_the_accounts_of_a_workspace_the_old_app_is_not_in(company):
    _own_in_use(company, "ana")
    changes.add(company.store, bot(), "dora")
    _moved_to_t2(company)
    assert company.accounts == set() and _told_to_stay(company), "There is nobody to lose."
    company.account("ben", "T2")
    company.account("on-discord", "guild", provider="discord")
    company.code("ana", "one")
    assert _stay(company) == {"on-discord"} and company.codes == set()
    with company.sessions() as session:
        assert {row.id for row in session.scalars(sa.select(ChannelConnectionRow))} == {"ana", "ben", "on-discord"}, "They are stored."


def test_going_back_in_the_same_workspace_keeps_everybody_who_came_since(company):
    _own_in_use(company, "ana")
    changes.add(company.store, bot(), "dora")
    company.account("ben")
    assert _stay(company) == {"ana", "ben"}


def test_going_back_again_and_again_keeps_everybody(company):
    """Nobody connects anew in between, so the keys remember their workspace."""
    _own_in_use(company, "ana")
    for number in range(1, 4):
        changes.add(company.store, bot(number=number), "dora")
        assert company.block["kept"] == KEPT | {"team_id": "T1"}
        assert _stay(company) == {"ana"}


@pytest.mark.parametrize("back_before", [False, True])
def test_new_keys_may_be_of_another_workspace_until_somebody_connects(company, back_before):
    _own_in_use(company, "ana")
    if back_before:
        changes.add(company.store, bot(), "dora")
        changes.use_own(company.store, "dora")
    # As the form saves them: over everything that is stored.
    company.store.set_provider_config("slack", company.block | {"bot_token": "xoxb-new-made-up-token", "app_token": "xapp-new-made-up-token"})
    changes.add(company.store, bot(), "dora")
    assert "team_id" not in company.block["kept"] and _stay(company) == set()
    company.account("ben", "T2")
    held = changes.add(company.store, bot(), "dora").held_id
    changes.use_held(company.store, held, "dora")
    assert company.block["kept"]["team_id"] == "T2"


@pytest.mark.parametrize(("configured", "known"), [({}, {"team_id": "T1"}), ({"bot_token": "xoxb-of-the-file"}, {})])
def test_keys_saved_once_may_have_replaced_those_of_the_file(company, configured, known):
    company.account("ana")
    company.store.set_provider_config("slack", dict(OWN))
    changes.add(company.store, bot(), "dora", configured=configured)
    assert company.block["kept"] == KEPT | known


def test_removed_keys_are_forgotten_with_their_workspace(company):
    _own_in_use(company, "ana")
    changes.add(company.store, bot(), "dora")
    changes.use_own(company.store, "dora")
    company.store.set_provider_disconnected("slack")
    company.store.set_provider_config("slack", dict(OWN))
    changes.add(company.store, bot(), "dora")
    assert company.block["kept"] == KEPT


def test_an_old_app_nobody_had_connected_with_may_be_anywhere(company):
    _own_in_use(company)
    changes.add(company.store, bot(), "dora")
    assert company.block["kept"] == KEPT
    company.account("ana")
    assert _stay(company) == set()


def test_accounts_from_the_time_of_the_provider_app_say_nothing_of_the_own_one(company):
    """Keys of an app in some other workspace were saved, and nobody connected with it."""
    changes.add(company.store, bot(), "dora")
    company.account("ana")
    changes.save_own(company.store, dict(OWN), "dora")
    changes.add(company.store, bot(), "dora")
    assert company.block["kept"] == KEPT and company.accounts == {"ana"}
    assert _stay(company) == set()


def test_the_newest_account_tells_where_the_own_app_is(company):
    """The keys may have been replaced by those of another workspace's app before."""
    _own_in_use(company, "ana")
    company.account("ben", "T2")
    held = changes.add(company.store, bot("T3"), "dora").held_id
    changes.use_held(company.store, held, "dora")
    assert company.block["kept"] == KEPT | {"team_id": "T2"}
    changes.add(company.store, bot("T2"), "dora")
    assert company.block["kept"] == KEPT | {"team_id": "T2"}, "It goes on from one workspace to the next."


def test_without_the_old_keys_there_is_no_way_back(company):
    _own_in_use(company)
    changes.add(company.store, bot(), "dora")
    version, running = company.version, running_block({}, company.block)
    changes.drop_kept(company.store, "dora")
    assert company.version == version + 1 and "kept" not in company.block
    assert running_block({}, company.block) == running, "Nothing restarts for it."
    for change in (changes.use_own, changes.drop_kept):
        with company.refused("app-changed"):
            change(company.store, "dora")


def test_saving_own_keys_takes_over_from_the_provider_app(company):
    _own_in_use(company, "ana")
    changes.add(company.store, bot(), "dora")
    new = {"enabled": True, "bot_token": OWN["bot_token"] + "-new", "app_token": OWN["app_token"] + "-new"}
    changes.save_own(company.store, new, "dan")
    assert company.block == new and company.accounts == {"ana"}
    assert company.tokens == [("leaving", "T1", bot().token)] and company.choice == ("own", "dan")


@pytest.mark.parametrize("before", ["own", "own, back from the provider's", "provider", "file"])
@pytest.mark.parametrize("same", [True, False], ids=["same keys", "new keys"])
def test_the_same_own_keys_saved_again_keep_their_workspace(company, before, same):
    configured = OWN if before == "file" else {}
    if before == "file":
        company.account("ana")
    else:
        _own_in_use(company, "ana")
    if before in ("own, back from the provider's", "provider"):
        changes.add(company.store, bot(), "dora")
    if before == "own, back from the provider's":
        changes.use_own(company.store, "dora")
    new = dict(OWN) if same else OWN | {"bot_token": OWN["bot_token"] + "-new"}
    for _ in range(2):  # As the form saves them: without what is noted beside the keys.
        changes.save_own(company.store, dict(new), "dora", configured=configured)
    assert running_block({}, company.block) == new, "Nothing restarts for the note."
    changes.add(company.store, bot(number=2), "dora", configured=configured)
    assert company.block["kept"].get("team_id") == ("T1" if same else None)
    assert _stay(company) == ({"ana"} if same else set())


def test_accounts_of_the_provider_app_do_not_tell_where_the_kept_keys_belong(company):
    """The kept keys were never used, so saving them again teaches nothing."""
    _own_in_use(company)
    changes.add(company.store, bot(), "dora")
    company.account("ana")
    changes.save_own(company.store, dict(OWN), "dora")
    changes.add(company.store, bot(), "dora")
    assert company.block["kept"] == KEPT


@pytest.mark.parametrize("stored", [None, OWN, "disconnected"])
def test_own_keys_beside_no_provider_app_are_the_row_that_was_always_written(company, stored):
    """The same text in the same row, and "switched on" only with first keys."""
    if stored == "disconnected":
        company.store.set_provider_disconnected("slack")
    elif stored:
        company.store.set_provider_config("slack", stored)
    company.switch(False)
    before = company.version or 0
    block = {"enabled": True, "note": "é", "app_token": "xapp-b", "bot_token": "xoxb-a"}
    changes.save_own(company.store, block, "dora")
    with company.sessions() as session:
        row = session.get(ChannelRuntimeConfigRow, "slack")
        written = company.store.unseal(row.config_ciphertext)
        assert (written, row.disconnected, row.version) == (json.dumps(block, ensure_ascii=False), False, before + 1)
    assert company.switched_on == ((False, "dan") if stored == OWN else (True, "dora"))
    assert company.tokens == []
    assert company.choice is None, "Nobody chose between two apps, so the release before can still take over."


def test_own_keys_after_the_provider_app_was_disconnected_are_a_choice(company):
    changes.add(company.store, bot(), "dora")
    changes.disconnect(company.store, company.block["added"], "dora")
    changes.save_own(company.store, OWN, "dan")
    assert company.choice == ("own", "dan")


def test_keys_of_the_configuration_file_were_working_keys(company):
    company.switch(False)
    changes.save_own(company.store, OWN, "dora", configured=OWN)
    assert company.switched_on == (False, "dan")


def test_a_block_of_the_provider_app_is_not_saved_as_own(company):
    with pytest.raises(ValueError):
        changes.save_own(company.store, {"app": "provider", "team_id": "T1"}, "dora")
    assert company.block is None


# --- disconnecting -------------------------------------------------------------


def test_disconnecting_forgets_everything_but_who_chose(company):
    _own_in_use(company, "ana", "ben")
    changes.add(company.store, bot(), "dora")
    company.account("on-discord", provider="discord")
    company.code("ana", "one")
    changes.disconnect(company.store, company.block["added"], "dan")
    assert company.block == TOMBSTONE
    with company.sessions() as session:
        assert session.get(ChannelRuntimeConfigRow, "slack").config_ciphertext is None
    assert (company.accounts, company.codes, company.tokens, company.switched_on) == ({"on-discord"}, set(), [], None)
    assert company.choice == ("provider", "dora"), "This tells it from a company that never had Slack."


def test_disconnecting_works_for_an_app_that_slack_removed(company):
    changes.add(company.store, bot(), "dora")
    changes.mark_removed(company.store, company.block["added"])
    changes.disconnect(company.store, company.block["added"], "dora")
    assert company.block == TOMBSTONE


def test_disconnecting_is_refused_when_the_app_was_added_again_or_changed(company):
    _own_in_use(company, "ana")
    changes.add(company.store, bot(), "dora")
    first = company.block["added"]
    changes.add(company.store, bot(number=2), "dan")
    company.code("ana", "one")
    before = company.contents()
    with company.refused("app-changed"):
        changes.disconnect(company.store, first, "dora")
    assert company.contents() == before
    second = company.block["added"]
    changes.use_own(company.store, "dora")
    with company.refused("app-changed"):
        changes.disconnect(company.store, second, "dora")
    assert company.block["bot_token"] == OWN["bot_token"]


# --- who, and what a failure leaves --------------------------------------------


def _prepare(here):
    """The provider's app is in use with kept keys, and a question about T2 is open."""
    _own_in_use(here, "ana")
    changes.add(here.store, bot(), "dora")
    held = changes.add(here.store, bot("T2"), "dora").held_id
    here.code("dora", "one")
    return held, here.block["added"]


CHANGES = {
    "add": lambda here, held, added, who: changes.add(here.store, bot(number=2), who),
    "hold": lambda here, held, added, who: changes.add(here.store, bot("T3"), who),
    "use held": lambda here, held, added, who: changes.use_held(here.store, held, who),
    "cancel held": lambda here, held, added, who: changes.cancel_held(here.store, held, who),
    "use own": lambda here, held, added, who: changes.use_own(here.store, who),
    "drop kept": lambda here, held, added, who: changes.drop_kept(here.store, who),
    "save own": lambda here, held, added, who: changes.save_own(here.store, OWN, who),
    "disconnect": lambda here, held, added, who: changes.disconnect(here.store, added, who),
    "mark removed": lambda here, held, added, who: changes.mark_removed(here.store, added),
}
BY_A_PERSON = [name for name in CHANGES if name != "mark removed"]


@pytest.mark.parametrize("fault", ["never one", "limited", "released", "unknown"])
@pytest.mark.parametrize("name", BY_A_PERSON)
def test_somebody_who_is_no_administrator_any_more_changes_nothing(company, name, fault):
    held, added = _prepare(company)
    if fault == "limited":
        with company.sessions.begin() as session:
            row = session.get(UserRow, "dora")
            row.oauth_provider, row.oauth_id, row.oauth_issuer = "company", "dora", "https://id.example.test"
            session.add(RoleLimitRow(issuer="https://id.example.test", subject="dora", role="user", limited_at=datetime.now(UTC)))
    elif fault == "released":
        with company.sessions.begin() as session:
            session.get(UserRow, "dora").released_at = datetime.now(UTC)
    before = company.contents()
    with company.refused("not-administrator"):
        CHANGES[name](company, held, added, {"never one": "ana", "unknown": "nobody"}.get(fault, "dora"))
    assert company.contents() == before


@pytest.mark.parametrize("name", CHANGES)
def test_a_crash_before_the_end_leaves_everything_as_it_was(company, monkeypatch, name):
    held, added = _prepare(company)
    before, changing = company.contents(), company.store.changing

    class Crash(Exception):
        pass

    @contextmanager
    def crashing(provider):
        with changing(provider) as session:
            yield session
            session.flush()
            raise Crash

    with monkeypatch.context() as broken:
        broken.setattr(company.store, "changing", crashing)
        with pytest.raises(Crash):
            CHANGES[name](company, held, added, "dora")
    assert company.contents() == before
    CHANGES[name](company, held, added, "dora")
    assert company.contents() != before


def test_without_the_key_nothing_is_stored(company):
    company.store._cipher = None
    before = company.contents()
    with pytest.raises(ChannelRuntimeConfigEncryptionUnavailable) as refusal:
        changes.add(company.store, bot(), "dora")
    company.said.append(str(refusal.value))
    assert company.contents() == before


def test_a_new_bot_does_not_show_its_token():
    assert bot().token not in repr(bot()) and "T1" in repr(bot())


# --- two at once ----------------------------------------------------------------


@contextmanager
def _waiting(call):
    """``call`` runs beside the block and must still wait at its end."""
    with ThreadPoolExecutor(1) as worker:
        running = worker.submit(call)
        time.sleep(0.4)
        assert not running.done(), "It did not wait."
        yield running


@pytest.mark.parametrize("name", CHANGES)
def test_every_change_waits_for_the_app(company, name):
    held, added = _prepare(company)
    with ThreadPoolExecutor(1) as worker:
        with company.sessions.begin() as session:
            hold_app(session, "slack")
            running = worker.submit(CHANGES[name], company, held, added, "dora")
            time.sleep(0.4)
            assert not running.done()
        running.result(timeout=20)


def test_a_person_who_is_released_meanwhile_is_refused(company):
    with ThreadPoolExecutor(1) as worker:
        with company.sessions.begin() as session:
            if not company.postgres:
                hold_app(session, "slack")
            # Releasing a seat takes the row, then the person's lock.
            assert lock_company_administrator(session, "dora")
            running = worker.submit(changes.add, company.store, bot(), "dora")
            time.sleep(0.4)
            assert not running.done()
            session.get(UserRow, "dora").released_at = datetime.now(UTC)
        with company.refused("not-administrator"):
            running.result(timeout=20)
    assert company.block is None


def _confirmed_beside(company, monkeypatch, change):
    """Dora's own code is confirmed in T1: the confirmation holds the code and still needs the row of its owner."""
    holds, go_on, live = Event(), Event(), connections_sql._binding_owner_live

    async def slowly(session, attempt):
        holds.set()
        await asyncio.to_thread(go_on.wait, 20)
        return await live(session, attempt)

    monkeypatch.setattr(connections_sql, "_binding_owner_live", slowly)

    def confirm():
        return asyncio.run(company.repo.confirm_binding(provider="slack", state="one", external_account_id="Udora", workspace_id="T1"))

    with ThreadPoolExecutor(2) as workers:
        confirming = workers.submit(confirm)
        assert holds.wait(20)
        running = workers.submit(change)
        time.sleep(0.5)
        waited = not running.done()
        go_on.set()
        assert confirming.result(timeout=20).owner_user_id == "dora"
        result = running.result(timeout=20)
    assert waited and company.codes == set()
    return result


@pytest.mark.parametrize("ending", ["use held", "disconnect"])
def test_a_code_confirmed_meanwhile_neither_locks_up_nor_leaves_an_account(company, monkeypatch, ending):
    held, added = _prepare(company)
    _confirmed_beside(company, monkeypatch, lambda: CHANGES[ending](company, held, added, "dora"))
    assert company.accounts == set()


def test_a_code_confirmed_while_another_workspace_is_added_is_asked_about(company, monkeypatch):
    _own_in_use(company)
    company.code("dora", "one")
    company.code("ana", "two")
    before = company.block
    added = _confirmed_beside(company, monkeypatch, lambda: changes.add(company.store, bot("T2"), "dora"))
    assert added.outcome == "other-workspace" and company.block == before and len(company.accounts) == 1


@pytest.mark.parametrize("round_", range(3))
@pytest.mark.parametrize(
    ("first", "second"),
    [("add", "save own"), ("use held", "disconnect"), ("add", "hold"), ("use own", "add"), ("use held", "cancel held"), ("use own", "mark removed"), ("disconnect", "save own")],
)
def test_two_changes_at_once_end_as_one_after_the_other(company, first, second, round_):
    """One app is in use, no token is lost, and whoever came too late reads that it changed."""
    held, added = _prepare(company)
    start = Event()

    def run(name):
        start.wait()
        try:
            return CHANGES[name](company, held, added, "dora")
        except changes.Refusal as refusal:
            return refusal.reason

    with ThreadPoolExecutor(2) as workers:
        running = [workers.submit(run, name) for name in (first, second)]
        start.set()
        results = [job.result(timeout=30) for job in running]
    assert set(results) <= {None, "app-changed", True, False, *(result for result in results if isinstance(result, changes.Added))}
    block = company.block
    in_use = block["team_id"] if block.get("app") == "provider" else None
    waiting = [team for _, team, _ in company.tokens]
    assert in_use not in waiting and len(waiting) == len(set(waiting))
    # Every workspace the provider's app was added to is in use, asked about or left, but for one it left already.
    gone = {"T1"} if "disconnect" in (first, second) or "mark removed" in (first, second) else set()
    assert {"T1", "T2"} - gone <= {in_use, *waiting}


def test_codes_are_made_while_the_app_changes(company):
    """Making a code takes the app, then its owner. So does every change."""
    _prepare(company)

    async def codes():
        results = []
        for number in range(12):
            results.append(await company.repo.create_oauth_state_within_cap(owner_user_id="dora", provider="slack", state=f"new-{number}", expires_at=datetime.now(UTC) + timedelta(minutes=5), max_pending=100, validate_issuance=_owner))
        return results

    async def _owner(session):
        await session.get(UserRow, "dora", with_for_update=True)

    with ThreadPoolExecutor(2) as workers:
        making = workers.submit(asyncio.run, codes())
        for number in range(3, 9):
            changes.add(company.store, bot(number=number), "dora")
            changes.use_own(company.store, "dora")
        assert all(making.result(timeout=60))
