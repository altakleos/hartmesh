"""Qualify existing ordinary storage for case-sensitive logical thread IDs. Defaults to a read-only plan."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import func, inspect, select
from sqlalchemy.exc import SQLAlchemyError

from deerflow.config.app_config import get_app_config
from deerflow.config.paths import _validate_user_id
from deerflow.persistence.engine import close_engine, get_session_factory, init_engine_from_config
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.directory_upgrade import DirectoryUpgradeRequired, OwnershipInventoryRequired, StorageLayout, gateway_storage_layout, migrate_thread_storage
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.utils.thread_id import validate_thread_id


async def read_database_inventory(session, inventory_path: Path | None = None) -> dict[str, str | None]:
    connection = await session.connection()
    tables = await connection.run_sync(lambda conn: set(inspect(conn).get_table_names()))
    if RunRow.__tablename__ in tables:
        live = select(RunRow.run_id).where(RunRow.lease_expires_at > func.now()).limit(1)
        if await session.scalar(live) is not None:
            raise DirectoryUpgradeRequired("An unexpired run lease remains. Drain writers and let their leases expire.")
    owners = {}
    if ThreadMetaRow.__tablename__ in tables:
        owners = dict((await session.execute(select(ThreadMetaRow.thread_id, ThreadMetaRow.user_id))).tuples().all())
    if inventory_path is not None:
        load_inventory(inventory_path, owners)
    if RunRow.__tablename__ in tables:
        # A run records a historical spelling even when its thread row is gone.
        # The run's requester is not necessarily the owner of the files.
        for tid in await session.scalars(select(RunRow.thread_id).distinct()):
            owners.setdefault(tid, None)
    return owners


async def configured_inventory(database, inventory_path: Path | None) -> dict[str, str | None]:
    try:
        await init_engine_from_config(database, read_only=True)
        sf = get_session_factory()
        if sf is None:
            owners = {}
            if inventory_path is not None:
                load_inventory(inventory_path, owners)
            return owners
        async with sf() as session:
            return await read_database_inventory(session, inventory_path)
    finally:
        await close_engine()


def load_inventory(path: Path, owners: dict[str, str | None]) -> None:
    """Supplement missing metadata without overriding a recorded owner."""
    records = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(records, list):
        raise ValueError("Expected a JSON list of thread_id/user_id records")
    seen = set()
    for item in records:
        if not isinstance(item, dict) or set(item) != {"thread_id", "user_id"}:
            raise ValueError("Each inventory record must contain thread_id and user_id")
        tid = validate_thread_id(item["thread_id"])
        if tid in seen:
            raise ValueError(f"Duplicate thread ID in inventory: {tid}")
        seen.add(tid)
        owner = item["user_id"]
        if owner is not None:
            if not isinstance(owner, str):
                raise ValueError(f"Invalid owner for {tid}")
            _validate_user_id(owner)
        if tid in owners and owners[tid] != owner:
            raise ValueError(f"Conflicting ownership records for {tid}")
        owners[tid] = owner


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    selected = parser.add_mutually_exclusive_group()
    selected.add_argument("--jsonl-bucket", type=Path, help="Qualify only this existing custom JSONL threads bucket")
    selected.add_argument("--threads-bucket", type=Path, action="append", help="Qualify only these existing ordinary provisioner hostPath buckets, mounted in this namespace (repeatable)")
    parser.add_argument("--inventory", type=Path, help="Reviewed historical thread IDs and owners to supplement missing database metadata")
    parser.add_argument("--apply", action="store_true", help="Apply the reviewed renames and mark the selected storage qualified")
    parser.add_argument("--offline", action="store_true", help="Confirm every Gateway, embedded client, sandbox and provisioner using these volumes is stopped and all storage leases drained")
    args = parser.parse_args(argv)
    if args.apply and not args.offline:
        parser.error("--apply requires --offline")
    try:
        config = get_app_config()
        if args.jsonl_bucket is not None:
            bucket = args.jsonl_bucket.absolute()
            if not bucket.is_dir():
                raise FileNotFoundError(f"Selected JSONL threads bucket does not exist: {bucket}")
            layout = StorageLayout(None, jsonl_bucket=bucket)
        elif args.threads_bucket:
            layout = StorageLayout(None, provisioner_buckets=tuple(p.absolute() for p in args.threads_bucket))
        else:
            layout = gateway_storage_layout(config.run_events.backend)
        try:
            moves = migrate_thread_storage(layout, {}, apply=args.apply)
        except OwnershipInventoryRequired:
            owners = asyncio.run(configured_inventory(config.database, args.inventory))
            moves = migrate_thread_storage(layout, owners, apply=args.apply)
    except (ValueError, OSError, DirectoryUpgradeRequired, SQLAlchemyError) as exc:
        print(exc, file=sys.stderr)
        return 1
    for source, destination in moves:
        print(f"{source} -> {destination}")
    noun = "directory" if len(moves) == 1 else "directories"
    print(f"{len(moves)} {noun} {'moved' if args.apply else 'to move'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
