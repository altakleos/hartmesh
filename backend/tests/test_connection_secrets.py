"""Connections use a separate encryption domain for each stored secret."""

import pytest

from app.connections.cipher import connections_cipher
from app.gateway.provider_keys.cipher import ProviderKeyCipher, UnreadableProviderKey


def test_connection_secrets_bind_row_and_column_across_rotation():
    """A previous secret reads its own row and cannot decrypt another field or domain."""
    old = {"HARTMESH_PROVIDER_KEYS_SECRET": "x" * 32}
    new = {"HARTMESH_PROVIDER_KEYS_SECRET": "y" * 32, "HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS": "x" * 32}
    original = connections_cipher(old)
    rotated = connections_cipher(new)
    field = "service-connection:abc:access"
    wrapped = original.wrap(field, "value")
    assert rotated.unwrap(field, wrapped).under_previous
    for other in ("service-connection:def:access", "service-connection:abc:refresh"):
        with pytest.raises(UnreadableProviderKey):
            rotated.unwrap(other, wrapped)
    with pytest.raises(UnreadableProviderKey):
        ProviderKeyCipher.from_environ(old).unwrap(field, wrapped)
    assert connections_cipher({}) is None
