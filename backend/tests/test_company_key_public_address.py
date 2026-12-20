"""Company keys at a typed-in address are called only by clients that refuse private addresses.

Such keys get ``endpoint_policy: public``. With tenant-written endpoints on,
that routes each model call through clients that check the address on every
call and never follow a redirect. The calls go over a socket to loopback stubs,
as in ``test_custom_model_endpoints``, whose fixtures these tests share.
"""

from __future__ import annotations

import pytest
from support.model_endpoint_stubs import MODEL_ID
from test_custom_model_endpoints import KEY, _calls, _tenant_written, deployment, network, stubs  # noqa: F401 - fixtures

from deerflow.config import company_keys
from deerflow.config.app_config import get_app_config
from deerflow.config.company_keys import CompanyKey
from deerflow.config.model_provider_catalog import load_providers
from deerflow.models.factory import create_chat_model


@pytest.mark.parametrize("provider", [None, "openai"], ids=["address-key", "provider-key-elsewhere"])
def test_a_written_address_that_redirects_is_refused_at_the_call(provider, stubs, monkeypatch):  # noqa: F811
    service, elsewhere = stubs(), stubs()
    # The written address is allowed; the address it redirects to is private and is not.
    _tenant_written(monkeypatch, service)
    service.redirect_to = f"{elsewhere.base_url()}/chat/completions"
    written = CompanyKey(id="written", sequence=1, provider=provider, address=service.base_url(), key=KEY, models=(MODEL_ID,), own_address=False)
    company_keys.hold([written], load_providers(None).providers, version=1)

    name = f"{provider}:{MODEL_ID}" if provider else company_keys.address_row_name(service.base_url(), MODEL_ID)
    assert get_app_config().get_model_config(name).endpoint_policy == "public"
    model = create_chat_model(name, attach_tracing=False, max_retries=0, timeout=5)
    for call in _calls(model):
        with pytest.raises(Exception):
            call()

    assert service.calls() == [("POST", "/v1/chat/completions")] * 2
    assert elsewhere.connections == 0


def test_the_products_check_of_a_written_address_that_redirects_is_refused(stubs, monkeypatch):  # noqa: F811
    """The check of a key (``model_checks``) is built through the same clients as a person's call."""
    import asyncio

    from app.gateway.provider_keys import model_checks
    from deerflow.config.company_keys import KeyRef
    from deerflow.config.key_states import CheckTarget

    service, elsewhere = stubs(), stubs()
    _tenant_written(monkeypatch, service)
    service.redirect_to = f"{elsewhere.base_url()}/chat/completions"
    written = CompanyKey(id="written", sequence=1, provider=None, address=service.base_url(), key=KEY, models=(MODEL_ID,), own_address=False)
    company_keys.hold([written], load_providers(None).providers, version=1)
    name = company_keys.address_row_name(service.base_url(), MODEL_ID)
    target = CheckTarget(key=KeyRef("company", "written"), model=MODEL_ID, entry=name, row=name, purpose="asked", config=get_app_config())

    outcome = asyncio.run(model_checks.send(target))

    assert outcome.works is False
    assert service.calls() == [("POST", "/v1/chat/completions")]
    assert elsewhere.connections == 0
