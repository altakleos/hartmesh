"""An administrator adds the provider's Slack app: there and back, whatever happens on the way."""

import asyncio
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from support.provider_app import ADDRESS, SERVICE_ID, SERVICE_SECRET, SETTINGS
from support.provider_app_company import RETURN
from support.sign_in_service_stub import Reply, refusal
from support.slack_adding import ANOTHER, SLACK
from support.slack_adding import adding as adding
from support.slack_app import PERMISSIONS, guide
from support.slack_app_company import KEPT, OWN
from support.slack_app_company import company as company

from app.channels import slack_app_changes as changes
from app.channels import slack_app_state
from app.channels.runtime_config_store import ChannelRuntimeConfigStore, SqlChannelRuntimeConfigStore
from app.connections import chat_sign_in, service_status
from deerflow.config import channel_catalog
from deerflow.mcp import service_credentials
from deerflow.persistence.channel_app_tokens import ChannelAppTokenRow
from deerflow.persistence.service_connections.model import ProviderAppRow, ServiceSignInRow
from deerflow.persistence.service_connections.sql import released_sign_ins
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio

SETUP = "/workspace?settings=channels&chat_app=company/slack/setup&channel_return=1"
READY = "/workspace?settings=channels&chat_app=company/slack/ready&channel_return=1"
INVALID = "/workspace?connection_return=invalid"
UNREACHABLE = "Slack cannot be added right now, so nothing was changed. Try again in a few minutes. If it goes on, tell Test Provider."
NOTHING = {"returned": None, "question": None}
HELD = SLACK + "/held/"


def _use(held):
    return {"json": {"use": "held", "id": held}}


def _own_in_use(here, *accounts):
    here.company.store.set_provider_config("slack", dict(OWN))
    here.company.switch(True)
    for name in accounts:
        here.company.account(name)


def _nothing_changed(here, before):
    after = here.company.contents()
    for table in ("provider_apps", "users"):  # The service's word, and what a test did to somebody.
        before, after = ({name: rows for name, rows in side.items() if name != table} for side in (before, after))
    assert after == before and here.channels.followed == []


async def _outcome(here, back, person="dora"):
    assert await here.come_back(back, person) == SETUP
    return (await here.returned(person))["returned"]["outcome"]


# --- there and back ------------------------------------------------------------


async def test_an_administrator_adds_it_and_slack_is_on(adding, caplog):
    url = await adding.start()
    assert url.startswith(f"{ADDRESS}/slack/authorize?") and adding.company.block is None
    assert [path for _, path in adding.signer.calls()] == ["/status"], "The service is asked before anybody leaves."
    back = await adding.allow(url)
    [asked] = adding.signer.requests_to("/slack/authorize")
    challenge = asked.pop("code_challenge")
    assert asked == {"response_type": "code", "client_id": SERVICE_ID, "redirect_uri": RETURN, "scope": " ".join(PERMISSIONS), "state": back["state"], "code_challenge_method": "S256"}
    assert await adding.come_back(back) == READY
    [form] = adding.exchanges
    assert len(form.pop("code_verifier")) >= 43 and len(challenge) == 43
    assert form == {"grant_type": "authorization_code", "code": back["code"], "redirect_uri": RETURN, "client_id": SERVICE_ID, "client_secret": SERVICE_SECRET}

    block, [token] = adding.company.block, adding.bots
    assert block | {"added": ""} == {"enabled": True, "app": "provider", "bot_token": token, "team_id": "T1", "team_name": "Workspace T1", "bot_user_id": "BT1", "added": ""}
    assert (adding.company.switched_on, adding.company.tokens) == ((True, "dora"), [])
    assert adding.channels.followed == [("slack", block)], "The app is started once, after it is stored."
    assert await adding.returned() == {"returned": {"outcome": "added"}, "question": None}
    assert await adding.returned() == NOTHING, "It is told once."
    assert adding.lines(caplog) == {}


async def test_it_takes_over_from_the_companys_own_app(adding):
    _own_in_use(adding, "ana", "ben")
    url = await adding.start()
    assert adding.company.block == OWN, "Until the return the old app runs."
    await adding.come_back(await adding.allow(url))
    assert adding.company.block["kept"] == KEPT | {"team_id": "T1"} and adding.company.accounts == {"ana", "ben"}


async def test_keys_of_the_configuration_file_are_kept_too(adding):
    adding.configured |= OWN
    assert await adding.add() == ("added", None)
    assert adding.company.block["kept"] == KEPT


async def test_the_outcome_is_not_told_among_the_connections(adding):
    await adding.come_back(await adding.allow(await adding.start()))
    listed = await adding.ask("GET", "/api/connections?returned=1")
    assert listed.status_code == 200 and listed.json()["returned"] is None
    assert (await adding.returned("dan"))["returned"] is None, "Nor to somebody else."
    # Nor the other way about.
    with adding.company.sessions.begin() as session:
        [row] = session.scalars(sa.select(ServiceSignInRow))
        values = {column.name: getattr(row, column.name) for column in ServiceSignInRow.__table__.columns}
        session.add(ServiceSignInRow(**(values | {"state_hash": "other", "service_id": "fern-mail", "outcome": "connected"})))
    assert (await adding.returned())["returned"] == {"outcome": "added"}
    assert (await adding.ask("GET", "/api/connections?returned=1")).json()["returned"]["service_id"] == "fern-mail"


# --- who ------------------------------------------------------------------------


@pytest.mark.parametrize(("method", "path", "options"), [("POST", "/sign-in", {}), ("GET", "/return", {}), ("PUT", "", _use("one")), ("DELETE", "/held/one", {})])
async def test_only_administrators_are_answered(adding, method, path, options):
    before = adding.company.contents()
    refused = await adding.ask(method, SLACK + path, "ana", **options)
    assert (refused.status_code, refused.json()["reason"]) == (403, "not-administrator")
    assert "Provider" not in refused.text and "Slack" not in refused.text
    assert adding.signer.calls() == [] and adding.sign_ins() == []
    _nothing_changed(adding, before)


async def test_somebody_who_lost_the_role_a_moment_ago_cannot_start(adding):
    """The request still says administrator; the database does not."""
    adding.company.change(UserRow, system_role="user")
    refused = await adding.ask("POST", SLACK + "/sign-in")
    assert (refused.status_code, refused.json()["reason"], adding.sign_ins()) == (403, "not-administrator", [])


async def test_somebody_who_is_no_administrator_any_more_on_return_adds_nothing(adding):
    back = await adding.allow(await adding.start())
    before = adding.company.contents()
    adding.company.change(UserRow, system_role="user")
    assert await adding.come_back(back) == SETUP
    assert adding.sign_ins()[0].outcome == "not-administrator"
    assert adding.exchanges == [], "The code is not exchanged, so the app is in no workspace."
    _nothing_changed(adding, before)


async def test_the_role_is_lost_while_the_service_answers(adding, monkeypatch, caplog):
    """The app is in the workspace by then. Nothing uses it, and its token is kept to take it out."""
    _own_in_use(adding, "ana")
    back = await adding.allow(await adding.start())
    add = changes.add

    def late(*args, **options):
        adding.company.change(UserRow, system_role="user")
        return add(*args, **options)

    monkeypatch.setattr(changes, "add", late)
    assert await adding.come_back(back) == SETUP
    assert adding.sign_ins()[0].outcome == "not-administrator"
    assert adding.company.block == OWN and adding.channels.followed == []
    assert adding.company.tokens == [("leaving", "T1", adding.bots[0])]
    assert adding.lines(caplog) == {}


async def test_nobody_comes_back_for_somebody_else(adding):
    back = await adding.allow(await adding.start())
    assert await adding.come_back(back, "dan") == INVALID
    assert await adding.come_back(back, "ana") == INVALID
    assert await adding.come_back(back, None) == "/login?next=%2Fworkspace%3Fconnection_return%3Dinvalid"
    assert adding.exchanges == [] and adding.company.block is None
    assert await adding.come_back(back) == READY, "The person themselves still can."


@pytest.mark.parametrize("parameters", [{}, {"state": "made-up", "code": "one"}])
async def test_a_return_that_nobody_started(adding, parameters):
    assert await adding.come_back(parameters) == INVALID and adding.signer.calls() == []


# --- once, in time, and two at once -----------------------------------------------


async def test_a_state_is_good_for_one_return(adding):
    back = await adding.allow(await adding.start())
    assert [await adding.come_back(back) for _ in range(3)] == [READY] * 3
    assert len(adding.exchanges) == 1 and len(adding.channels.followed) == 1


async def test_the_same_return_twice_at_once_is_exchanged_once(adding):
    back = await adding.allow(await adding.start())
    adding.signer.slow["authorization_code"] = 0.3
    assert set(await asyncio.gather(*(adding.come_back(back) for _ in range(3)))) <= {READY, SETUP}
    assert len(adding.exchanges) == 1 and adding.company.block["bot_token"] == adding.bots[0]


async def test_a_return_that_took_too_long(adding):
    back = await adding.allow(await adding.start())
    [row] = adding.sign_ins()
    assert row.expires_at - row.created_at == timedelta(minutes=15)
    adding.company.change(ServiceSignInRow, expires_at=datetime.now(UTC) - timedelta(seconds=1))
    assert await _outcome(adding, back) == "state-expired"
    assert adding.exchanges == [] and adding.company.block is None
    assert await adding.come_back(back) == SETUP and adding.exchanges == []


async def test_two_starts_are_two_ways_that_both_lead_back(adding):
    first, second = await adding.allow(await adding.start()), await adding.allow(await adding.start("dan"))
    third = await adding.allow(await adding.start())
    assert len({first["state"], second["state"], third["state"]}) == 3
    assert await adding.come_back(third) == READY
    assert await adding.come_back(first) == READY
    assert await adding.come_back(second, "dan") == READY
    assert adding.company.block["bot_token"] == adding.bots[-1] and adding.company.tokens == [], "One workspace has one app."


async def test_two_administrators_come_back_at_once_from_two_workspaces(adding):
    dora = await adding.allow(await adding.start())
    adding.signer.workspace = {"id": "T2", "name": "Workspace T2"}
    dan = await adding.allow(await adding.start("dan"))
    assert await asyncio.gather(adding.come_back(dora), adding.come_back(dan, "dan")) == [READY, READY]
    used = adding.company.block["team_id"]
    assert adding.company.tokens == [("leaving", {"T1": "T2", "T2": "T1"}[used], next(token for token in adding.bots if token != adding.company.block["bot_token"]))]


async def test_no_more_than_ten_ways_wait_for_one_person(adding):
    for _ in range(12):
        await adding.start()
    await adding.start("dan")
    assert sorted(row.user_id for row in adding.sign_ins()) == ["dan"] + ["dora"] * 10


# --- what the person or the service says --------------------------------------------


async def test_declined_and_waiting_for_approval(adding):
    _own_in_use(adding, "ana")
    before = adding.company.contents()
    adding.signer.declines = True
    assert await _outcome(adding, await adding.allow(await adding.start())) == "declined"
    adding.signer.declines, adding.signer.awaits_approval = False, True
    assert await _outcome(adding, await adding.allow(await adding.start())) == "approval"
    assert adding.exchanges == []
    _nothing_changed(adding, before)
    # It is approved, and the person presses again.
    adding.signer.awaits_approval = False
    assert await adding.add() == ("added", None)


async def test_a_workspace_of_another_installation_and_a_whole_organisation(adding, caplog):
    _own_in_use(adding, "ana")
    before = adding.company.contents()
    adding.signer.workspaces["T1"] = ANOTHER
    assert await adding.add() == ("workspace-taken", None)
    adding.signer.workspace = None
    back = await adding.allow(await adding.start())
    assert await _outcome(adding, back) == "organisation"
    _nothing_changed(adding, before)
    assert adding.bots == [] and adding.lines(caplog) == {}


async def test_a_permission_that_the_app_may_not_ask_for_is_for_the_operator(adding, caplog):
    adding.signer.apps["slack"].scopes = ("chat:write",)
    for _ in range(2):
        assert await _outcome(adding, await adding.allow(await adding.start())) == "sign-in-unreachable"
    [(line, times)] = adding.lines(caplog).items()
    assert "invalid_scope" in line and times == 1
    adding.signer.apps["slack"].scopes = None
    assert await adding.add() == ("added", None)
    assert any("takes what this installation asks for again" in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize("word", ["stopped", "ended"])
@pytest.mark.parametrize("accounts", [(), ("ana",)])
async def test_an_app_that_is_not_open_starts_nothing(adding, word, accounts):
    for name in accounts:
        adding.company.account(name)
    adding.word(word)
    refused = await adding.ask("POST", SLACK + "/sign-in")
    kept = "Every account is kept. " if accounts else ""
    assert (refused.status_code, refused.json()) == (409, {"reason": "sign-in-stopped", "detail": f"HartMesh can't be added to Slack right now. {kept}Ask Test Provider when it comes back."})
    assert adding.sign_ins() == []


async def test_it_is_stopped_while_the_person_is_away(adding):
    url = await adding.start()
    adding.word("stopped")
    back = await adding.allow(url)
    assert back["error"] == "temporarily_unavailable"
    assert await _outcome(adding, back) == "sign-in-unreachable", "Nobody has said yet that it is stopped."
    adding.company.change(ProviderAppRow, state="open")
    adding.word("open")
    url = await adding.start()
    adding.word("stopped")
    back = await adding.allow(url)
    await service_status.ask(adding.service)
    assert await _outcome(adding, back) == "sign-in-stopped"


@pytest.mark.parametrize("fault", ["silent", "another page", "slow"])
async def test_without_the_services_word_nobody_is_sent_away(adding, monkeypatch, fault):
    """Five seconds at most, and nothing in the database is held meanwhile."""
    assert service_status.ASK_SECONDS == 5
    if fault == "silent":
        adding.signer.lost.add("status")
    elif fault == "another page":
        adding.signer.answer["status"] = Reply(200, "Welcome")
    else:
        monkeypatch.setattr(service_status, "ASK_SECONDS", 0.5)
        adding.signer.slow["status"] = 30
    before, began = adding.company.contents(), time.monotonic()
    asking = asyncio.create_task(adding.ask("POST", SLACK + "/sign-in"))
    await asyncio.sleep(0.2)
    await asyncio.to_thread(adding.company.account, "ana")  # Somebody writes meanwhile.
    refused = await asking
    assert time.monotonic() - began < 20
    assert (refused.status_code, refused.json()) == (502, {"reason": "sign-in-unreachable", "detail": UNREACHABLE})
    assert adding.sign_ins() == [] and adding.company.block is None and before["channel_runtime_configs"] == []


# --- the token is given out and does not arrive ----------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        "lost",
        "not JSON",
        Reply(502, "Bad gateway"),
        Reply(200, {"access_token": "xoxb-made", "token_type": "Bearer"}),
        Reply(200, {"access_token": "xoxb-made", "token_type": "Bearer", "team": {"id": "../T1"}}),
        Reply(200, {"access_token": "xoxb-made", "token_type": "Bearer", "team": "T1"}),
        Reply(200, {"access_token": ["xoxb-made"], "token_type": "Bearer", "team": {"id": "T1"}}),
        Reply(200, {"access_token": "xoxb-made\r\nX: y", "token_type": "Bearer", "team": {"id": "T1"}}),
        Reply(200, {"token_type": "Bearer", "team": {"id": "T1"}}),
        Reply(200, {"access_token": "xoxb-made", "token_type": "bot", "team": {"id": "T1"}}),
    ],
    ids=["lost", "text", "a page", "no workspace", "a path", "a word", "a list", "two lines", "no token", "another kind"],
)
async def test_an_answer_that_is_lost_or_of_no_use_changes_nothing_and_the_operator_knows(adding, caplog, answer):
    _own_in_use(adding, "ana")
    before = adding.company.contents()
    if answer == "lost":
        adding.signer.lost.add("authorization_code")
    else:
        adding.signer.answer["authorization_code"] = answer
    back = await adding.allow(await adding.start())
    assert await _outcome(adding, back) == "sign-in-unreachable"
    assert await adding.come_back(back) == SETUP and len(adding.exchanges) == 1, "A code is not tried twice."
    _nothing_changed(adding, before)
    [(line, times)] = [item for item in adding.lines(caplog).items() if "without this installation having its token" in item[0]]
    assert times == 1 and "xoxb" not in caplog.text
    # Adding it again repairs that, since the workspace is this installation's already.
    adding.signer.lost.clear()
    adding.signer.answer.clear()
    assert await adding.add() == ("added", None)
    assert adding.company.block["bot_token"] == adding.bots[-1]
    assert _over(caplog) == 1


@pytest.mark.parametrize(
    ("answer", "times"),
    [
        (refusal(400, "invalid_grant"), 0),
        (refusal(503, "temporarily_unavailable"), 1),
        (refusal(500, "server_error"), 1),
        (Reply(502, {"error": "Bad Gateway"}), 1),
        (refusal(409, "something_new"), 1),
        (refusal(400, "workspace_taken"), 1),
        (refusal(200, "workspace_taken"), 1),
    ],
    ids=["code", "maker", "fault", "proxy", "new", "wrong status", "status 200"],
)
async def test_only_what_is_known_as_a_refusal_is_no_lost_token(adding, caplog, answer, times):
    """The maker's own answer may be the one that was lost, and then the app is in the workspace."""
    adding.signer.answer["authorization_code"] = answer
    assert await _outcome(adding, await adding.allow(await adding.start())) == "sign-in-unreachable"
    assert adding.company.block is None and _lost(adding, caplog) == times == sum(adding.lines(caplog).values())


async def test_a_service_that_cannot_be_reached_was_sent_no_code(adding, caplog):
    back = await adding.allow(await adding.start())
    adding.signer._server.shutdown()
    adding.signer._server.server_close()
    assert await _outcome(adding, back) == "sign-in-unreachable" and adding.lines(caplog) == {}


# --- a possible loss is what is stored, not who comes back ---------------------------------


def _lost(here, caplog):
    return sum(times for line, times in here.lines(caplog).items() if "without this installation having its token" in line)


def _over(caplog):
    return sum("no lost answer of the sign-in service is open any more" in record.getMessage() for record in caplog.records)


def _since(here, caplog):
    """The losses after which a token was stored, by the workspace it is for."""
    lines = {line: times for line, times in here.lines(caplog).items() if "if that answer was for another workspace" in line}
    return {line.split("a token for workspace ")[1].split()[0]: times for line, times in lines.items()}


async def _crash(here, monkeypatch, person="dora"):
    """The process ends when the service has given the token out."""
    back = await here.allow(await here.start(person))
    ask = chat_sign_in._ask_for_token

    async def dies(exchange):
        await ask(exchange)
        raise SystemError

    with monkeypatch.context() as patch:
        patch.setattr(chat_sign_in, "_ask_for_token", dies)
        await here.ask("GET", "/api/connections/callback", person, params=back)


def _later(here, **ago):
    """Time goes by for every exchange that was begun."""
    then = datetime.now(UTC) - timedelta(**ago)
    here.company.change(ServiceSignInRow, consumed_at=then, expires_at=then)


async def _round(here, monkeypatch):
    """One round of asking for the service's word. Nobody has to come back for it."""

    class Over(BaseException):
        pass

    async def over(_seconds):
        raise Over

    with monkeypatch.context() as patch:
        patch.setattr(service_status, "asyncio", SimpleNamespace(sleep=over, to_thread=asyncio.to_thread))
        with pytest.raises(Over):
            await service_status.poll(here.service)


@pytest.mark.parametrize("ago", [{"minutes": 2}, {"days": 2}])
async def test_a_crash_is_told_although_nobody_comes_back(adding, monkeypatch, caplog, ago):
    await _crash(adding, monkeypatch)
    await _round(adding, monkeypatch)
    assert _lost(adding, caplog) == 0, "It may still be under way."
    _later(adding, **ago)
    # Nothing that clears old sign-ins away takes it unseen.
    adding.service.store.sweep()
    await adding.start()
    await _round(adding, monkeypatch)
    await _round(adding, monkeypatch)
    assert _lost(adding, caplog) == 1
    # After a restart it is told again, until it is repaired.
    service_credentials._told.clear()
    await _round(adding, monkeypatch)
    assert _lost(adding, caplog) == 2 and _over(caplog) == 0
    assert await adding.add(person="dan") == ("added", None)
    assert _over(caplog) == 1
    await _round(adding, monkeypatch)
    assert (_lost(adding, caplog), _over(caplog)) == (2, 1)


async def test_a_loss_outlives_the_person_and_goes_after_a_month(adding, monkeypatch, caplog):
    await _crash(adding, monkeypatch)
    await adding.start()
    _later(adding, days=2)
    adding.company.change(ServiceSignInRow, user_id="gone")
    with adding.company.sessions.begin() as session:
        session.execute(sa.delete(ServiceSignInRow).where(released_sign_ins("gone")))
    assert len(adding.sign_ins()) == 2, "An exchange that began stays."
    _later(adding, days=31)
    adding.service.store.sweep()
    assert len(adding.sign_ins()) == 2, "Nobody was told yet."
    await _round(adding, monkeypatch)
    assert _lost(adding, caplog) == 1
    # Only a start clears it away: nothing was repaired, so nothing says so.
    adding.company.change(ServiceSignInRow, user_id="dora")
    await adding.start()
    await _round(adding, monkeypatch)
    assert len(adding.sign_ins()) == 3 and _over(caplog) == 0
    adding.service.store.sweep()
    assert len(adding.sign_ins()) == 1


@pytest.mark.parametrize("team", ["T1", "T2"])
async def test_a_loss_nobody_read_before_a_token_was_stored_is_told_all_the_same(adding, monkeypatch, caplog, team):
    """Which workspace the lost answer was for is not known, so no token is said to repair it."""
    await _crash(adding, monkeypatch)
    adding.company.change(ServiceSignInRow, consumed_at=datetime.now(UTC) - timedelta(minutes=2))
    adding.signer.workspace = {"id": team, "name": team}
    await adding.come_back(await adding.allow(await adding.start("dan")), "dan")
    assert (await adding.returned("dan"))["returned"] == {"outcome": "added"}
    for _ in range(2):
        await _round(adding, monkeypatch)
    assert (_lost(adding, caplog), _since(adding, caplog)) == (0, {team: 1})
    # Told once is enough, also for another process and after a restart.
    service_credentials._told.clear()
    await _round(adding, monkeypatch)
    assert (_lost(adding, caplog), _since(adding, caplog)) == (0, {team: 1})
    assert (await adding.returned())["returned"] == {"outcome": "sign-in-unreachable"}, "Its person reads it too."
    # The next real loss is told.
    adding.signer.lost.add("authorization_code")
    await adding.come_back(await adding.allow(await adding.start()))
    assert _lost(adding, caplog) == 1


async def test_a_token_stored_while_another_exchange_runs_says_nothing_of_it(adding, monkeypatch, caplog):
    """The first process dies only after the other one has stored its token."""
    back = await adding.allow(await adding.start())
    ask = chat_sign_in._ask_for_token

    async def dies(exchange):
        monkeypatch.setattr(chat_sign_in, "_ask_for_token", ask)
        assert await adding.add("T2", person="dan") == ("added", None)
        raise SystemError

    monkeypatch.setattr(chat_sign_in, "_ask_for_token", dies)
    await adding.ask("GET", "/api/connections/callback", params=back)
    _later(adding, minutes=2)
    await _round(adding, monkeypatch)
    assert (_lost(adding, caplog), _since(adding, caplog), _over(caplog)) == (1, {}, 0)


async def test_a_loss_that_is_not_told_yet_is_not_cleared_away(adding, monkeypatch, caplog):
    """The process ends between storing the token and the line, and the next one comes days later."""
    await _crash(adding, monkeypatch)
    _later(adding, minutes=2)
    with monkeypatch.context() as patch:
        patch.setattr(chat_sign_in, "_tell_losses", lambda *args: None)
        await adding.come_back(await adding.allow(await adding.start()))
    _later(adding, days=3)
    adding.company.change(ServiceSignInRow, user_id="gone")
    with adding.company.sessions.begin() as session:
        session.execute(sa.delete(ServiceSignInRow).where(released_sign_ins("gone")))
    adding.service.store.sweep()
    await _round(adding, monkeypatch)
    assert _since(adding, caplog) == {"T1": 1}
    adding.service.store.sweep()
    assert adding.sign_ins() == []


async def test_a_month_that_is_over_is_not_called_a_token(adding, monkeypatch, caplog):
    """One process told it and another one, that starts, has cleared it away."""
    await _crash(adding, monkeypatch)
    _later(adding, days=31)
    await _round(adding, monkeypatch)
    adding.service.store.sweep()
    assert adding.sign_ins() == []
    await _round(adding, monkeypatch)
    [line] = [record.getMessage() for record in caplog.records if "no lost answer" in record.getMessage()]
    assert "a token was stored since, or a month has passed" in line and _since(adding, caplog) == {}


async def test_a_crash_is_not_kept_for_ever_where_the_app_is_not_offered_any_more(adding, monkeypatch, caplog):
    await _crash(adding, monkeypatch)
    adding.install(settings={})
    await _round(adding, monkeypatch)
    _later(adding, days=2)
    adding.service.store.sweep()
    assert [row.outcome for row in adding.sign_ins()] == ["exchange-lost"], "It is over, and the app may be offered again."
    _later(adding, days=31)
    adding.service.store.sweep()
    assert adding.sign_ins() == [] and _lost(adding, caplog) == 0


async def test_an_exchange_under_way_is_not_ended_by_a_start(adding, monkeypatch):
    await _crash(adding, monkeypatch)
    adding.service.store.sweep()
    assert [row.outcome for row in adding.sign_ins()] == [None]


async def test_a_question_and_a_leaving_token_count_too(adding, monkeypatch, caplog):
    _own_in_use(adding, "ana")
    for number in (1, 2):
        adding.signer.lost.add("authorization_code")
        assert await adding.add("T2") == ("sign-in-unreachable", None)
        adding.signer.lost.clear()
        assert _lost(adding, caplog) == number
        outcome, question = await adding.add("T2")
        assert outcome == "other-workspace" and _over(caplog) == number
        await adding.ask("DELETE", HELD + question["id"])
    adding.signer.lost.add("authorization_code")
    await adding.add("T2")
    adding.signer.lost.clear()
    monkeypatch.setattr(changes, "add", lambda *args, **options: (_ for _ in ()).throw(RuntimeError()))
    assert await adding.add("T2") == ("sign-in-unreachable", None)
    assert (_lost(adding, caplog), _over(caplog)) == (3, 3) and adding.company.tokens == [("leaving", "T2", adding.bots[-1])]


async def test_a_loss_after_somebody_else_stored_one_is_not_repaired_by_that(adding, monkeypatch, caplog):
    """Its exchange was under way when the other one ended."""
    back = await adding.allow(await adding.start())
    ask = chat_sign_in._ask_for_token

    async def meanwhile(exchange):
        monkeypatch.setattr(chat_sign_in, "_ask_for_token", ask)
        assert await adding.add(person="dan") == ("added", None)
        adding.signer.lost.add("authorization_code")
        return await ask(exchange)

    monkeypatch.setattr(chat_sign_in, "_ask_for_token", meanwhile)
    assert await adding.come_back(back) == SETUP
    assert _lost(adding, caplog) == 1 and _over(caplog) == 0


async def test_an_exchange_that_took_longer_than_expected_still_counts(adding, monkeypatch, caplog):
    back = await adding.allow(await adding.start())
    ask = chat_sign_in._ask_for_token

    async def late(exchange):
        adding.company.change(ServiceSignInRow, consumed_at=datetime.now(UTC) - timedelta(minutes=2))
        assert (await adding.returned())["returned"] == {"outcome": "sign-in-unreachable"}
        return await ask(exchange)

    monkeypatch.setattr(chat_sign_in, "_ask_for_token", late)
    assert await adding.come_back(back) == READY
    assert (await adding.returned())["returned"] == {"outcome": "added"}
    assert (_lost(adding, caplog), _over(caplog)) == (1, 1)


@pytest.mark.parametrize("accounts", [(), ("ana",)], ids=["used", "asked"])
async def test_the_token_and_its_outcome_are_stored_together(adding, monkeypatch, caplog, accounts):
    """The process ends right after the commit, or the database fails then."""
    _own_in_use(adding, *accounts)
    adding.signer.workspace = {"id": "T2", "name": "Workspace T2"}
    back = await adding.allow(await adding.start())

    def fails(*_args):
        raise SystemError

    with monkeypatch.context() as patch:
        patch.setattr(chat_sign_in, "_record", fails)
        patch.setattr(chat_sign_in, "_tell_losses", fails)
        patch.setattr(adding.channels, "follow_config", fails)
        await adding.ask("GET", "/api/connections/callback", params=back)
    _later(adding, minutes=2)
    await _round(adding, monkeypatch)
    assert (await adding.returned())["returned"] == {"outcome": "other-workspace" if accounts else "added"}
    assert _lost(adding, caplog) == 0


async def test_an_outcome_that_cannot_be_stored_stores_no_token_either(adding, monkeypatch, caplog):
    _own_in_use(adding)
    monkeypatch.setattr(chat_sign_in, "_settle_with_token", lambda *args: (_ for _ in ()).throw(ConnectionError()))
    back = await adding.allow(await adding.start())
    assert await _outcome(adding, back) == "sign-in-unreachable"
    assert adding.company.block == OWN and adding.company.tokens == [] and _lost(adding, caplog) == 1


async def test_a_question_of_somebody_else_is_not_mine(adding, monkeypatch, caplog):
    _own_in_use(adding, "ana")
    _, question = await adding.add("T2", "dan")
    monkeypatch.setattr(changes, "add", lambda *args, **options: (_ for _ in ()).throw(RuntimeError()))
    assert await adding.add("T2") == ("sign-in-unreachable", None)
    assert (await adding.returned("dan"))["question"] == question and [row[0] for row in adding.company.tokens] == ["asked"]
    assert _lost(adding, caplog) == 0, "The app there has a token, which goes by the answer."


async def test_while_it_is_closed_the_round_looks_at_nothing(adding, monkeypatch, caplog):
    await _crash(adding, monkeypatch)
    _later(adding, minutes=2)
    monkeypatch.setattr(channel_catalog, "SLACK_APP_READY", False)
    await _round(adding, monkeypatch)
    assert _lost(adding, caplog) == 0


async def test_the_operator_reads_that_the_installation_is_not_known(adding, caplog):
    back = await adding.allow(await adding.start())
    adding.signer.answer["authorization_code"] = refusal(401, "invalid_client")
    assert await _outcome(adding, back) == "sign-in-unreachable"
    assert [line for line in adding.lines(caplog) if "HARTMESH_SIGN_IN_SERVICE_SECRET" in line]


async def test_a_store_that_fails_lets_the_app_leave(adding, monkeypatch, caplog):
    _own_in_use(adding, "ana")

    def broken(*args, **options):
        raise RuntimeError(f"at {args[1].token}")

    monkeypatch.setattr(changes, "add", broken)
    assert await adding.add() == ("sign-in-unreachable", None)
    assert adding.company.block == OWN and adding.channels.followed == []
    assert adding.company.tokens == [("leaving", "T1", adding.bots[0])]
    assert "(RuntimeError)" in caplog.text


@pytest.mark.parametrize("accounts", [(), ("ana",)], ids=["used", "asked"])
async def test_a_commit_whose_answer_is_lost_counts(adding, monkeypatch, accounts):
    """The database did it and could not say so. The app in use must not be taken out."""
    _own_in_use(adding, *accounts)
    add = changes.add

    def done_and_lost(*args, **options):
        add(*args, **options)
        raise ConnectionError

    monkeypatch.setattr(changes, "add", done_and_lost)
    outcome, question = await adding.add("T2")
    purposes = [purpose for purpose, _, _ in adding.company.tokens]
    if accounts:
        assert outcome == "other-workspace" and question["workspace"]["id"] == "T2" and purposes == ["asked"]
    else:
        assert outcome == "added" and adding.company.block["team_id"] == "T2" and purposes == []


async def test_a_database_that_is_gone_is_told_to_the_operator(adding, monkeypatch, caplog):
    monkeypatch.setattr(SqlChannelRuntimeConfigStore, "changing", lambda self, provider: (_ for _ in ()).throw(ConnectionError(self)))
    back = await adding.allow(await adding.start())
    assert await _outcome(adding, back) == "sign-in-unreachable"
    assert _lost(adding, caplog) == 1


async def test_a_browser_that_leaves_does_not_cost_the_token(adding):
    back = await adding.allow(await adding.start())
    adding.signer.slow["authorization_code"] = 0.4
    coming = asyncio.create_task(adding.come_back(back))
    while not adding.exchanges:
        await asyncio.sleep(0.01)
    coming.cancel()
    with pytest.raises(asyncio.CancelledError):
        await coming
    assert adding.company.block["bot_token"] == adding.bots[0]
    assert (await adding.returned())["returned"] == {"outcome": "added"} and len(adding.channels.followed) == 1


async def test_a_gateway_that_stops_between_start_and_return(adding):
    back = await adding.allow(await adding.start())
    adding.install()
    assert await adding.come_back(back) == READY


async def test_a_gateway_that_dies_during_the_exchange_is_not_forgotten(adding, monkeypatch, caplog):
    back = await adding.allow(await adding.start())

    async def dies(*_args):
        raise SystemError

    with monkeypatch.context() as patch:
        patch.setattr(chat_sign_in, "_ask_for_token", dies)
        assert (await adding.ask("GET", "/api/connections/callback", params=back)).status_code == 500
    assert await adding.returned() == NOTHING and adding.lines(caplog) == {}, "It may still be under way."
    adding.company.change(ServiceSignInRow, consumed_at=datetime.now(UTC) - timedelta(minutes=2))
    assert (await adding.returned())["returned"] == {"outcome": "sign-in-unreachable"}
    assert len([line for line in adding.lines(caplog) if "without this installation having its token" in line]) == 1
    assert await adding.returned() == NOTHING


async def test_a_line_that_cannot_start_leaves_it_added(adding, monkeypatch):
    """What fails after the commit is done by a later round. It takes nothing back."""

    async def fails(name):
        raise ConnectionError(name)

    monkeypatch.setattr(adding.channels, "follow_config", fails)
    back = await adding.allow(await adding.start())
    await adding.ask("GET", "/api/connections/callback", params=back)
    assert adding.company.block["team_id"] == "T1" and (await adding.returned())["returned"] == {"outcome": "added"}


# --- the question about another workspace --------------------------------------------------


async def _asked(here, team="T2", person="dora"):
    _own_in_use(here, "ana")
    outcome, question = await here.add(team, person)
    assert outcome == "other-workspace"
    return question


async def test_another_workspace_asks_first_and_use_changes(adding):
    before = adding.company.contents()
    question = await _asked(adding)
    assert question["workspace"] == {"id": "T2", "name": "Workspace T2"} and adding.company.block == OWN and adding.company.accounts == {"ana"}
    assert before["channel_app_tokens"] == [] and adding.channels.followed == []
    until = datetime.fromisoformat(question["expires_at"]) - datetime.now(UTC)
    assert timedelta(minutes=59) < until <= timedelta(hours=1)
    assert await adding.returned() == {"returned": None, "question": question}, "It is still there after a reload."
    assert (await adding.returned("dan"))["question"] is None

    used = await adding.ask("PUT", SLACK, **_use(question["id"]))
    assert (used.status_code, used.json()) == (200, {"outcome": "added"})
    assert (adding.company.block["team_id"], adding.company.block["bot_token"], adding.company.block["kept"]) == ("T2", adding.bots[0], KEPT | {"team_id": "T1"})
    assert adding.company.accounts == set() and adding.company.tokens == []
    assert adding.channels.followed == [("slack", adding.company.block)]
    assert await adding.returned() == NOTHING
    again = await adding.ask("PUT", SLACK, **_use(question["id"]))
    assert (again.status_code, again.json()["reason"]) == (409, "app-changed")


async def test_two_workspaces_of_one_name_are_told_apart(adding):
    """The page finds out by the ID whether the one it asked about is used now."""

    def used():
        return slack_app_state.read_state(adding.service.channels, adding.company.store).shared_app(adding.service.channels, own_in_use=False)["workspace"]

    first = changes.add(adding.company.store, changes.NewBot("made-up-token", "T1", "Workspace T2", "BT1"), "dora")
    adding.company.account("ana")
    outcome, question = await adding.add("T2")
    assert (first.outcome, outcome) == ("added", "other-workspace")
    assert (used(), question["workspace"]) == ({"id": "T1", "name": "Workspace T2"}, {"id": "T2", "name": "Workspace T2"})
    assert (await adding.ask("PUT", SLACK, **_use(question["id"]))).status_code == 200
    assert used() == question["workspace"]


async def test_cancel_leaves_everything_and_the_new_app_leaves(adding):
    question = await _asked(adding)
    answer = await adding.ask("DELETE", HELD + question["id"])
    assert (answer.status_code, answer.text) == (204, "")
    assert adding.company.block == OWN and adding.company.accounts == {"ana"}
    assert adding.company.tokens == [("leaving", "T2", adding.bots[0])] and await adding.returned() == NOTHING
    again = await adding.ask("DELETE", HELD + question["id"])
    assert (again.status_code, again.json()["reason"]) == (409, "app-changed")


async def test_only_the_person_who_was_asked_answers(adding):
    question = await _asked(adding)
    before = adding.company.contents()
    for method, path, options in (("PUT", SLACK, _use(question["id"])), ("DELETE", HELD + question["id"], {})):
        refused = await adding.ask(method, path, "dan", **options)
        assert (refused.status_code, refused.json()["reason"]) == (409, "app-changed")
    assert adding.company.contents() == before


@pytest.mark.parametrize("way", ["use", "read"])
async def test_after_the_hour_it_is_cancelled(adding, way):
    question = await _asked(adding)
    adding.company.change(ChannelAppTokenRow, expires_at=datetime.now(UTC) - timedelta(seconds=1))
    if way == "use":
        refused = await adding.ask("PUT", SLACK, **_use(question["id"]))
        assert (refused.status_code, refused.json()["reason"]) == (409, "app-changed")
    else:
        assert await adding.returned() == NOTHING
    assert adding.company.block == OWN and adding.company.tokens == [("leaving", "T2", adding.bots[0])]


async def test_a_newer_return_replaces_the_question(adding):
    first = await _asked(adding)
    outcome, second = await adding.add("T3")
    assert outcome == "other-workspace" and second["id"] != first["id"]
    assert [(purpose, team) for purpose, team, _ in adding.company.tokens] == [("asked", "T3"), ("leaving", "T2")]
    refused = await adding.ask("PUT", SLACK, **_use(first["id"]))
    assert refused.json()["reason"] == "app-changed" and adding.company.block == OWN


async def test_nobody_gives_up_a_working_app_for_one_that_has_ended(adding):
    question = await _asked(adding)
    adding.word("stopped")
    await service_status.ask(adding.service)
    adding.company.change(ProviderAppRow, state="ended")
    refused = await adding.ask("PUT", SLACK, **_use(question["id"]))
    assert (refused.status_code, refused.json()["reason"]) == (409, "sign-in-stopped") and adding.company.block == OWN
    adding.company.change(ProviderAppRow, state="stopped")
    assert (await adding.ask("PUT", SLACK, **_use(question["id"]))).status_code == 200, "Stopped is for new ones only."


@pytest.mark.parametrize("body", [{}, {"use": "provider"}, {"use": "held"}, {"use": "held", "id": ""}, {"use": "held", "id": "x", "token": "y"}, {"use": "held", "id": 5}])
async def test_an_answer_that_is_none(adding, body):
    refused = await adding.ask("PUT", SLACK, json=body)
    assert (refused.status_code, refused.json()) == (422, {"detail": "Invalid connection settings."})


# --- where it is not offered ------------------------------------------------------------------


UNOFFERED = {
    "address": {"address": None},
    "ID": {"settings": {name: value for name, value in SETTINGS.items() if not name.endswith("_ID")}},
    "secret": {"settings": {name: value for name, value in SETTINGS.items() if not name.endswith("_SECRET")}},
    "pack": {"shared": "absent"},
    "day": {"shared": {"verified": None}},
    "permissions": {"slack_guide": guide([])},
    "return address": {"public": False},
}


def _unoffer(here, missing):
    if missing == "key":
        here.company.store._cipher = None
    elif missing == "database":
        here.app.state.channel_runtime_config_store = ChannelRuntimeConfigStore(here.tmp_path / "runtime.json")
    else:
        here.install(**UNOFFERED[missing])


@pytest.mark.parametrize("missing", [*UNOFFERED, "key", "database"])
async def test_without_one_of_its_parts_the_way_is_not_offered(adding, missing):
    back = await adding.allow(await adding.start())
    calls = adding.signer.calls()
    _unoffer(adding, missing)
    for method, options in (("POST", {}), ("PUT", _use("one"))):
        refused = await adding.ask(method, SLACK + ("/sign-in" if method == "POST" else ""), **options)
        assert (refused.status_code, refused.json()["reason"]) == (409, "way-not-offered")
    if missing == "database":
        refused = await adding.ask("DELETE", HELD + "one")
        assert (refused.status_code, refused.json()["reason"]) == (409, "way-not-offered")
        assert (await adding.returned())["question"] is None
    # Nor does somebody who was on the way add it.
    assert await _outcome(adding, back) == "way-not-offered"
    assert adding.signer.calls() == calls


async def test_in_verification_mode_an_untested_app_is_added(adding):
    adding.install(shared={"verified": None})
    adding.service.channels = channel_catalog.load_channels(adding.service.catalog.report.source, True)
    assert await adding.add() == ("added", None)


async def test_the_closed_addresses_are_not_in_the_schema(adding, monkeypatch):
    def paths():
        adding.app.openapi_schema = None
        return {path for path in adding.app.openapi()["paths"] if path.startswith(SLACK)}

    assert paths() == {SLACK, SLACK + "/sign-in", SLACK + "/return", SLACK + "/kept", SLACK + "/held/{held_id}"}
    monkeypatch.setattr(channel_catalog, "SLACK_APP_READY", False)
    assert paths() == set()


async def test_a_code_goes_only_where_the_person_was_sent(adding):
    back = await adding.allow(await adding.start())
    adding.install(address="https://moved.example.test")
    assert await _outcome(adding, back) == "state-invalid" and adding.exchanges == []


async def test_a_new_id_does_not_take_the_old_ones_code(adding):
    back = await adding.allow(await adding.start())
    adding.install(settings=SETTINGS | {"HARTMESH_SIGN_IN_SERVICE_ID": "a-new-id"})
    assert await _outcome(adding, back) == "state-invalid" and adding.exchanges == []


async def test_while_it_is_closed_no_address_is_there(adding, monkeypatch):
    """The same answer as for an address that never was, to everybody and whatever is sent."""
    question = await _asked(adding)
    back = await adding.allow(await adding.start())
    calls, before = adding.signer.calls(), adding.company.contents()
    monkeypatch.setattr(channel_catalog, "SLACK_APP_READY", False)
    for person in ("dora", "ana", None):
        for method, path in (("POST", "/sign-in"), ("GET", "/return"), ("PUT", ""), ("DELETE", "/held/" + question["id"]), ("GET", "/sign-in"), ("GET", "")):
            answer = await adding.ask(method, SLACK + path, person, content=b"{")
            never = await adding.ask(method, SLACK + "/never" + path, person, content=b"{")
            assert (answer.status_code, answer.content) == (never.status_code, never.content) == (404, b'{"detail":"Not Found"}')
    # Whoever was on the way when it was closed adds nothing.
    assert await adding.come_back(back) == SETUP
    assert adding.signer.calls() == calls and adding.company.contents() == before
    assert adding.sign_ins()[-1].outcome == "way-not-offered"
