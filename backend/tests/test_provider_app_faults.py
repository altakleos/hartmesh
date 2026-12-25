"""What a fault means depends on who answers: the vendor of the company's own app, or the provider's sign-in service.

Only a refusal of the person's own access asks for a new sign-in where the
provider's app is used. Every other fault passes by itself or is the
operator's. With the company's own app everything stays as it was.
"""

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from functools import partial
from types import SimpleNamespace

import httpx
import pytest
import sqlalchemy as sa
from support.provider_app import SERVICE_ID, SERVICE_SECRET, SETTINGS
from support.provider_app_company import company as company
from support.provider_app_company import database as database
from support.service_endpoint_stub import Reply
from support.sign_in_service_stub import UNAVAILABLE, App, refusal

from app.connections import lifetime, sign_in
from app.connections.probes import check
from app.connections.sign_in_service import SignInServiceSettings
from app.connections.store import ConnectionRefusal
from deerflow.agent_instances.connection_tools import _GUIDANCE, InstanceConnectionTool
from deerflow.mcp import service_credentials
from deerflow.persistence.service_connections.model import ConnectionClientRow, ServiceSignInRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository

pytestmark = pytest.mark.asyncio
OPERATOR = "the sign-in service does not accept this installation's ID and secret"

# An answer at the token address, then what a renewal comes to with the own app and with the provider's:
# the reason stored at the connection (none: it stays as it is), and whether the own app is marked.
ANSWERS = {
    "the person's access is refused": (refusal(400, "invalid_grant"), ("renewal-refused", False), "renewal-refused"),
    "the app is not known": (refusal(401, "invalid_client"), ("client-replaced", True), None),
    "the app is not known, as 400": (refusal(400, "invalid_client"), ("client-replaced", True), None),
    "another 400": (refusal(400, "invalid_request"), ("renewal-refused", False), None),
    "the word of who declined": (refusal(400, "access_denied"), ("renewal-refused", False), None),
    "a 400 without a word": (Reply(400), ("renewal-refused", False), None),
    "a 401 without a word": (Reply(401), ("renewal-refused", False), None),
    "403 with the word of a refusal": (refusal(403, "invalid_grant"), (None, False), None),
    "409": (refusal(409, "conflict"), (None, False), None),
    "429": (refusal(429, "slow_down", headers={"Retry-After": "30"}), (None, False), None),
    "500": (Reply(500), (None, False), None),
    "503": (UNAVAILABLE, (None, False), None),
    "503 with the word of a refusal": (refusal(503, "invalid_grant"), (None, False), None),
    "another address": (Reply(307, headers={"Location": "https://moved.example.test/token"}), (None, False), None),
    "nothing that can be read": ("<html>Down for a moment</html>", (None, False), None),
    "no access in it": (Reply(200, {"token_type": "Bearer"}), (None, False), None),
    "an access of another kind": (Reply(200, {"access_token": "a", "token_type": "mac"}), (None, False), None),
}


def _own_app_refused(here):
    with here.sessions() as session:
        return session.get(ConnectionClientRow, here.key).refused_at is not None


def _kept(here, before):
    after = here.row("ana")
    return (after.state, after.state_reason, after.version, after.access_token_enc, after.refresh_token_enc) == ("connected", None, before.version, before.access_token_enc, before.refresh_token_enc)


@pytest.mark.parametrize("what", ANSWERS)
async def test_a_renewal_with_the_providers_app(company, what):
    answer, _, reason = ANSWERS[what]
    here = company(own=False)
    await here.connect("ana")
    tool = await here.tool("ana")
    here.end_access("ana")
    before = here.row("ana")
    here.signer.answer["refresh_token"] = answer
    refused = await here.use(tool, "ana")
    row = here.row("ana")
    if reason:
        assert (refused.reason, row.state, row.state_reason) == ("needs-reconnect", "needs-reconnect", reason)
        assert refused.ask_admin is False
        return
    assert refused.reason == "sign-in-unreachable" and refused.tool_artifact is None
    assert "Fern Mail cannot be reached right now" in refused.guidance and "do not tell the person to reconnect it" in refused.guidance
    assert _kept(here, before) and row.refresh_lease_owner is None
    assert here.service.feature("ana", False)["attention"] == here.service.feature("dora", True)["attention"] == 0
    # It works again by itself.
    here.signer.answer.clear()
    assert await here.use(tool, "ana") is None


@pytest.mark.parametrize("what", ANSWERS)
async def test_a_renewal_with_the_own_app_is_as_before(company, monkeypatch, what):
    answer, (reason, marked), _ = ANSWERS[what]
    here = company(own=True)
    await here.connect("ana")
    tool = await here.tool("ana")
    here.end_access("ana")
    # This side always answers in JSON; what cannot be read is the empty object to the product.
    here.vendor.renewal_reply = answer if isinstance(answer, Reply) else Reply(200, [])
    refused = await here.use(tool, "ana")
    row = here.row("ana")
    assert (refused.reason, row.state_reason) == (("needs-reconnect", reason) if reason else ("unreachable", None))
    assert _own_app_refused(here) is marked and here.signer.calls() == []


@pytest.mark.parametrize("what", ANSWERS)
async def test_signing_in_with_the_providers_app(company, what):
    answer, _, reason = ANSWERS[what]
    here = company()
    assert await here.connect("ana") == "connected"
    before = here.row("ana")
    back = await here.browse(await here.begin("ana"))
    here.signer.answer["authorization_code"] = answer
    await here.come_back("ana", back)
    outcome = await here.outcome("ana")
    # A code that is refused asks for another try. Any other fault is not the person's.
    assert outcome["outcome"] == ("exchange-failed" if reason else "sign-in-unreachable")
    assert _kept(here, before), "The connection there was goes on."
    assert here.view("dora")["setup"]["state"] == "ready"


@pytest.mark.parametrize(
    ("answer", "outcome", "marked"),
    [(refusal(400, "invalid_grant"), "exchange-failed", False), (refusal(401, "invalid_client"), "exchange-failed", True), (UNAVAILABLE, "exchange-failed", False)],
    ids=["refused", "app not known", "503"],
)
async def test_signing_in_with_the_own_app_is_as_before(company, answer, outcome, marked):
    here = company(own=True)
    here.vendor.exchange_reply = answer
    assert await here.connect("ana") == outcome
    assert _own_app_refused(here) is marked and here.signer.calls() == []


@pytest.mark.parametrize("maker", ["refuses the person", "refuses the app", "fails"])
async def test_what_the_maker_of_the_app_says_reaches_a_person_only_if_it_is_theirs(company, maker):
    here = company()
    await here.connect("ana")
    here.end_access("ana")
    here.signer.maker = maker
    refused = await here.call("ana")
    theirs = maker == "refuses the person"
    assert refused.reason == ("needs-reconnect" if theirs else "sign-in-unreachable")
    assert here.view("ana")["personal"]["state"] == ("needs-reconnect" if theirs else "connected")
    assert await here.connect("ben") == ("exchange-failed" if theirs else "sign-in-unreachable")


@pytest.mark.parametrize("wrong", ["ID", "secret"])
async def test_a_wrong_id_or_secret_of_the_installation_is_for_the_operator(company, wrong, caplog):
    """A typing mistake must not ask the whole company to sign in again."""
    caplog.set_level(logging.DEBUG)
    here = company()
    await here.connect("ana")
    here.end_access("ana")
    before = here.row("ana")
    begun = await here.browse(await here.begin("ben"))
    name = {"ID": "HARTMESH_SIGN_IN_SERVICE_ID", "secret": "HARTMESH_SIGN_IN_SERVICE_SECRET"}[wrong]
    here.service.store.sign_in_settings = SignInServiceSettings.from_environ(SETTINGS | {name: "mistyped-value"})
    refused = await here.call("ana")
    assert refused.reason == "sign-in-unreachable" and _kept(here, before)
    [line] = [record for record in caplog.records if OPERATOR in record.getMessage()]
    assert (line.levelno, line.name) == (logging.ERROR, "deerflow.mcp.service_connections")
    assert "HARTMESH_SIGN_IN_SERVICE_ID" in line.getMessage() and "HARTMESH_SIGN_IN_SERVICE_SECRET" in line.getMessage()

    # Who was on the way comes back to a sign-in that cannot be finished, and nobody else is sent away.
    await here.come_back("ben", begun)
    assert (await here.outcome("ben"))["outcome"] == ("setup-needed" if wrong == "ID" else "sign-in-unreachable")
    with pytest.raises(ConnectionRefusal) as sent_away:
        await here.begin("ben")
    assert sent_away.value.reason == "sign-in-unreachable" and here.row("ben") is None
    assert len([record for record in caplog.records if OPERATOR in record.getMessage()]) == 1, "One line, however often it is met."
    for value in (SERVICE_ID, SERVICE_SECRET, "mistyped-value", *here.signer.issued):
        assert value not in caplog.text

    # Put right, the same connection goes on.
    here.service.store.sign_in_settings = SignInServiceSettings.from_environ(SETTINGS)
    assert await here.call("ana") is None and here.row("ana").id == before.id


@pytest.mark.parametrize(
    ("fault", "outcome"),
    [("access_denied", "declined"), ("invalid_scope", "service-refused"), ("temporarily_unavailable", "sign-in-unreachable"), ("temporarily_unavailable, stopped", "sign-in-stopped"), ("temporarily_unavailable, ended", "sign-in-stopped")],
)
async def test_coming_back_with_a_fault(company, fault, outcome):
    here = company()
    error, _, word = fault.partition(", ")
    if error == "access_denied":
        here.signer.declines = True
    elif error == "invalid_scope":
        here.signer.apps[here.key] = App(scopes=("openid",))
    url = await here.begin("ana")
    # It is stopped just after it was asked for its word.
    if word:
        here.says(word)
    elif error == "temporarily_unavailable":
        here.signer.apps[here.key].state = "stopped"
    back = await here.browse(url)
    assert back == {"error": error, "state": back["state"]}
    await here.come_back("ana", back)
    assert (await here.outcome("ana"))["outcome"] == outcome
    assert here.signer.requests_to("/fennel/token") == [] and here.row("ana") is None


async def test_the_same_faults_on_the_way_back_from_the_vendor_are_as_before(company):
    here = company(own=True)
    here.vendor.authorization_error = "temporarily_unavailable"
    assert await here.connect("ana") == "service-refused"


async def test_a_stopped_app_goes_on_for_who_is_connected_and_an_ended_one_keeps_them(company):
    here = company()
    await here.connect("ana")
    begun = await here.browse(await here.begin("ben"))
    here.signer.apps[here.key].state = "stopped"
    here.end_access("ana")
    assert await here.call("ana") is None
    await here.come_back("ben", begun)
    assert (await here.outcome("ben"))["outcome"] == "sign-in-unreachable"
    here.signer.apps[here.key].state = "ended"
    here.end_access("ana")
    assert (await here.call("ana")).reason == "sign-in-unreachable"
    assert here.view("ana")["personal"]["state"] == "connected"
    here.signer.apps[here.key].state = "open"
    assert await here.call("ana") is None


@pytest.mark.parametrize("fault", ["slow", "lost", "not there"])
async def test_a_service_that_does_not_answer_changes_nothing(company, monkeypatch, fault):
    here = company()
    await here.connect("ana")
    here.end_access("ana")
    before = here.row("ana")
    begun = await here.browse(await here.begin("ben"))
    again = await here.browse(await here.begin("ana"))
    kinds = ("refresh_token", "authorization_code")
    if fault == "slow":
        here.signer.slow = dict.fromkeys(kinds, 1.0)
    elif fault == "lost":
        here.signer.lost = set(kinds)
    else:
        here.signer._server.server_close()
    with monkeypatch.context() as patch:
        # The real waits are ten and fifteen seconds.
        patch.setattr(service_credentials, "REFRESH_SECONDS", 0.4)
        patch.setattr(sign_in, "post_service", partial(sign_in.post_service, timeout=0.4))
        refused = await here.call("ana")
        assert refused.reason == "sign-in-unreachable" and _kept(here, before)
        for person, back in (("ben", begun), ("ana", again)):
            await here.come_back(person, back)
            assert (await here.outcome(person))["outcome"] == "sign-in-unreachable"
    assert here.row("ben") is None and _kept(here, before)
    if fault == "not there":
        return
    here.signer.slow, here.signer.lost = {}, set()
    assert await here.call("ana") is None
    assert await here.connect("ben") == "connected"


async def test_a_connection_works_until_its_access_has_run_out(company):
    """It is renewed a minute early. While that cannot be done, the access there is still counts."""
    here = company()
    await here.connect("ana")
    here.change("ana", access_expires_at=time.time() + 40)
    here.signer.answer["refresh_token"] = UNAVAILABLE
    assert await here.call("ana") is None
    assert len(here.signer.requests_to("/fennel/token")) > 1
    here.change("ana", access_expires_at=time.time() - 1)
    assert (await here.call("ana")).reason == "sign-in-unreachable"


@pytest.mark.parametrize("reason", ["unreachable", "busy"])
async def test_the_own_app_is_renewed_before_it_is_used_as_ever(company, monkeypatch, reason):
    here = company(own=True)
    await here.connect("ana")
    tool = await here.tool("ana")
    here.change("ana", access_expires_at=time.time() + 40)
    if reason == "unreachable":
        here.vendor.renewal_reply = Reply(503)
    else:
        monkeypatch.setattr(service_credentials, "LEASE_WAIT_SECONDS", 0.3)
        row = here.row("ana")
        with here.sessions.begin() as session:
            assert ServiceConnectionRepository(session).claim_refresh(row.id, version=row.version, lease_owner="another")
    assert (await here.use(tool, "ana")).reason == reason


async def test_an_access_the_service_refuses_early_is_no_reason_to_sign_in_again(company):
    here = company()
    await here.connect("ana")
    tool = await here.tool("ana")
    here.vendor.expire_access(here.tokens("ana")[0])
    here.change("ana", access_expires_at=time.time() + 40)
    here.signer.answer["refresh_token"] = UNAVAILABLE
    assert (await here.use(tool, "ana")).reason == "sign-in-unreachable"
    assert here.row("ana").state == "connected"


async def test_a_check_says_that_it_does_not_work_right_now(company):
    here = company()
    await here.connect("ana")
    here.end_access("ana")
    here.signer.answer["refresh_token"] = UNAVAILABLE
    assert await check(here.service, here.slug, "personal", "ana") == {"state": "connected", "tool_count": None, "problem": "sign-in-unreachable"}
    here.signer.answer.clear()
    assert (await check(here.service, here.slug, "personal", "ana"))["problem"] is None


async def test_a_code_that_is_used_too_old_or_for_another_is_refused_and_can_be_tried_again(company):
    here = company()
    back = await here.browse(await here.begin("ana"))
    await here.come_back("ana", back)
    await here.come_back("ana", back)  # The page is loaded once more.
    assert len(here.signer.requests_to("/fennel/token")) == 1
    assert (await here.outcome("ana"))["outcome"] == "connected"

    before = here.row("ana")
    late = await here.browse(await here.begin("ana"))
    for wrong in (back["code"], late["code"]):
        here.signer.now = (lambda: time.time() + 61) if wrong == late["code"] else time.time
        fresh = await here.browse(await here.begin("ana")) if wrong != late["code"] else late
        await here.come_back("ana", {**fresh, "code": wrong})
        assert (await here.outcome("ana"))["outcome"] == "exchange-failed"
    # The proof of one sign-in does not fit the code of another.
    here.signer.now = time.time
    one, two = [await here.browse(await here.begin("ana")) for _ in range(2)]
    await here.come_back("ana", {**one, "code": two["code"]})
    assert (await here.outcome("ana"))["outcome"] == "exchange-failed" and _kept(here, before)
    assert await here.connect("ana") == "reconnected"


async def test_what_the_service_says_is_told_without_anything_secret(company):
    here = company()
    here.signer.answer["authorization_code"] = Reply(400, {"error": "invalid_grant", "error_description": f"{SERVICE_ID} {SERVICE_SECRET} leaked", "refresh_token": "sealed"})
    back = await here.browse(await here.begin("dora"))
    await here.come_back("dora", back)
    told = await here.outcome("dora")
    assert told["outcome"] == "exchange-failed" and told["detail"] == "invalid_grant: [redacted] [redacted] leaked"
    # A member is told what happened and nothing of what was said.
    await here.connect("ana")
    here.signer.answer["authorization_code"] = refusal(400, "invalid_grant")
    await here.come_back("ana", await here.browse(await here.begin("ana")))
    assert (await here.outcome("ana"))["detail"] is None


async def test_a_synth_is_told_the_same(company):
    """The words of a call through a synth, and the reason kept with its run."""
    tool = InstanceConnectionTool.model_construct(service_id="fern-mail", service_name="Fern Mail", connection_name="fern-mail")
    cause = service_credentials.ServiceConnectionUnavailable("sign-in-unreachable", service="Fern Mail")
    refused = tool._refusal(cause.reason, cause)
    assert (refused.reason, refused.guidance) == ("sign-in-unreachable", cause.guidance)
    assert refused.reason in _GUIDANCE, "A reason that is not known is kept as another."


async def test_the_stand_in_tells_one_word_for_each_app_to_who_it_knows(company):
    here = company()
    here.signer.apps["moss"].state, here.signer.apps["reed"].state = "stopped", "ended"
    address = here.signer.url("/status")
    async with httpx.AsyncClient() as client:
        assert (await client.get(address, auth=(SERVICE_ID, SERVICE_SECRET))).json() == {"fennel": "open", "moss": "stopped", "reed": "ended"}
        for wrong in (None, (SERVICE_ID, "another"), ("nobody", SERVICE_SECRET)):
            assert (await client.get(address, auth=wrong)).status_code == 401
    assert here.signer.saw(SERVICE_SECRET) == {"/status"}


async def test_a_sign_in_that_takes_too_long_ends_at_a_plain_page(company):
    here = company()
    here.signer.takes = 15 * 60 + 1
    assert (await here.browse(await here.begin("ana"))).status == 400
    here.signer.takes = 15 * 60
    assert await here.connect("ana") == "connected"


async def test_a_running_gateway_forgets_an_accounts_name_nobody_reads(company, monkeypatch, caplog):
    here = company()
    await here.come_back("ana", {"state": (await here.browse(await here.begin("ana")))["state"], "error": "access_denied"})
    monkeypatch.setattr(lifetime, "FORGET_SECONDS", 0.05)
    monkeypatch.setattr(lifetime, "build_service", lambda config: here.service)
    forget, faults = ServiceConnectionRepository.forget_accounts, []

    def fails_when_told(repository, now):
        if faults:
            raise faults.pop()
        return forget(repository, now)

    monkeypatch.setattr(ServiceConnectionRepository, "forget_accounts", fails_when_told)

    def leave_a_name():
        with here.sessions.begin() as session:
            session.execute(sa.update(ServiceSignInRow).values(outcome_account="ana@example.test", outcome_at=datetime.now(UTC) - timedelta(minutes=11)))

    async def name(seconds):
        until = time.monotonic() + seconds
        while True:
            with here.sessions() as session:
                found = session.scalar(sa.select(ServiceSignInRow.outcome_account))
            if found is None or time.monotonic() > until:
                return found
            await asyncio.sleep(0.05)

    def warnings():
        return [record for record in caplog.records if "names of refused accounts" in record.getMessage()]

    leave_a_name()
    faults.append(RuntimeError("no such table"))
    async with lifetime.connection_service_lifetime(SimpleNamespace(state=SimpleNamespace()), None):
        # The tables may not be there before the service has started, so nothing is tried and nothing is said.
        assert await name(0.5) and faults and not warnings()
        faults.clear()
        here.service.startup()
        assert await name(0) is None, "What was left when a Gateway stopped goes when the next one starts."
        leave_a_name()
        assert await name(10) is None
        # Failures are not the end of it, and are said once, not every minute.
        faults += [RuntimeError("the database is away"), RuntimeError("the database is away")]
        leave_a_name()
        assert await name(10) is None
        assert [record.levelname for record in warnings()] in (["WARNING"], ["WARNING", "INFO"])
    leave_a_name()
    assert await name(0.5), "Nothing goes on after the Gateway has stopped."
