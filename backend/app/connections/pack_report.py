"""Compare service packs without loading either into the Gateway."""

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from deerflow.config.model_provider_catalog import load_providers
from deerflow.mcp.service_catalog import ServiceEntry, load_service_pack
from deerflow.mcp.service_pack import pack_summary
from deerflow.mcp.theme_pack import load_themes

_ADDRESSES = ("mcp_url", "authorization_endpoint", "token_endpoint", "registration_endpoint", "revocation_endpoint")
_TESTED = (
    *_ADDRESSES,
    "client",
    "token_endpoint_auth_method",
    "scopes",
    "authorize_params",
    "resource",
    "issuer",
    "account_label",
    "kinds",
    "key_fields",
    "tools",
)


def _previous_entries(path: Path) -> tuple[ServiceEntry, ...]:
    if path.is_dir():
        catalogue = load_service_pack(path)
        if catalogue.report.state != "ready":
            raise ValueError("Previous pack cannot be read")
        return catalogue.valid_entries()
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("version") != 1 or not isinstance(document.get("services"), list):
        raise ValueError("Expected a service pack directory or a version 1 catalogue file")
    return tuple(ServiceEntry.model_validate({field: value for field, value in item.items() if field in ServiceEntry.model_fields}) for item in document["services"])


def _credential_names(entry: ServiceEntry) -> frozenset[str]:
    return frozenset(field.name for field in entry.key_fields or ())


def _hosts(entry: ServiceEntry) -> frozenset[str]:
    return frozenset(host for field in _ADDRESSES if (host := urlsplit(getattr(entry, field) or "").hostname))


def _comparable(entry: ServiceEntry, field: str):
    value = getattr(entry, field)
    if field == "key_fields":
        return tuple(item.model_dump(exclude={"label"}) for item in value or ())
    return value


def _compare(previous: tuple[ServiceEntry, ...], entries: tuple[ServiceEntry, ...]) -> set[str]:
    current = {entry.id: entry for entry in entries}
    older = {entry.id: entry for entry in previous}
    removed = older.keys() - current.keys()
    for identifier in sorted(removed):
        print(f"removed: {identifier}")
    for identifier in sorted(older.keys() & current.keys()):
        before, after = older[identifier], current[identifier]
        fields = [field for field in _TESTED if _comparable(before, field) != _comparable(after, field)]
        if fields:
            print(f"changed: {identifier}: {', '.join(fields)}; tested day: {after.verified or 'unset'}")
        if _hosts(before) != _hosts(after):
            print(f"identity: {identifier}: hosts changed")
        if before.client_key != after.client_key:
            print(f"identity: {identifier}: client key changed")
        if _credential_names(before) != _credential_names(after):
            print(f"identity: {identifier}: key field names changed")
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--notes", type=Path)
    parser.add_argument("--tenant", type=Path)
    parser.add_argument("--name-today")
    parser.add_argument("--new-name", action="store_true")
    args = parser.parse_args(argv)
    if args.notes and not args.previous:
        parser.error("--notes requires --previous")
    from deerflow.config.identity_pack import read_identity

    lines, attention = read_identity(args.directory).report(args.name_today, args.tenant, new_name=args.new_name)
    for line in lines:
        print(line)
    catalogue = load_service_pack(args.directory)
    print(pack_summary(catalogue))
    import os

    from deerflow.config.channel_catalog import load_channels

    for line in load_providers(args.directory, os.environ.get("HARTMESH_MODEL_VERIFY") == "on").lines():
        print(line)
    for line in load_channels(args.directory, os.environ.get("HARTMESH_CHANNEL_VERIFY") == "on").lines():
        print(line)
    themes = load_themes(args.directory)
    print(themes.summary())
    for line in themes.problems:
        print(line)
    if args.previous and args.previous.is_dir():
        previous = load_themes(args.previous)
        for theme in sorted(previous.records.keys() - themes.records.keys()):
            print(f"removed theme: {theme}")
    if catalogue.report.state != "ready":
        return 1
    entries = catalogue.valid_entries()
    for entry in sorted(entries, key=lambda item: item.id):
        if entry.verified:
            print(f"offered: {entry.id}: {entry.verified}")
        else:
            print(f"awaiting test: {entry.id}")
    for identifier, _ in catalogue.report.left_out:
        print(f"left out: {identifier}")
    if args.previous:
        try:
            removed = _compare(_previous_entries(args.previous), entries)
            notes = args.notes.read_text(encoding="utf-8") if args.notes else None
        except (OSError, ValueError, TypeError, AttributeError) as error:
            print(f"Cannot compare service packs: {error.__class__.__name__}", file=sys.stderr)
            return 1
        if notes is not None:
            missing = sorted(identifier for identifier in removed if not re.search(rf"(?<![\w-]){re.escape(identifier)}(?![\w-])", notes))
            if missing:
                print(f"Name the removed service ids in the notes: {', '.join(missing)}", file=sys.stderr)
                return 1
    return int(attention)


if __name__ == "__main__":
    raise SystemExit(main())
