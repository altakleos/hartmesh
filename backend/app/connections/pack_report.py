"""Compare service packs without loading either into the Gateway."""

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from deerflow.config import synth_start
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
    "actions",
)


def _previous_entries(path: Path) -> tuple[ServiceEntry, ...]:
    if path.is_dir():
        if not (path / "connections").exists() and any((path / name).is_dir() for name in ("services", "clients", "pictures")):
            print("Previous layout detected. Services were not compared.")
            return ()
        catalogue = load_service_pack(path)
        if catalogue.report.state != "ready":
            raise ValueError("Previous pack cannot be read")
        return catalogue.valid_entries()
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("version") != 1 or not isinstance(document.get("services"), list):
        raise ValueError("Expected a service pack directory or a version 1 catalogue file")
    known = ServiceEntry.model_fields.keys() - (set() if synth_start.SYNTH_START_READY else {"actions"})
    return tuple(ServiceEntry.model_validate({field: value for field, value in item.items() if field in known}) for item in document["services"])


def _credential_names(entry: ServiceEntry) -> frozenset[str]:
    return frozenset(field.name for field in entry.key_fields or ())


def _hosts(entry: ServiceEntry):
    destinations = [urlsplit(getattr(entry, field) or "") for field in _ADDRESSES]
    return [(url.hostname, url.port) for url in destinations]


def _comparable(entry: ServiceEntry, field: str):
    value = getattr(entry, field)
    if field == "key_fields":
        return tuple(item.model_dump(exclude={"label"}) for item in value or ())
    return value


def _compare(previous: tuple[ServiceEntry, ...], entries: tuple[ServiceEntry, ...]) -> set[str]:
    current = {entry.id: entry for entry in entries}
    older = {entry.id: entry for entry in previous}
    affected = older.keys() - current.keys()
    for identifier in sorted(affected):
        print(f"removed: {identifier}")
    for identifier in sorted(older.keys() & current.keys()):
        before, after = older[identifier], current[identifier]
        fields = [field for field in _TESTED if _comparable(before, field) != _comparable(after, field)]
        if fields:
            print(f"changed: {identifier}: {', '.join(fields)}; tested day: {after.verified or 'unset'}")
        changes = []
        if _hosts(before) != _hosts(after):
            changes.append("hosts changed")
        if before.client_key != after.client_key:
            changes.append("client key changed")
        if _credential_names(before) != _credential_names(after):
            changes.append("key field names changed")
        if before.token_endpoint != after.token_endpoint:
            changes.append("token endpoint changed")
        if {k.name: (k.header, k.prefix) for k in before.key_fields or ()} != {k.name: (k.header, k.prefix) for k in after.key_fields or ()}:
            changes.append("key delivery changed")
        if changes:
            affected.add(identifier)
        for reason in changes:
            print(f"identity: {identifier}: {reason}")
    return affected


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
    from deerflow.access.team_pack import read_proposal
    from deerflow.config.identity_pack import read_identity
    from deerflow.config.prompt_pack import read_prompts

    lines, attention = read_identity(args.directory).report(args.name_today, args.tenant, new_name=args.new_name)
    for line in lines:
        print(line)
    prompts = read_prompts(args.directory)
    for line in prompts.lines():
        print(line)
    attention |= prompts.invalid
    proposal = read_proposal(args.directory)
    print(proposal.report() + " (offline check, permissions unchanged)")
    attention |= bool(proposal.fault)
    catalogue = load_service_pack(args.directory)
    attention |= bool(catalogue.description_faults)
    attention |= bool(catalogue.review_faults)
    print(pack_summary(catalogue))
    for problem in catalogue.report.problems:
        print(problem)
    # The digest leaves out pack.json, so the address and its change are named here.
    apps = catalogue.shared_apps()
    import os

    from app.connections.sign_in_service import left_out_line
    from deerflow.config import channel_catalog

    channels = channel_catalog.load_channels(args.directory, os.environ.get("HARTMESH_CHANNEL_VERIFY") == "on")
    if catalogue.sign_in_address or apps or channels.shared or channels.left_out:
        print(f"sign-in service: address {catalogue.sign_in_address or 'missing'}")
    for key, app in apps.items():
        print(f"{key}: the provider's app: {f'tested {app.verified}' if app.verified else 'awaiting test'}")
    for name, app in channels.shared.items():
        print(f"chat app {name}: the provider's app: {f'tested {app.verified}' if app.verified else 'awaiting test'}{'' if app.permissions else '; no usable list of permissions'}")
    for name in sorted(channels.left_out):
        print(left_out_line(name))
    if args.previous and args.previous.is_dir():
        for name in sorted(channel_catalog.load_channels(args.previous).shared.keys() - channels.shared.keys()):
            print(f"removed: chat app {name}: the provider's app")
        before = load_service_pack(args.previous)
        for change in catalogue.description_changes(before):
            print(change)
        for change in catalogue.review_changes(before):
            print(change)
        if before.sign_in_address != catalogue.sign_in_address:
            print(f"changed: sign-in service address: {before.sign_in_address or 'none'} to {catalogue.sign_in_address or 'none'}")
        for key in sorted(before.shared_apps().keys() - apps.keys()):
            print(f"removed: {key}: the provider's app")
    from app.gateway import first_page
    from deerflow.config import job_catalog, synth_start
    from deerflow.config.starter_catalog import report_lines

    if first_page.FIRST_PAGE_READY:
        for line in report_lines(args.directory, args.tenant):
            print(line)
    if synth_start.SYNTH_START_READY:
        for line in job_catalog.report_lines(args.directory, args.tenant, catalogue):
            print(line)
    for line in load_providers(args.directory, os.environ.get("HARTMESH_MODEL_VERIFY") == "on").lines():
        print(line)
    for line in channels.lines():
        print(line)
    themes = load_themes(args.directory)
    print(themes.summary())
    for line in themes.problems:
        print(line)
    if args.previous and args.previous.is_dir():
        previous = load_themes(args.previous)
        for theme in sorted(previous.records.keys() - themes.records.keys()):
            print(f"removed theme: {theme}")
    from deerflow.config.model_lists import ListFault, read_lists, resolve_lists

    try:
        inputs = read_lists(args.directory, None)
        if inputs[1] is not None:
            from app.gateway.provider_keys.profile import _load_renderer

            renderer = _load_renderer(Path(__file__).resolve().parents[3] / "deploy/compose/gateway/render_config.py")
            resolve_lists(inputs, (), {}, renderer.validate_model_entry)
    except ListFault as error:
        print(error)
        attention = True
    if catalogue.report.state != "ready":
        return 1
    entries = catalogue.valid_entries()
    for entry in sorted(entries, key=lambda item: item.id):
        if entry.verified:
            print(f"offered: {entry.id}: {entry.verified}")
        else:
            print(f"awaiting test: {entry.id}")
    for entry in sorted(entries, key=lambda item: item.id):
        if entry.actions:
            print(f"with a choice: {entry.id}: tools sorted {entry.actions.sorted}")
    for identifier, _ in catalogue.report.left_out:
        print(f"left out: {identifier}")
    if args.previous:
        try:
            affected = _compare(_previous_entries(args.previous), entries)
            notes = args.notes.read_text(encoding="utf-8") if args.notes else None
        except (OSError, ValueError, TypeError, AttributeError) as error:
            print(f"Cannot compare service packs: {error.__class__.__name__}", file=sys.stderr)
            return 1
        if affected:
            missing = sorted(identifier for identifier in affected if not re.search(rf"(?<![\w-]){re.escape(identifier)}(?![\w-])", notes or ""))
            if missing:
                print(f"Name the affected service ids in the notes: {', '.join(missing)}", file=sys.stderr)
                return 1
    return int(attention)


if __name__ == "__main__":
    raise SystemExit(main())
