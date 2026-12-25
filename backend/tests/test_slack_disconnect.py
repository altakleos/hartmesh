"""An administrator ends the provider's Slack app, goes back to the company's own, or removes its keys."""

import asyncio
import time
from datetime import timedelta

import httpx
import pytest
from support.provider_app import SERVICE_ID, SERVICE_SECRET, SETTINGS
from support.sign_in_service_stub import Reply, refusal
from support.slack_adding import ANOTHER, SLACK, until
from support.slack_adding import adding as adding
from support.slack_app_company import KEPT, OWN
from support.slack_app_company import company as company
from test_channel_runtime_config_db_store import TOMBSTONE

from app.channels import slack_app_changes as changes
from app.channels.slack_app import running_block
from app.connections import chat_leaving
from deerflow.mcp.service_http import ServiceNotReached
from deerflow.persistence.service_connections.model import ServiceSignInRow

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def nothing_told(monkeypatch):
    monkeypatch.setattr(chat_leaving, "_answers", {}, raising=False)


UNREACHABLE = "Slack could not be disconnected right now, so nothing was changed. Try again in a few minutes. If it goes on, tell Test Provider."


def _asked_to_leave(here):
    return [path.removeprefix("/slack/workspaces/") for method, path in here.signer.calls() if method == "DELETE"]


async def _in_use(here, *accounts):
    """The company went over from its own app to the provider's."""
    here.company.store.set_provider_config("slack", dict(OWN))
    here.company.switch(True)
    for name in accounts:
        here.company.account(name)
    assert await here.add() == ("added", None)
    here.channels.followed.clear()


def _refused(answer, status, reason):
    assert (answer.status_code, answer.json()["reason"]) == (status, reason), answer.text
    return answer.json()["detail"]


def _forgotten(here):
    state = here.company
    assert (state.block, state.accounts, state.codes, state.tokens, state.switched_on) == (TOMBSTONE, {"on-discord"}, set(), [], None)
    assert state.choice == ("provider", "dora"), "Who chose last is what tells a company that disconnected."


async def test_disconnecting_takes_the_app_out_and_then_forgets_everything(adding):
    await _in_use(adding, "ana", "ben")
    adding.company.account("on-discord", "guild", provider="discord")
    adding.company.code("ana", "one")
    ended = await adding.ask("DELETE", SLACK)
    assert (ended.status_code, ended.text) == (204, "")
    assert _asked_to_leave(adding) == ["T1"] and adding.signer.left == ["T1"] and adding.signer.workspaces == {}
    assert adding.signer.saw(adding.bots[0]) == {"/slack/workspaces/T1"} and adding.signer.saw(SERVICE_SECRET) >= {"/slack/workspaces/T1"}
    _forgotten(adding)
    assert adding.channels.followed == [("slack", TOMBSTONE)]

    again = await adding.ask("DELETE", SLACK, "dan")
    assert again.status_code == 204 and _asked_to_leave(adding) == ["T1"], "There is nothing to take out."
    _forgotten(adding)


FAULTS = {
    "lost": None,
    "unavailable": refusal(503, "temporarily_unavailable"),
    "elsewhere": refusal(404, "not_found"),
    "unknown": refusal(401, "invalid_client"),
    "not json": "a page",
    "ok but not 204": Reply(200, {}),
}


@pytest.mark.parametrize("fault", FAULTS)
async def test_without_the_services_word_nothing_is_deleted(adding, fault):
    await _in_use(adding, "ana")
    before = adding.company.contents()
    if fault == "lost":
        adding.signer.lost.add("leave")
    else:
        adding.signer.answer["leave"] = FAULTS[fault]
    detail = _refused(await adding.ask("DELETE", SLACK), 502, "sign-in-unreachable")
    assert detail == UNREACHABLE
    after = adding.company.contents()
    # After a lost answer, one more row says for a while that the app may still be on its way out.
    assert len(after["channel_app_tokens"]) == (fault == "lost")
    assert after | {"channel_app_tokens": []} == before and adding.channels.followed == []

    # Lost was only the answer: the app is out. Asking again ends it.
    adding.signer.lost.clear()
    adding.signer.answer.clear()
    assert (await adding.ask("DELETE", SLACK)).status_code == 204
    assert adding.company.block == TOMBSTONE and adding.company.accounts == set()


async def test_a_service_that_is_down_and_one_without_settings(adding, monkeypatch):
    await _in_use(adding, "ana")
    before = adding.company.contents()
    adding.install(settings={name: value for name, value in SETTINGS.items() if name != "HARTMESH_SIGN_IN_SERVICE_ID"})
    _refused(await adding.ask("DELETE", SLACK), 502, "sign-in-unreachable")
    assert _asked_to_leave(adding) == []
    adding.install()

    async def nobody_there(*args, **options):
        raise ServiceNotReached("The service could not be reached.")

    monkeypatch.setattr(chat_leaving, "delete_service_json", nobody_there)
    _refused(await adding.ask("DELETE", SLACK), 502, "sign-in-unreachable")
    assert adding.company.contents() == before


async def test_a_slow_service_is_not_waited_for_longer_than_told(adding, monkeypatch):
    assert chat_leaving.ASK_SECONDS == 20
    await _in_use(adding)
    monkeypatch.setattr(chat_leaving, "ASK_SECONDS", 0.2)
    adding.signer.slow["leave"] = 5
    began = time.monotonic()
    _refused(await adding.ask("DELETE", SLACK), 502, "sign-in-unreachable")
    assert time.monotonic() - began < 4


@pytest.mark.parametrize("error", ["no_workspace", "workspace_taken"])
async def test_an_answer_the_service_did_not_promise_is_no_word_that_the_app_is_out(adding, caplog, error):
    await _in_use(adding, "ana")
    before = adding.company.contents()
    adding.signer.answer["leave"] = refusal(409, error)
    for _ in range(2):
        _refused(await adding.ask("DELETE", SLACK), 502, "sign-in-unreachable")
    assert adding.company.contents() == before and adding.channels.followed == []
    assert [(times, "T1" in line) for line, times in adding.lines(caplog).items() if f"409 {error}" in line] == [(1, True)]


# --- while somebody adds the app ---------------------------------------------------


async def test_adding_waits_until_the_app_is_out(adding):
    """Else the new token would be for an app that is taken out right after."""
    await _in_use(adding, "ana")
    with adding.signer.holding("before leaving") as request:
        ending = asyncio.create_task(adding.ask("DELETE", SLACK))
        await until(request.reached.is_set)
        coming = asyncio.create_task(adding.add("T1", "dan"))
        await until(adding.adding_waits.is_set)
    assert await coming == ("added", None)
    assert (await ending).status_code == 204
    assert set(adding.signer.workspaces) == {"T1"} and adding.company.block["bot_token"] == adding.bots[1]
    assert adding.company.accounts == set() and adding.company.tokens == []


async def test_disconnecting_waits_for_an_exchange_and_leaves_what_it_added(adding):
    await _in_use(adding, "ana")
    adding.signer.workspace = {"id": "T1", "name": "Workspace T1"}
    back = await adding.allow(await adding.start("dan"))
    with adding.signer.holding("authorization_code") as exchange:
        coming = asyncio.create_task(adding.come_back(back, "dan"))
        await until(exchange.reached.is_set)
        ending = asyncio.create_task(adding.ask("DELETE", SLACK))
        await until(adding.disconnecting_waits.is_set)
    _refused(await ending, 409, "app-changed")
    await coming
    assert (await adding.returned("dan"))["returned"] == {"outcome": "added"}
    assert _asked_to_leave(adding) == [] and set(adding.signer.workspaces) == {"T1"} and adding.company.accounts == {"ana"}


async def test_an_exchange_that_does_not_end_is_not_waited_for_for_ever(adding, monkeypatch):
    assert chat_leaving.WAIT_SECONDS == 20
    monkeypatch.setattr(chat_leaving, "WAIT_SECONDS", 0.3)
    await _in_use(adding, "ana")
    adding.company.change(ServiceSignInRow, outcome=None)
    before = adding.company.contents()
    _refused(await adding.ask("DELETE", SLACK), 502, "sign-in-unreachable")
    assert adding.company.contents() == before and _asked_to_leave(adding) == []


async def test_after_a_lost_answer_the_app_may_still_be_on_its_way_out(adding, monkeypatch):
    """The service may do it after all, so an exchange waits until that is over. Pressing again does not."""
    monkeypatch.setattr(changes, "LEAVING_ASKED", timedelta(seconds=2))
    await _in_use(adding)
    adding.signer.lost.add("leave")
    began = time.monotonic()
    _refused(await adding.ask("DELETE", SLACK), 502, "sign-in-unreachable")
    assert await adding.add("T1", "dan") == ("added", None)
    assert time.monotonic() - began >= 2 and adding.company.block["bot_token"] == adding.bots[1]


async def test_a_second_administrator_whose_request_is_still_under_way_holds_adding_up_too(adding):
    await _in_use(adding)
    with adding.signer.holding("before leaving") as first:
        endings = [asyncio.create_task(adding.ask("DELETE", SLACK))]
        await until(first.reached.is_set)
        with adding.signer.holding("before leaving") as second:
            endings.append(asyncio.create_task(adding.ask("DELETE", SLACK, "dan")))
            await until(second.reached.is_set)
            first.go_on.set()
            assert (await endings[0]).status_code == 204
            coming = asyncio.create_task(adding.add("T1", "dan"))
            await until(adding.adding_waits.is_set)
    assert (await endings[1]).status_code in {204, 409}
    assert adding.company.tokens == [], "What the second one claimed goes with it, and nobody waits for it any more."
    assert await coming == ("added", None)
    assert set(adding.signer.workspaces) == {"T1"} and adding.company.block["bot_token"] == adding.bots[1]


async def test_a_crash_after_the_app_was_taken_out(adding, monkeypatch):
    """Slack's own news makes it "removed" then, and pressing again finishes without the service."""
    await _in_use(adding, "ana")
    with monkeypatch.context() as crash:
        crash.setattr(changes, "disconnect", lambda *args, **options: (_ for _ in ()).throw(ConnectionError("gone")))
        assert (await adding.ask("DELETE", SLACK)).status_code == 500
    assert adding.signer.left == ["T1"] and adding.company.accounts == {"ana"}
    changes.mark_removed(adding.company.store, adding.company.block["added"])
    adding.signer.answer["leave"] = refusal(503, "temporarily_unavailable")
    assert (await adding.ask("DELETE", SLACK)).status_code == 204
    assert len(_asked_to_leave(adding)) == 1 and adding.company.block == TOMBSTONE and adding.company.accounts == set()


async def test_slacks_news_of_the_removal_may_come_before_the_answer(adding, monkeypatch):
    await _in_use(adding, "ana")
    disconnect = changes.disconnect

    def after_the_news(store, added, actor):
        assert changes.mark_removed(store, added)
        disconnect(store, added, actor)

    monkeypatch.setattr(changes, "disconnect", after_the_news)
    assert (await adding.ask("DELETE", SLACK)).status_code == 204
    assert adding.company.block == TOMBSTONE


async def test_two_administrators_at_once_both_find_it_disconnected(adding):
    await _in_use(adding, "ana")
    adding.signer.slow["leave"] = 0.2
    answers = await asyncio.gather(adding.ask("DELETE", SLACK), adding.ask("DELETE", SLACK, "dan"))
    assert [answer.status_code for answer in answers] == [204, 204]
    assert adding.company.block == TOMBSTONE and adding.company.accounts == set()


@pytest.mark.parametrize("meanwhile", ["own", "again"])
async def test_what_another_administrator_did_meanwhile_stays(adding, meanwhile):
    await _in_use(adding, "ana")
    with adding.signer.holding("leave") as answer:
        ending = asyncio.create_task(adding.ask("DELETE", SLACK))
        await until(answer.reached.is_set)
        if meanwhile == "own":
            await asyncio.to_thread(changes.use_own, adding.company.store, "dan")
        else:
            await asyncio.to_thread(changes.add, adding.company.store, changes.NewBot(adding.bots[0], "T1", "Workspace T1", "BT1"), "dan")
        before = adding.company.contents()
    _refused(await ending, 409, "app-changed")
    after = adding.company.contents()
    del before["channel_app_tokens"], after["channel_app_tokens"]
    assert after == before and adding.company.accounts == {"ana"}
    # The refused request leaves nothing. Going back to the own app put the provider's token there, to leave with.
    assert adding.company.tokens == ([("leaving", "T1", adding.bots[0])] if meanwhile == "own" else [])


async def test_a_browser_that_goes_away_costs_nothing(adding):
    await _in_use(adding, "ana")
    with adding.signer.holding("leave") as answer:
        ending = asyncio.create_task(adding.ask("DELETE", SLACK))
        await until(answer.reached.is_set)
        ending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await ending
    assert adding.company.block == TOMBSTONE and adding.company.accounts == set()


@pytest.mark.parametrize("place", ["stored", "config.yaml"])
async def test_the_companys_own_app_is_not_ended_here(adding, place):
    if place == "stored":
        adding.company.store.set_provider_config("slack", dict(OWN))
    else:
        adding.configured = dict(OWN)
    adding.company.account("ana")
    before = adding.company.contents()
    _refused(await adding.ask("DELETE", SLACK), 409, "app-changed")
    assert adding.company.contents() == before and _asked_to_leave(adding) == []


# --- back to the own app, and its keys -------------------------------------------


async def test_switching_back_brings_the_old_app_and_lets_the_provider_app_leave(adding):
    await _in_use(adding, "ana")
    back = await adding.ask("PUT", SLACK, "dan", json={"use": "own"})
    assert (back.status_code, back.json()) == (200, {"outcome": "own"})
    assert running_block({}, adding.company.block) == OWN and adding.company.accounts == {"ana"}
    assert adding.company.choice == ("own", "dan") and adding.company.tokens == [("leaving", "T1", adding.bots[0])]
    assert [name for name, _ in adding.channels.followed] == ["slack"]
    before = adding.company.contents()
    _refused(await adding.ask("PUT", SLACK, json={"use": "own"}), 409, "app-changed")
    assert adding.company.contents() == before


async def test_switching_back_works_while_the_provider_app_does_not(adding):
    """Ended, or not offered at all: that is when it is needed."""
    await _in_use(adding)
    adding.word("ended")
    adding.install(settings={})
    assert (await adding.ask("PUT", SLACK, json={"use": "own"})).status_code == 200
    assert adding.company.block == OWN


async def test_removing_the_kept_keys_leaves_the_provider_app_in_use(adding):
    await _in_use(adding, "ana")
    assert adding.company.block["kept"] == KEPT | {"team_id": "T1"}
    gone = await adding.ask("DELETE", SLACK + "/kept", "dan")
    assert (gone.status_code, gone.text) == (204, "")
    assert "kept" not in adding.company.block and adding.company.block["bot_token"] == adding.bots[0] and adding.company.accounts == {"ana"}
    before = adding.company.contents()
    _refused(await adding.ask("DELETE", SLACK + "/kept"), 409, "app-changed")
    _refused(await adding.ask("PUT", SLACK, json={"use": "own"}), 409, "app-changed")
    assert adding.company.contents() == before


ROUTES = [("PUT", SLACK, {"use": "own"}), ("DELETE", SLACK + "/kept", None), ("DELETE", SLACK, None)]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
async def test_only_administrators(adding, method, path, body):
    await _in_use(adding, "ana")
    before = adding.company.contents()
    options = {"json": body} if body else {}
    assert (await adding.ask(method, path, None, **options)).status_code == 403
    _refused(await adding.ask(method, path, "ana", **options), 403, "not-administrator")
    assert adding.company.contents() == before and _asked_to_leave(adding) == []


@pytest.mark.parametrize("body", [{"use": "own", "id": "x"}, {"use": "held"}, {"use": "provider"}, {}, {"use": "own", "more": 1}])
async def test_a_body_that_says_something_else_changes_nothing(adding, body):
    await _in_use(adding)
    before = adding.company.contents()
    assert (await adding.ask("PUT", SLACK, json=body)).status_code == 422
    assert adding.company.contents() == before


async def test_the_stand_in_keeps_to_what_a_service_promises(adding):
    """Each installation takes out only its own, and what was done before is done."""
    adding.signer.workspaces = {"T1": SERVICE_ID, "T2": ANOTHER}

    async def leave(team, **options):
        async with httpx.AsyncClient() as client:
            return (await client.request("DELETE", f"http://127.0.0.1:{adding.signer.port}/slack/workspaces/{team}", json={"token": "made-up"}, **options)).status_code

    ours = {"auth": (SERVICE_ID, SERVICE_SECRET)}
    assert [await leave("T1", **ours), await leave("T1", **ours), await leave("T2", **ours), await leave("T1")] == [204, 204, 409, 401]
    assert adding.signer.workspaces == {"T2": ANOTHER}
