"""A role goes with the address or the claim the account has after the sign-in, whatever happens meanwhile."""

from datetime import UTC, datetime

import pytest
from support.account_installation import ISSUER, PASSWORD
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway.auth.models import User
from app.gateway.auth.oidc import OIDCIdentity
from app.gateway.auth.user_provisioning import get_or_provision_oidc_user
from deerflow.config.auth_config import OIDCProviderConfig

pytestmark = pytest.mark.asyncio
OLD, NEW = "toni@example.com", "toni.new@example.com"


async def _company_sign_in(installation, *, email=NEW, claims=None, **configured):
    config = OIDCProviderConfig(display_name="Company", issuer=ISSUER, client_id="one", client_secret="FAKE-CREDENTIAL-SENTINEL-NOT-A-KEY", **configured)
    claims = claims or {}
    identity = OIDCIdentity(provider="sso", subject="sub-toni", email=email, email_verified=True, name="Toni", claims=claims, id_token_claims=claims)
    return (await get_or_provision_oidc_user("sso", config, identity, installation.provider))["user"]


async def _toni(installation):
    row = next(row for row in await installation.rows("users") if row["oauth_id"] == "sub-toni")
    return row["email"], row["system_role"]


@pytest.fixture
def before_the_write(installation, monkeypatch):
    """Runs something once, after the sign-in made up its mind and before it writes; notes every role that was stored."""

    def arrange(happens):
        write, waiting, roles = installation.provider.record_sign_in, [happens], []

        async def record(user, **values):
            if waiting:
                await waiting.pop()()
            answer = await write(user, **values)
            roles.append((await _toni(installation))[1])
            return answer

        monkeypatch.setattr(installation.provider, "record_sign_in", record)
        return roles

    return arrange


async def _toni_came_before(installation, role="user"):
    """Whoever has a company account signed in when it was made; without that time it would wait for somebody let in again."""
    await installation.users.create_user(User(email=OLD, system_role=role, oauth_provider="sso", oauth_id="sub-toni", oauth_issuer=ISSUER, last_sign_in_at=datetime.now(UTC)))


async def _created(installation, role):
    # Ana is there so that nobody here is the last administrator.
    await installation.provider.create_user("ana@example.com", PASSWORD, system_role="admin")
    await _toni_came_before(installation, role)


async def test_who_came_once_keeps_the_address_when_the_new_one_is_taken(installation):
    """The first sign-in makes the account and is stored with it, so the next one is an ordinary one."""
    await _company_sign_in(installation, email=OLD)
    await installation.provider.create_user(NEW, PASSWORD)
    assert (await _company_sign_in(installation)).email == OLD


@pytest.mark.parametrize("moment", ["noticed in time", "at the last moment"])
@pytest.mark.parametrize("listed", [[OLD], [NEW], []], ids=["old address listed", "new address listed", "nobody listed"])
@pytest.mark.parametrize("role", ["user", "admin"])
async def test_the_address_that_stays_is_looked_up_when_somebody_else_has_the_new_one(installation, before_the_write, role, listed, moment):
    await _created(installation, role)
    if listed:
        role = "admin" if listed == [OLD] else "user"

    async def casey_takes_it():
        await installation.provider.create_user(NEW, PASSWORD)

    if moment == "noticed in time":
        await casey_takes_it()
        user = await _company_sign_in(installation, admin_emails=listed)
    else:
        stored = before_the_write(casey_takes_it)
        user = await _company_sign_in(installation, admin_emails=listed)
        assert set(stored) == {role}, "not for a moment either"
    assert (user.email, user.system_role) == await _toni(installation) == (OLD, role)
    assert user.last_sign_in_at is not None


async def test_an_address_that_was_lost_makes_nobody_an_administrator_who_existed(installation, before_the_write):
    await _toni_came_before(installation)
    before_the_write(lambda: installation.provider.create_user(NEW, PASSWORD))
    await _company_sign_in(installation, admin_emails=[NEW])
    assert await installation.rows("installation_facts") == []


@pytest.mark.parametrize("role", ["user", "admin"])
async def test_the_role_of_a_claim_counts_without_the_address(installation, before_the_write, role):
    await _created(installation, "admin" if role == "user" else "user")
    before_the_write(lambda: installation.provider.create_user(NEW, PASSWORD))
    user = await _company_sign_in(installation, claims={"groups": ["them"]}, access_claim="groups", access_values=["them"], access_roles={"them": role})
    assert (user.email, user.system_role) == await _toni(installation) == (OLD, role)


async def test_a_sign_in_that_read_the_account_earlier_does_not_bring_the_old_role_back(installation, before_the_write):
    """Two sign-ins of one person: the one with the new address is stored first, the one with the old address after it."""
    await _created(installation, "admin")
    before_the_write(lambda: _company_sign_in(installation, admin_emails=[OLD]))
    await _company_sign_in(installation, email=OLD, admin_emails=[OLD])
    assert await _toni(installation) == (NEW, "user")


async def test_a_new_address_that_is_free_brings_its_role(installation):
    await _created(installation, "user")
    user = await _company_sign_in(installation, admin_emails=[NEW])
    assert (user.email, user.system_role) == await _toni(installation) == (NEW, "admin")
