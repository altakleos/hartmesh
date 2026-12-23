"""A private account at the company's sign-in gets a code of its own.

The two refusals that usually mean "you picked the wrong account" (an email
domain the deployment does not allow, a token the admission claim does not
admit) carry one code, and only the sign-in that follows such a refusal asks
the identity provider to let the person choose an account. Every other refusal
keeps its code.
"""

from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from test_oidc_auth import _provider_config, _start_oidc_login

from app.gateway.auth.oidc import OIDCIdentity
from app.gateway.auth.repositories.sqlite import NoSeatLeft
from app.gateway.auth.user_provisioning import get_or_provision_oidc_user
from deerflow.config.auth_config import OIDCProviderConfig

_ISSUER = "https://issuer.example.com"


class _Accounts:
    """The few reads and writes a first sign-in makes."""

    def __init__(self, *, disabled=False, existing=None, holder=None, full=False) -> None:
        self.disabled, self.existing, self.holder, self.full = disabled, existing, holder, full

    async def is_identity_disabled(self, issuer, subject):
        return self.disabled

    async def get_user_by_oauth(self, provider, subject):
        return self.existing

    async def get_user_by_email(self, email):
        return self.holder

    async def create_oauth_user(self, **values):
        assert self.full, "no refusal here ends in an account"
        raise NoSeatLeft(1, 1)


def _config(**values) -> OIDCProviderConfig:
    return OIDCProviderConfig(display_name="Company", issuer=_ISSUER, client_id="client", client_secret="FAKE-CREDENTIAL-SENTINEL-NOT-A-KEY", **values)


def _identity(email="pat@example.com", *, verified=True, claims=None) -> OIDCIdentity:
    return OIDCIdentity(provider="sso", subject="sub-pat", email=email, email_verified=verified, name="Pat", claims=claims or {}, id_token_claims=claims or {}, userinfo_claims={})


async def _refusal(accounts, config, identity) -> tuple[int, str | None]:
    with pytest.raises(Exception) as refused:
        await get_or_provision_oidc_user("sso", config, identity, accounts)
    return refused.value.status_code, getattr(refused.value, "redirect_code", None)


@pytest.mark.asyncio
async def test_an_address_from_a_domain_that_is_not_allowed_is_the_wrong_account() -> None:
    config = _config(allowed_email_domains=["company.example"])

    assert await _refusal(_Accounts(), config, _identity("pat@private.example")) == (403, "sso_wrong_account")


@pytest.mark.asyncio
@pytest.mark.parametrize("claims", [{}, {"groups": []}, {"groups": ["visitors"]}], ids=["missing", "empty", "not-admitted"])
async def test_a_token_the_admission_claim_does_not_admit_is_the_wrong_account(claims) -> None:
    config = _config(access_claim="groups", access_values=["staff"])

    assert await _refusal(_Accounts(), config, _identity(claims=claims)) == (403, "sso_wrong_account")


_OTHER_ISSUER = SimpleNamespace(disabled_at=None, released_at=None, oauth_provider="sso", oauth_id="sub-pat", oauth_issuer="https://elsewhere.example.com", password_hash=None)

# The status and code each other refusal had before; the route maps a missing code by the status.
_OTHER_REFUSALS = {
    "turned-off": (_Accounts(disabled=True), {}, {}, (403, "sso_access_off")),
    "unverified-email": (_Accounts(), {}, {"verified": False}, (403, None)),
    "no-email": (_Accounts(), {}, {"email": ""}, (403, "sso_email_unusable")),
    "unusable-email": (_Accounts(), {}, {"email": "not-an-address"}, (403, "sso_email_unusable")),
    "email-held-by-a-password": (_Accounts(holder=SimpleNamespace(password_hash="x")), {}, {}, (409, None)),
    "email-held-by-a-provider-account": (_Accounts(holder=SimpleNamespace(password_hash=None, oauth_provider="sso", oauth_id="sub-other", oauth_issuer=_ISSUER, id="other")), {}, {}, (409, "sso_email_taken")),
    "creation-off": (_Accounts(), {"auto_create_users": False}, {}, (403, None)),
    "another-issuer": (_Accounts(existing=_OTHER_ISSUER), {}, {}, (403, None)),
    "no-seat": (_Accounts(full=True), {}, {}, (403, "no_seats_left")),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("name", _OTHER_REFUSALS)
async def test_every_other_refusal_keeps_its_code(name, monkeypatch: pytest.MonkeyPatch) -> None:
    accounts, configured, asserted, expected = _OTHER_REFUSALS[name]
    if name == "unusable-email":
        from app.gateway.auth.models import User

        async def refuse_the_address(**values):
            User(email=values["email"])

        monkeypatch.setattr(accounts, "create_oauth_user", refuse_the_address)

    assert await _refusal(accounts, _config(**configured), _identity(**asserted)) == expected


async def _authorization_query(monkeypatch, path: str, **configured) -> dict[str, list[str]]:
    response = await _start_oidc_login(monkeypatch, _provider_config(**configured), path=path)
    assert response.status_code == 302
    return parse_qs(urlsplit(response.headers["location"]).query)


@pytest.mark.asyncio
async def test_the_provider_is_asked_to_let_one_choose_only_when_the_page_asks(monkeypatch: pytest.MonkeyPatch) -> None:
    plain = await _authorization_query(monkeypatch, "/api/v1/auth/oauth/keycloak")
    asked = await _authorization_query(monkeypatch, "/api/v1/auth/oauth/keycloak?prompt=select_account")

    assert "prompt" not in plain
    assert asked["prompt"] == ["select_account"]
    assert set(asked) == set(plain) | {"prompt"}


@pytest.mark.asyncio
@pytest.mark.parametrize("asked", ["none", "login", "consent", "select_account%20consent", ""])
async def test_no_other_prompt_can_be_asked_for_through_the_address(monkeypatch: pytest.MonkeyPatch, asked) -> None:
    query = await _authorization_query(monkeypatch, f"/api/v1/auth/oauth/keycloak?prompt={asked}")

    assert "prompt" not in query


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "configured,sent",
    [
        ("login", "login select_account"),
        ("login%20consent", "login consent select_account"),
        ("login+select_account", "login select_account"),
        # "none" forbids any screen, so it cannot stand beside a choice.
        ("none", "select_account"),
    ],
)
async def test_asking_to_choose_keeps_a_prompt_the_operator_configured(monkeypatch: pytest.MonkeyPatch, configured, sent) -> None:
    endpoint = f"https://issuer.example.com/auth?prompt={configured}&tenant=acme"

    query = await _authorization_query(monkeypatch, "/api/v1/auth/oauth/keycloak?prompt=select_account", authorization_endpoint=endpoint)

    assert query["prompt"] == [sent]
    assert query["tenant"] == ["acme"]
