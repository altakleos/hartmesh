"""Provider-only interactive capture. No arguments can name a person or a destination."""

import asyncio
import getpass
import hashlib
import json
import logging
import os
import tempfile
import warnings
from pathlib import Path

from sqlalchemy import select

from app.connections.probes import check
from app.gateway.auth.config import existing_signing_key
from app.gateway.auth.jwt import TokenPayload, decode_token
from app.gateway.auth.mode import require_live_account
from app.gateway.auth_disabled import is_auth_disabled
from app.gateway.deps import validate_resolved_session_user
from deerflow.mcp.service_catalog import load_service_pack
from deerflow.mcp.service_connections import account_active, set_connection_store
from deerflow.mcp.tool_reviews import MAX_BYTES, MAX_TOOLS, capture_listing, parse_reviews, service_identity, version, wording_only
from deerflow.persistence.service_connections.model import ServiceConnectionRow
from deerflow.persistence.user.access import holds_admin_role
from deerflow.persistence.user.model import UserRow


def _terminal():
    # Refuse getpass's echoing fallback, even if /dev/tty disappears.
    screen = open("/dev/tty", "w", encoding="ascii", buffering=1)

    def ask(prompt):
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass(prompt + " ", stream=screen)

    return screen, ask


def _directory():
    return Path(tempfile.mkdtemp(prefix="provider-review-", dir="/tmp"))


def _publish(entry, data):
    directory = _directory()
    target = directory / (entry.id + ".json")
    with tempfile.NamedTemporaryFile(dir=directory) as stage:
        stage.write(data)
        stage.flush()
        os.fsync(stage.fileno())
        # Atomic publication without clobbering even a dangling symlink.
        os.link(stage.name, target)
    return target


def _authority(service, entry, scope, token):
    """Revalidate the session against the same database as Check, including identity ceilings."""
    payload = decode_token(token)
    if not isinstance(payload, TokenPayload):
        raise ValueError
    with service.store.transaction() as db:
        user = db.get(UserRow, payload.sub)
        if not user or not account_active(db, user.id) or validate_resolved_session_user(user, payload):
            raise ValueError
        require_live_account(user)
        if scope == "company" and not holds_admin_role(db, user):
            raise ValueError
        row = db.scalars(select(ServiceConnectionRow).where(ServiceConnectionRow.scope == scope, ServiceConnectionRow.service_id == entry.id, ServiceConnectionRow.owner_user_id == (user.id if scope == "personal" else None))).one()
        # Reject a reflected credential or personal label before inspection or serialization.
        private = {token, row.account_label, user.display_name, user.email, user.id, row.id, row.owner_user_id, row.connected_by, row.client_id}
        for column, _, value in service.store.inspect_credentials(row):
            if not value:
                raise ValueError
            if row.method == "key" and column == "access_token_enc":
                private.update(json.loads(value.key).values())
            else:
                private.add(value.key)
        if row.method == "sign-in":
            registration = service.store.registration(db, entry.client_key, row.client_origin)
            if registration:
                private.update((registration.client_id, registration.secret))
        return (user.id, row.id, row.connected_at, row.version), private


def _encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _contains_private(value, private):
    if isinstance(value, dict):
        return any(_contains_private(key, private) or _contains_private(item, private) for key, item in value.items())
    if isinstance(value, list):
        return any(_contains_private(item, private) for item in value)
    return isinstance(value, str) and any(part and part in value for part in private)


async def _listing(service, entry, scope, token, expected=None):
    before, private = _authority(service, entry, scope, token)
    if expected and expected != before:
        raise ValueError
    with capture_listing() as capture:
        result = await check(service, entry.id, scope, before[0])
    tools = capture.tools
    after, current = _authority(service, entry, scope, token)
    if before != after or result.get("state") != "connected" or result.get("problem") is not None:
        raise ValueError
    if len(tools) > MAX_TOOLS or len(_encoded(tools)) > MAX_BYTES or _contains_private(tools, private | current):
        raise ValueError
    listing = {tool["name"]: tool for tool in tools}
    if len(listing) != len(tools) or sorted(capture.names) != sorted(result["tool_names"]) or result["tool_count"] != len(capture.names) or not capture.digest:
        raise ValueError
    return after, listing, (capture.digest, {name: version(tool) for name, tool in listing.items()})


def _show(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False)


def _changes(old, new, path=()):
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(old.keys() | new.keys()):
            part = (*path, key)
            if key not in old:
                yield f"+ {_show(part)} {_show(new[key])}"
            elif key not in new:
                yield f"- {_show(part)} {_show(old[key])}"
            else:
                yield from _changes(old[key], new[key], part)
    elif _show(old) != _show(new):
        # Replace an array as a unit so reordering and repeated items are unambiguous.
        yield f"~ {_show(path)} {_show(old)} -> {_show(new)}"


def _inspect(screen, ask, listing, reviews):
    records = {}
    decisions = []
    for name, review in reviews.items():
        records[name] = {"approved": list(review.approved.values())}
        if review.use:
            records[name]["use"] = review.use
    for name in sorted(set(reviews) - set(listing)):
        print("absent from listing (kept)", _show(name), file=screen)
    for name, tool in sorted(listing.items()):
        review = reviews.get(name)
        approved = review.approved if review else {}
        key = version(tool)
        print("Current", _show(name), key, _show(tool), file=screen)
        record = records.get(name, {"approved": []})
        if approved:
            base = review.use or next(reversed(approved))
            if len(approved) > 1:
                for i, identifier in enumerate(approved, 1):
                    print(i, identifier, "selected" if identifier == review.use else "", file=screen)
                index = ask(f"Compare with number, Enter for {base} or cancel")
                if index == "cancel":
                    return None
                if index:
                    if index not in {str(i) for i in range(1, len(approved) + 1)}:
                        raise ValueError
                    base = list(approved)[int(index) - 1]
            old = approved[base]
            print("Reviewed", base, _show(old), file=screen)
            print("unchanged" if base == key else "wording only" if wording_only(old, tool) else "structural", file=screen)
            budget = MAX_BYTES
            for line in _changes(old, tool):
                budget -= len(line) + 1
                if budget < 0:
                    raise ValueError
                print(line, file=screen)
        else:
            print("addition", file=screen)
        print("Current wording selection", record.get("use", "Review changes"), file=screen)
        options = "approve, use, withdraw reviewed baseline" if approved else "approve, use"
        action = ask(f"{options}, Enter to skip or cancel")
        if action == "cancel":
            return None
        if not action:
            continue
        if action == "withdraw" and approved:
            key = base
            record["approved"] = [item for identifier, item in approved.items() if identifier != base]
            if record.get("use") == base:
                del record["use"]
        elif action in ("approve", "use"):
            if key not in approved:
                record["approved"].append(tool)
            if action == "use":
                record["use"] = key
        else:
            raise ValueError
        if record["approved"]:
            records[name] = record
        else:
            del records[name]
        decisions.append([name, key, action, record.get("use", "Review changes")])
    return records, decisions


async def _review(service, entry, scope, screen, ask):
    token = ask("Session cookie for your provider test account")
    stamp, listing, keys = await _listing(service, entry, scope, token)
    identity = service_identity(entry)
    print("Provider test", entry.id, scope, identity, _show(entry.mcp_url), "Nothing selected", file=screen)
    choices = _inspect(screen, ask, listing, service.catalog.reviews.get(entry.id, {}))
    if not choices or not choices[1]:
        return {"note": "no candidate written", "selected": 0}
    records, decisions = choices
    candidate = {"service": entry.id, "identity": identity, "version": 1, "tools": records}
    data = _encoded(candidate)
    if len(data) > MAX_BYTES or parse_reviews(json.loads(data), entry)[1]:
        raise ValueError
    code = hashlib.sha256(_encoded([candidate, scope, decisions, keys])).hexdigest()[:12]
    print("Candidate", entry.id, scope, identity, file=screen)
    for withdrawal, heading in ((False, "Approvals"), (True, "Withdrawals")):
        items = [item for item in decisions if (item[2] == "withdraw") == withdrawal]
        print(heading, len(items), file=screen)
        for decision in items:
            print(_show(decision), file=screen)
    if ask(f"Type {code} to save these choices or Enter to cancel") != code:
        return {"note": "no candidate written", "selected": 0}
    _, _, fresh = await _listing(service, entry, scope, token, stamp)
    current = load_service_pack(Path(service.catalog.report.source), verification=True)
    if fresh != keys or current.report != service.catalog.report or current.review_faults or _authority(service, entry, scope, token)[0] != stamp:
        raise ValueError
    path = _publish(entry, data)
    return {"note": "candidate only", "candidate": str(path), "selected": len(decisions)}


def review(service, service_id, scope):
    if not service.verification or not service.catalog.verification or scope not in {"company", "personal"} or is_auth_disabled() or not existing_signing_key():
        raise ValueError
    # The companion binds the catalogue contract. The authorized probe uses the connection's actual origin.
    entry = service.catalog.entry(service_id, "own")
    if not entry or service.catalog.review_faults or service.catalog.report.state != "ready":
        raise ValueError
    screen, ask = _terminal()
    previous = set_connection_store(service.store)
    level = logging.root.manager.disable
    try:
        # CLI process only. Even normal verification can otherwise log names.
        logging.disable(logging.CRITICAL)
        return asyncio.run(_review(service, entry, scope, screen, ask))
    finally:
        logging.disable(level)
        set_connection_store(previous)
        screen.close()
