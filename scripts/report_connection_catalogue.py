"""Print the catalogue availability for a release, in catalogue order."""

import argparse
import json
import re
import subprocess
from datetime import date
from pathlib import Path

from release_notes import extract_release_notes

ROOT = Path(__file__).resolve().parents[1]
CATALOGUE_PATH = "backend/packages/harness/deerflow/mcp/service_catalog.json"
CATALOGUE = ROOT / CATALOGUE_PATH


def previous_catalogue(version):
    """The release workflows check out the entire history, including tags."""

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True)

    tags = [
        tag
        for tag in git(
            "tag",
            "--merged",
            "HEAD",
            "--list",
            "v*+hartmesh.*",
            "--sort=-version:refname",
        ).splitlines()
        if tag != f"v{version}"
    ]
    if (
        not tags
        or not git("ls-tree", "--name-only", tags[0], "--", CATALOGUE_PATH).strip()
    ):
        return []
    return json.loads(git("show", f"{tags[0]}:{CATALOGUE_PATH}"))["services"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalogue", type=Path, default=CATALOGUE, nargs="?")
    parser.add_argument(
        "--version",
        help="compare with the previous HartMesh release and check this version's changelog entry",
    )
    args = parser.parse_args()
    document = json.loads(args.catalogue.read_text(encoding="utf-8"))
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
    if args.version:
        notes = extract_release_notes(
            (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), args.version
        )
        current_ids = {entry["id"] for entry in document["services"]}
        removed = [
            entry
            for entry in previous_catalogue(args.version)
            if entry["id"] not in current_ids
        ]
        print(
            "Removed services: "
            + (", ".join(entry["id"] for entry in removed) or "none")
        )
        for entry in removed:
            if not any(
                re.search(
                    r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", notes, re.IGNORECASE
                )
                for name in (entry["id"], entry["name"])
            ):
                parser.exit(
                    1,
                    f"Name the removed service {entry['id']} in the release notes for {args.version}.\n",
                )


if __name__ == "__main__":
    main()
