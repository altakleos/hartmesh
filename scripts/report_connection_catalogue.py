"""Print the catalogue availability for a release, in catalogue order."""

import argparse
import json
from datetime import date
from pathlib import Path

CATALOGUE = Path(__file__).resolve().parents[1] / "backend/packages/harness/deerflow/mcp/service_catalog.json"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalogue", type=Path, default=CATALOGUE, nargs="?")
    path = parser.parse_args().catalogue
    document = json.loads(path.read_text(encoding="utf-8"))
    if document["version"] != 1:
        raise ValueError("Unsupported connection catalogue version")
    offered, pending = [], []
    for entry in document["services"]:
        identifier, verified = entry["id"], entry["verified"]
        if verified is None:
            pending.append(identifier)
        else:
            day = date.fromisoformat(verified)
            if day.isoformat() != verified:
                raise ValueError(f"Invalid verification date for {identifier}")
            offered.append(f"{identifier} ({verified})")
    print("Offered services: " + (", ".join(offered) or "none"))
    print("Awaiting verification: " + (", ".join(pending) or "none"))


if __name__ == "__main__":
    main()
