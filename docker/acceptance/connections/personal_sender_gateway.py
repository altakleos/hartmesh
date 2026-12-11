"""A disposable candidate Gateway using its shipped app and an offline mail provider."""

import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from personal_sender_provider import Mail
from support import service_endpoint_stub
from support.service_examples import example_entry

from deerflow.mcp import personal_network
from deerflow.mcp.service_catalog import ServiceCatalog


def offline_client(mail):
    # Give the personal-connection client a private copy of its transport dependencies.
    # The model, PostgreSQL, external auth and every other Gateway dependency keep their normal clients.
    spec = importlib.util.spec_from_file_location(
        "candidate_personal_network", personal_network.__file__
    )
    local = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(local)
    local.httpx = SimpleNamespace(**vars(httpx))
    with patch.object(service_endpoint_stub, "personal_network", local):
        service_endpoint_stub.route_service_stubs(
            SimpleNamespace(setattr=setattr), mail
        )
    return local.personal_httpx_client_factory


def catalogue(mail, *, verification=False):
    entry = example_entry("sample-mail")
    pins = {
        "issuer": mail.origin,
        "mcp_url": mail.endpoint("mcp"),
        "authorization_endpoint": mail.endpoint("authorize"),
        "token_endpoint": mail.endpoint("token"),
        "resource": mail.endpoint("mcp"),
        "verified": None,
    }
    return ServiceCatalog(
        [entry.model_copy(update=pins)], (), verification=verification
    )


def create_app():
    import atexit

    if os.environ.get("HARTMESH_SYNTHETIC_PERSONAL_SENDERS") != "signed-disposable":
        raise RuntimeError("This fixture requires the signed disposable installation")
    from app.connections import service
    from app.gateway.app import app
    from deerflow.mcp import service_http

    mail = Mail()
    mail.__enter__()
    atexit.register(mail.__exit__, None, None, None)
    Path("/tmp/personal-sender-provider.port").write_text(str(mail.port))
    client = offline_client(mail)
    service.configured_service_catalog = lambda _config, *, verification=False: catalogue(
        mail, verification=verification
    )
    personal_network.personal_httpx_client_factory = (
        service_http.personal_httpx_client_factory
    ) = client
    return app
