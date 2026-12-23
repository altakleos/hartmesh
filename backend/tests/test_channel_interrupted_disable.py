"""A refusal survives a stop before the command's first hold, even if an enable follows."""

from datetime import UTC, datetime, timedelta

import pytest
from test_channel_connect_issuance import _CONNECT
from test_channel_connect_issuance import stores as stores

from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.accounts import AccountsCommand
from app.gateway.auth.models import User
from deerflow.persistence.channel_connections import ChannelConnectionRepository, ChannelCredentialCipher

pytestmark = [pytest.mark.anyio, pytest.mark.parametrize("stores", ["sqlite", "postgres"], indirect=True)]
_ISSUER = "https://login.example.com"


@pytest.mark.parametrize("legacy", [False, True])
async def test_interrupted_disable_cannot_restore_a_code_or_replay(stores, legacy):
    users, issuing, peer, client = stores
    worker = ChannelConnectionRepository(peer.session_factory, cipher=ChannelCredentialCipher.from_key("test"))
    owner = await users.create_user(User(email="user@example.com", oauth_provider="sso", oauth_id="one", oauth_issuer=_ISSUER))
    prior = await users.create_user(User(email="prior@example.com"))
    target = {"provider": "slack", "workspace_id": "workspace", "external_account_id": "prior"}
    binding = await worker.upsert_connection(**target, owner_user_id=str(prior.id))
    await worker.store_credentials(binding["id"], access_token="offline")
    credentials = await worker.get_credentials(binding["id"])
    assert credentials is not None
    if legacy:
        first, second = "delivered", "pending"
        for state in (first, second):
            await issuing.create_oauth_state(owner_user_id=str(owner.id), provider="slack", state=state, expires_at=datetime.now(UTC) + timedelta(minutes=10))
    else:
        async with client(owner, issuing) as browser:
            first = (await browser.post(_CONNECT)).json()["code"]
            second = (await browser.post(_CONNECT)).json()["code"]
    delivered = {**target, "external_account_id": "existing", "state": first, "platform_event_id": "event-1"}
    assert await worker.confirm_binding(**delivered)
    assert (await worker.confirm_binding(**delivered)).replayed

    # Stop immediately after recording the refusal, before _disable_reach.
    await users.disable_identity(_ISSUER, "one", actor=OPERATOR)
    command = AccountsCommand(users, schedules=None, tokens=None, channel_connections=peer)
    assert (await command.run("enable", email=owner.email))["verdict"] == "enabled"

    replay = await worker.confirm_binding(**delivered)
    transfer = await worker.confirm_binding(**target, state=second, platform_event_id="event-2")
    assert (replay, transfer) == (None, None)
    assert (await worker.find_connection_by_external_identity(**target))["id"] == binding["id"]
    assert await worker.get_credentials(binding["id"]) == credentials
    assert await peer.get_binding_connection_id(owner_user_id=str(owner.id), provider="slack", attempt_id=peer.hash_state(first)) is None


@pytest.mark.parametrize("when", ["before_insert", "stale_account_write", "after_insert", "after_insert_still_disabled"])
async def test_interrupted_disable_fences_in_flight_issuance(stores, monkeypatch, when):
    users, issuing, peer, client = stores
    owner = await users.create_user(User(email="user@example.com", oauth_provider="sso", oauth_id="one", oauth_issuer=_ISSUER))
    issue = issuing.create_oauth_state_within_cap
    attempted = []

    async def interrupt(**kwargs):
        attempted.append(kwargs["state"])
        inserted = when.startswith("after_insert")
        if inserted:
            assert await issue(**kwargs)
        await users.disable_identity(_ISSUER, "one", actor=OPERATOR)
        if when == "stale_account_write":
            await users.update_user(owner.model_copy(update={"email": "changed@example.com"}))
        if when != "after_insert_still_disabled":
            assert (await AccountsCommand(users, schedules=None, tokens=None).run("enable", issuer=_ISSUER, subject="one"))["verdict"] == "enabled"
        return inserted or await issue(**kwargs)

    monkeypatch.setattr(issuing, "create_oauth_state_within_cap", interrupt)
    async with client(owner, issuing) as browser:
        response = await browser.post(_CONNECT)
    [code] = attempted
    transfer = await peer.confirm_binding(provider="slack", state=code, external_account_id="other", workspace_id="workspace")
    assert (response.status_code, code in response.text, transfer) == (409, False, None)
    refreshed = await users.get_user_by_id(str(owner.id))
    assert refreshed.token_version == owner.token_version + 1
    if refreshed.disabled_at is None:
        async with client(refreshed, peer) as fresh:
            assert (await fresh.post(_CONNECT)).status_code == 200


async def test_enable_retires_only_personal_codes_of_the_refused_identity(stores):
    users, issuing, peer, _ = stores
    owner = await users.create_user(User(email="user@example.com", oauth_provider="sso", oauth_id="one", oauth_issuer=_ISSUER))
    sibling = await users.create_user(User(email="other@example.com", oauth_provider="second", oauth_id="one", oauth_issuer=_ISSUER))
    expires = datetime.now(UTC) + timedelta(minutes=10)
    for account in (owner, sibling):
        await issuing.create_oauth_state(owner_user_id=str(account.id), provider="telegram", state=account.email, expires_at=expires)
    managed = dict(owner_user_id=str(owner.id), provider="telegram", expires_at=expires, metadata={"telegram_bot_link_id": "managed-link"})
    await issuing.create_oauth_state(state="managed", **managed)
    await issuing.create_oauth_state(owner_user_id="unrelated", provider="telegram", state="other", expires_at=expires)

    assert not await users.enable_identity(_ISSUER, "one", actor=OPERATOR)
    assert await peer.get_pending_binding_metadata(provider="telegram", state=owner.email) == {}
    assert await users.disable_identity(_ISSUER, "one", actor=OPERATOR)
    # The refusal itself ends both kinds.
    assert await peer.count_oauth_states(owner_user_id=str(owner.id), provider="telegram", active_only=True) == 0
    await issuing.create_oauth_state(state="managed later", **managed)
    assert await users.enable_identity(_ISSUER, "one", actor=OPERATOR)
    for account in (owner, sibling):
        assert await peer.consume_oauth_state(provider="telegram", state=account.email) is None
        assert (await users.get_user_by_id(str(account.id))).token_version == account.token_version + 1
    assert await peer.count_oauth_states(owner_user_id=str(owner.id), provider="telegram", active_only=True) == 1
    assert await peer.consume_oauth_state(provider="telegram", state="other")
