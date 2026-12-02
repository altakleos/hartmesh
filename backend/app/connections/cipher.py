"""Domain-separated wrapping for catalogue connection credentials."""

from collections.abc import Mapping

from app.gateway.provider_keys.cipher import ProviderKeyCipher

CONNECTIONS_LABEL = b"hartmesh-connections/v1"


def connections_cipher(environ: Mapping[str, str]) -> ProviderKeyCipher | None:
    return ProviderKeyCipher.from_environ(environ, label=CONNECTIONS_LABEL)
