"""Load the same synthetic service definitions shipped as operator examples."""

import os
from pathlib import Path

from deerflow.mcp.service_catalog import ServiceCatalog, ServiceEntry, load_service_pack

EXAMPLE_PACK = Path(os.environ["CONNECTION_FIXTURE_EXAMPLE_PATH"]) if "CONNECTION_FIXTURE_EXAMPLE_PATH" in os.environ else Path(__file__).resolve().parents[3] / "deploy/compose/examples/product"


def example_catalogue(*, verification: bool = True) -> ServiceCatalog:
    return load_service_pack(EXAMPLE_PACK, verification=verification)


def example_entry(identifier: str) -> ServiceEntry:
    entry = example_catalogue().entry(identifier)
    if entry is None:
        raise KeyError(identifier)
    return entry
