"""A service's view says where its client keeps what a person chose to always allow.

``approvals_address`` comes from the client entry of the provider's pack; the
browser shows its sentences only where it is set.
"""

from types import SimpleNamespace

import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker
from support.service_examples import example_catalogue

from app.connections.service import build_service
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow


def _service(tmp_path, catalogue):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'connections.db'}")
    for model in (ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow):
        model.__table__.create(engine)
    cfg = SimpleNamespace(database=SimpleNamespace(backend="sqlite"), connection_sign_in=SimpleNamespace(public_base_url="https://app.example.org", verification=True))
    service = build_service(cfg, environ={"HARTMESH_PROVIDER_KEYS_SECRET": "x" * 40}, sessions=sessionmaker(engine, expire_on_commit=False), read_extensions=lambda: {"mcpServers": {}}, catalog=catalogue)
    service.set_enabled("sample-mail", True, "admin")
    service.set_enabled("sample-reach", True, "admin")
    return service


def test_the_view_carries_the_clients_approvals_address_for_everyone(tmp_path):
    service = _service(tmp_path, example_catalogue())
    assert service.service_view("sample-mail", "ana", False)["approvals_address"] == "console.example.com/approvals"
    assert service.service_view("sample-mail", "admin", True)["approvals_address"] == "console.example.com/approvals"


def test_a_client_without_one_says_none(tmp_path):
    catalogue = example_catalogue()
    catalogue._clients = {key: value.model_copy(update={"approvals_address": None}) for key, value in catalogue._clients.items()}
    service = _service(tmp_path, catalogue)
    assert service.service_view("sample-mail", "ana", False)["approvals_address"] is None
    assert service.service_view("sample-reach", "ana", False)["approvals_address"] is None
